# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``motion.hold`` check: how far each held joint of a motion case drifts (design-v8.8 M6.9a; O29 (c); bead
bhn-bn3w.9.24).

A ``[[motion_case]]`` of ``assembly.toml`` holds some joints at a start pose under gravity and the payloads for its
``duration``. A ``dynamics`` provider runs it (``dynamics/hold``) and returns one drift for each held joint, in
degrees for a revolute joint and mm for a prismatic one. Each held joint is one subject, ``<case>/<joint>``
(:func:`benchhand_core.checks.expected.hold_subject`), and :func:`hold_results` gives one :class:`CheckResult` for it:

- with a drift, ``measured`` carries it as the quantity ``drift``, and the status judges it against the limit of
  every requirement whose ``quantity`` is ``drift`` and whose ``verified_by`` names the subject: ``pass`` when it lies
  within each, ``fail`` when it lies outside any, and ``unknown`` with ``limit.missing`` when no requirement gives a
  limit, or one gives a limit whose unit can't bound the joint's drift;
- a held joint with no ``friction_nm`` has no figure to hold it: every held joint of its case is ``unknown`` with
  ``motion.friction_missing``, and the case is never sent, since a frictionless joint moves the others too;
- a case that names a joint the record doesn't hold, holds a fixed joint, starts a joint outside its range (the
  case's ``start`` where it gives one, the joint's ``nominal`` where it doesn't, the same start the request sends), or
  puts a payload on an instance path no part of the built scene has, or has a duration or a payload mass that is no
  single value of a time or a mass, is ``unknown`` with ``motion.case_invalid``, and is never sent either;
- a case the provider didn't answer with a usable output is ``unknown`` with ``motion.not_run``, and a reply that
  contradicts the request (another case, a joint left out or added, a unit that isn't the joint's, a drift that is no
  finite number) is ``unknown`` with ``motion.reply_inconsistent``. Nothing is credited from either;
- a case whose run passed its bound of time, the provider's own (a ``fail`` whose reason starts ``motion.timeout``)
  or the host's hook deadline, is ``unknown`` with ``motion.timeout``;
- a case where a part that moves with a held joint has only an estimated mass, such as an FDM part's solid volume
  times its density, whose infill makes the real mass lower by an unknown amount (:func:`estimated_results`), earns no
  ``pass``: it is ``unknown`` with ``motion.mass_estimated``, its drift kept in ``measured`` as information. Opposing
  loads mean a heavier part doesn't bound the drift, so a lighter one can move a joint the estimate holds. A ``fail``
  stays one only when the case fails at the low end of every estimated mass too; otherwise it is ``unknown`` the same
  way. A part whose ``part.toml`` declares its ``mass``, weighed or a slicer's figure for the print settings, has a
  known mass, and the run uses it (M6.9c).

A drift is simulated motion and never clearance evidence: no collision check reads this module. :func:`hold_input`
builds the request, with the record's quantities in the wire's seconds and grams and the built scene's bodies, and
:func:`hold_of` reads the hook's reply. A build dispatches each case (:mod:`benchhand_core.kernel.motion_stage`)."""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction
from typing import Any, Final

from benchhand_contracts import violations
from benchhand_contracts.models.common.quantity_schema import Quantity, Quantity4, Units
from benchhand_contracts.models.process.check_result_schema import (
    CheckResult,
    CheckResultMeasured,
    CheckResultMilestone,
    CheckResultStatus,
)
from benchhand_contracts.models.project.assembly_schema import (
    ProjectJoint,
    ProjectJointType,
    ProjectMotionCase,
    ProjectMotionJoint,
    ProjectMotionPayload,
)
from benchhand_contracts.models.project.part_schema import PartDeclaredMass
from benchhand_contracts.models.project.requirements_schema import (
    ProjectRequirementLimit1,
    ProjectRequirementLimit2,
    RequirementsFile,
)
from benchhand_contracts.models.provider.protocol_schema import DynamicsDrift, DynamicsHoldOutput
from benchhand_contracts.quantity import UnitEntry, unit_entry
from benchhand_contracts.schema_ids import contract_id

from benchhand_core.checks.expected import hold_subject
from benchhand_core.checks.limits import of_requirement
from benchhand_core.checks.mass import LIMIT_MISSING
from benchhand_core.kernel.scene import Instance
from benchhand_core.providers import ProviderFailure
from benchhand_core.providers.calls import HookOutcome, failed
from benchhand_core.providers.diagnostics import PROVIDER_TIMEOUT

