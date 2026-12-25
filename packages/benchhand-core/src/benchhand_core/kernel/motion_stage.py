# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A build's motion cases: each ``[[motion_case]]`` of the assembly run on the ``dynamics-mujoco`` provider and
judged into ``motion.hold`` (design-v8.8 M6.9b; O29 (c); bead bhn-bn3w.9.25).

:func:`motion_results` runs after the joint sweep, over the scene the ``assemble`` stage was sent and each part's
geometry as the build verified it. A version with no motion case asks nothing: no provider is leased, so a build of
it never creates the dynamics provider's environment. For a version with cases:

1. each case that :func:`~benchhand_core.checks.motion.unsendable` keeps back is judged at once, and sent nowhere;
2. for the others, one ``kernel/inspect`` ``mass_props`` request on :data:`MASS_KERNEL`'s provider gives each part's
   mass and centre from its verified STEP and its material's density, in ``motion/mass/``. A part of the scene with
   no density, or a reply without a usable mass for every part, sends no case: each is ``motion.not_run``, since a
   part left out would leave its weight out and the drift would err low;
3. each case's ``dynamics/hold`` request, with the scene's ``bodies`` (each part occurrence's placement at nominal,
   mass and centre), is checked against its contract and sent in its own ``motion/<n>/`` folder, in the record's
   order. :func:`~benchhand_core.checks.motion.hold_results` judges the reply.

A build with no built scene, a cancel before the stage, or no provider port gives each case ``motion.not_run``.
Nothing here is clearance evidence: no collision check reads it."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Protocol

from benchhand_contracts import Finding, violations
from benchhand_contracts.models.process.check_result_schema import CheckResult
from benchhand_contracts.models.project.assembly_schema import ProjectJoint, ProjectMotionCase
from benchhand_contracts.models.project.requirements_schema import RequirementsFile
from benchhand_contracts.models.provider.protocol_schema import KernelMassPropsOutput

from benchhand_core.checks import motion
from benchhand_core.kernel.link import KernelReply
from benchhand_core.kernel.replies import answer_inspect
from benchhand_core.kernel.scene import Instance
from benchhand_core.kernel.sweep_stage import SWEEP_HOOK, SWEEP_KERNEL
from benchhand_core.providers import ProviderFailure
from benchhand_core.providers.calls import HookOutcome, failed

__all__ = ["DYNAMICS", "MASS_KERNEL", "MOTION_OUT", "MotionScene", "Requests", "motion_results"]

DYNAMICS: Final = "dynamics-mujoco"
"""The dynamics provider a build sends its motion cases to."""
MASS_KERNEL: Final = f"kernel-{SWEEP_KERNEL.value}"
"""The kernel provider that gives the parts' masses: the one that sweeps, which every build with joints needs."""
MOTION_OUT: Final = "motion"
_OPERATION: Final = "mass_props"
_INPUT: Final = "https://benchhand.dev/contracts/provider/protocol.schema.json#/$defs/DynamicsHoldInput"
_INSPECT_OUTPUT: Final = (
    "https://benchhand.dev/contracts/provider/protocol.schema.json#/$defs/KernelInspectOutput"
)


class Requests(Protocol):
    """The build's provider port: one ``hook`` request of ``stage`` on the provider ``name``, writing below
    ``out_dir``, which ends in the hook's outcome or the failure that kept it from being sent."""

    def request(
        self, name: str, out_dir: Path, stage: Mapping[str, Any], hook: str = ...
    ) -> HookOutcome | ProviderFailure: ...


@dataclass(frozen=True)
class MotionScene:
    """What a motion case runs over: the record's ``joints`` and ``requirements``, the built scene's ``instances``,
    each part's verified ``geometry`` entry (``PartGeometry``, as JSON) by part number, and each part's ``density``
    in g/cm^3 by part number, from its material."""

    joints: Mapping[str, ProjectJoint]
    requirements: RequirementsFile | None
    instances: Sequence[Instance]
    geometry: Mapping[str, Mapping[str, Any]]
    density: Mapping[str, float]


