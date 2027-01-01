# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``requirements_met``: each ``must`` requirement judged against its kept build's results (design-v8.7 §2
Requirements; RC-3, VC-RC3, VI-N4, V7-5, C-09, C-16; bead bhn-hdcaj.5, M4.5).

A requirement is credited only by measurement: ``status = "met"`` is its author's assertion and never a pass. Each
``must`` requirement gets one result, on its id:

- *measured, not met* (``fail``, ``requirement.not_met``): a ``verified_by`` pair whose result is ``fail``, or a
  pair with a result whose measured value lies outside the limit, whatever that result's status and whatever the
  other pairs hold [C-09]. A 60 g part that passes its own ``mass_target_g = 60`` still fails a requirement of at
  most 50 g, and so does one whose ``mass_target`` is ``unknown`` for want of a tolerance. The value and the limit
  are compared exactly, as fractions in the dimension's canonical unit, so no unit factor rounds a bound across
  the value;
- *measured, met* (``pass``): ``verified_by`` isn't empty, every pair is ``pass``, each establishes the
  requirement's ``quantity``, and for a scalar quantity every pair's value lies within the limit;
- *unknown*, never a pass: no ``quantity``, or one no check establishes (``requirement.not_measured``, "asserted, not
  measured" when the author says met); an empty ``verified_by`` (``requirement.unverified``); a pair whose check
  doesn't establish the quantity (``requirement.check_mismatch``); a scalar with no limit
  (``requirement.no_limit``, "mass measured, criterion not assessed"); a limit in a unit of another dimension than
  the measured value (``requirement.unit_mismatch``); a ``min`` on a quantity its check reports only as an upper
  bound, or such a bound above the ``max`` (``requirement.bound_one_sided``) [C-16]; and a pair that is ``unknown``, ``warn`` or has no result, or
  passed without measuring the quantity (``requirement.pair_unknown``).

Only build-milestone results count (:mod:`~benchhand_core.release.checks` passes no other). A pair with more than
one result is judged by its worst: ``fail``, then ``unknown``, ``warn``, then ``pass``, so a ``pass`` followed by an
``unknown`` earns no measured credit; every result's measured value is judged against the limit.

A release waiver turns an unknown into *waived*, never *measured* (:mod:`benchhand_core.release.view`). A project with
no ``must`` requirement gets one ``not_applicable`` result on ``project`` with ``requirement.no_must``, which the
release registry declares, so the check is never an empty pass."""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction
from typing import Literal

from benchhand_contracts.models.process.check_result_schema import (
    CheckResult,
    CheckResultMeasured,
    CheckResultMilestone,
    CheckResultStatus,
)
from benchhand_contracts.models.project.part_schema import PartFile
from benchhand_contracts.models.project.requirements_schema import (
    ProjectRequirement,
    ProjectRequirementLimit1,
    ProjectRequirementLimit2,
    ProjectRequirementPriority,
    ProjectRequirementStatus,
    RequirementsFile,
)
from benchhand_contracts.models.release.view_schema import (
    ReleaseCheckId,
    ReleasePair,
    ReleaseResult,
    RequirementCredit,
)
from benchhand_contracts.quantity import UnitEntry, unit_entry

from benchhand_core.checks.mass import mass_is_upper_bound
from benchhand_core.project.checks.requirements import ESTABLISHES, SCALAR_DIMENSIONS, UPPER_BOUND_CHECKS

__all__ = [
    "BOUND_ONE_SIDED",
    "CHECK_MISMATCH",
    "NOT_MEASURED",
    "NOT_MET",
    "NO_LIMIT",
    "NO_MUST",
    "PAIR_UNKNOWN",
    "UNIT_MISMATCH",
    "UNVERIFIED",
    "Results",
    "by_pair",
    "capped",
    "release_result",
    "requirements_met",
    "worst",
]

NOT_MET = "requirement.not_met"
UNVERIFIED = "requirement.unverified"
NOT_MEASURED = "requirement.not_measured"
PAIR_UNKNOWN = "requirement.pair_unknown"
NO_LIMIT = "requirement.no_limit"
UNIT_MISMATCH = "requirement.unit_mismatch"
BOUND_ONE_SIDED = "requirement.bound_one_sided"
CHECK_MISMATCH = "requirement.check_mismatch"
NO_MUST = "requirement.no_must"
PROJECT = "project"
MISSING = "missing"

type Results = Mapping[tuple[str, str], Sequence[CheckResult]]
"""A build's results by (check, subject)."""

_CHECK = ReleaseCheckId.requirements_met
_FAIL = CheckResultStatus.fail
_PASS = CheckResultStatus.pass_
_UNKNOWN = CheckResultStatus.unknown
_MESSAGE_MAX = 4000
"""The longest message a release result or pair carries (``release/view``)."""
_RANK: Mapping[CheckResultStatus | Literal["missing"], int] = {
    CheckResultStatus.fail: 0,
    MISSING: 1,
    CheckResultStatus.unknown: 2,
    CheckResultStatus.warn: 3,
    CheckResultStatus.pass_: 4,
    CheckResultStatus.not_applicable: 5,
}


def worst(results: Sequence[CheckResult]) -> CheckResult:
    """The result of ``results`` that counts for their pair: the first of the worst status, ``fail`` first, then
    ``unknown``, ``warn``, ``pass`` and ``not_applicable``."""
    return min(results, key=lambda each: _RANK[each.status])


def capped(message: str) -> str:
    """``message``, cut to the length a release result or pair carries."""
    return message[:_MESSAGE_MAX]


@dataclass(frozen=True)
class _Pair:
    """One ``verified_by`` pair: its check and subject, the status, message and measured value of its worst result
    (``missing`` with none), and the value each of its results measured, None for one that measured none."""

    check: str
    subject: str
    status: CheckResultStatus | Literal["missing"]
    message: str
    measured: CheckResultMeasured | None
    reasons: tuple[str, ...]
    values: tuple[CheckResultMeasured | None, ...] = ()

    def of(self, quantity: str) -> list[CheckResultMeasured]:
        """The values its results measured of ``quantity``."""
        return [each for each in self.values if each is not None and each.quantity == quantity]

    def shown(self) -> ReleasePair:
        return ReleasePair(
            milestone=CheckResultMilestone.build,
            check=self.check,
            subject=self.subject,
            status=self.status,
            reasons=list(self.reasons),
            message=capped(self.message),
            measured=self.measured,
        )


def _pair(check: str, subject: str, results: Results) -> _Pair:
    found = results.get((check, subject), ())
    if not found:
        return _Pair(check, subject, MISSING, f"the build has no result of {check} on {subject}", None, ())
    first = worst(found)
    reasons = tuple(dict.fromkeys(each.reason for each in found if each.reason))
    values = tuple(each.measured for each in found)
    return _Pair(check, subject, first.status, first.message, first.measured, reasons, values)


@dataclass(frozen=True)
class _Verdict:
    status: CheckResultStatus
    code: str | None
    message: str
    credit: RequirementCredit
    measured: CheckResultMeasured | None = None


def _number(value: float) -> str:
    return f"{value:g}"


def _limit_text(requirement: ProjectRequirement) -> str:
    limit = requirement.limit
    if limit is None:
        return "no limit"
    unit = limit.unit.value
    sides = []
    if limit.min is not None:
        sides.append(f"at least {_number(limit.min)} {unit}")
    if limit.max is not None:
        sides.append(f"at most {_number(limit.max)} {unit}")
    return " and ".join(sides)


def _canonical(value: float | Fraction | None, unit: str) -> tuple[str, Fraction] | None:
    """``value`` in ``unit`` as its dimension and an exact fraction in that dimension's canonical unit, as
    ``checks/motion`` compares a limit; None for an unknown unit or a value that is no finite number."""
    entry: UnitEntry | None = unit_entry(unit)
    if entry is None or value is None or (isinstance(value, float) and not math.isfinite(value)):
        return None
    return entry.dimension, Fraction(value) * Fraction(entry.factor) + Fraction(entry.offset)


def _exact(measured: CheckResultMeasured) -> float | Fraction | None:
    """The value a limit is compared with: the result's ``exact`` fraction when it gives one, so a value rounded onto
    a limit is never taken for one on it (PR #1440 delta review, P0), else its ``value``. None when ``exact`` doesn't
    round to ``value``, since then the result says two things."""
    if measured.exact is None:
        return measured.value
    exact = Fraction(measured.exact)
    try:
        rounded = float(exact)
    except OverflowError:
        return None
    return exact if rounded == measured.value else None


@dataclass(frozen=True)
class _Judged:
    """A scalar pair's value against the limit: ``outside`` when it lies past a side that can be judged, ``unit``
    when its unit has another dimension than the limit's, and ``unsettled`` when it is an upper bound above the
    limit's maximum, which the real value may lie below."""

    outside: bool = False
    unit: bool = False
    unsettled: bool = False


def _judge(measured: CheckResultMeasured, requirement: ProjectRequirement, *, upper_only: bool) -> _Judged:
    limit = requirement.limit
    if limit is None:
        return _Judged()
    value = _canonical(_exact(measured), measured.unit.value)
    low = None if limit.min is None else _canonical(limit.min, limit.unit.value)
    high = None if limit.max is None else _canonical(limit.max, limit.unit.value)
    if (
        value is None
        or any(side is None or side[0] != value[0] for side in (low, high) if side is not None)
        or (low is None and high is None)
    ):
        return _Judged(unit=True)
    # An upper bound: the real value lies at or below it. One below the minimum shows the real value is below it
    # too; one above the maximum shows nothing, as the real value may lie under it (bead bhn-b8h6v).
    below = low is not None and value[1] < low[1]
    above = high is not None and value[1] > high[1]
    return _Judged(outside=below or (above and not upper_only), unsettled=above and upper_only)


def _upper_only(requirement: ProjectRequirement, pair: _Pair, parts: Mapping[str, PartFile]) -> bool:
    part = parts.get(pair.subject)
    return pair.check in UPPER_BOUND_CHECKS and part is not None and mass_is_upper_bound(part)


def _failing_pair(
    requirement: ProjectRequirement,
    req_id: str,
    pairs: Sequence[_Pair],
    bounded: Mapping[str, PartFile] | None,
) -> _Verdict | None:
    """*measured, not met* by the first failing pair; with ``bounded``, the parts of a scalar requirement with a
    limit, a pair that reports only an upper bound is skipped, as its limit judges it instead."""
    for pair in pairs:
        if pair.status is _FAIL and not (bounded is not None and _upper_only(requirement, pair, bounded)):
            message = capped(f"{req_id}: {pair.check} on {pair.subject} fails: {pair.message}")
            return _Verdict(_FAIL, NOT_MET, message, RequirementCredit.measured, pair.measured)
    return None


def _failed(
    requirement: ProjectRequirement, req_id: str, pairs: Sequence[_Pair], parts: Mapping[str, PartFile]
) -> _Verdict | None:
    """*measured, not met*: a failing pair, or a scalar pair whose value lies outside the limit. A pair that reports
    only an upper bound is judged by the requirement's own limit, not by its status: that status judges the part's
    target band, another criterion than the requirement's."""
    quantity = requirement.quantity or ""
    scalar = quantity in SCALAR_DIMENSIONS and requirement.limit is not None
    failing = _failing_pair(requirement, req_id, pairs, parts if scalar else None)
    if failing is not None or not scalar:
        return failing
    for pair in pairs:
        upper_only = _upper_only(requirement, pair, parts)
        for measured in pair.of(quantity):
            if _judge(measured, requirement, upper_only=upper_only).outside:
                message = (
                    f"{req_id}: {pair.check} on {pair.subject} measured {_number(measured.value)} "
                    f"{measured.unit.value}, against {_limit_text(requirement)}"
                )
                return _Verdict(_FAIL, NOT_MET, capped(message), RequirementCredit.measured, measured)
    return None


def _asserted(requirement: ProjectRequirement) -> RequirementCredit:
    return (
        RequirementCredit.asserted
        if requirement.status is ProjectRequirementStatus.met
        else RequirementCredit.none
    )


def _unmeasured(requirement: ProjectRequirement, req_id: str) -> _Verdict | None:
    """*unknown*: nothing measures it, or nothing verifies it."""
    credit = _asserted(requirement)
    said = ", asserted, not measured" if credit is RequirementCredit.asserted else ""
    quantity = requirement.quantity
    if quantity is None or quantity not in ESTABLISHES.values():
        what = "names no quantity" if quantity is None else f"names {quantity}, which no check establishes"
        return _Verdict(_UNKNOWN, NOT_MEASURED, f"{req_id} {what}{said}", credit)
    if not requirement.verified_by:
        return _Verdict(
            _UNKNOWN, UNVERIFIED, f"{req_id}: no verified_by pair measures {quantity}{said}", credit
        )
    return None


def _criterion(
    requirement: ProjectRequirement, req_id: str, pairs: Sequence[_Pair], parts: Mapping[str, PartFile]
) -> _Verdict | None:
    """*unknown*: a pair that can't credit the quantity, or a scalar criterion that can't be judged."""
    quantity = requirement.quantity or ""
    credit = _asserted(requirement)
    for pair in pairs:
        if ESTABLISHES.get(pair.check) != quantity:
            return _Verdict(
                _UNKNOWN, CHECK_MISMATCH, f"{req_id}: {pair.check} doesn't establish {quantity}", credit
            )
    if quantity not in SCALAR_DIMENSIONS:
        return None
    limit = requirement.limit
    if limit is None:
        return _Verdict(_UNKNOWN, NO_LIMIT, f"{req_id}: {quantity} measured, criterion not assessed", credit)
    for pair in pairs:
        upper_only = _upper_only(requirement, pair, parts)
        found = pair.of(quantity)
        measured = next(
            (each for each in found if _judge(each, requirement, upper_only=upper_only).unit), None
        )
        if measured is not None:
            message = f"{req_id}: {pair.subject}'s {quantity} in {measured.unit.value} can't be judged in {limit.unit.value}"
            return _Verdict(_UNKNOWN, UNIT_MISMATCH, message, credit, measured)
        if found and upper_only:
            verdict = _one_sided((requirement, limit), req_id, pair, found)
            if verdict is not None:
                return verdict
    return None


def _one_sided(
    judged: tuple[ProjectRequirement, ProjectRequirementLimit1 | ProjectRequirementLimit2],
    req_id: str,
    pair: _Pair,
    found: Sequence[CheckResultMeasured],
) -> _Verdict | None:
    """*unknown* with ``requirement.bound_one_sided``: an upper bound can't show a minimum is met, nor that a
    maximum it lies above is missed."""
    requirement, limit = judged
    quantity, credit = requirement.quantity or "", _asserted(requirement)
    above = next((each for each in found if _judge(each, requirement, upper_only=True).unsettled), None)
    if above is not None:
        message = (
            f"{req_id}: {pair.check} reports only an upper bound of {pair.subject}'s {quantity}, "
            f"{_number(above.value)} {above.unit.value}, above at most {_number(limit.max or 0)} "
            f"{limit.unit.value}, and the real {quantity} may lie below it, so it can't be judged"
        )
        return _Verdict(_UNKNOWN, BOUND_ONE_SIDED, capped(message), credit, above)
    if limit.min is not None:
        message = (
            f"{req_id}: {pair.check} reports only an upper bound of {pair.subject}'s {quantity}, so "
            f"at least {_number(limit.min)} {limit.unit.value} can't be judged"
        )
        return _Verdict(_UNKNOWN, BOUND_ONE_SIDED, message, credit, found[0])
    return None


def _open_pair(requirement: ProjectRequirement, req_id: str, pairs: Sequence[_Pair]) -> _Verdict | None:
    """*unknown*: a pair with no pass, or a scalar pass that measured nothing."""
    quantity = requirement.quantity or ""
    credit = _asserted(requirement)
    for pair in pairs:
        if pair.status is not _PASS:
            message = (
                f"{req_id}: {pair.check} on {pair.subject} is {pair.status}, so {quantity} isn't established"
            )
            return _Verdict(_UNKNOWN, PAIR_UNKNOWN, message, credit)
        if quantity in SCALAR_DIMENSIONS and len(pair.of(quantity)) != len(pair.values):
            message = f"{req_id}: {pair.check} on {pair.subject} passed without measuring {quantity}"
            return _Verdict(_UNKNOWN, PAIR_UNKNOWN, message, credit)
    return None


def _met(requirement: ProjectRequirement, req_id: str, pairs: Sequence[_Pair]) -> _Verdict:
    first = pairs[0]
    measured = first.measured
    if measured is not None and requirement.limit is not None:
        found = ", ".join(
            f"{_number(each.value)} {each.unit.value} on {pair.subject}"
            for pair in pairs
            for each in pair.of(measured.quantity)
        )
        message = f"{req_id}: measured, met: {found}, {_limit_text(requirement)}"
    else:
        message = f"{req_id}: measured, met: every verified_by pair passes"
    return _Verdict(_PASS, None, capped(message), RequirementCredit.measured, measured)


def _verdict(
    requirement: ProjectRequirement, req_id: str, pairs: Sequence[_Pair], parts: Mapping[str, PartFile]
) -> _Verdict:
    return (
        _failed(requirement, req_id, pairs, parts)
        or _unmeasured(requirement, req_id)
        or _criterion(requirement, req_id, pairs, parts)
        or _open_pair(requirement, req_id, pairs)
        or _met(requirement, req_id, pairs)
    )


def _result(
    requirement: ProjectRequirement, req_id: str, results: Results, parts: Mapping[str, PartFile]
) -> ReleaseResult:
    pairs = [_pair(each.check, each.subject, results) for each in requirement.verified_by or []]
    verdict = _verdict(requirement, req_id, pairs, parts)
    return ReleaseResult(
        check=_CHECK,
        subject=req_id,
        status=verdict.status,
        reason=verdict.code,
        message=verdict.message,
        measured=verdict.measured,
        limit=requirement.limit,
        credit=verdict.credit,
        covers=[pair.shown() for pair in pairs],
    )


def by_pair(results: Iterable[CheckResult]) -> dict[tuple[str, str], list[CheckResult]]:
    """``results`` by (check, subject), in their order."""
    found: dict[tuple[str, str], list[CheckResult]] = {}
    for each in results:
        found.setdefault((each.check, each.subject), []).append(each)
    return found


def requirements_met(
    requirements: RequirementsFile | None, results: Results, parts: Mapping[str, PartFile]
) -> list[ReleaseResult]:
    """One result per ``must`` requirement of ``requirements``, by id, judged on the build ``results`` (the
    module's rules); with none, one ``not_applicable`` result on ``project``."""
    found = [
        _result(requirement, req_id, results, parts)
        for req_id, requirement in sorted((requirements.root if requirements is not None else {}).items())
        if requirement.priority is ProjectRequirementPriority.must
    ]
    if found:
        return found
    message = "the project has no must requirement, so no requirement needs a measurement to release"
    return [release_result(_CHECK, PROJECT, CheckResultStatus.not_applicable, message, code=NO_MUST)]


def release_result(
    check: ReleaseCheckId,
    subject: str,
    status: CheckResultStatus,
    message: str,
    *,
    code: str | None = None,
) -> ReleaseResult:
    """A release check's result on ``subject``, with ``code`` as the finding code that says why."""
    return ReleaseResult(check=check, subject=subject, status=status, reason=code, message=message, covers=[])
