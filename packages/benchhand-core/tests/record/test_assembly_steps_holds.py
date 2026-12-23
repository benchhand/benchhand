# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""record/rules/assembly_steps.py's hold and cure rules (FR-025) and the step field rules (ADR-0017)."""

from __future__ import annotations

from typing import Any

import pytest
from benchhand_contracts import violations
from benchhand_core.record import documents
from benchhand_core.record.contracts import schema
from benchhand_core.record.finding import Severity
from benchhand_core.record.rules import assembly_steps as ops
from benchhand_core.record.rules import step_fields
from benchhand_core.record.rules.steps import order as order_module
from benchhand_core.record.rules.steps import (
    step_rules,
)
from benchhand_core.record.units import Unknown

from .assembly_steps_support import (
    ASSEMBLY_OPERATION,
    CURE,
    HANGER,
    OPEN_FACT,
    PLACE,
    SUPPLIER,
    USER,
    bond,
    codes,
    cure_steps,
    order,
    placed_and_facts,
    sourced,
    unit_record,
    unit_steps,
)

# --------------------------------------------------------------------------- the step field rules (ADR-0017)


def test_the_step_field_rules_come_from_the_published_schema() -> None:
    """The normalizer reads the per-kind field rules and the sub-build pattern from record/assembly's schema."""
    document = schema(documents.ASSEMBLY.contract)
    assert step_fields.read(document) == step_fields.RULES
    assert step_fields.RULES.sub_build_pattern == document["$defs"]["subassembly_id"]["pattern"]
    assert ops.SUB_BUILD_ID.pattern == step_fields.RULES.sub_build_pattern
    # FR-021: a bench step requires sub_build, and allows fixture, orientation and instructions only.
    assert step_fields.RULES.only["bench"] == {
        "id",
        "kind",
        "part",
        "sub_build",
        "fixture",
        "orientation",
        "instructions",
    }
    assert step_fields.RULES.required["bench"] == ("sub_build",)
    assert {"retained_by", "fixture", "orientation", "duration", "cure"} <= set(step_fields.RULES.gated)


def test_magnets_bonded_then_cured_then_the_hanger_installed_is_clean() -> None:
    """#334 95999a32 SubBuildTests.test_magnets_bonded_on_the_bench_then_the_hanger_installed_is_clean, its cure
    half: the hold is the hanger build's last bench step and passes with every other step."""
    steps = cure_steps(dict(CURE))
    report = order(steps)
    assert report.findings == ()
    assert {row["outcome"] for row in report.outcomes} == {"pass"}
    assert report.outcome("assembly.order@op:cure-hanger")["outcome"] == "pass"
    placed, _ = placed_and_facts(unit_record())
    state = ops.sequence(ops.normalize({"operations": steps}), placed)
    assert [op.id for op in state.builds["hanger"].steps] == [
        "bench-hanger",
        "bond-mag-a",
        "bond-mag-b",
        "cure-hanger",
    ]


def test_the_cure_hold_sees_only_its_sub_build() -> None:
    """#334 95999a32 SubBuildTests.test_the_cure_hold_sees_only_its_sub_build. The hanger's cure hold is judged
    against the hanger build, where the hanger is in place. The same hold in the main build, before the install, sees
    the housing alone: the hanger isn't in place there, so `assembly.part_absent` fails the hold's own step. After the
    install the main build holds the hanger, and the same hold passes."""
    in_main = {key: value for key, value in CURE.items() if key != "sub_build"}
    bench, bond_a, bond_b, place = unit_steps()

    own = order([bench, bond_a, bond_b, dict(CURE), place])
    assert own.findings == ()
    assert own.outcome("assembly.order@op:cure-hanger")["outcome"] == "pass"

    early = order([bench, bond_a, bond_b, in_main, place])
    assert codes(early) == ["assembly.part_absent"]
    assert codes(early, "cure-hanger") == ["assembly.part_absent"]
    assert early.outcome("assembly.order@op:cure-hanger")["outcome"] == "fail"
    assert early.outcome("assembly.order@op:install-hanger")["outcome"] == "pass"

    late = order([bench, bond_a, bond_b, place, in_main])
    assert late.findings == ()
    assert late.outcome("assembly.order@op:cure-hanger")["outcome"] == "pass"