def motion_results(
    cases: Sequence[ProjectMotionCase],
    scene: MotionScene | str,
    port: Requests | None,
    folder: Callable[[str], Path | Finding],
) -> list[CheckResult]:
    """The ``motion.hold`` results of every case. ``scene`` is what the cases run over, or why the build has none;
    ``folder`` makes a new folder of the job directory by its ``/``-separated path."""
    if not cases:
        return []
    if isinstance(scene, str) or port is None:
        why = scene if isinstance(scene, str) else "the build has no provider host to send it to"
        return [each for case in cases for each in motion.not_run(case, why)]
    sendable = {
        i for i, case in enumerate(cases) if motion.unsendable(case, scene.joints, scene.instances) is None
    }
    bodies: list[dict[str, Any]] | str = []
    if sendable:
        made = folder(MOTION_OUT)
        bodies = made.message if isinstance(made, Finding) else _bodies(scene, port, folder)
    found: list[CheckResult] = []
    for index, case in enumerate(cases):
        if index not in sendable:
            found.extend(motion.hold_results(case, scene.joints, scene.instances, scene.requirements, None))
        elif isinstance(bodies, str):
            found.extend(motion.not_run(case, bodies))
        else:
            found.extend(_held(case, scene, (bodies, index), port, folder))
    return found


def _held(
    case: ProjectMotionCase,
    scene: MotionScene,
    sent: tuple[list[dict[str, Any]], int],
    port: Requests,
    folder: Callable[[str], Path | Finding],
) -> list[CheckResult]:
    """Send ``case`` with the scene's bodies in ``motion/<n>/`` and judge its reply."""
    bodies, index = sent
    request = motion.hold_input(case, scene.joints, bodies)
    broken = violations(_INPUT, request)
    if broken:
        where = broken[0].pointer or "/"
        return motion.not_run(case, f"its request breaks DynamicsHoldInput at {where}: {broken[0].message}")
    out_dir = folder(f"{MOTION_OUT}/{index + 1}")
    if isinstance(out_dir, Finding):
        return motion.not_run(case, out_dir.message)
    outcome = port.request(DYNAMICS, out_dir, request, motion.HOLD_HOOK)
    hold = motion.hold_of(DYNAMICS, outcome)
    return motion.hold_results(case, scene.joints, scene.instances, scene.requirements, hold)


def _bodies(
    scene: MotionScene, port: Requests, folder: Callable[[str], Path | Finding]
) -> list[dict[str, Any]] | str:
    """Each part occurrence of the scene as a ``DynamicsBody``, its mass from one ``mass_props`` request, or why
    there is none."""
    pns = sorted({each.pn for each in scene.instances})
    missing = [pn for pn in pns if pn not in scene.geometry]
    if missing:
        return f"the scene places {', '.join(missing)}, which has no verified geometry in this build"
    light = [pn for pn in pns if pn not in scene.density]
    if light:
        return f"{', '.join(light)} has no material density, so the run would leave its weight out"
    out_dir = folder(f"{MOTION_OUT}/mass")
    if isinstance(out_dir, Finding):
        return out_dir.message
    request = {
        "operation": _OPERATION,
        "geometry": [dict(scene.geometry[pn]) for pn in pns],
        "parts": pns,
        "densities": [{"pn": pn, "gPerCm3": scene.density[pn]} for pn in pns],
    }
    masses = _masses(port.request(MASS_KERNEL, out_dir, request, SWEEP_HOOK), pns)
    if isinstance(masses, str):
        return masses
    return [
        {
            "occurrence": each.path,
            "placement": list(each.placement),
            "mass_g": masses[each.pn][0],
            "centre_mm": list(masses[each.pn][1]),
        }
        for each in scene.instances
    ]


def _masses(outcome: HookOutcome | ProviderFailure, pns: Sequence[str]) -> dict[str, tuple[float, Any]] | str:
    """Each part's mass in grams and centre in mm from the ``mass_props`` reply, or why the reply gives none: the raw
    output is judged by its schema first, and a part left out or without a mass above 0 gives none."""
    hooked = failed(outcome) if isinstance(outcome, ProviderFailure) else outcome
    raw: Any = (hooked.result or {}).get("output") if hooked.failure is None else None
    if raw is not None and violations(_INSPECT_OUTPUT, raw):
        return f"the mass_props reply of {MASS_KERNEL} breaks its contract"
    answer = answer_inspect(KernelReply(hooked, MASS_KERNEL), _OPERATION, _OPERATION)
    if not isinstance(answer.output, KernelMassPropsOutput) or hooked.coverage != "pass":
        why = answer.findings[0].message if answer.findings else hooked.reason or "no usable output"
        return f"{MASS_KERNEL} gave no masses: {why}"
    rows = {row.pn: row for row in answer.output.values.parts}
    found: dict[str, tuple[float, Any]] = {}
    for pn in pns:
        row = rows.get(pn)
        if row is None or row.mass_g is None or not row.mass_g > 0:
            return f"{MASS_KERNEL} gave no mass above 0 for {pn}, so the run would leave its weight out"
        found[pn] = (row.mass_g, row.centre_mm)
    return found
