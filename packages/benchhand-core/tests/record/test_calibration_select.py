# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""benchhand_core.record.calibration.select picks the calibration that speaks for one characteristic and scope
(spec 005, FR-019 to FR-022, SC-004; research R9; data-model.md, Supplier calibration).

The characteristic is synthetic: `min_wall` of a `pa12` part, against a limit of 1 mm that a figure meets when it is
at most that. `verdict` is the pass or fail a Phase 4 check builds on the selected figure through `units.compare`;
it carries the basis with the figure (FR-020). Every fixture is checked against the published
`record/manufacturing-capabilities` contract, so a record the contract rejects can't pass for a case.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

import pytest
from benchhand_contracts.models.common.quantity_schema import Quantity, Units
from benchhand_contracts.models.record.manufacturing_capabilities_schema import Calibration, Profile, Scope
from benchhand_contracts.models.record.manufacturing_guideline_schema import Limit
from benchhand_contracts.validation import violations
from benchhand_core.record.calibration import (
    CALIBRATION_AMBIGUOUS,
    CALIBRATION_NOT_MEASURED,
    Basis,
    Selection,
    Winner,
    select,
)
from benchhand_core.record.units import UNIT_INCOMPARABLE, UNIT_OVERFLOW, Ordering, Unknown, compare

CONTRACTS = "https://benchhand.github.io/benchhand/contracts/"
CHARACTERISTIC = "min_wall"
SCOPE_SCHEMA = f"{CONTRACTS}record/manufacturing-capabilities.schema.json#/$defs/calibration/properties/scope"


def scope(document: dict[str, Any]) -> Scope:
    """A request scope, after the contract has accepted it as a calibration scope."""
    assert violations(SCOPE_SCHEMA, document) == []
    return Scope.model_validate(document)


SCOPE = scope({"material": "pa12"})
LIMIT = Quantity(value=1.0, units=Units("mm"))
ON = date(2026, 12, 1)
PROFILE_SCHEMA = f"{CONTRACTS}record/manufacturing-capabilities.schema.json#/$defs/profile"
LIMIT_SCHEMA = f"{CONTRACTS}record/manufacturing-guideline.schema.json#/$defs/limit"


def source(kind: str) -> dict[str, Any]:
    """A source the contract accepts: an estimate or calculation gives its reason, a guideline its sha256."""
    result: dict[str, Any] = {
        "kind": kind,
        "reference": "TST source",
        "revision": "rev A",
        "url": "https://example.com/tst",
        "accessed": "2026-11-20",
    }
    if kind in ("estimate", "calculation"):
        result["reason"] = "TST reason"
    if kind == "guideline":
        result["sha256"] = "0" * 64
    return result


def calibration(name: str, kind: str, figure_mm: float, **fields: Any) -> dict[str, Any]:
    """One calibration of `min_wall` in `pa12`, dated 2026-11-20; `fields` replace `date`, `scope`, `characteristic`,
    `valid_until`, `limits` or `samples`. The contract lets only a supplier calibration omit `samples`, so a supplier
    one has none unless `fields` gives them and every other kind has 5."""
    samples = fields.pop("samples", None if kind == "supplier" else 5)
    limits = fields.pop("limits", {"value": figure_mm, "units": "mm"})
    result: dict[str, Any] = {"limits": limits}
    if samples is not None:
        result["samples"] = samples
    return {
        "id": name,
        "characteristic": CHARACTERISTIC,
        "scope": {"material": "pa12"},
        "result": result,
        "source": source(kind),
        "date": "2026-11-20",
    } | fields


def profile_document(*calibrations: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": "tst_bureau",
        "revision": 1,
        "title": "TST bureau",
        "process": "mjf",
        "provider": "outsourced",
        "parameters": {},
        "materials": {"status": "unknown", "reason": "TST not recorded"},
        "calibrations": list(calibrations),
    }