def test_a_cure_hold_in_the_main_build_does_not_see_a_magnet_bonded_on_the_bench() -> None:
    """The hold's part is a bench-only occurrence: the main build holds the housing alone until the hanger is
    installed, so the hold in the main build before the install is `assembly.part_absent`."""
    in_main = {key: value for key, value in CURE.items() if key != "sub_build"}
    bench, bond_a, bond_b, place = unit_steps()
    report = order([bench, bond_a, bond_b, {**in_main, "part": "@mag-a"}, place])
    assert codes(report, "cure-hanger") == ["assembly.part_absent"]


def test_a_hold_normalizes_its_own_fields() -> None:
    """FR-025: a hold reads its duration, fixture, orientation and cure; no other kind has them. It acts on its
    part in place, so it installs and removes nothing."""
    hold, bond_a = ops.normalize({"operations": [{**CURE, "orientation": [0, 0, 2]}, bond("mag-a")]}).items
    assert (hold.kind, hold.installs, hold.removes, hold.installs_unit) == ("hold", False, False, False)
    assert hold.duration == CURE["duration"]
    assert (hold.fixture, hold.orientation, hold.cure) == ("bench cure jig", (0.0, 0.0, 1.0), CURE["cure"])
    assert (bond_a.duration, bond_a.fixture, bond_a.orientation, bond_a.cure) == (None, None, None, None)
    plain = {key: value for key, value in CURE.items() if key != "cure"}
    assert ops.normalize({"operations": [plain]}).items[0].cure is None


def test_the_hold_record_is_valid_against_the_schema() -> None:
    """#334 95999a32 SubBuildTests.test_the_bench_record_is_valid_against_the_schema, its hold half, against
    record/assembly 1.2.0: "only a hold has a duration", and a hold with no duration or a cure with no time is
    refused."""
    assert violations(ASSEMBLY_OPERATION, CURE) == []
    assert violations(ASSEMBLY_OPERATION, {**bond("mag-a"), "duration": sourced(1, "h")}) != []
    assert violations(ASSEMBLY_OPERATION, {**bond("mag-a"), "cure": CURE["cure"]}) != []
    assert violations(ASSEMBLY_OPERATION, {k: v for k, v in CURE.items() if k != "duration"}) != []
    assert violations(ASSEMBLY_OPERATION, {**CURE, "cure": {"temperature": sourced(23, "deg_C")}}) != []


def test_no_hold_short_for_an_unsourced_cure_time_which_is_not_compared_with_the_hold() -> None:
    """#334 95999a32 SubBuildTests.test_an_unsourced_cure_time_is_not_compared_with_the_hold: a one-hour hold of an
    unsourced 24 h cure time gives `assembly.cure_unsourced` and nothing else, no `assembly.hold_short`."""
    unsourced = {**CURE, "duration": sourced(1, "h"), "cure": {"time": sourced(24, "h", USER)}}
    assert codes(order(cure_steps(unsourced))) == [ops.CURE_UNSOURCED]


def test_findings_of_two_steps_whose_ids_slug_alike_keep_distinct_ids() -> None:
    """bhn-b120 R1-01: `cure-left` and `cure_left` slug alike, so the second step's finding takes a numeric suffix
    and no finding id repeats across the report."""
    unsourced = {"time": sourced(24, "h", USER)}
    left = {**CURE, "id": "cure-left", "cure": unsourced}
    right = {**CURE, "id": "cure_left", "cure": unsourced}
    bench, bond_a, bond_b, place = unit_steps()
    report = order([bench, bond_a, bond_b, left, right, place])
    assert [item["id"] for item in report.findings] == [
        "cure_left_cure_unsourced",
        "cure_left_cure_unsourced_2",
    ]
    assert [item["subject"] for item in report.findings] == [
        {"assembly_operation": "cure-left"},
        {"assembly_operation": "cure_left"},
    ]
    assert report.outcome("assembly.order@op:cure_left")["findings"] == ["cure_left_cure_unsourced_2"]


