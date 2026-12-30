# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The typed limit a check result carries beside its ``measured`` value (``process/check-result``
``CheckResultLimit``; design-v8.8 M6.1; bead bhn-5p7ka).

A check that judges a measured value against a limit gives the limit it judged by, never one read from its message.
The limit is what the report shows beside the value: the status stays the check's own, and nothing re-judges it."""

from __future__ import annotations

from benchhand_contracts.models.common.quantity_schema import Units
from benchhand_contracts.models.process.check_result_schema import CheckResultComparison, CheckResultLimit
from benchhand_contracts.models.project.requirements_schema import (
    ProjectRequirementLimit1,
    ProjectRequirementLimit2,
)

__all__ = ["at_least", "at_most", "of_requirement", "within"]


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
