# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The dynamics-mujoco provider: ``dynamics/hold`` with MuJoCo (mujoco-core 4.2.0, Apache-2.0; design-v8.8 M6.9b;
O29 (c)).

One request runs one motion case. Its input is ``DynamicsHoldInput`` with its ``bodies``: every joint of the scene,
gravity, ``duration_s``, the payloads and each part occurrence's placement, mass and inertia. The model is ``scene.py``'s:
contacts off, the held joints free but for their declared dry friction and damping, every other joint welded at its
start. The run is ``run.py``'s: fixed steps that end at the duration, single-threaded, bounded in wall time by one
deadline that starts before the scene is built and is checked again before a drift is returned. The output is
``DynamicsHoldOutput``, one drift for each held joint in the request's joint order, in degrees or mm, with
coverage ``pass``: a drift is a measurement, and the host judges it against the requirement's limit.

- Work past its bound (``run.BOUND_S``), the scene's building included, is ``fail`` with the reason
  ``motion.timeout`` and no output.
- The request is refused with ``invalid-params`` before any run when its input breaks ``DynamicsHoldInput`` (read as
  a receiver reads it), names no ``bodies`` or a body without ``inertia_g_mm2``, or gives a scene the model can't be
  built from (``scene.SceneError``), such as one that names a body or a joint twice.
- A run MuJoCo didn't take as asked (a value that isn't finite, a warning it counted, such as the reset after a bad
  velocity, or a clock that slipped) is ``internal-error``: no drift is better than a wrong one.

The provider takes one request at a time, writes no file and reads none."""

from __future__ import annotations

import importlib.metadata
from typing import Any, Final

from benchhand_provider import (
    Context,
    Coverage,
    HookParamsBase,
    HookResultBase,
    Needs,
    ProtocolError,
    Provider,
    ProviderOptions,
    contract,
)

from . import run
from .probe import probe
from .scene import SceneError, scene_of

NAME = "dynamics-mujoco"
VERSION = "1.0.0"
INPUT_DEFINITION = "DynamicsHoldInput"
OUTPUT_DEFINITION = "DynamicsHoldOutput"
TIMEOUT = "motion.timeout"
LIBRARY_VERSION = importlib.metadata.version("mujoco-core")
CONTRACT: Final = "provider protocol 2.18.0"

provider = Provider(
    NAME,
    VERSION,
    ProviderOptions(
        needs=Needs(freecad=False, chromium=False, network=False),
        optional_features=("progress", "cancel"),
        max_in_flight=1,
    ),
)


def checked_input(params: HookParamsBase) -> dict[str, Any]:
    """The request's ``input`` as a receiver reads it (protocol section 9), with its ``bodies``, or
    ``invalid-params``."""
    received, found = contract.receive(INPUT_DEFINITION, params.input)
    if found:
        first = found[0]
        raise ProtocolError(
            "invalid-params",
            f"the input breaks {INPUT_DEFINITION} at {first.pointer or '/'}: {first.message}",
            detail={"pointer": f"/input{first.pointer}", "schemaPath": first.schema_path},
        )
    if "bodies" not in received:
        raise ProtocolError(
            "invalid-params",
            f"the input names no bodies, so the run has no mass to move: send {CONTRACT}'s bodies",
        )
    bare = [each["occurrence"] for each in received["bodies"] if "inertia_g_mm2" not in each]
    if bare:
        raise ProtocolError(
            "invalid-params",
            f"the body {bare[0]} has no inertia_g_mm2, so the run can't turn it: send {CONTRACT}'s inertias",
        )
    return received


def _checked_output(output: dict[str, Any]) -> dict[str, Any]:
    """``output``, or ``internal-error`` when it breaks ``DynamicsHoldOutput``: never a result the host refuses."""
    found = contract.check(OUTPUT_DEFINITION, output)
    if found:
        first = found[0]
        raise ProtocolError(
            "internal-error",
            f"the run gave an output that breaks {OUTPUT_DEFINITION} at {first.pointer or '/'}: {first.message}",
        )
    return output


def _checkpoint(ctx: Context) -> Any:
    def check(fraction: float) -> None:
        ctx.raise_if_cancelled()
        ctx.progress(fraction=fraction, stage="simulate")

    return check


def hold_result(request: dict[str, Any], ctx: Context, bound_s: float = run.BOUND_S) -> HookResultBase:
    """The result of the checked ``request``: the drifts, or ``fail`` with ``motion.timeout`` once the work, from
    the scene's building to the output's check, passed ``bound_s``."""
    deadline = run.clock() + bound_s
    try:
        scene = scene_of(request)
    except SceneError as error:
        raise ProtocolError("invalid-params", f"the scene can't be modelled: {error}") from None
    try:
        found = run.drifts(scene, float(request["duration_s"]), _checkpoint(ctx), (deadline, bound_s))
        drift = [{"joint": each.joint, "unit": each.unit, "value": each.value} for each in found]
        output = _checked_output({"case": request["case"], "drift": drift})
        if run.clock() > deadline:
            raise run.OverBound(bound_s, float(request["duration_s"]))
    except run.OverBound as over:
        reason = f"{TIMEOUT}: {over}, so motion case {request['case']} has no drift"
        return HookResultBase(
            coverage=Coverage.model_validate({"status": "fail", "reason": reason}), artifacts=[]
        )
    except run.Diverged as error:
        raise ProtocolError("internal-error", f"the run diverged: {error}") from None
    return HookResultBase(coverage=Coverage.model_validate({"status": "pass"}), artifacts=[], output=output)


@provider.hook("dynamics", "hold")
def hold(params: HookParamsBase, ctx: Context) -> HookResultBase:
    return hold_result(checked_input(params), ctx)


provider.cli("probe")(probe(NAME))