def profile(*calibrations: dict[str, Any]) -> Profile:
    """The profile, after the contract has accepted it: a fixture the contract rejects fails its test here."""
    document = profile_document(*calibrations)
    assert violations(PROFILE_SCHEMA, document) == []
    return Profile.model_validate(document)


def limit_document(figure_mm: float, characteristic: str) -> dict[str, Any]:
    return {
        "characteristic": characteristic,
        "operator": ">=",
        "quantity": {"value": figure_mm, "units": "mm"},
        "citations": [source("guideline")],
    }


def guideline(figure_mm: float, characteristic: str = CHARACTERISTIC) -> Limit:
    document = limit_document(figure_mm, characteristic)
    assert violations(LIMIT_SCHEMA, document) == []
    return Limit.model_validate(document)


def pick(profile: Profile, scope: Scope = SCOPE, shipped: Limit | None = None, *, on: date = ON) -> Selection:
    return select(profile, CHARACTERISTIC, scope, shipped, on=on)


def verdict(selection: Selection) -> tuple[str, Basis | None]:
    """The outcome of a check that the selected figure is at most LIMIT, and the basis it rests on: a figure that
    `compare` can't order, or only overlaps, is unknown."""
    winner = selection.winner
    if winner is None:
        return "unknown", None
    ordering = compare(winner.figure, LIMIT)
    if isinstance(ordering, Unknown) or ordering is Ordering.overlap:
        return "unknown", winner.basis
    return ("pass" if ordering in (Ordering.less, Ordering.equal) else "fail"), winner.basis


def test_no_calibration_and_no_guideline_is_unknown() -> None:
    selection = pick(profile(), SCOPE)
    assert verdict(selection) == ("unknown", None)
    assert selection.findings == ()


def test_a_supplier_calibration_turns_unknown_into_pass_or_fail_labelled_supplier() -> None:
    meets = pick(profile(calibration("quote", "supplier", 0.8)), SCOPE)
    misses = pick(profile(calibration("quote", "supplier", 1.4)), SCOPE)
    assert verdict(meets) == ("pass", Basis.supplier)
    assert verdict(misses) == ("fail", Basis.supplier)
    assert meets.winner is not None and meets.winner.calibration is not None
    assert meets.winner.calibration.id == "quote"


def test_a_supplier_calibration_outranks_the_shipped_guideline() -> None:
    selection = pick(profile(calibration("quote", "supplier", 0.8)), SCOPE, guideline(2.0))
    assert verdict(selection) == ("pass", Basis.supplier)


def test_the_shipped_guideline_speaks_when_no_calibration_does() -> None:
    selection = pick(profile(), SCOPE, guideline(0.9))
    assert verdict(selection) == ("pass", Basis.guideline)
    assert selection.winner is not None and selection.winner.calibration is None
    ignored = pick(profile(), SCOPE, guideline(0.9, "min_hole"))
    assert verdict(ignored) == ("unknown", None)


def test_a_guideline_calibration_outranks_the_shipped_guideline_and_ranks_below_a_supplier_one() -> None:
    guided = calibration("guided", "guideline", 0.7)
    quote = calibration("quote", "supplier", 1.5)
    over_shipped = pick(profile(guided), SCOPE, guideline(2.0))
    assert over_shipped.winner is not None
    assert (over_shipped.winner.basis, over_shipped.winner.calibration.id) == (Basis.guideline, "guided")  # type: ignore[union-attr]
    assert verdict(pick(profile(guided, quote), SCOPE)) == ("fail", Basis.supplier)


def test_a_measured_calibration_of_the_same_scope_wins_over_a_supplier_one() -> None:
    supplier = calibration("quote", "supplier", 0.8)
    measured = calibration("coupon", "calibration", 1.2)
    selection = pick(profile(supplier, measured), SCOPE, guideline(2.0))
    assert verdict(selection) == ("fail", Basis.measured)