def test_a_hold_with_an_unresolved_part_still_gives_cure_unsourced() -> None:
    """bhn-b120 R1-02: a hold whose part names no occurrence gives `assembly.cure_unsourced` beside
    `assembly.step_reference`, not only after the reference is fixed; its order outcome fails."""
    hold = {**CURE, "part": "@nowhere", "cure": {"time": sourced(24, "h", USER)}}
    steps = cure_steps(hold)
    placed, facts = placed_and_facts(unit_record())
    report = order(steps)
    assert report.unresolved == ("cure-hanger",)
    assert codes(report) == [ops.CURE_UNSOURCED]
    assert report.outcome("assembly.order@op:cure-hanger")["outcome"] == "fail"
    found = ops.validator_findings({"operations": steps}, placed, facts)
    assert [(item.code, item.subject) for item in found] == [
        (ops.CURE_UNSOURCED, "cure-hanger"),
        (ops.STEP_REFERENCE, "cure-hanger"),
    ]


def test_a_hold_with_an_unresolved_part_and_a_sourced_cure_stays_unknown() -> None:
    """The unresolved hold with nothing wrong in its cure keeps its `unknown` outcome and no finding."""
    report = order(cure_steps({**CURE, "part": "@nowhere"}))
    assert report.findings == ()
    assert report.outcome("assembly.order@op:cure-hanger")["outcome"] == "unknown"


def test_each_hold_compares_its_duration_with_its_cure_time_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """bhn-376: one comparison gives a hold's finding and its outcome, so `_cure_order` runs once per hold."""
    seen: list[str] = []
    real = ops._cure_order

    def counting(op: Any) -> Any:
        if op.kind == "hold":
            seen.append(op.id)
        return real(op)

    monkeypatch.setattr(order_module, "_cure_order", counting)
    short = {**CURE, "duration": sourced(1, "h")}
    report = order(cure_steps(short))
    assert codes(report) == [ops.HOLD_SHORT]
    assert seen == ["cure-hanger"]
    seen.clear()
    order(cure_steps(dict(CURE)))
    assert seen == ["cure-hanger"]


def test_a_hold_row_names_each_field_it_has_and_no_other() -> None:
    """bhn-377: `_hold_row` gives orientation, duration and cure each only when present, so a hold without cure
    still shows its orientation and duration."""
    bare = ops.normalize({"operations": [{k: v for k, v in CURE.items() if k != "cure"}]}).items[0]
    assert ops._hold_row(bare) == {"orientation": [0, 0, 1], "duration": sourced(24, "h")}
    assert ops._hold_row(ops.normalize({"operations": [dict(PLACE)]}).items[0]) == {}


def test_validate_gives_cure_unsourced_at_its_hold_quoting_no_record_value() -> None:
    """FR-025 on the validate path: an error at the hold's pointer with fixed text, the hold its subject."""
    steps = cure_steps(
        {**CURE, "cure": {"time": sourced(24, "h"), "temperature": sourced(23, "deg_C", SUPPLIER)}}
    )
    record = {**unit_record(), "operations": steps}
    placed, facts = placed_and_facts(record)
    [found] = ops.validator_findings(record, placed, facts)
    assert (found.code, found.severity, found.path) == (
        ops.CURE_UNSOURCED,
        Severity.error,
        documents.ASSEMBLY.path,
    )
    assert (found.pointer, found.subject) == ("/operations/3", "cure-hanger")
    assert "temperature" in found.message
    for value in ("cure-hanger", "23", "deg_C", "email", HANGER, "bench cure jig"):
        assert value not in found.message
        assert value not in (found.action or "")


