# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Matching check results against the expected set (design-v8.7 §2 Matching, §14 M3.2; C-01, C-09; constitution V).
Ports flow/test_obligations.py's unknown-never-passes and fail, unknown, not_assessed, pass cases to build results."""

from __future__ import annotations

import pytest
from benchhand_contracts.models.process.check_result_schema import (
    CheckResult,
    CheckResultMilestone,
    CheckResultStatus,
)
from benchhand_core.checks.expected import ExpectedPair, ExpectedSet
from benchhand_core.checks.matching import Aggregate, aggregate, match

PAIR = ExpectedPair("fdm.enclosure", "LMP-0001")


def given(
    status: CheckResultStatus,
    reason: str | None = None,
    pair: ExpectedPair = PAIR,
    milestone: CheckResultMilestone = CheckResultMilestone.build,
) -> CheckResult:
    return CheckResult(
        milestone=milestone,
        check=pair.check,
        subject=pair.subject,
        status=status,
        reason=reason,
        message="stub result",
    )


def settled(pair: ExpectedPair, *results: CheckResult) -> tuple[str, str | None]:
    (only,) = match(ExpectedSet((pair,)), results).results
    return only.status.value, only.reason


def test_a_check_with_no_result_is_unknown_with_check_not_run() -> None:
    assert settled(PAIR) == ("unknown", "check.not_run")


def test_a_pair_a_list_left_out_with_no_result_is_unknown_with_check_excluded() -> None:
    assert settled(ExpectedPair("fdm.enclosure", "LMP-0001", excluded=True)) == ("unknown", "check.excluded")


@pytest.mark.parametrize(
    "supplied",
    [
        (CheckResultStatus.pass_, None),
        (CheckResultStatus.warn, "wall.sampled"),
        (CheckResultStatus.unknown, "wall.indeterminate"),
        (CheckResultStatus.not_applicable, "enclosure.not_needed"),
    ],
)
def test_a_pair_a_list_left_out_is_unknown_with_check_excluded_whatever_result_would_credit_it(
    supplied: tuple[CheckResultStatus, str | None],
) -> None:
    left_out = ExpectedPair("fdm.enclosure", "LMP-0001", excluded=True)
    assert settled(left_out, given(*supplied, pair=left_out)) == ("unknown", "check.excluded")


def test_a_fail_for_a_pair_a_list_left_out_stays_a_fail() -> None:
    left_out = ExpectedPair("fdm.enclosure", "LMP-0001", excluded=True)
    failed = given(CheckResultStatus.fail, "enclosure.required", left_out)
    assert settled(left_out, failed) == ("fail", "enclosure.required")
    assert settled(left_out, failed, given(CheckResultStatus.pass_, pair=left_out)) == (
        "fail",
        "enclosure.required",
    )


def test_a_pair_declared_inapplicable_that_a_list_left_out_is_still_not_applicable() -> None:
    left_out = ExpectedPair("joint_sweep", "j-1/low", inapplicable="joint.fixed", excluded=True)
    assert settled(left_out, given(CheckResultStatus.pass_, pair=left_out)) == (
        "not_applicable",
        "joint.fixed",
    )


def test_a_deferred_check_with_no_result_is_unknown_with_check_not_built() -> None:
    assert settled(ExpectedPair("cad.document", "project", gap="not_built")) == ("unknown", "check.not_built")


def test_a_part_whose_process_has_no_plugin_is_unknown_with_process_unsupported() -> None:
    assert settled(ExpectedPair("fdm", "LMP-0001", gap="unsupported")) == ("unknown", "process.unsupported")


@pytest.mark.parametrize("excluded", [False, True], ids=["listed", "left out"])
@pytest.mark.parametrize("status", [CheckResultStatus.pass_, CheckResultStatus.fail])
def test_the_pair_of_a_process_with_no_plugin_takes_no_result_and_stays_process_unsupported(
    excluded: bool, status: CheckResultStatus
) -> None:
    unsupported = ExpectedPair("cnc", "LMP-0003", gap="unsupported", excluded=excluded)
    found = given(status, pair=unsupported)
    matched = match(ExpectedSet((unsupported,)), [found])
    assert [(each.status.value, each.reason) for each in matched.results] == [
        ("unknown", "process.unsupported")
    ]
    assert matched.unexpected == (found,)


