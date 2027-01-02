# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``mass_target`` check (design-v8.7 §2 Requirements [C-16]; §14 M3.6).

The mass the check reports is the nominal solid mass, the CAD volume times the density. For a made part of a process
that models infill below 100 % it is an upper bound, because the printed part holds less, and the message says so. The
status judges that nominal figure against the part's ``mass_target_g`` within the flow's ``tolerance_pct``. A bound
isn't a measurement: an upper bound below the band fails, since the printed part weighs less still, and any other is
``unknown`` with ``mass.upper_bound``, never a pass, since the printed mass may lie below the band (bead bhn-b8h6v).
``measured`` keeps the value and the message keeps the caveat, and a requirement reading the value as a lower limit
gets ``requirement.bound_one_sided`` (the ``references`` save check)."""

from __future__ import annotations

import math
from collections.abc import Mapping
from fractions import Fraction
from typing import Any

from benchhand_contracts.models.common.quantity_schema import Units
from benchhand_contracts.models.process.check_result_schema import (
    CheckResult,
    CheckResultLimit,
    CheckResultMeasured,
    CheckResultMilestone,
    CheckResultStatus,
)
from benchhand_contracts.models.project.part_schema import PartFile

from benchhand_core.checks.limits import within

__all__ = [
    "LIMIT_MISSING",
    "MASS_RECORD_MISSING",
    "MASS_UPPER_BOUND",
    "MEASUREMENT_MISSING",
    "mass_is_upper_bound",
    "mass_target",
    "withheld_mass",
    "within_tolerance",
]

MASS_TARGET = "mass_target"
LIMIT_MISSING = "limit.missing"
MEASUREMENT_MISSING = "measurement.missing"
MASS_UPPER_BOUND = "mass.upper_bound"
MASS_RECORD_MISSING = "mass.record_missing"


def mass_is_upper_bound(part: PartFile) -> bool:
    """Whether the nominal solid mass of ``part`` is only an upper bound: an FDM part whose infill isn't stated as
    100 %. An unstated infill is below 100 % in every slicer."""
    if part.process != "fdm":
        return False
    fdm = part.hints.fdm if part.hints is not None else None
    return (fdm.infill_pct if fdm is not None else None) != 100


def withheld_mass(row: Mapping[str, Any], part: PartFile | None) -> dict[str, Any] | None:
    """A copy of the ``checks.json`` row ``row`` turned ``unknown`` with ``mass.upper_bound``, when it is a
    ``mass_target`` pass an older build published for a part whose pinned record ``part`` makes the nominal solid
    mass only an upper bound; else None. With no pinned record to judge it by, the pass is ``unknown`` with
    ``mass.record_missing`` (bead bhn-aal4t): the nominal mass may be only a bound. Before bead bhn-b8h6v such a bound passed within the band, but the printed
    part weighs less and may lie below it. The row's ``measured`` and ``limit`` stay."""
    if row.get("check") != MASS_TARGET or row.get("status") != "pass":
        return None
    if part is None:
        return _record_missing(row)
    if not mass_is_upper_bound(part):
        return None
    message = (
        f"{row.get('subject')}: an older build marked mass_target as passed on the nominal solid mass, but the part "
        "record doesn't state infill_pct = 100, so that mass is only an upper bound and the printed part may weigh "
        "less than the band; it counts as unknown. Weigh a printed part, or state infill_pct = 100 in [hints.fdm] "
        "if it prints solid, then build again"
    )
    return _withheld(row, MASS_UPPER_BOUND, message)


def _record_missing(row: Mapping[str, Any]) -> dict[str, Any]:
    """A copy of the ``mass_target`` pass ``row`` turned ``unknown`` with ``mass.record_missing``."""
    message = (
        f"{row.get('subject')}: the build marked mass_target as passed, but the part record of the version it built "
        "can't be read, so whether that mass is only an upper bound can't be told; it counts as unknown. Build the "
        "saved version again"
    )
    return _withheld(row, MASS_RECORD_MISSING, message)


def _withheld(row: Mapping[str, Any], code: str, message: str) -> dict[str, Any]:
    """A copy of the pass ``row`` turned ``unknown`` with ``code`` and ``message``; its ``measured`` and ``limit`` stay."""
    return {**row, "status": "unknown", "reason": code, "message": message}