@pytest.mark.parametrize(
    ("duration", "positive"),
    [
        pytest.param(sourced(0, "h"), False, id="zero"),
        pytest.param(sourced(-1, "h"), False, id="negative"),
        pytest.param(sourced(-48, "min"), False, id="negative minutes"),
        pytest.param(
            {**sourced(1, "h"), "value": {"lower": 0, "upper": 2, "units": "h"}}, False, id="from zero"
        ),
        pytest.param(
            {**sourced(1, "h"), "value": {"lower": -1, "upper": 2, "units": "h"}}, False, id="from <0"
        ),
        pytest.param(OPEN_FACT, False, id="open fact"),
        pytest.param({"status": "not_applicable", "reason": "no hold"}, False, id="not applicable"),
        pytest.param(sourced(1, "h"), True, id="one hour"),
        pytest.param(sourced(90, "min"), True, id="minutes"),
        pytest.param(sourced(1, "s"), True, id="one second"),
        pytest.param(
            {**sourced(1, "h"), "value": {"lower": 1, "upper": 2, "units": "h"}}, True, id="an interval"
        ),
    ],
)
def test_a_hold_that_is_not_a_positive_time_stays_unknown(duration: dict[str, Any], positive: bool) -> None:
    """#334 95999a32 SubBuildTests.test_a_hold_without_a_cure_needs_a_positive_duration (zero and negative), widened
    to a time from zero and an open fact (FR-025): such a hold's order outcome is unknown, never pass and never a
    guessed time, and no finding stands in for it."""
    plain = {key: value for key, value in CURE.items() if key != "cure"}
    report = order(cure_steps({**plain, "duration": duration}))
    row = report.outcome("assembly.order@op:cure-hanger")
    assert report.findings == ()
    assert row["outcome"] == ("pass" if positive else "unknown")
    if not positive:
        assert "not a known positive time" in row["uncertainty"]
    assert {other["outcome"] for other in report.outcomes if other is not row} == {"pass"}


def test_no_hold_short_when_a_cured_hold_has_a_non_positive_duration_it_is_unknown() -> None:
    """#334 95999a32 SubBuildTests.test_a_hold_that_is_not_a_positive_time_is_short (a -48 h hold of a 24 h cure time)
    and `_hold_doubt`: the same with or without a cure, a datasheet cure time doesn't make a zero or negative duration
    known, and main gives it `unknown` instead of `assembly.hold_short`."""
    for duration in (sourced(0, "h"), sourced(-48, "h")):
        report = order(cure_steps({**CURE, "duration": duration}))
        assert report.outcome("assembly.order@op:cure-hanger")["outcome"] == "unknown"
        assert report.findings == ()


@pytest.mark.parametrize(
    ("duration", "cure_time", "measured"),
    [
        pytest.param(
            sourced(90, "min"), sourced(1, "d"), "1.5 h, the cure time is 24 h", id="minutes and a day"
        ),
        pytest.param(
            sourced(90, "min"), sourced(2, "h"), "1.5 h, the cure time is 2 h", id="minutes and hours"
        ),
        pytest.param(
            sourced(1, "s"), sourced(24, "h"), "0.000277778 h, the cure time is 24 h", id="a second"
        ),
    ],
)
def test_hold_short_when_the_hold_is_shorter_than_the_cure_time(
    duration: dict[str, Any], cure_time: dict[str, Any], measured: str
) -> None:
    """#334 95999a32 SubBuildTests.test_a_hold_shorter_than_the_cure_time_fails (a 90 min hold of a 1 d cure time
    gives `assembly.hold_short`, `1.5 h, the cure time is 24 h`), with the hold and the cure time in different units
    (FR-025, research R9: compared through spec 005's `compare`)."""
    report = order(cure_steps({**CURE, "duration": duration, "cure": {"time": cure_time}}))
    [found] = report.findings
    assert (found["code"], found["severity"]) == ("assembly.hold_short", "major")
    assert found["subject"] == {"assembly_operation": "cure-hanger"}
    assert found["measured"]["text"] == f"the hold lasts {measured}"
    assert report.outcome("assembly.order@op:cure-hanger")["outcome"] == "fail"