@pytest.mark.parametrize("excluded", [False, True], ids=["listed", "left out"])
def test_an_ambiguous_pair_takes_no_result_and_fails_with_check_subject_ambiguous(excluded: bool) -> None:
    """Two load cases of one part with one id share ``<PN>/<id>``: one passing result can't credit either."""
    ambiguous = ExpectedPair("fea.strength", "BEAM-0001/tip", gap="ambiguous", excluded=excluded)
    found = given(CheckResultStatus.pass_, pair=ambiguous)
    matched = match(ExpectedSet((ambiguous,)), [found])
    assert [(each.status.value, each.reason) for each in matched.results] == [
        ("fail", "check.subject_ambiguous")
    ]
    assert matched.unexpected == (found,)


def test_a_duplicate_is_fail_with_check_duplicate_even_when_both_pass() -> None:
    assert settled(PAIR, given(CheckResultStatus.pass_), given(CheckResultStatus.pass_)) == (
        "fail",
        "check.duplicate",
    )


def test_one_result_stands_as_the_check_gave_it() -> None:
    assert settled(PAIR, given(CheckResultStatus.warn, "wall.sampled")) == ("warn", "wall.sampled")


def test_a_result_for_a_check_the_registry_declares_applicable_cannot_be_not_applicable() -> None:
    assert settled(PAIR, given(CheckResultStatus.not_applicable, "enclosure.not_needed")) == (
        "unknown",
        "check.not_applicable_undeclared",
    )


def test_a_not_applicable_without_a_reason_is_undeclared_even_where_the_registry_declares_none() -> None:
    assert settled(PAIR, given(CheckResultStatus.not_applicable)) == (
        "unknown",
        "check.not_applicable_undeclared",
    )


def test_a_not_applicable_with_another_reason_than_the_declared_one_is_undeclared() -> None:
    declared = ExpectedPair("joint_sweep", "j-1/low", inapplicable="joint.fixed")
    assert settled(declared, given(CheckResultStatus.not_applicable, "joint.other", declared)) == (
        "unknown",
        "check.not_applicable_undeclared",
    )


def test_a_not_applicable_the_registry_declares_stands() -> None:
    declared = ExpectedPair("joint_sweep", "j-1/low", inapplicable="joint.fixed")
    assert settled(declared, given(CheckResultStatus.not_applicable, "joint.fixed", declared)) == (
        "not_applicable",
        "joint.fixed",
    )


def test_a_pair_declared_inapplicable_with_no_result_is_recorded_not_applicable_with_its_reason() -> None:
    assert settled(ExpectedPair("joint_sweep", "j-1/low", inapplicable="joint.fixed")) == (
        "not_applicable",
        "joint.fixed",
    )


def test_a_result_for_no_expected_pair_or_another_milestone_is_returned_apart_and_counts_for_no_pair() -> (
    None
):
    stray = given(CheckResultStatus.pass_, pair=ExpectedPair("fdm.other", "LMP-0001"))
    release = given(CheckResultStatus.pass_, milestone=CheckResultMilestone.release)
    matched = match(ExpectedSet((PAIR,)), [stray, release])
    assert [(each.status.value, each.reason) for each in matched.results] == [("unknown", "check.not_run")]
    assert matched.unexpected == (stray, release)


def test_results_come_back_in_the_order_of_the_expected_set() -> None:
    second = ExpectedPair("readback", "LMP-0004")
    matched = match(ExpectedSet((PAIR, second)), [given(CheckResultStatus.pass_, pair=second)])
    assert [(each.check, each.status.value) for each in matched.results] == [
        ("fdm.enclosure", "unknown"),
        ("readback", "pass"),
    ]


def test_an_aggregate_of_a_pass_and_an_unknown_is_not_assessed() -> None:
    pair_two = ExpectedPair("readback", "LMP-0004")
    matched = match(ExpectedSet((PAIR, pair_two)), [given(CheckResultStatus.pass_, pair=pair_two)])
    assert aggregate(each.status for each in matched.results) == "not_assessed"


@pytest.mark.parametrize(
    ("statuses", "expected"),
    [
        ((), "not_assessed"),
        ((CheckResultStatus.not_applicable,), "not_assessed"),
        ((CheckResultStatus.pass_,), "pass"),
        ((CheckResultStatus.pass_, CheckResultStatus.not_applicable), "pass"),
        ((CheckResultStatus.pass_, CheckResultStatus.warn), "warn"),
        ((CheckResultStatus.warn, CheckResultStatus.unknown), "not_assessed"),
        ((CheckResultStatus.unknown,), "not_assessed"),
        ((CheckResultStatus.pass_, CheckResultStatus.unknown, CheckResultStatus.fail), "fail"),
    ],
)
def test_an_aggregate_reads_fail_then_not_assessed_then_warn_then_pass(
    statuses: tuple[CheckResultStatus, ...], expected: Aggregate
) -> None:
    assert aggregate(statuses) == expected