def _result(
    pn: str,
    status: CheckResultStatus,
    message: str,
    code: str | None = None,
    mass_g: tuple[float, Fraction] | None = None,
) -> CheckResult:
    """The result, with ``mass_g`` as the float it shows and the exact fraction a limit is compared with."""
    return CheckResult(
        milestone=CheckResultMilestone.build,
        check=MASS_TARGET,
        subject=pn,
        status=status,
        reason=code,
        message=message,
        measured=CheckResultMeasured(quantity="mass", value=mass_g[0], exact=str(mass_g[1]), unit=Units.g)
        if mass_g is not None
        else None,
    )


def _exact(value: float | int | Fraction | None) -> Fraction | None:
    """``value`` as an exact fraction, an integer kept whole, None when it isn't a finite number of at least zero or
    is a bool."""
    if (
        value is None
        or isinstance(value, bool)
        or (isinstance(value, float) and not math.isfinite(value))
        or value < 0
    ):
        return None
    return Fraction(value)


def _shown(value: Fraction) -> float | None:
    """``value`` as the float a message and ``measured.value`` show, None when it is past the largest float."""
    try:
        return float(value)
    except OverflowError:
        return None


def _bounds(target_g: float, tolerance_pct: Fraction) -> tuple[Fraction, Fraction]:
    """``target_g`` minus and plus ``tolerance_pct`` %, as exact fractions."""
    target = Fraction(target_g)
    margin = target * tolerance_pct / 100
    return target - margin, target + margin


def within_tolerance(mass_g: Fraction, target_g: float, tolerance_pct: Fraction) -> bool:
    """Whether ``mass_g`` lies in ``target_g`` plus or minus ``tolerance_pct`` %, bounds included. The nominal mass and
    both bounds are exact fractions, as the release gate compares them, so no rounded intermediate moves a mass across
    a bound."""
    lower, upper = _bounds(target_g, tolerance_pct)
    return lower <= mass_g <= upper


def _limit(target_g: float, tolerance_pct: Fraction) -> CheckResultLimit | None:
    """The band ``mass_target`` judged the mass by, as the floats the report shows; None when a bound is past the
    largest float."""
    lower, upper = (_shown(bound) for bound in _bounds(target_g, tolerance_pct))
    return within("mass", lower, upper, Units.g) if lower is not None and upper is not None else None


def mass_target(
    pn: str, part: PartFile, mass_g: float | Fraction | None, tolerance_pct: float | int | None
) -> CheckResult:
    """The ``mass_target`` result of ``part``: ``mass_g`` is the nominal solid mass the kernel measured, exact when the
    caller holds it as a fraction, None when it has none (a part with no density), and ``tolerance_pct`` the flow's
    ``[args.mass_target]`` figure, None when the flow gives none. A part with no ``mass_target_g`` has no pair, so none
    is judged here. A usable mass is kept in ``measured`` whatever the status, so a requirement with its own limit can
    still judge it."""
    target = part.mass_target_g
    if target is None:
        raise ValueError(f"{pn} has no mass_target_g, so mass_target has no pair for it")
    exact = _exact(mass_g)
    shown_g = None if exact is None else _shown(exact)
    if exact is None or shown_g is None:
        return _result(
            pn,
            CheckResultStatus.unknown,
            f"{pn}'s mass wasn't measured: its material states no density, or its volume wasn't measured",
            MEASUREMENT_MISSING,
        )
    caveat = " (an upper bound: infill is below 100 %)" if mass_is_upper_bound(part) else ""
    shown = f"{shown_g:g} g nominal solid mass{caveat}, target {target:g} g"
    tolerance = _exact(tolerance_pct)
    if tolerance is None:
        message = f"{shown}, but flow.toml gives no tolerance_pct under [args.mass_target] to judge it by"
        return _result(pn, CheckResultStatus.unknown, message, LIMIT_MISSING, (shown_g, exact))
    band = f"{float(tolerance):g} %"
    lower, _ = _bounds(target, tolerance)
    if mass_is_upper_bound(part) and exact >= lower:
        # Bead bhn-b8h6v: the printed part weighs less than this bound, so it may lie anywhere below it, within the
        # band or under it. Only a bound below the band says something: the print is below it too.
        message = (
            f"{shown}, so the printed part, which weighs less than this, can't be shown to be within {band}. Weigh "
            "a printed part, or state infill_pct = 100 in [hints.fdm] if it prints solid"
        )
        judged = _result(pn, CheckResultStatus.unknown, message, MASS_UPPER_BOUND, (shown_g, exact))
    else:
        within = within_tolerance(exact, target, tolerance)
        status = CheckResultStatus.pass_ if within else CheckResultStatus.fail
        message = f"{shown}, {'within' if within else 'outside'} {band}"
        judged = _result(pn, status, message, mass_g=(shown_g, exact))
    return judged.model_copy(update={"limit": _limit(target, tolerance)})