__all__ = [
    "CASE_INVALID",
    "CHECK",
    "FRICTION_MISSING",
    "HOLD_HOOK",
    "MASS_ESTIMATED",
    "NOT_RUN",
    "QUANTITY",
    "REPLY_INCONSISTENT",
    "TIMEOUT",
    "Blocked",
    "DynamicsHold",
    "hold_input",
    "hold_of",
    "declared_results",
    "declared_rows",
    "estimated_results",
    "grams",
    "hold_results",
    "moving",
    "not_run",
    "unsendable",
]

CHECK: Final = "motion.hold"
QUANTITY: Final = "drift"
HOLD_HOOK: Final = "dynamics/hold"
FRICTION_MISSING: Final = "motion.friction_missing"
CASE_INVALID: Final = "motion.case_invalid"
NOT_RUN: Final = "motion.not_run"
REPLY_INCONSISTENT: Final = "motion.reply_inconsistent"
TIMEOUT: Final = "motion.timeout"
MASS_ESTIMATED: Final = "motion.mass_estimated"

_UNITS: Final = {ProjectJointType.revolute: Units.deg, ProjectJointType.prismatic: Units.mm}
_OUTPUT: Final = contract_id("provider/protocol.schema.json#/$defs/DynamicsHoldOutput")
_MESSAGE_CAP: Final = 4000
_SECONDS: Final = "s"
_GRAMS: Final = "g"

Limit = ProjectRequirementLimit1 | ProjectRequirementLimit2


@dataclass(frozen=True)
class DynamicsHold:
    """What a ``dynamics/hold`` call came to: the ``provider`` asked, and the validated ``output``, or ``why`` the
    call gave none, with ``code``, :data:`TIMEOUT` for a run past its bound and :data:`NOT_RUN` for any other."""

    provider: str
    output: DynamicsHoldOutput | None = None
    why: str | None = None
    code: str = NOT_RUN


@dataclass(frozen=True)
class Blocked:
    """Why a motion case isn't sent: its ``code`` and ``message``."""

    code: str
    message: str


def unsendable(
    case: ProjectMotionCase, joints: Mapping[str, ProjectJoint], instances: Sequence[Instance]
) -> Blocked | None:
    """What keeps ``case`` from being sent, judged against the record's ``joints`` and the built scene's
    ``instances``, else None:
    ``motion.case_invalid`` before ``motion.friction_missing``, since a joint that isn't there has no friction to
    miss."""
    invalid = [*_joint_problems(case, joints), *_quantity_problems(case), *_payload_problems(case, instances)]
    if invalid:
        return Blocked(CASE_INVALID, f"motion case {case.id} can't be run: {'; '.join(invalid)}")
    figures = case.joint or {}
    bare = [
        joint for joint in case.held if (figures.get(joint) is None or figures[joint].friction_nm is None)
    ]
    if bare:
        message = (
            f"motion case {case.id} declares no friction_nm for {', '.join(bare)}, so nothing holds the joint"
        )
        return Blocked(FRICTION_MISSING, message)
    return None


def _joint_problems(case: ProjectMotionCase, joints: Mapping[str, ProjectJoint]) -> Iterable[str]:
    figures = case.joint or {}
    for held in case.held:
        joint = joints.get(held)
        if joint is None:
            yield f"it holds {held}, which is no joint of the assembly"
        elif joint.type is ProjectJointType.fixed:
            yield f"it holds {held}, a fixed joint, which has no pose to drift from"
    for name in figures:
        if name not in joints and name not in case.held:
            yield f"it gives figures for {name}, which is no joint of the assembly"
    yield from _start_problems(figures, joints)


def _start_problems(
    figures: Mapping[str, ProjectMotionJoint], joints: Mapping[str, ProjectJoint]
) -> Iterable[str]:
    """Each joint the request would start outside its range, by the start :func:`_start` gives it."""
    for name, joint in joints.items():
        own = figures.get(name)
        start = _start(own, joint)
        if not min(joint.range) <= start <= max(joint.range):
            how = "at" if own is not None and own.start is not None else "at its nominal"
            yield f"it starts {name} {how} {start:g}, outside its range {joint.range}"


