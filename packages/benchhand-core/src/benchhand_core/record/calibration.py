# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Which calibration speaks for one characteristic and scope, and on what basis (spec 005, FR-019 to FR-022;
research R9; data-model.md, Supplier calibration).

The tiers, best first: measured (a calibration with `samples` whose source kind is none of `supplier`, `estimate`,
`calculation` and `guideline`), supplier (source kind `supplier`), then guideline (a calibration whose source kind is
`guideline`, and the shipped guideline limit). Within a tier the later `date` wins; two of one tier and one date give
UNKNOWN. A calibration whose source kind is `estimate` or `calculation` is never selected.

A calibration whose `valid_until` is before the date `on` is not a candidate. `select` never reads the clock; the
caller passes the assessment date. A scope quantity that `units.compare` can't order against the requested one
(different dimensions, or an overflow) leaves the calibration neither matching nor excluded: when its tier is not
below the best tier of a matching calibration, the result is UNKNOWN with the unit's own finding code, never a
fallback to a lower tier or to the shipped guideline (FR-056).

A calibration of source kind `guideline` is dated and recorded for this scope, so it outranks the shipped guideline,
which has no date. The contract ranks a calibration above the guideline sets the same way.

The basis goes with the figure in `Winner`, so a pass or fail built on the figure can say whose data it rests on
(FR-020). The basis names no `allowable`: a supplier figure never becomes one (FR-021).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from enum import Enum

from benchhand_contracts.models.common.quantity_schema import Quantity, Quantity4
from benchhand_contracts.models.record.common_schema import Kind
from benchhand_contracts.models.record.common_schema import Quantity as CommonQuantity
from benchhand_contracts.models.record.manufacturing_capabilities_schema import Calibration, Profile, Scope
from benchhand_contracts.models.record.manufacturing_guideline_schema import Limit

from benchhand_core.record import documents
from benchhand_core.record.finding import Finding, info, warning
from benchhand_core.record.units import Ordering, Unknown, compare

__all__ = [
    "CALIBRATION_AMBIGUOUS",
    "CALIBRATION_NOT_MEASURED",
    "Basis",
    "Selection",
    "Winner",
    "select",
]

CALIBRATION_NOT_MEASURED = "calibration.not_measured"
CALIBRATION_AMBIGUOUS = "calibration.ambiguous"

# The kinds that never rank as measured, whatever their sample count.
_NOT_MEASURED_KINDS = frozenset({Kind.estimate, Kind.calculation})
_PLAIN_SCOPE_FIELDS = ("material", "condition", "feature", "orientation", "setup", "tool", "finish")
_QUANTITY_SCOPE_FIELDS = ("size", "thickness")


class Basis(Enum):
    """Whose data a figure rests on."""

    measured = "measured"
    supplier = "supplier"
    guideline = "guideline"


@dataclass(frozen=True, slots=True)
class Winner:
    """The figure and the basis it rests on. `calibration` is None when the shipped guideline won."""

    basis: Basis
    figure: Quantity | Quantity4
    calibration: Calibration | None


@dataclass(frozen=True, slots=True)
class Selection:
    """`winner` is None for UNKNOWN. The findings name calibrations by id and quote no record value."""

    winner: Winner | None
    findings: tuple[Finding, ...]


def select(
    profile: Profile, characteristic: str, scope: Scope, guideline: Limit | None = None, *, on: date
) -> Selection:
    """The winning calibration of `profile` for `characteristic` in exactly `scope` on the date `on`, else
    `guideline`, else UNKNOWN.

    `guideline` is the shipped guideline's limit for the characteristic, already resolved and applicable: the caller
    (the Phase 4 process check) has applied `applies_to` and resolved any relative value against the part. Only a
    limit with a single `quantity` is a figure here, so one without it, or one for another characteristic, is no
    candidate.
    """
    covering, unresolved = _in_scope(profile, characteristic, scope, on)
    findings = tuple(_not_measured(c) for c in covering if c.source.kind in _NOT_MEASURED_KINDS)
    for basis in Basis:
        chosen = _of_basis(basis, covering, unresolved, findings)
        if chosen is not None:
            return chosen
    shipped = _guideline_figure(guideline, characteristic)
    winner = None if shipped is None else Winner(Basis.guideline, shipped, None)
    return Selection(winner, findings)


