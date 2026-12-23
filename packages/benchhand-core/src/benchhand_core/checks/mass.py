# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``mass_target`` check (design-v8.7 §2 Requirements [C-16]; §14 M3.6).

The mass the check reports is the nominal solid mass, the CAD volume times the density. For a made part of a process
that models infill below 100 % it is an upper bound, because the printed part holds less, and the message says so. The
status judges that nominal figure against the part's ``mass_target_g`` within the flow's ``tolerance_pct``: a bound
isn't a measurement, so ``measured`` keeps the value and the message keeps the caveat, and a requirement reading the
value as a lower limit gets ``requirement.bound_one_sided`` (the ``references`` save check)."""

from __future__ import annotations

import math
from typing import TypeGuard

from benchhand_contracts.models.common.quantity_schema import Units
from benchhand_contracts.models.process.check_result_schema import (
    CheckResult,
    CheckResultMeasured,
    CheckResultMilestone,
    CheckResultStatus,
)
from benchhand_contracts.models.project.part_schema import PartFile

__all__ = ["LIMIT_MISSING", "MEASUREMENT_MISSING", "mass_is_upper_bound", "mass_target"]

MASS_TARGET = "mass_target"
LIMIT_MISSING = "limit.missing"
MEASUREMENT_MISSING = "measurement.missing"


def mass_is_upper_bound(part: PartFile) -> bool:
    """Whether the nominal solid mass of ``part`` is only an upper bound: an FDM part whose infill isn't stated as
    100 %. An unstated infill is below 100 % in every slicer."""
    if part.process != "fdm":
        return False
    fdm = part.hints.fdm if part.hints is not None else None
    return (fdm.infill_pct if fdm is not None else None) != 100


def _result(
    pn: str,
    status: CheckResultStatus,
    message: str,
    code: str | None = None,
    mass_g: float | None = None,
) -> CheckResult:
    return CheckResult(
        milestone=CheckResultMilestone.build,
        check=MASS_TARGET,
        subject=pn,
        status=status,
        reason=code,
        message=message,
        measured=CheckResultMeasured(quantity="mass", value=mass_g, unit=Units.g)
        if mass_g is not None
        else None,
    )


def _usable(value: float | None) -> TypeGuard[float]:
    return value is not None and math.isfinite(value) and value >= 0


def mass_target(pn: str, part: PartFile, mass_g: float | None, tolerance_pct: float | None) -> CheckResult:
    """The ``mass_target`` result of ``part``: ``mass_g`` is the nominal solid mass the kernel measured, None when it
    has none (a part with no density), and ``tolerance_pct`` the flow's ``[args.mass_target]`` figure, None when the
    flow gives none. A part with no ``mass_target_g`` has no pair, so none is judged here. A usable mass is kept in
    ``measured`` whatever the status, so a requirement with its own limit can still judge it."""
    target = part.mass_target_g
    if target is None:
        raise ValueError(f"{pn} has no mass_target_g, so mass_target has no pair for it")
    if not _usable(mass_g):
        return _result(pn, CheckResultStatus.unknown, f"{pn} has no measured mass", MEASUREMENT_MISSING)
    caveat = " (an upper bound: infill is below 100 %)" if mass_is_upper_bound(part) else ""
    shown = f"{mass_g:g} g nominal solid mass{caveat}, target {target:g} g"
    if not _usable(tolerance_pct):
        message = f"{shown}, and the flow gives no tolerance_pct to judge it by"
        return _result(pn, CheckResultStatus.unknown, message, LIMIT_MISSING, mass_g)
    within = abs(mass_g - target) <= target * tolerance_pct / 100
    status = CheckResultStatus.pass_ if within else CheckResultStatus.fail
    word = "within" if within else "outside"
    return _result(pn, status, f"{shown}, {word} {tolerance_pct:g} %", mass_g=mass_g)