def _payload_problems(case: ProjectMotionCase, instances: Sequence[Instance]) -> Iterable[str]:
    """A payload on an instance path that no part of the built scene has: the load would act on nothing."""
    paths = {each.path for each in instances}
    for missing in dict.fromkeys(p.occurrence for p in case.payload or [] if p.occurrence not in paths):
        yield f"it puts a payload on {missing}, which is no part occurrence of the scene"


def _quantity_problems(case: ProjectMotionCase) -> Iterable[str]:
    """A duration that is no single time, or a payload mass that is no single mass: the request can't carry it."""
    if _in(case.duration, _SECONDS) is None:
        yield f"its duration {_shown(case.duration)} is no single value of a time"
    for payload in case.payload or []:
        if _in(payload.mass, _GRAMS) is None:
            yield f"its payload on {payload.occurrence} has the mass {_shown(payload.mass)}, no single value of a mass"


def grams(figure: Quantity | Quantity4) -> float | None:
    """``figure``'s value in grams, such as a part's declared mass; None when it is an interval, no mass, or no finite
    number."""
    return _in(figure, _GRAMS)


def _in(figure: Quantity | Quantity4, unit: str) -> float | None:
    """``figure``'s value in ``unit``, such as a duration in ``s``; None when it is an interval, its unit has another
    dimension than ``unit``'s, or the value is no finite number."""
    have, want = unit_entry(figure.units.value), unit_entry(unit)
    if figure.value is None or have is None or want is None or have.dimension != want.dimension:
        return None
    value = figure.value * have.factor / want.factor
    return value if math.isfinite(value) else None


def _shown(figure: Quantity | Quantity4) -> str:
    if figure.value is not None:
        return f"{figure.value:g} {figure.units.value}"
    return f"{figure.lower:g} to {figure.upper:g} {figure.units.value}"


def _start(own: ProjectMotionJoint | None, joint: ProjectJoint) -> float:
    """The pose the case starts ``joint`` at: the case's own ``start`` where it gives one, else the joint's
    nominal. :func:`unsendable` judges this start, and :func:`hold_input` sends it."""
    return own.start if own is not None and own.start is not None else joint.nominal


