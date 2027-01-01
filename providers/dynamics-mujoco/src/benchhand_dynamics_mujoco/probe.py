# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``probe`` subcommand of dynamics-mujoco: ``benchhand dynamics-mujoco probe`` (bead bhn-sdf1k).

The answer is a ``ProviderProbeReport`` (``provider/probe``). The provider needs MuJoCo and nothing else, so the probe
checks two things: that ``mujoco`` imports, with the version of ``mujoco-core``, and that it steps: a free ball under
gravity, built from XML, takes one step and falls. A MuJoCo that imports and can't step is ``missing`` its
``simulation:one-step``, never ``found``. The probe reads and writes no file."""

from __future__ import annotations

import math

from benchhand_contracts.models.provider.probe_schema import ProbeFinding, ProbeNeed
from benchhand_contracts.models.provider.protocol_schema import CliRunParams
from benchhand_provider import Context, HookResultBase
from benchhand_provider import probe as reporting

STEP_NEED = "simulation:one-step"
FIX = "Rebuild the provider's environment: run benchhand doctor --warm."
BALL = "<mujoco><worldbody><body pos='0 0 1'><freejoint/><geom type='sphere' size='0.1'/></body></worldbody></mujoco>"
"""A free ball one metre up, which gravity moves at once."""


def stepped() -> ProbeNeed:
    """``simulation:one-step``: found when the ball's height after one step is finite and lower than it began."""
    try:
        import mujoco  # noqa: PLC0415 - this provider's one library

        model = mujoco.MjModel.from_xml_string(BALL)
        data = mujoco.MjData(model)
        mujoco.mj_step(model, data)
        height = float(data.qpos[2])
    except Exception:  # noqa: BLE001 - whatever MuJoCo raises, the provider can't run a motion case
        return reporting.missing(STEP_NEED)
    return (
        reporting.found(STEP_NEED) if math.isfinite(height) and height < 1.0 else reporting.missing(STEP_NEED)
    )


def checked() -> tuple[list[ProbeNeed], list[ProbeFinding]]:
    """The needs of this provider, each with what the probe found, and the findings of those it didn't."""
    library = reporting.python_module("mujoco", "mujoco-core")
    if library.state.value == "unverified":
        return [library, reporting.missing(STEP_NEED)], [reporting.module_finding("dynamics", library, FIX)]
    if library.state.value != "found":
        finding = reporting.named(
            "dynamics.mujoco_missing",
            "MuJoCo isn't importable in this provider's environment, so no motion case can run.",
            FIX,
        )
        return [library, reporting.missing(STEP_NEED)], [finding]
    step = stepped()
    if step.state.value != "found":
        finding = reporting.named(
            "dynamics.step_failed", "MuJoCo imports, and it couldn't build a ball from XML and step it.", FIX
        )
        return [library, step], [finding]
    return [library, step], []


def probe(name: str):  # noqa: ANN201 - the runtime's handler type isn't public
    """The subcommand's body for provider ``name``."""

    def run(params: CliRunParams, _ctx: Context) -> HookResultBase:
        reporting.no_arguments(params)
        needs, findings = checked()
        return reporting.probe_result(name, needs, findings)

    return run