def _in_scope(
    profile: Profile, characteristic: str, scope: Scope, on: date
) -> tuple[list[Calibration], list[tuple[Calibration, Unknown]]]:
    """The live calibrations of ``characteristic`` whose scope is exactly ``scope``, and those whose scope can't
    be compared, each with why."""
    live = [c for c in profile.calibrations if c.characteristic == characteristic and not _expired(c, on)]
    matches = [(c, _same_scope(c.scope, scope)) for c in live]
    covering = [c for c, match in matches if match is True]
    unresolved = [(c, match) for c, match in matches if isinstance(match, Unknown)]
    return covering, unresolved


def _of_basis(
    basis: Basis,
    covering: list[Calibration],
    unresolved: list[tuple[Calibration, Unknown]],
    findings: tuple[Finding, ...],
) -> Selection | None:
    """The selection the calibrations of ``basis`` decide: UNKNOWN for a scope that can't be compared or a tie on
    the latest date, else the latest one. None when none is of ``basis``."""
    doubtful = [(c, unknown) for c, unknown in unresolved if _tier(c) is basis]
    if doubtful:
        return Selection(None, (*findings, _unit_unknown(*doubtful[0])))
    candidates = [c for c in covering if _tier(c) is basis]
    if not candidates:
        return None
    latest = max(c.date for c in candidates)
    tied = [c for c in candidates if c.date == latest]
    if len(tied) > 1:
        return Selection(None, (*findings, _ambiguous(tied)))
    return Selection(Winner(basis, tied[0].result.limits.root, tied[0]), findings)


def _expired(calibration: Calibration, on: date) -> bool:
    """`valid_until` is a `YYYY-MM-DD` string, which the contract checks by pattern only, so it is compared as text and
    never parsed: a string such as `2026-02-31` orders, where a parse would raise. The day itself is still valid. A
    `datetime` passed as `on` counts by its calendar date, so a timestamp on the last valid day doesn't expire it."""
    day = on.date() if isinstance(on, datetime) else on
    return calibration.valid_until is not None and calibration.valid_until < day.isoformat()


def _tier(calibration: Calibration) -> Basis | None:
    kind = calibration.source.kind
    if kind in _NOT_MEASURED_KINDS:
        return None
    if kind is Kind.supplier:
        return Basis.supplier
    if kind is Kind.guideline:
        return Basis.guideline
    return Basis.measured


def _guideline_figure(guideline: Limit | None, characteristic: str) -> Quantity | Quantity4 | None:
    if guideline is None or guideline.quantity is None or guideline.characteristic.value != characteristic:
        return None
    return guideline.quantity.root


def _same_scope(a: Scope, b: Scope) -> bool | Unknown:
    """Whether the two scopes are one; UNKNOWN when no field differs for certain but a quantity can't be compared."""
    if any(getattr(a, name) != getattr(b, name) for name in _PLAIN_SCOPE_FIELDS):
        return False
    unknown: Unknown | None = None
    for name in _QUANTITY_SCOPE_FIELDS:
        same = _same_quantity(getattr(a, name), getattr(b, name))
        if same is False:
            return False
        if isinstance(same, Unknown):
            unknown = unknown or same
    return True if unknown is None else unknown


def _same_quantity(a: CommonQuantity | None, b: CommonQuantity | None) -> bool | Unknown:
    """Both absent, or both present and equal in the canonical unit (a scope of 1 mm covers one of 1000 um)."""
    if a is None or b is None:
        return a is b
    ordering = compare(a.root, b.root)
    return ordering if isinstance(ordering, Unknown) else ordering is Ordering.equal


def _not_measured(calibration: Calibration) -> Finding:
    return info(
        CALIBRATION_NOT_MEASURED,
        documents.manufacturing("capabilities").path,
        f"calibration {calibration.id} is estimated or calculated, so it is not a measured figure and is not selected",
        subject=calibration.id,
    )


def _ambiguous(tied: list[Calibration]) -> Finding:
    ids = " and ".join(c.id for c in tied)
    return warning(
        CALIBRATION_AMBIGUOUS,
        documents.manufacturing("capabilities").path,
        f"calibrations {ids} are of one tier and one date, so none is selected",
        subject=tied[0].id,
    )


def _unit_unknown(calibration: Calibration, unknown: Unknown) -> Finding:
    return warning(
        unknown.code,
        documents.manufacturing("capabilities").path,
        f"calibration {calibration.id} has a scope that can't be compared with the requested one, "
        f"so none is selected: {unknown.message}",
        subject=calibration.id,
    )