def test_a_calibration_of_another_characteristic_or_scope_is_not_a_candidate() -> None:
    other_characteristic = calibration("hole", "calibration", 0.5, characteristic="min_hole")
    other_material = calibration("pa11", "calibration", 0.5, scope={"material": "pa11"})
    other_feature = calibration("rib", "calibration", 0.5, scope={"material": "pa12", "feature": "rib"})
    selection = pick(profile(other_characteristic, other_material, other_feature), SCOPE)
    assert verdict(selection) == ("unknown", None)


def test_a_scope_quantity_matches_in_the_canonical_unit() -> None:
    in_um = calibration(
        "coupon", "calibration", 0.5, scope={"material": "pa12", "thickness": {"value": 2000, "units": "um"}}
    )
    wanted = scope({"material": "pa12", "thickness": {"value": 2, "units": "mm"}})
    thicker = scope({"material": "pa12", "thickness": {"value": 3, "units": "mm"}})
    assert verdict(pick(profile(in_um), wanted)) == ("pass", Basis.measured)
    assert verdict(pick(profile(in_um), thicker)) == ("unknown", None)
    assert verdict(pick(profile(in_um), SCOPE)) == ("unknown", None)


@pytest.mark.parametrize("kind", ["estimate", "calculation"])
def test_an_estimate_or_calculation_is_not_selected_and_a_finding_names_it(kind: str) -> None:
    selection = pick(profile(calibration("guess", kind, 0.5)), SCOPE)
    assert verdict(selection) == ("unknown", None)
    (finding,) = selection.findings
    assert (finding.code, finding.severity.value, finding.subject) == (
        CALIBRATION_NOT_MEASURED,
        "info",
        "guess",
    )
    assert "guess" in finding.message
    assert "estimated or calculated" in finding.message
    assert "source kind" not in finding.message
    assert {"estimate": "calculated", "calculation": "estimated"}[kind] in finding.message


def test_an_estimate_does_not_hide_the_calibration_that_is_selected() -> None:
    quote = calibration("quote", "supplier", 0.8)
    selection = pick(profile(calibration("guess", "estimate", 0.1), quote), SCOPE)
    assert verdict(selection) == ("pass", Basis.supplier)
    assert [finding.code for finding in selection.findings] == [CALIBRATION_NOT_MEASURED]


def test_of_two_measured_calibrations_the_later_date_wins() -> None:
    early = calibration("early", "calibration", 0.5, date="2026-01-10")
    late = calibration("late", "test", 1.5, date="2026-06-10")
    for order in ((early, late), (late, early)):
        selection = pick(profile(*order), SCOPE)
        assert verdict(selection) == ("fail", Basis.measured)
        assert selection.winner is not None and selection.winner.calibration is not None
        assert selection.winner.calibration.id == "late"


def test_two_of_one_tier_and_one_date_are_unknown_and_the_finding_names_both() -> None:
    first = calibration("coupon_a", "calibration", 0.5)
    second = calibration("coupon_b", "test", 1.5)
    selection = pick(profile(first, second), SCOPE, guideline(0.9))
    assert verdict(selection) == ("unknown", None)
    (finding,) = selection.findings
    assert (finding.code, finding.severity.value) == (CALIBRATION_AMBIGUOUS, "warning")
    assert "coupon_a" in finding.message and "coupon_b" in finding.message


def test_a_tie_in_a_better_tier_is_not_settled_by_a_worse_tier() -> None:
    tied = [calibration("coupon_a", "calibration", 0.5), calibration("coupon_b", "calibration", 0.6)]
    quote = calibration("quote", "supplier", 0.8)
    assert verdict(pick(profile(*tied, quote), SCOPE)) == ("unknown", None)


def test_a_tie_in_a_worse_tier_does_not_hide_a_better_one() -> None:
    measured = calibration("coupon", "calibration", 0.5)
    tied = [
        calibration("quote_a", "supplier", 0.8),
        calibration("quote_b", "supplier", 0.9),
    ]
    assert verdict(pick(profile(measured, *tied), SCOPE)) == ("pass", Basis.measured)