@pytest.mark.parametrize(
    ("duration", "cure_time"),
    [
        pytest.param(sourced(1, "d"), sourced(24, "h"), id="a day for 24 hours"),
        pytest.param(sourced(25, "h"), sourced(1, "d"), id="longer than the cure"),
        pytest.param(sourced(1500, "min"), sourced(1, "d"), id="minutes for a day"),
    ],
)
def test_no_hold_short_when_the_hold_lasts_the_cure_time(
    duration: dict[str, Any], cure_time: dict[str, Any]
) -> None:
    """#334 95999a32 SubBuildTests.test_magnets_bonded_on_the_bench_then_the_hanger_installed_is_clean (a 24 h hold of
    a 24 h cure time passes), across units: a hold that lasts the cure time, however its units are stated, gives no
    `assembly.hold_short`."""
    report = order(cure_steps({**CURE, "duration": duration, "cure": {"time": cure_time}}))
    assert report.findings == ()
    assert report.outcome("assembly.order@op:cure-hanger")["outcome"] == "pass"


def test_hold_short_when_a_hold_interval_overlaps_the_cure_time() -> None:
    """FR-025, spec 005 FR-056: a 20 to 30 h hold may be shorter than the 24 h cure time, and an overlap never passes
    on its own, so it gives `assembly.hold_short`; an interval wholly above the cure time is clean."""
    for lower, upper, expected in ((20, 30, ["assembly.hold_short"]), (25, 30, [])):
        duration = _interval(sourced(1, "h"), lower, upper, "h")
        report = order(cure_steps({**CURE, "duration": duration}))
        assert codes(report) == expected, (lower, upper)
    report = order(cure_steps({**CURE, "duration": _interval(sourced(1, "h"), 20, 30, "h")}))
    assert report.findings[0]["measured"]["text"] == "the hold lasts 20 to 30 h, the cure time is 24 h"


@pytest.mark.parametrize(
    "cure_time",
    [
        pytest.param(sourced(-24, "h"), id="negative"),
        pytest.param(sourced(0, "h"), id="zero"),
        pytest.param(sourced(1e308, "d"), id="overflowing"),
    ],
)
def test_no_hold_short_when_the_cure_time_cannot_be_compared_the_hold_is_unknown(
    cure_time: dict[str, Any],
) -> None:
    """#334 95999a32 SubBuildTests.test_a_cure_time_that_is_not_a_positive_time_fails_the_hold (its negative and zero
    cure time), which main reads as `unknown` instead of `assembly.hold_short` (FR-025: a time that isn't positive
    stays unknown; lead ruling 2026-12-04, bhn-6eef). A cure time whose conversion isn't finite is no ordering of
    `compare`, so it is unknown too, never a pass."""
    report = order(cure_steps({**CURE, "cure": {"time": cure_time}}))
    row = report.outcome("assembly.order@op:cure-hanger")
    assert report.findings == ()
    assert row["outcome"] == "unknown"
    assert "cure time is not a known positive time" in row["uncertainty"]


def test_no_hold_short_when_the_hold_cannot_be_converted_the_hold_is_unknown() -> None:
    """The hold's own duration is a positive time whose conversion to the canonical unit overflows: `compare` has no
    ordering, so the step is unknown with no `assembly.hold_short`, never a pass."""
    report = order(cure_steps({**CURE, "duration": sourced(1e308, "d")}))
    assert report.findings == ()
    assert report.outcome("assembly.order@op:cure-hanger")["outcome"] == "unknown"