def hold_input(
    case: ProjectMotionCase,
    joints: Mapping[str, ProjectJoint],
    bodies: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """The ``dynamics/hold`` request, as JSON, for ``case`` over the record's ``joints``: every joint, a fixed one
    too, at its start pose, the case's start where it gives one and the joint's nominal where it doesn't. Only a
    case :func:`unsendable` passes is sent; the caller validates the request against the contract. The record's
    duration goes as seconds and each payload's mass as grams, the wire's ``duration_s`` and ``mass_g``. ``bodies``,
    each part occurrence of the built scene with its mass (``DynamicsBody``), goes as they are."""
    figures = case.joint or {}
    rows = []
    for name, joint in joints.items():
        own = figures.get(name)
        row: dict[str, Any] = {
            "joint": name,
            **joint.model_dump(
                mode="json", include={"type", "parent", "child", "axis", "origin", "nominal", "range"}
            ),
            "start": _start(own, joint),
            "held": name in case.held,
        }
        if own is not None and own.friction_nm is not None:
            row["friction_nm"] = own.friction_nm.value
        if own is not None and own.damping is not None:
            row["damping"] = own.damping.value
        rows.append(row)
    request = {
        "case": case.id,
        "joints": rows,
        "gravity_m_s2": list(case.gravity_m_s2),
        "duration_s": _in(case.duration, _SECONDS),
        "payloads": [_payload(payload) for payload in case.payload or []],
    }
    if bodies is not None:
        request["bodies"] = [dict(body) for body in bodies]
    return request


def _payload(payload: ProjectMotionPayload) -> dict[str, Any]:
    return {"occurrence": payload.occurrence, "mass_g": _in(payload.mass, _GRAMS), "at": list(payload.at)}


def hold_of(name: str, outcome: HookOutcome | ProviderFailure) -> DynamicsHold:
    """The hold's output from the hook's ``outcome`` on the provider ``name``: the raw output is judged by the
    generated JSON Schema before the model reads it, and an output whose coverage isn't ``pass`` is no output."""
    hooked = failed(outcome) if isinstance(outcome, ProviderFailure) else outcome
    unusable = _unusable(name, hooked)
    if unusable is not None:
        return unusable
    raw = (hooked.result or {}).get("output")
    found = violations(_OUTPUT, raw) if raw is not None else None
    if raw is None or found:
        where = f" at {found[0].pointer or '/'}" if found else ""
        return DynamicsHold(
            name, why=f"the {HOLD_HOOK} reply of {name} has no output its contract accepts{where}"
        )
    return DynamicsHold(name, DynamicsHoldOutput.model_validate(raw))


def _unusable(name: str, hooked: HookOutcome) -> DynamicsHold | None:
    """No output, with why, for a call that failed or a coverage that isn't ``pass``: :data:`TIMEOUT` for the host's
    deadline or the provider's own bound (a ``fail`` whose reason starts ``motion.timeout``), else
    :data:`NOT_RUN`."""
    if hooked.failure is not None:
        code = TIMEOUT if hooked.failure.diagnostic == PROVIDER_TIMEOUT else NOT_RUN
        return DynamicsHold(name, why=f"{name} failed: {hooked.failure.message}", code=code)
    if hooked.coverage == "pass":
        return None
    reason = hooked.reason or "no reason"
    code = TIMEOUT if hooked.coverage == "fail" and reason.startswith(TIMEOUT) else NOT_RUN
    return DynamicsHold(name, why=f"{name} gave {hooked.coverage}: {reason}", code=code)


def hold_results(
    case: ProjectMotionCase,
    joints: Mapping[str, ProjectJoint],
    instances: Sequence[Instance],
    requirements: RequirementsFile | None,
    hold: DynamicsHold | None,
) -> list[CheckResult]:
    """One ``motion.hold`` result for each held joint of ``case``, over the record's ``joints`` and the built scene's
    ``instances``, from ``hold``, the reply of the call that ran it, None when none was made."""
    blocked = unsendable(case, joints, instances)
    if blocked is not None:
        return _unknown_all(case, blocked.code, blocked.message)
    if hold is None or hold.output is None:
        why = "no dynamics provider was asked" if hold is None else hold.why or "it gave no output"
        code = NOT_RUN if hold is None else hold.code
        return _unknown_all(case, code, f"motion case {case.id} wasn't run: {why}")
    problem = _contradiction(case, joints, hold.output)
    if problem is not None:
        message = f"the {HOLD_HOOK} reply of {hold.provider} contradicts the request: {problem}, so nothing is credited"
        return _unknown_all(case, REPLY_INCONSISTENT, message)
    drifts = {drift.joint: drift for drift in hold.output.drift}
    return [
        _judged(case.id, drifts[held], _limits(requirements, hold_subject(case.id, held)))
        for held in case.held
    ]


def moving(case: ProjectMotionCase, joints: Mapping[str, ProjectJoint], paths: Iterable[str]) -> set[str]:
    """The instance paths of ``paths`` that move with a joint ``case`` holds, by the provider's model
    (``dynamics-mujoco``'s scene): an occurrence rides the joint whose ``child`` is the occurrence or holds it, the
    longest such child first, and that joint rides on whatever its ``parent`` rides on; an occurrence moves when a held
    joint is on that chain. A chain that loops counts as moving, so a broken table never hides a mass."""
    held = set(case.held)

    def covering(path: str) -> str | None:
        found = [
            (len(joint.child), name)
            for name, joint in joints.items()
            if path == joint.child or path.startswith(f"{joint.child}/")
        ]
        return max(found)[1] if found else None

    def moves(path: str) -> bool:
        seen: set[str] = set()
        name = covering(path)
        while name is not None:
            if name in held or name in seen:
                return True
            seen.add(name)
            name = covering(joints[name].parent)
        return False

    return {path for path in paths if moves(path)}


def estimated_results(
    nominal: Sequence[CheckResult], low: Sequence[CheckResult] | None, estimated: Sequence[str]
) -> list[CheckResult]:
    """``nominal``, the results of a run with every estimated mass at its estimate, judged for parts whose mass is
    only ``estimated`` (their part numbers, each moving with a held joint): a ``pass`` is ``unknown`` with
    :data:`MASS_ESTIMATED`, its drift kept in ``measured`` as information, and a ``fail`` stays one only when the
    result for its subject in ``low``, a run with each of those masses at its low end, is a ``fail`` too. ``low`` is
    None when no low run was made. Any other result stays as it is."""
    lows = {each.subject: each for each in low or []}
    parts = ", ".join(estimated)
    why = (
        f"the mass of {parts} is only an estimate, such as an FDM part's solid volume times its density; a mass "
        "its part.toml declares, weighed or reported for the print settings, is known"
    )
    found: list[CheckResult] = []
    for result in nominal:
        if result.status is CheckResultStatus.fail and _failed(lows.get(result.subject)):
            message = f"{result.message}, and at the low end of the estimated mass of {parts} too"
            found.append(result.model_copy(update={"message": message[:_MESSAGE_CAP]}))
        elif result.status in (CheckResultStatus.pass_, CheckResultStatus.fail):
            how = (
                "earns no pass" if result.status is CheckResultStatus.pass_ else "doesn't fail at its low end"
            )
            message = f"{result.message}; {why}, and the case {how}, so the drift is information only"
            unknown = _result(
                result.subject, CheckResultStatus.unknown, MASS_ESTIMATED, message, result.measured
            )
            found.append(unknown.model_copy(update={"limit": result.limit}))
        else:
            found.append(result)
    return found


def declared_results(
    results: Sequence[CheckResult], declared: Mapping[str, PartDeclaredMass]
) -> list[CheckResult]:
    """``results``, each of a case the run judged, a ``pass``, a ``fail`` or one with a drift ``measured``, naming the
    evidence that is not the kernel's: each part of ``declared`` whose part.toml declares the mass it was sent at, by
    part number with that mass in the message, and by part number in ``report``'s ``declared_mass`` (PR #1324 review
    r1, P0). The build's ``checks.json`` lists each of those parts once, with its mass and its source
    (:func:`declared_rows`), so a scene with many cases repeats no source in every result (bead bhn-vxfcy). A
    slicer's figure and a scale's both earn a verdict, so the verdict says which it rests on. Any other result, and
    every result when ``declared`` is empty, stays as it is."""
    if not declared:
        return list(results)
    parts = sorted(declared)
    named = "; ".join(f"{pn} at its declared {_shown(declared[pn].value)}" for pn in parts)
    found: list[CheckResult] = []
    for result in results:
        if result.measured is None and result.status not in (CheckResultStatus.pass_, CheckResultStatus.fail):
            found.append(result)
            continue
        message = f"{result.message}; the run sent {named}"
        report = {**(result.report or {}), "declared_mass": parts}
        found.append(result.model_copy(update={"message": message[:_MESSAGE_CAP], "report": report}))
    return found


def declared_rows(
    results: Sequence[CheckResult], declared: Mapping[str, PartDeclaredMass]
) -> list[dict[str, Any]]:
    """The ``store/checks`` ``declared_mass`` rows of ``results``: each part a ``motion.hold`` result names in its
    report's ``declared_mass``, once, in part-number order, with its mass and its source as ``declared`` holds them
    and the grams it was sent at. ``KeyError`` for a part ``declared`` doesn't hold, since a verdict must never name
    evidence ``checks.json`` can't show."""
    named = {
        pn
        for result in results
        if result.check == CHECK and result.report is not None
        for pn in result.report.get("declared_mass") or ()
    }
    return [
        {
            "part": pn,
            "declared": declared[pn].model_dump(mode="json", exclude_none=True),
            "mass_g": grams(declared[pn].value),
        }
        for pn in sorted(named)
    ]


def _failed(result: CheckResult | None) -> bool:
    return result is not None and result.status is CheckResultStatus.fail


def not_run(case: ProjectMotionCase, why: str) -> list[CheckResult]:
    """``unknown`` with ``motion.not_run`` for every held joint of ``case``, which wasn't sent because ``why``."""
    return _unknown_all(case, NOT_RUN, f"motion case {case.id} wasn't run: {why}")


def _unknown_all(case: ProjectMotionCase, code: str, message: str) -> list[CheckResult]:
    """``unknown`` with ``code`` for every held joint of ``case``."""
    return [
        _result(hold_subject(case.id, held), CheckResultStatus.unknown, code, message) for held in case.held
    ]


def _contradiction(
    case: ProjectMotionCase, joints: Mapping[str, ProjectJoint], output: DynamicsHoldOutput
) -> str | None:
    if output.case != case.id:
        return f"it answers the case {output.case}, not {case.id}"
    named = [drift.joint for drift in output.drift]
    if sorted(named) != sorted(case.held):
        return f"it gives drift for {', '.join(named)}, and the case holds {', '.join(case.held)}"
    for drift in output.drift:
        if not math.isfinite(drift.value):
            return f"it gives {drift.joint}'s drift as {drift.value}, which is no finite number"
        unit = _UNITS[joints[drift.joint].type]
        if drift.unit.value != unit.value:
            return (
                f"it gives {drift.joint}'s drift in {drift.unit.value}, and the joint's unit is {unit.value}"
            )
    return None


def _limits(requirements: RequirementsFile | None, subject: str) -> list[tuple[str, Limit | None]]:
    """Each requirement of ``drift`` that ``motion.hold`` on ``subject`` verifies, by id, with its limit, None for
    one with no limit."""
    found: list[tuple[str, Limit | None]] = []
    for req_id, requirement in (requirements.root if requirements is not None else {}).items():
        pairs = requirement.verified_by or []
        if requirement.quantity == QUANTITY and any(p.check == CHECK and p.subject == subject for p in pairs):
            found.append((req_id, requirement.limit))
    return found


def _judged(case: str, drift: DynamicsDrift, limits: Sequence[tuple[str, Limit | None]]) -> CheckResult:
    shown = f"{drift.joint} drifts {drift.value:g} {drift.unit.value} over motion case {case}"
    measured = CheckResultMeasured(quantity=QUANTITY, value=drift.value, unit=Units(drift.unit.value))
    verdicts = [(req_id, _within(drift, limit)) for req_id, limit in limits]
    beyond = [req_id for req_id, verdict in verdicts if verdict is False]
    unjudged = [req_id for req_id, verdict in verdicts if verdict is None]
    subject = hold_subject(case, drift.joint)
    if beyond:
        message = f"{shown}, outside the limit of {', '.join(beyond)}"
        return _limited(_result(subject, CheckResultStatus.fail, None, message, measured), limits, verdicts)
    if unjudged or not verdicts:
        note = (
            f"and {', '.join(unjudged)} gives no limit that can bound it"
            if unjudged
            else "and no requirement of drift gives a limit to judge it by"
        )
        return _result(subject, CheckResultStatus.unknown, LIMIT_MISSING, f"{shown}, {note}", measured)
    message = f"{shown}, within the limit of {', '.join(req for req, _ in verdicts)}"
    return _limited(_result(subject, CheckResultStatus.pass_, None, message, measured), limits, verdicts)


def _limited(
    result: CheckResult,
    limits: Sequence[tuple[str, Limit | None]],
    verdicts: Sequence[tuple[str, bool | None]],
) -> CheckResult:
    """``result`` with the typed limit it was judged by when exactly one requirement of drift bounds its subject and
    the drift was compared with it; with several there is no one limit to show, and each stays in the requirements."""
    limit = limits[0][1] if len(limits) == 1 else None
    if limit is None or verdicts[0][1] is None:
        return result
    return result.model_copy(update={"limit": of_requirement(QUANTITY, limit)})


def _within(drift: DynamicsDrift, limit: Limit | None) -> bool | None:
    """Whether ``drift`` lies within ``limit``, compared in the canonical unit of its dimension; None when there is
    no limit, its unit has another dimension than the drift's, or a bound is no finite number. The conversion is
    exact, so no factor rounds a nonzero bound to zero or moves a value across it."""
    if limit is None:
        return None
    have, bound = unit_entry(drift.unit.value), unit_entry(limit.unit.value)
    if have is None or bound is None or bound.dimension != have.dimension:
        return None
    edges = (limit.min, limit.max)
    if any(edge is not None and not math.isfinite(edge) for edge in edges):
        return None
    value = _canonical(drift.value, have)
    low, high = (_canonical(edge, bound) if edge is not None else None for edge in edges)
    return (low is None or value >= low) and (high is None or value <= high)


def _canonical(value: float, entry: UnitEntry) -> Fraction:
    """``value`` in its dimension's canonical unit, as an exact fraction of the floats it is made of."""
    return Fraction(value) * Fraction(entry.factor) + Fraction(entry.offset)


def _result(
    subject: str,
    status: CheckResultStatus,
    code: str | None,
    message: str,
    measured: CheckResultMeasured | None = None,
) -> CheckResult:
    return CheckResult(
        milestone=CheckResultMilestone.build,
        check=CHECK,
        subject=subject,
        status=status,
        reason=code,
        message=message[:_MESSAGE_CAP],
        measured=measured,
    )
