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
   mass, centre and inertia about that centre from its verified STEP and its density (its own, else its material's), in
   ``motion/mass/``. A part of the scene with no density, or a reply without a usable mass and inertia for every part
   or with two rows for one, sends no case: each is ``motion.not_run``, since a part left out would leave its weight
   out, and nothing tells which of two rows is the part's. A part whose ``part.toml`` declares its ``mass`` is run at
   that mass, its inertia scaled with it, and counts as known (M6.9c); it still needs a density, since the inertia
   scaled is the kernel's at that density, and its part.toml is read from the version's bytes only. A declared mass
   that is no single mass above 0 sends no case either, and each judged result names every declared mass the run
   sent, by part number, which the build's ``checks.json`` lists once with its source;
3. each case's ``dynamics/hold`` request, with the scene's ``bodies`` (each part occurrence's placement at nominal,
   mass, centre and inertia), is checked against its contract and sent in its own ``motion/<n>/`` folder, in the
   record's order. :func:`~benchhand_core.checks.motion.hold_results` judges the reply. A case where a body that
   moves with it has an inertia with a principal moment that isn't above 0, such as six zeros, isn't sent: it is
   ``motion.not_run``, since a solid that moves turns as a solid, never as a point;
4. a part whose mass is only an estimate (:attr:`MotionScene.estimated`) and that moves with a held joint of the case
   earns the case no pass (:func:`~benchhand_core.checks.motion.estimated_results`). When the case fails at the
   estimate, it is sent once more in ``motion/<n>-low/`` with each such part at the low end of its mass, its inertia
   scaled with it, and the failure stands only when that run fails too.

A build with no built scene, a cancel before the stage, or no provider port gives each case ``motion.not_run``.
Nothing here is clearance evidence: no collision check reads it."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final, Protocol

from benchhand_contracts import Finding, violations
from benchhand_contracts.models.process.check_result_schema import CheckResult, CheckResultStatus
from benchhand_contracts.models.project.assembly_schema import ProjectJoint, ProjectMotionCase
from benchhand_contracts.models.project.part_schema import PartDeclaredMass
from benchhand_contracts.models.project.requirements_schema import RequirementsFile
from benchhand_contracts.models.provider.protocol_schema import KernelMassPropsOutput
from benchhand_contracts.schema_ids import contract_id

from benchhand_core.checks import motion
from benchhand_core.kernel.link import KernelReply
from benchhand_core.kernel.replies import answer_inspect
from benchhand_core.kernel.scene import Instance
from benchhand_core.kernel.sweep_stage import SWEEP_HOOK, SWEEP_KERNEL
from benchhand_core.providers import ProviderFailure
from benchhand_core.providers.calls import HookOutcome, failed

__all__ = [
    "DYNAMICS",
    "LOW_FLOOR",
    "MASS_KERNEL",
    "MOTION_OUT",
    "MotionScene",
    "Requests",
    "low_fraction",
    "motion_results",
]

DYNAMICS: Final = "dynamics-mujoco"
"""The dynamics provider a build sends its motion cases to."""
MASS_KERNEL: Final = f"kernel-{SWEEP_KERNEL.value}"
"""The kernel provider that gives the parts' masses: the one that sweeps, which every build with joints needs."""
MOTION_OUT: Final = "motion"
LOW_FLOOR: Final = 0.001
"""The low end of an estimated mass, as a fraction of the solid mass, for a part whose infill isn't stated or is 0 %:
its walls weigh something, and the run needs a mass above 0."""
_OPERATION: Final = "mass_props"
_INPUT: Final = contract_id("provider/protocol.schema.json#/$defs/DynamicsHoldInput")
_INSPECT_OUTPUT: Final = contract_id("provider/protocol.schema.json#/$defs/KernelInspectOutput")


class Requests(Protocol):
    """The build's provider port: one ``hook`` request of ``stage`` on the provider ``name``, writing below
    ``out_dir``, which ends in the hook's outcome or the failure that kept it from being sent."""

    def request(
        self, name: str, out_dir: Path, stage: Mapping[str, Any], hook: str = ...
    ) -> HookOutcome | ProviderFailure: ...


@dataclass(frozen=True)
class MotionScene:
    """What a motion case runs over: the record's ``joints`` and ``requirements``, the built scene's ``instances``,
    each part's verified ``geometry`` entry (``PartGeometry``, as JSON) by part number, each part's ``density`` in
    g/cm^3 by part number, its own or else its material's, ``estimated``: for each part whose solid volume times
    density is only an estimate of its mass, by part number, the fraction of that mass it may weigh at least, above 0
    and below 1 (:func:`low_fraction`), and ``declared``: each part's ``mass`` as its ``part.toml`` declares it, by
    part number, which the run uses as known in place of its solid mass (M6.9c). A part that declares a mass is never
    ``estimated``."""

    joints: Mapping[str, ProjectJoint]
    requirements: RequirementsFile | None
    instances: Sequence[Instance]
    geometry: Mapping[str, Mapping[str, Any]]
    density: Mapping[str, float]
    estimated: Mapping[str, float] = field(default_factory=dict)
    declared: Mapping[str, PartDeclaredMass] = field(default_factory=dict)


def low_fraction(infill_pct: float | None) -> float:
    """The fraction of its solid mass an FDM part printed at ``infill_pct`` weighs at least: the infill's own share,
    since its walls and skins are solid, or :data:`LOW_FLOOR` when the infill isn't stated or is 0 %."""
    if infill_pct is None or not infill_pct > 0:
        return LOW_FLOOR
    return max(LOW_FLOOR, min(infill_pct, 100.0) / 100.0)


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
    """Send ``case`` with the scene's bodies in ``motion/<n>/`` and judge its reply, and, when a part that moves with
    it has an estimated mass and the case fails, once more at the low end of those masses in ``motion/<n>-low/``.
    Each judged result names the declared mass of each part the run sent at one, by part number."""
    bodies, index = sent
    paths = motion.moving(case, scene.joints, [each.path for each in scene.instances])
    flat = _flat(bodies, paths)
    if flat is not None:
        return motion.not_run(case, flat)
    nominal = _run(case, scene, (bodies, f"{MOTION_OUT}/{index + 1}"), port, folder)
    declared = {each.pn: scene.declared[each.pn] for each in scene.instances if each.pn in scene.declared}
    estimated = sorted(
        {each.pn for each in scene.instances if each.path in paths and each.pn in scene.estimated}
    )
    if not estimated:
        return motion.declared_results(nominal, declared)
    low = None
    if any(each.status is CheckResultStatus.fail for each in nominal):
        pns = {each.path: each.pn for each in scene.instances}
        lighter = [_lighter(body, scene.estimated.get(pns[body["occurrence"]])) for body in bodies]
        low = _run(case, scene, (lighter, f"{MOTION_OUT}/{index + 1}-low"), port, folder)
    return motion.declared_results(motion.estimated_results(nominal, low, estimated), declared)


def _flat(bodies: Sequence[Mapping[str, Any]], paths: set[str]) -> str | None:
    """Why the case can't be sent when a body of ``paths``, which move with it, has an inertia with a principal
    moment that isn't above 0, such as six zeros: a solid that moves turns as a solid, and a point model of it can
    show a joint still that moves. None when each has all three above 0."""
    for body in bodies:
        if body["occurrence"] in paths and not _positive_definite(body["inertia_g_mm2"]):
            return (
                f"{MASS_KERNEL} gave {body['occurrence']}, which moves with the case, an inertia with a principal "
                "moment that isn't above 0, so the run would turn it as a point"
            )
    return None


def _positive_definite(inertia: Sequence[float]) -> bool:
    """Whether the tensor ``[xx, yy, zz, xy, xz, yz]`` has each principal moment above 0, by Sylvester's rule: each
    leading minor of the matrix is above 0."""
    xx, yy, zz, xy, xz, yz = inertia
    second = xx * yy - xy * xy
    third = xx * (yy * zz - yz * yz) - xy * (xy * zz - yz * xz) + xz * (xy * yz - yy * xz)
    return xx > 0 and second > 0 and third > 0


def _lighter(body: Mapping[str, Any], fraction: float | None) -> dict[str, Any]:
    """``body`` at ``fraction`` of its mass, its inertia scaled with it and its centre kept, or as it is for None."""
    if fraction is None:
        return dict(body)
    inertia = [each * fraction for each in body["inertia_g_mm2"]]
    return {**body, "mass_g": body["mass_g"] * fraction, "inertia_g_mm2": inertia}


def _run(
    case: ProjectMotionCase,
    scene: MotionScene,
    sent: tuple[Sequence[Mapping[str, Any]], str],
    port: Requests,
    folder: Callable[[str], Path | Finding],
) -> list[CheckResult]:
    """Send ``case`` with ``bodies`` in the folder ``relative`` and judge the reply."""
    bodies, relative = sent
    request = motion.hold_input(case, scene.joints, bodies)
    broken = violations(_INPUT, request)
    if broken:
        where = broken[0].pointer or "/"
        return motion.not_run(case, f"its request breaks DynamicsHoldInput at {where}: {broken[0].message}")
    out_dir = folder(relative)
    if isinstance(out_dir, Finding):
        return motion.not_run(case, out_dir.message)
    outcome = port.request(DYNAMICS, out_dir, request, motion.HOLD_HOOK)
    hold = motion.hold_of(DYNAMICS, outcome)
    return motion.hold_results(case, scene.joints, scene.instances, scene.requirements, hold)


def _bodies(
    scene: MotionScene, port: Requests, folder: Callable[[str], Path | Finding]
) -> list[dict[str, Any]] | str:
    """Each part occurrence of the scene as a ``DynamicsBody``, its mass, centre and inertia from one ``mass_props``
    request, or why there is none."""
    pns = sorted({each.pn for each in scene.instances})
    missing = [pn for pn in pns if pn not in scene.geometry]
    if missing:
        return f"the scene places {', '.join(missing)}, which has no verified geometry in this build"
    light = [pn for pn in pns if pn not in scene.density]
    if light:
        return f"{', '.join(light)} has no material density, so the run would leave its weight out"
    declared = _declared(scene, pns)
    if isinstance(declared, str):
        return declared
    out_dir = folder(f"{MOTION_OUT}/mass")
    if isinstance(out_dir, Finding):
        return out_dir.message
    request = {
        "operation": _OPERATION,
        "geometry": [dict(scene.geometry[pn]) for pn in pns],
        "parts": pns,
        "densities": [{"pn": pn, "gPerCm3": scene.density[pn]} for pn in pns],
        "inertia": True,
    }
    masses = _masses(port.request(MASS_KERNEL, out_dir, request, SWEEP_HOOK), pns)
    if isinstance(masses, str):
        return masses
    return [
        _known(
            {
                "occurrence": each.path,
                "placement": list(each.placement),
                "mass_g": masses[each.pn][0],
                "centre_mm": list(masses[each.pn][1]),
                "inertia_g_mm2": list(masses[each.pn][2]),
            },
            declared.get(each.pn),
        )
        for each in scene.instances
    ]


def _declared(scene: MotionScene, pns: Sequence[str]) -> dict[str, float] | str:
    """The mass in grams each part of ``pns`` declares, by part number, or why the run can't use one: a declared mass
    that is an interval, or no single value above 0, gives no figure to run the part at, and its solid mass is not
    what it declares."""
    found: dict[str, float] = {}
    for pn in pns:
        mass = scene.declared.get(pn)
        if mass is None:
            continue
        value = motion.grams(mass.value)
        if value is None or not value > 0:
            return (
                f"{pn} declares a mass that is no single value of a mass above 0, so the run has none to use"
            )
        found[pn] = value
    return found


def _known(body: dict[str, Any], declared_g: float | None) -> dict[str, Any]:
    """``body`` at the mass its part declares, its inertia scaled with it and its centre kept, since the declared
    mass is the solid's own spread over the same shape; as it is when the part declares none. The body's mass is the
    declared one itself, not the kernel's times a ratio, which can round to another float (PR #1367 review r1, P0)."""
    if declared_g is None:
        return body
    scaled = _lighter(body, declared_g / body["mass_g"])
    return {**scaled, "mass_g": declared_g}


def _masses(
    outcome: HookOutcome | ProviderFailure, pns: Sequence[str]
) -> dict[str, tuple[float, Any, Any]] | str:
    """Each part's mass in grams, centre in mm and inertia in g mm^2 from the ``mass_props`` reply, or why the reply
    gives none: the raw output is judged by its schema first, and a part left out, named twice, or without a mass
    above 0 or an inertia gives none."""
    hooked = failed(outcome) if isinstance(outcome, ProviderFailure) else outcome
    raw: Any = (hooked.result or {}).get("output") if hooked.failure is None else None
    if raw is not None and violations(_INSPECT_OUTPUT, raw):
        return f"the mass_props reply of {MASS_KERNEL} breaks its contract"
    answer = answer_inspect(KernelReply(hooked, MASS_KERNEL), _OPERATION, _OPERATION)
    if not isinstance(answer.output, KernelMassPropsOutput) or hooked.coverage != "pass":
        why = answer.findings[0].message if answer.findings else hooked.reason or "no usable output"
        return f"{MASS_KERNEL} gave no masses: {why}"
    rows = _by_pn(answer.output.values.parts)
    if isinstance(rows, str):
        return rows
    found: dict[str, tuple[float, Any, Any]] = {}
    for pn in pns:
        one = _usable(rows.get(pn), pn)
        if isinstance(one, str):
            return one
        found[pn] = one
    return found


def _usable(row: Any, pn: str) -> tuple[float, Any, Any] | str:
    """``pn``'s mass, centre and inertia from its ``row``, or why the run can't use it."""
    if row is None or row.mass_g is None or not row.mass_g > 0:
        return f"{MASS_KERNEL} gave no mass above 0 for {pn}, so the run would leave its weight out"
    if row.inertia_g_mm2 is None:
        return f"{MASS_KERNEL} gave no inertia for {pn}, so the run can't turn it as the solid turns"
    return (row.mass_g, row.centre_mm, row.inertia_g_mm2)


def _by_pn(parts: Sequence[Any]) -> dict[str, Any] | str:
    """The reply's rows by part number, or why not: two rows for one part contradict each other, and list order
    is no reason to believe either."""
    rows: dict[str, Any] = {}
    for row in parts:
        if row.pn in rows:
            return f"{MASS_KERNEL} gave two masses for {row.pn}, and nothing tells which is the part's"
        rows[row.pn] = row
    return rows