def test_the_selected_calibration_is_the_recorded_one() -> None:
    raw = calibration("coupon", "calibration", 0.5)
    selection = pick(profile(raw), SCOPE)
    assert selection.winner is not None
    assert selection.winner.calibration == Calibration.model_validate(raw)


def test_a_supplier_typical_fact_is_still_refused_as_an_allowable() -> None:
    """FR-021: the contract still asks an allowable for its conditions and derivation, so a supplier's typical
    figure relabelled as one is refused; kept as `supplier_typical` it is valid. A supplier calibration gives the
    basis `supplier`, and no basis of `select` is an allowable."""
    fact = f"{CONTRACTS}record/common.schema.json#/$defs/fact"
    typical = {"status": "known", "value": 1, "sources": [source("supplier")], "basis": "supplier_typical"}
    relabelled = {**typical, "basis": "allowable"}
    assert violations(fact, typical) == []
    assert violations(fact, relabelled) != []
    assert "allowable" not in {basis.value for basis in Basis}


def test_every_fixture_builder_makes_documents_the_contract_accepts() -> None:
    """Each source kind the tests use, with and without `samples` where the contract allows it, validates; the
    contract still refuses what the earlier fixtures were, so the check bites."""
    for kind in ("calibration", "test", "supplier", "estimate", "calculation", "guideline"):
        assert violations(PROFILE_SCHEMA, profile_document(calibration("fixture", kind, 0.5))) == [], kind
    quote = calibration("quote", "supplier", 0.8, samples=None)
    assert violations(PROFILE_SCHEMA, profile_document(quote)) == []
    assert violations(LIMIT_SCHEMA, limit_document(0.9, CHARACTERISTIC)) == []
    no_reason = {
        **calibration("guess", "estimate", 0.5),
        "source": {**source("calibration"), "kind": "estimate"},
    }
    no_hash = {
        **calibration("guided", "guideline", 0.5),
        "source": {**source("calibration"), "kind": "guideline"},
    }
    no_samples = calibration("coupon", "calibration", 0.5, samples=None)
    for refused in (no_reason, no_hash, no_samples):
        assert violations(PROFILE_SCHEMA, profile_document(refused)) != [], refused["id"]


def test_an_expired_measured_calibration_does_not_beat_a_current_supplier_one() -> None:
    expired = calibration("coupon", "calibration", 1.2, valid_until="2026-11-30")
    quote = calibration("quote", "supplier", 0.8)
    selection = pick(profile(expired, quote), SCOPE, guideline(2.0))
    assert verdict(selection) == ("pass", Basis.supplier)


def test_a_calibration_is_valid_through_the_day_of_valid_until_and_expired_after_it() -> None:
    coupon = calibration("coupon", "calibration", 0.5, valid_until="2026-12-01")
    assert verdict(pick(profile(coupon), SCOPE, on=date(2026, 12, 1))) == ("pass", Basis.measured)
    assert verdict(pick(profile(coupon), SCOPE, on=date(2026, 12, 2))) == ("unknown", None)
    assert verdict(pick(profile(coupon), SCOPE, guideline(0.9), on=date(2026, 12, 2))) == (
        "pass",
        Basis.guideline,
    )


def test_a_timestamp_on_the_last_valid_day_does_not_expire_the_calibration() -> None:
    coupon = calibration("coupon", "calibration", 0.5, valid_until="2026-12-01")
    midnight = datetime(2026, 12, 1, tzinfo=UTC)
    assert verdict(pick(profile(coupon), SCOPE, on=midnight)) == ("pass", Basis.measured)
    assert verdict(pick(profile(coupon), SCOPE, on=datetime(2026, 12, 2, tzinfo=UTC))) == ("unknown", None)


def test_a_valid_until_the_contract_accepts_but_no_calendar_has_orders_without_raising() -> None:
    coupon = calibration("coupon", "calibration", 0.5, valid_until="2026-02-31")
    assert verdict(pick(profile(coupon), SCOPE, on=date(2026, 2, 28))) == ("pass", Basis.measured)
    assert verdict(pick(profile(coupon), SCOPE, on=date(2026, 3, 1))) == ("unknown", None)


