# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``assembly.tool_reach`` result of one assembly step, from the kernel's ``tool_reach`` (design-v8.8 §14 M6.7b;
bead bhn-bn3w.9.21).

A step with ``tool_access`` gets one result, whose subject is its id. Each tool access of it, once for every copy of
the step a sub-build's walk makes, is one reach the kernel backs its envelope out along (``kernel/inspect``
``tool_reach``), against the occurrences in place at the step's state, the operated part and its unit among them. The
step is:

- ``pass`` when every reach is certified clear over its whole travel. The operated part and what moves with it are
  obstacles past the engagement tolerance at the engaged pose, the kernel's ``ENGAGEMENT_MM``, and only within it may
  the envelope meet them: a screw head that meets its seat there is no contact of the tool, and it passes (bead
  bhn-r8r), but an envelope that crosses the operated part further out fails (PR #1441 review r1, P0);
- ``fail`` with ``reach.collision`` when one reach meets an obstacle, naming it and the distance along the approach;
- ``unknown`` with ``reach.clearance_unbounded`` when the kernel couldn't bound the clearance of a stretch or its
  budget ran out, ``reach.envelope_missing`` for a tool that holds no envelope, approach or reach the kernel could
  place, such as one known by name only, and ``reach.unplaced`` for an occurrence the scene doesn't place.

A failure stays one whatever else is open [C-09]. The result measures no quantity, so a requirement that the tools
reach (REQ-007) stays ``unknown`` until a release waives it.

Fail closed. A reach the reply holds no subject for, holds twice, or holds with a placement of another base, a pass whose
travel doesn't end at the requested reach, or a collision with an occurrence that isn't an obstacle of the reach is
``unknown`` with ``reach.reply_inconsistent``, and a request that wasn't sent or got no usable reply leaves every
reach ``unknown`` with ``reach.not_run``, or ``reach.timeout`` when the host stopped the request at its hook deadline.

This module builds the kernel's request from the plan the project gives (:mod:`benchhand_core.project.checks.
reach_plan`) and judges its reply. It runs neither."""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from benchhand_contracts.models.process.check_result_schema import (
    CheckResult,
    CheckResultMilestone,
    CheckResultStatus,
)
from benchhand_contracts.models.provider.protocol_schema import (
    KernelReachBudget,
    KernelReachFail,
    KernelReachPass,
    KernelReachUnbounded,
    KernelToolReachOutput,
)

from benchhand_core.kernel.scene import Instance

__all__ = [
    "CHECK",
    "CLEARANCE_UNBOUNDED",
    "COLLISION",
    "ENVELOPE_MISSING",
    "MAX_REACH_MM",
    "NOT_RUN",
    "REPLY_INCONSISTENT",
    "TIMEOUT",
    "UNPLACED",
    "INSERTION_BLOCKED",
    "INSERTION_CHECK",
    "INSERTION_INCONSISTENT",
    "INSERTION_NOT_RUN",
    "INSERTION_TIMEOUT",
    "INSERTION_UNASSESSED",
    "INSERTION_UNBOUNDED",
    "Access",
    "Asked",
    "Doubt",
    "Reach",
    "StepReach",
    "ask",
    "not_run",
    "reach_results",
]

KernelReachSubject = KernelReachPass | KernelReachFail | KernelReachUnbounded | KernelReachBudget

CHECK: Final = "assembly.tool_reach"
COLLISION: Final = "reach.collision"
CLEARANCE_UNBOUNDED: Final = "reach.clearance_unbounded"
ENVELOPE_MISSING: Final = "reach.envelope_missing"
UNPLACED: Final = "reach.unplaced"
NOT_RUN: Final = "reach.not_run"
REPLY_INCONSISTENT: Final = "reach.reply_inconsistent"
TIMEOUT: Final = "reach.timeout"
MAX_REACH_MM: Final = 10000.0
"""The farthest the contract lets an envelope back out, in mm."""
_PLACEMENT_TOLERANCE: Final = 1e-6
_TRAVEL_TOLERANCE: Final = 1e-6
"""How far past the requested reach a collision may be read; a pass must certify exactly the requested travel,
which the kernel echoes."""


INSERTION_CHECK: Final = "assembly.insertion_access"
"""The check of a part's own insertion path (:mod:`benchhand_core.checks.insertion`), which judges its reaches here
with its own codes: a reach whose ``travels`` is set, or a request made with ``insertion``."""
INSERTION_BLOCKED: Final = "insertion.blocked"
INSERTION_UNBOUNDED: Final = "insertion.clearance_unbounded"
INSERTION_UNASSESSED: Final = "insertion.unassessed"
INSERTION_NOT_RUN: Final = "insertion.not_run"
INSERTION_INCONSISTENT: Final = "insertion.reply_inconsistent"
INSERTION_TIMEOUT: Final = "insertion.timeout"


@dataclass(frozen=True)
class Reach:
    """One tool access of one step in its state: the instance paths of the operated ``base``, of ``unit``, what moves
    with it, of everything ``in_place`` at the step's state and of the ``receiving`` occurrence whose frame the
    ``approach`` is in, then the approach, how far the envelope backs out in mm and the part number whose built
    geometry is the envelope."""

    tool: str
    base: str
    unit: tuple[str, ...]
    in_place: tuple[str, ...]
    receiving: str
    approach: tuple[float, float, float]
    reach_mm: float
    envelope_pn: str
    travels: bool = False
    """Whether the unit travels with the envelope, a part's own insertion path: no occurrence of it is an obstacle."""
    fits: tuple[Mapping[str, Any], ...] = ()
    """A part's own insertion path's intended engagement regions, its step's interface as ``KernelReachFit`` rows."""


@dataclass(frozen=True)
class Doubt:
    """A tool access nothing can be asked of: the ``code`` that says why it is unknown, and the reason."""

    tool: str
    code: str
    why: str


Access = Reach | Doubt


@dataclass(frozen=True)
class StepReach:
    """A step with ``tool_access``, by its id, and each tool access of it, in the order of its copies."""

    step: str
    accesses: tuple[Access, ...]


@dataclass(frozen=True)
class Asked:
    """What a build sends and judges against: the kernel's ``request`` (None when no access can be asked) and the
    ``steps`` as asked, a reach whose occurrence or geometry the scene doesn't hold turned into a :class:`Doubt`."""

    request: dict[str, Any] | None
    steps: tuple[StepReach, ...]
    ids: Mapping[str, Reach] = field(default_factory=dict)
    """Each reach the request holds, by the id the kernel's subject repeats."""


def _label(step: str, number: int) -> str:
    return f"{step}#{number}"


def _paths(reach: Reach) -> tuple[str, ...]:
    return (reach.base, reach.receiving, *reach.unit, *reach.in_place)


def _checked(
    reach: Reach, placed: Mapping[str, Instance], geometry: Mapping[str, Any], insertion: bool
) -> Doubt | Reach:
    """``reach``, or the doubt of an occurrence the scene doesn't place, one with no verified geometry, or an envelope
    part with none."""
    absent = sorted({path for path in _paths(reach) if path not in placed})
    if absent:
        return Doubt(
            reach.tool,
            INSERTION_UNASSESSED if insertion else UNPLACED,
            f"the scene places no occurrence {absent[0]}",
        )
    bare = sorted({placed[path].pn for path in _paths(reach) if placed[path].pn not in geometry})
    if bare:
        return Doubt(
            reach.tool,
            INSERTION_UNASSESSED if insertion else UNPLACED,
            f"{bare[0]} has no verified geometry in this build",
        )
    if reach.envelope_pn not in geometry:
        why = f"the envelope part {reach.envelope_pn} has no verified geometry in this build"
        return Doubt(reach.tool, INSERTION_UNASSESSED if insertion else ENVELOPE_MISSING, why)
    return reach


def _row(ident: str, each: Reach) -> dict[str, Any]:
    row = {
        "id": ident,
        "base": each.base,
        "unit": list(each.unit),
        "in_place": list(each.in_place),
        "receiving": each.receiving,
        "approach": list(each.approach),
        "reach_mm": each.reach_mm,
        "envelope": {"pn": each.envelope_pn},
    }
    if not each.travels:
        return row
    return {**row, "unit_travels": True, **({"fits": [dict(fit) for fit in each.fits]} if each.fits else {})}


def ask(
    steps: Sequence[StepReach],
    instances: Sequence[Instance],
    geometry: Mapping[str, Any],
    insertion: bool = False,
) -> Asked:
    """The kernel's ``tool_reach`` request for ``steps`` over the scene's ``instances`` at nominal, each placed in the
    world frame, and the verified ``geometry`` of each built part by part number (``PartGeometry`` values or their
    JSON). A reach the scene can't place is a doubt, and the request holds only the rest; it is None when none is
    left. The caller validates it against the contract."""
    placed = {each.path: each for each in instances}
    asked: list[StepReach] = []
    ids: dict[str, Reach] = {}
    for step in steps:
        accesses: list[Access] = []
        for number, access in enumerate(step.accesses):
            found = _checked(access, placed, geometry, insertion) if isinstance(access, Reach) else access
            accesses.append(found)
            if isinstance(found, Reach):
                ids[_label(step.step, number)] = found
        asked.append(StepReach(step.step, tuple(accesses)))
    if not ids:
        return Asked(None, tuple(asked), ids)
    names = sorted({path for each in ids.values() for path in _paths(each)})
    pns = sorted({placed[name].pn for name in names} | {each.envelope_pn for each in ids.values()})
    request = {
        "operation": "tool_reach",
        "geometry": [geometry[pn] for pn in pns],
        "occurrences": [
            {"occurrence": name, "pn": placed[name].pn, "placement": list(placed[name].placement)}
            for name in names
        ],
        "reaches": [_row(ident, each) for ident, each in ids.items()],
    }
    return Asked(request, tuple(asked), ids)


@dataclass(frozen=True)
class _Entry:
    """How one tool access reads: its status, the ``code`` that says why, a line for the message and its report."""

    status: CheckResultStatus
    code: str | None
    line: str
    report: dict[str, Any]


def _unknown(tool: str, code: str, why: str, **report: Any) -> _Entry:
    return _Entry(CheckResultStatus.unknown, code, f"{tool}: {why}", {"tool": tool, "reason": code, **report})


def _mm(value: float) -> str:
    return f"{value:g} mm"


def _same(a: Sequence[float], b: Sequence[float]) -> bool:
    return len(a) == len(b) and all(
        math.isclose(x, y, rel_tol=1e-9, abs_tol=_PLACEMENT_TOLERANCE) for x, y in zip(a, b, strict=True)
    )


def _contradiction(reach: Reach, subject: KernelReachSubject, placed: Mapping[str, Instance]) -> str | None:
    """Why the reply's ``subject`` contradicts the reach it answers, else None."""
    if not _same(subject.base_placement, placed[reach.base].placement):
        return "its base is placed other than the request placed it"
    if isinstance(subject, KernelReachPass):
        last = subject.intervals[-1]
        if last.to != reach.reach_mm:
            return f"its pass is certified over {_mm(last.to)}, not the requested {_mm(reach.reach_mm)}"
        if subject.measured != reach.reach_mm:
            return f"its pass measures {_mm(subject.measured)}, not the requested {_mm(reach.reach_mm)}"
    if isinstance(subject, KernelReachFail):
        if subject.collision.obstacle not in _obstacles(reach):
            return f"its collision is with {subject.collision.obstacle}, which is no obstacle of the reach"
        if subject.collision.pose > reach.reach_mm + _TRAVEL_TOLERANCE:
            return (
                f"its collision is at {_mm(subject.collision.pose)}, past the requested {_mm(reach.reach_mm)}"
            )
    return None


def _entry(
    reach: Reach, subject: KernelReachSubject, placed: Mapping[str, Instance], insertion: bool
) -> _Entry:
    problem = _contradiction(reach, subject, placed)
    if problem is not None:
        return _unknown(
            reach.tool,
            INSERTION_INCONSISTENT if insertion else REPLY_INCONSISTENT,
            f"the CAD kernel's answer doesn't match what was asked ({problem}), so nothing is credited. Build again",
            problem=problem,
        )
    base = {"tool": reach.tool, "reach_mm": reach.reach_mm, "samples": subject.samples}
    if isinstance(subject, KernelReachPass):
        line = f"{reach.tool} backs out clear over {_mm(reach.reach_mm)} past {len(_obstacles(reach))} occurrence(s)"
        return _Entry(CheckResultStatus.pass_, None, line, {**base, "status": "pass"})
    if isinstance(subject, KernelReachFail):
        found = subject.collision
        line = (
            f"{reach.tool} meets {found.obstacle} {_mm(found.pose)} along its approach "
            f"(clear to {_mm(subject.measured)})"
        )
        detail = {"obstacle": found.obstacle, "travel_mm": found.pose, "clear_mm": subject.measured}
        code = INSERTION_BLOCKED if insertion else COLLISION
        return _Entry(
            CheckResultStatus.fail,
            code,
            line,
            {**base, "status": "fail", "reason": code, **detail, "overlap_mm3": found.overlap_mm3},
        )
    spent = subject.reason == "reach.budget_exceeded"
    why = (
        "the check ran out of sample points before it could show the tool's path is clear"
        if spent
        else "the clearance along part of the tool's path couldn't be measured closely enough to show it is clear"
    )
    return _unknown(
        reach.tool,
        INSERTION_UNBOUNDED if insertion else CLEARANCE_UNBOUNDED,
        why,
        reach_mm=reach.reach_mm,
        samples=subject.samples,
        kernel_reason=subject.reason,
    )


def _obstacles(reach: Reach) -> set[str]:
    """What the envelope may not meet: everything in place, and past the engaged pose the operated unit too, unless
    the unit travels with the envelope."""
    if reach.travels:
        return set(reach.in_place) - set(reach.unit)
    return set(reach.in_place) | set(reach.unit)


def _subjects(output: KernelToolReachOutput) -> dict[str, KernelReachSubject | None]:
    """The reply's subjects by id; a subject named twice has none to trust."""
    found: dict[str, KernelReachSubject | None] = {}
    for each in output.values.reaches:
        found[each.id] = None if each.id in found else each
    return found


def _not_run(
    asked: Asked, why: str, insertion: bool, deadline: Mapping[str, Any] | None = None
) -> dict[str, _Entry]:
    """Each reach's entry while the kernel gave no reply: ``reach.not_run``, or ``insertion.not_run``; with
    ``deadline``, what the host's stop of the request at its hook deadline gave, ``reach.timeout`` or
    ``insertion.timeout``, its report holding those facts (bead bhn-yxku6)."""
    if deadline is not None:
        code = INSERTION_TIMEOUT if insertion else TIMEOUT
        return {
            ident: _Entry(
                CheckResultStatus.unknown,
                code,
                f"{each.tool}: {why}",
                {"tool": each.tool, "reason": code, **deadline},
            )
            for ident, each in asked.ids.items()
        }
    code = INSERTION_NOT_RUN if insertion else NOT_RUN
    return {ident: _unknown(each.tool, code, why) for ident, each in asked.ids.items()}


def _entries(
    asked: Asked,
    output: KernelToolReachOutput,
    placed: Mapping[str, Instance],
    insertion: bool,
) -> dict[str, _Entry]:
    """Each reach's entry by id, from the reply's subject."""
    code = INSERTION_INCONSISTENT if insertion else REPLY_INCONSISTENT
    subjects = _subjects(output)
    if not subjects.keys() <= asked.ids.keys():
        extra = sorted(subjects.keys() - asked.ids.keys())[0]
        text = f"the CAD kernel's answer covers {extra!r}, which wasn't asked"
        return {ident: _unknown(each.tool, code, text, problem=text) for ident, each in asked.ids.items()}
    found: dict[str, _Entry] = {}
    for ident, reach in asked.ids.items():
        if ident not in subjects:
            found[ident] = _unknown(
                reach.tool, code, "the CAD kernel's answer has no result for it. Build again"
            )
        elif subjects[ident] is None:
            found[ident] = _unknown(reach.tool, code, "the CAD kernel's answer gives it twice. Build again")
        else:
            found[ident] = _entry(reach, subjects[ident], placed, insertion)  # type: ignore[arg-type]
    return found


def _doubt(access: Doubt) -> _Entry:
    return _unknown(access.tool, access.code, access.why)


def _step_result(step: StepReach, entries: Mapping[str, _Entry], insertion: bool) -> CheckResult:
    rows = [
        entries[_label(step.step, number)] if isinstance(access, Reach) else _doubt(access)
        for number, access in enumerate(step.accesses)
    ]
    failed = [each for each in rows if each.status is CheckResultStatus.fail]
    open_ = [each for each in rows if each.status is CheckResultStatus.unknown]
    report = {"accesses": [each.report for each in rows]}
    if failed:
        status, code = CheckResultStatus.fail, INSERTION_BLOCKED if insertion else COLLISION
        message = f"{step.step}: {'; '.join(each.line for each in failed)}"
    elif open_:
        status, code = CheckResultStatus.unknown, open_[0].code
        message = f"{step.step}'s tool path isn't shown to be clear: {'; '.join(each.line for each in open_)}"
    else:
        status, code = CheckResultStatus.pass_, None
        message = f"{step.step}: {'; '.join(each.line for each in rows)}"
    return CheckResult(
        milestone=CheckResultMilestone.build,
        check=INSERTION_CHECK if insertion else CHECK,
        subject=step.step,
        status=status,
        reason=code,
        message=message[:4000],
        report=report,
    )


def reach_results(
    asked: Asked,
    reply: tuple[KernelToolReachOutput | None, str],
    instances: Sequence[Instance],
    insertion: bool = False,
    deadline: Mapping[str, Any] | None = None,
) -> list[CheckResult]:
    """One result per step of ``asked``, in its order. ``reply`` is the kernel's validated output, or None and why
    there is none (a request that wasn't sent, a cancel, a call that gave no usable reply): each reach asked is then
    ``reach.not_run``, or ``reach.timeout`` when the host stopped the request at its hook deadline, which
    ``deadline`` then says: the provider, the hook, the operation, the seconds and the setting that raises them. A
    doubt keeps its own code either way."""
    output, why = reply
    placed = {each.path: each for each in instances}
    entries = (
        _not_run(asked, why, insertion, deadline)
        if output is None
        else _entries(asked, output, placed, insertion)
    )
    return [_step_result(step, entries, insertion) for step in asked.steps]


def not_run(steps: Iterable[StepReach], why: str, insertion: bool = False) -> list[CheckResult]:
    """Each step ``unknown``, its reaches ``reach.not_run`` and its doubts as they were, for a build that couldn't ask the
    kernel: ``why`` says which."""
    asked = Asked(
        None,
        tuple(steps),
        {
            _label(step.step, number): access
            for step in steps
            for number, access in enumerate(step.accesses)
            if isinstance(access, Reach)
        },
    )
    return reach_results(asked, (None, why), (), insertion)