def test_no_hold_short_when_compare_gives_no_ordering_the_hold_is_unknown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`compare` gives UNKNOWN after both times converted (no real input reaches it: the units are listed and the
    figures positive, so it is patched): the step is unknown with no `assembly.hold_short`, never a pass, and the
    finding and the outcome read the same comparison."""
    monkeypatch.setattr(
        step_rules, "compare", lambda held, needed: Unknown("record.unit_overflow", "no ordering")
    )
    report = order(cure_steps({**CURE, "duration": sourced(90, "min"), "cure": {"time": sourced(1, "d")}}))
    row = report.outcome("assembly.order@op:cure-hanger")
    assert report.findings == ()
    assert row["outcome"] == "unknown"
    assert "cure time is not a known positive time" in row["uncertainty"]


def test_validate_gives_hold_short_at_its_hold_quoting_no_record_value() -> None:
    """FR-025 on the validate path: `assembly.hold_short` is an error at the hold's pointer with fixed text, the
    hold its subject."""
    steps = cure_steps({**CURE, "duration": sourced(90, "min"), "cure": {"time": sourced(1, "d")}})
    record = {**unit_record(), "operations": steps}
    placed, facts = placed_and_facts(record)
    [found] = ops.validator_findings(record, placed, facts)
    assert (found.code, found.severity, found.path) == (
        "assembly.hold_short",
        Severity.error,
        documents.ASSEMBLY.path,
    )
    assert (found.pointer, found.subject) == ("/operations/3", "cure-hanger")
    for value in ("cure-hanger", "1.5", "24", "90", HANGER, "bench cure jig"):
        assert value not in found.message
        assert value not in (found.action or "")


def _interval(fact: dict[str, Any], lower: float, upper: float, units: str) -> dict[str, Any]:
    return {**fact, "value": {"lower": lower, "upper": upper, "units": units}}


REVERSED = [
    pytest.param(
        "duration",
        lambda: {**CURE, "duration": _interval(sourced(1, "s"), 10, 5, "s")},
        ("10", "5"),
        id="duration",
    ),
    pytest.param(
        "cure/time",
        lambda: {**CURE, "cure": {"time": _interval(sourced(1, "h"), 24, 12, "h")}},
        ("24", "12"),
        id="cure time",
    ),
    pytest.param(
        "cure/temperature",
        lambda: {
            **CURE,
            "cure": {**CURE["cure"], "temperature": _interval(sourced(1, "deg_C"), 30, 20, "deg_C")},
        },
        ("30", "20"),
        id="cure temperature",
    ),
]


@pytest.mark.parametrize(("field", "make", "bounds"), REVERSED)
def test_a_hold_figure_with_a_reversed_interval_is_refused_not_read_as_known(
    field: str, make: Any, bounds: tuple[str, str]
) -> None:
    """FR-025, quantity.tsp (lower <= upper): a reversed interval is never known, so it is refused with
    `intent.schema` naming the field and quoting no value, not read as a positive time."""
    with pytest.raises(ops.OperationsError) as refused:
        ops.normalize({"operations": [make()]})
    assert refused.value.code == "intent.schema"
    assert f"operations/0/{field}" in str(refused.value)
    assert "reversed" in str(refused.value)
    for bound in bounds:
        assert bound not in str(refused.value)


@pytest.mark.parametrize(("lower", "upper"), [(5, 10), (5, 5)])
def test_an_ordered_or_degenerate_interval_is_still_read(lower: float, upper: float) -> None:
    plain = {key: value for key, value in CURE.items() if key != "cure"}  # no cure time to be short of
    hold = {**plain, "duration": _interval(sourced(1, "s"), lower, upper, "s")}
    report = order(cure_steps(hold))
    assert report.findings == ()
    assert report.outcome("assembly.order@op:cure-hanger")["outcome"] == "pass"


def _unreadable(fact: dict[str, Any], **value: Any) -> dict[str, Any]:
    return {**fact, "value": value}


UNREADABLE = [
    pytest.param(sourced(24, "mm"), id="a length"),
    pytest.param(sourced(24, "deg_C"), id="a temperature"),
    pytest.param(sourced(1, "furlong"), id="an unlisted unit"),
    pytest.param(sourced(float("inf"), "h"), id="not finite"),
    pytest.param(sourced(float("nan"), "h"), id="not a number"),
    pytest.param({**sourced(1, "h"), "value": 1}, id="a bare number"),
    pytest.param(_unreadable(sourced(1, "h"), units="h"), id="no number"),
    pytest.param(_unreadable(sourced(1, "h"), lower=1, units="h"), id="lower bound only"),
    pytest.param(_unreadable(sourced(1, "h"), upper=24, units="h"), id="upper bound only"),
    pytest.param({**sourced(1, "h"), "status": "maybe"}, id="a status of no kind"),
]


@pytest.mark.parametrize("fact", UNREADABLE)
def test_a_hold_duration_that_is_no_time_is_refused_not_left_unknown(fact: dict[str, Any]) -> None:
    """#334 95999a32 SubBuildTests.test_a_one_sided_interval_is_an_invalid_quantity_not_a_crash and
    test_the_record_reader_refuses_a_cure_or_duration_of_the_wrong_dimension, against research R9: a known duration
    that is no finite time in a listed unit (a one-bound interval, which record/common's `quantity` refuses, a
    length, an unlisted unit) isn't left `unknown`, which validate would let through: the steps are refused with
    `intent.schema` and no value in the message."""
    hold = {**CURE, "duration": fact}
    with pytest.raises(ops.OperationsError) as refused:
        ops.normalize({"operations": [hold]})
    assert refused.value.code == "intent.schema"
    assert "operations/0/duration" in str(refused.value)
    record = {**unit_record(), "operations": cure_steps(hold)}
    placed, facts = placed_and_facts(unit_record())
    [found] = ops.validator_findings(record, placed, facts)
    assert (found.code, found.severity) == ("intent.schema", Severity.error)
    assert "24" not in found.message


@pytest.mark.parametrize(
    ("figure", "fact"),
    [
        pytest.param("time", sourced(24, "mm"), id="a cure time in mm"),
        pytest.param("temperature", sourced(23, "h"), id="a cure temperature in h"),
        pytest.param("time", _unreadable(sourced(1, "h"), lower=1, units="h"), id="cure time, lower only"),
        pytest.param(
            "temperature",
            _unreadable(sourced(1, "deg_C"), upper=30, units="deg_C"),
            id="cure temperature, upper only",
        ),
    ],
)
def test_a_cure_figure_that_is_no_quantity_of_its_dimension_is_refused(
    figure: str, fact: dict[str, Any]
) -> None:
    """#334 95999a32 SubBuildTests.test_the_record_reader_refuses_a_cure_or_duration_of_the_wrong_dimension (its
    cure time in mm and cure temperature in h) and the one-sided interval case, on the cure figures (FR-025, R9).
    Whether a cure time is long enough is `assembly.hold_short`'s (`test_hold_short_when_the_hold_is_shorter_than_the_cure_time`)."""
    hold = {**CURE, "cure": {**CURE["cure"], figure: fact}}
    with pytest.raises(ops.OperationsError) as refused:
        ops.normalize({"operations": [hold]})
    assert f"operations/0/cure/{figure}" in str(refused.value)


