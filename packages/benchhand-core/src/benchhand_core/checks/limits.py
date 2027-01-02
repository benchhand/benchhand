# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The typed limit a check result carries beside its ``measured`` value (``process/check-result``
``CheckResultLimit``; design-v8.8 M6.1; bead bhn-5p7ka).

A check that judges a measured value against a limit gives the limit it judged by, never one read from its message.
The limit is what the report shows beside the value: the status stays the check's own, and nothing re-judges it."""

from __future__ import annotations

import math
from collections.abc import Sequence
from fractions import Fraction

from benchhand_contracts.models.common.quantity_schema import Units
from benchhand_contracts.models.process.check_result_schema import CheckResultComparison, CheckResultLimit
from benchhand_contracts.models.project.requirements_schema import (
    ProjectRequirementLimit1,
    ProjectRequirementLimit2,
    RequirementsFile,
)
from benchhand_contracts.quantity import UnitEntry, unit_entry

__all__ = [
    "RequirementLimit",
    "at_least",
    "at_most",
    "judged_by",
    "lies_within",
    "of_requirement",
    "requirement_limits",
    "within",
]

RequirementLimit = ProjectRequirementLimit1 | ProjectRequirementLimit2


def at_least(quantity: str, value: float, unit: Units) -> CheckResultLimit:
    """A measured ``quantity`` clears the limit at ``value`` ``unit`` or more."""
    return CheckResultLimit(
        quantity=quantity, comparison=CheckResultComparison.at_least, value=value, unit=unit
    )


def at_most(quantity: str, value: float, unit: Units) -> CheckResultLimit:
    """A measured ``quantity`` clears the limit at ``value`` ``unit`` or less."""
    return CheckResultLimit(
        quantity=quantity, comparison=CheckResultComparison.at_most, value=value, unit=unit
    )


def within(quantity: str, lower: float, upper: float, unit: Units) -> CheckResultLimit:
    """A measured ``quantity`` clears the limit from ``lower`` to ``upper`` ``unit``, both included."""
    return CheckResultLimit(
        quantity=quantity, comparison=CheckResultComparison.within, lower=lower, upper=upper, unit=unit
    )


def of_requirement(
    quantity: str, limit: ProjectRequirementLimit1 | ProjectRequirementLimit2
) -> CheckResultLimit:
    """A requirement's ``limit`` on ``quantity``: ``within`` for one with both ``min`` and ``max``, else
    ``at_least`` its ``min`` or ``at_most`` its ``max``, in its own unit."""
    unit = Units(limit.unit.value)
    if isinstance(limit, ProjectRequirementLimit1):
        if limit.min is None:
            return at_most(quantity, limit.max, unit)
        return within(quantity, limit.min, limit.max, unit)
    if limit.max is None:
        return at_least(quantity, limit.min, unit)
    return within(quantity, limit.min, limit.max, unit)


def requirement_limits(
    requirements: RequirementsFile | None, check: str, quantity: str, subject: str
) -> list[tuple[str, RequirementLimit | None]]:
    """Each requirement of ``quantity`` that ``check`` on ``subject`` verifies, by id, with its limit, None for one
    with no limit."""
    found: list[tuple[str, RequirementLimit | None]] = []
    for req_id, requirement in (requirements.root if requirements is not None else {}).items():
        pairs = requirement.verified_by or []
        if requirement.quantity == quantity and any(p.check == check and p.subject == subject for p in pairs):
            found.append((req_id, requirement.limit))
    return found


def lies_within(value: float, unit: str, limit: RequirementLimit | None) -> bool | None:
    """Whether ``value`` in ``unit`` lies within ``limit``, compared in the canonical unit of its dimension; None when
    there is no limit, its unit has another dimension than the value's, or a bound is no finite number. The conversion
    is exact, so no factor rounds a nonzero bound to zero or moves a value across it."""
    if limit is None:
        return None
    have, bound = unit_entry(unit), unit_entry(limit.unit.value)
    if have is None or bound is None or bound.dimension != have.dimension:
        return None
    edges = (limit.min, limit.max)
    if any(edge is not None and not math.isfinite(edge) for edge in edges):
        return None
    figure = _canonical(value, have)
    low, high = (_canonical(edge, bound) if edge is not None else None for edge in edges)
    return (low is None or figure >= low) and (high is None or figure <= high)


def _canonical(value: float, entry: UnitEntry) -> Fraction:
    """``value`` in its dimension's canonical unit, as an exact fraction of the floats it is made of."""
    return Fraction(value) * Fraction(entry.factor) + Fraction(entry.offset)


def judged_by(
    quantity: str,
    limits: Sequence[tuple[str, RequirementLimit | None]],
    verdicts: Sequence[tuple[str, bool | None]],
) -> CheckResultLimit | None:
    """The typed limit a result was judged by when exactly one requirement bounds its subject and the value was
    compared with it; with several there is no one limit to show, and each stays in the requirements."""
    limit = limits[0][1] if len(limits) == 1 else None
    if limit is None or verdicts[0][1] is None:
        return None
    return of_requirement(quantity, limit)