def test_an_expired_calibration_does_not_make_an_equal_dated_one_ambiguous() -> None:
    expired = calibration("old", "calibration", 1.5, valid_until="2026-11-30")
    current = calibration("coupon", "test", 0.5)
    selection = pick(profile(expired, current), SCOPE)
    assert verdict(selection) == ("pass", Basis.measured)
    assert selection.findings == ()


def scope_with(size: dict[str, Any]) -> Scope:
    return scope({"material": "pa12", "size": size})


HUGE = {"value": 1e308, "units": "m"}


def test_a_scope_that_overflows_is_unknown_with_the_unit_finding_and_never_a_fallback() -> None:
    coupon = calibration("coupon", "calibration", 0.5, scope={"material": "pa12", "size": HUGE})
    selection = pick(profile(coupon), scope_with(HUGE), guideline(0.9))
    assert verdict(selection) == ("unknown", None)
    (finding,) = selection.findings
    assert (finding.code, finding.severity.value, finding.subject) == (UNIT_OVERFLOW, "warning", "coupon")
    assert "coupon" in finding.message and "1e+308" not in finding.message


def test_a_scope_of_another_dimension_is_unknown_with_the_incomparable_finding() -> None:
    coupon = calibration(
        "coupon", "calibration", 0.5, scope={"material": "pa12", "size": {"value": 1, "units": "m"}}
    )
    area = scope_with({"value": 1, "units": "mm2"})
    selection = pick(profile(coupon), area, guideline(0.9))
    assert verdict(selection) == ("unknown", None)
    (finding,) = selection.findings
    assert (finding.code, finding.subject) == (UNIT_INCOMPARABLE, "coupon")


def test_a_scope_that_cannot_be_compared_does_not_fall_through_to_a_lower_tier() -> None:
    coupon = calibration("coupon", "calibration", 0.5, scope={"material": "pa12", "size": HUGE})
    exact = calibration(
        "exact", "supplier", 0.8, scope={"material": "pa12", "size": {"value": 1, "units": "m"}}
    )
    one_metre = scope_with({"value": 1, "units": "m"})
    assert verdict(pick(profile(exact), one_metre)) == ("pass", Basis.supplier)
    selection = pick(profile(coupon, exact), one_metre, guideline(0.9))
    assert selection.winner is None
    assert [finding.code for finding in selection.findings] == [UNIT_OVERFLOW]


def test_a_scope_that_cannot_be_compared_in_a_lower_tier_does_not_hide_the_winner() -> None:
    coupon = calibration(
        "coupon", "calibration", 0.5, scope={"material": "pa12", "size": {"value": 1, "units": "m"}}
    )
    quote = calibration("quote", "supplier", 0.8, scope={"material": "pa12", "size": HUGE})
    selection = pick(profile(coupon, quote), scope_with({"value": 1, "units": "m"}))
    assert verdict(selection) == ("pass", Basis.measured)
    assert selection.findings == ()


def test_a_scope_that_cannot_be_compared_but_differs_in_another_field_is_no_candidate() -> None:
    other_material = calibration("pa11", "calibration", 0.5, scope={"material": "pa11", "size": HUGE})
    selection = pick(profile(other_material), scope_with(HUGE), guideline(0.9))
    assert verdict(selection) == ("pass", Basis.guideline)
    assert selection.findings == ()


def test_the_verdict_of_a_figure_of_another_dimension_than_the_limit_is_unknown_not_fail() -> None:
    """The contract keeps `min_wall` in a length, so no record holds this figure: the selection is built by hand to
    run the verdict's branch for a figure `compare` can't order."""
    mass = Selection(Winner(Basis.measured, Quantity(value=1.0, units=Units("g")), None), ())
    assert verdict(mass) == ("unknown", Basis.measured)