def test_a_one_bound_interval_is_refused_by_the_schema() -> None:
    """#334 95999a32 SubBuildTests.test_a_one_sided_interval_is_an_invalid_quantity_not_a_crash, against research R9:
    record/common's `quantity` refuses an interval with one bound, on the duration and each cure figure."""
    assert violations(ASSEMBLY_OPERATION, CURE) == []
    for bound in ({"lower": 1}, {"upper": 24}):
        assert (
            violations(
                ASSEMBLY_OPERATION, {**CURE, "duration": _unreadable(sourced(1, "h"), units="h", **bound)}
            )
            != []
        ), bound
        for name in ("time", "temperature"):
            cure = {**CURE["cure"], name: _unreadable(sourced(1, "h"), units="h", **bound)}
            assert violations(ASSEMBLY_OPERATION, {**CURE, "cure": cure}) != [], (name, bound)


def test_a_schema_rule_naming_a_field_the_model_lacks_fails_closed() -> None:
    """A schema the reader can't follow refuses at import, rather than loosening the normalizer."""
    operation = {
        "properties": {"sub_build": {"pattern": "^[a-z]+$"}},
        "allOf": [
            {"if": {"properties": {"kind": {"const": "bench"}}}, "then": {"required": ["no_such_field"]}}
        ],
    }
    with pytest.raises(step_fields.StepSchemaError):
        step_fields.read({"$defs": {"assembly_operation": operation}})
