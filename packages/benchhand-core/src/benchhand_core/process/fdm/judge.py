# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Where a figure stands against a limit, and whose data the limit is (design-v8.7 §6 FDM, §14 M3.6; INV-6).

A limit carries its ``basis``: ``calibrated`` for a figure the machine's calibration measured, ``machine`` for one of
the machine's own fields, ``generic`` for a stated rule of thumb. A v8 machine holds one value per field, so the
prototype's ranking of calibrations by tier, date and expiry has nothing to rank (§7). A limit with no source is
unknown, never a pass, and a figure of another dimension than its limit is unknown, not a fail: both come back as
:class:`~benchhand_core.record.units.Unknown`, which a check records as ``unknown``."""

from __future__ import annotations

from dataclasses import dataclass

from benchhand_contracts.models.common.quantity_schema import Quantity, Units
from benchhand_contracts.models.process.check_result_schema import CheckResultBasis

from benchhand_core.checks.mass import LIMIT_MISSING
from benchhand_core.record.units import Ordering, Unknown, compare

__all__ = ["Limit", "mm", "standing"]


@dataclass(frozen=True)
class Limit:
    """A limit and the ``basis`` of its source."""

    quantity: Quantity
    basis: CheckResultBasis


def mm(value: float) -> Quantity:
    """``value`` millimetres."""
    return Quantity(value=value, units=Units.mm)


def standing(figure: Quantity, limit: Limit | None) -> Ordering | Unknown:
    """How ``figure`` stands to ``limit``: less, equal or greater, else UNKNOWN when there is no limit, when the two
    can't be ordered (another dimension, or an overflow), or when they only overlap."""
    if limit is None:
        return Unknown(LIMIT_MISSING, "no source gives a limit to judge the figure by")
    ordering = compare(figure, limit.quantity)
    if isinstance(ordering, Unknown) or ordering is Ordering.overlap:
        return (
            ordering
            if isinstance(ordering, Unknown)
            else Unknown(LIMIT_MISSING, "the figure only overlaps its limit")
        )
    return ordering
