# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The release checks always run, a list that leaves one out never credits it, and a fail is never waivable
(design-v8.7 §2 Release reading, §5 Release; C-01, C-09, C-57, ADR-0032 decision 37; bead bhn-hdcaj.5, M4.5).

Each case judges the facts a version and its kept build give: their save and build results, as their
``checks.json`` files hold them, and the version's ``flow.toml``, read by the project loader. On main,
``benchhand_core.release`` doesn't exist."""

from __future__ import annotations

from benchhand_contracts.models.process.check_result_schema import (
    CheckResult,
    CheckResultMilestone,
    CheckResultStatus,
)
from benchhand_contracts.models.project.flow_schema import FlowFile
from benchhand_contracts.models.project.part_schema import PartFile
from benchhand_contracts.models.release.view_schema import ReleaseResult
from benchhand_core.project.load import FLOW, PART, judge
from benchhand_core.release.checks import ReleaseFacts, release_checks, sort_pairs

_SIX = [
    "save_checks",
    "build_checks",
    "outputs_present",
    "requirements_met",
    "drift_accepted",
    "machine_resolved",
]
_FULL_FLOW = f"[release]\nchecks = {_SIX!r}\n".replace("'", '"')
_PART = 'title = "Head"\nsupply = "make"\nmaterial = "petg"\nprocess = "fdm"\nmodel = "model.py"\n'
_SNAPSHOT = "5" * 64


def _flow(text: str) -> FlowFile:
    loaded = judge("flow.toml", text, FLOW)
    assert loaded.model is not None, loaded.findings
    return loaded.model


def _part() -> PartFile:
    loaded = judge("parts/LMP-0004/part.toml", _PART, PART)
    assert loaded.model is not None, loaded.findings
    return loaded.model


def _result(
    check: str,
    status: CheckResultStatus,
    reason: str | None = None,
    *,
    subject: str = "LMP-0004",
    milestone: CheckResultMilestone = CheckResultMilestone.build,
) -> CheckResult:
    return CheckResult(
        milestone=milestone,
        check=check,
        subject=subject,
        status=status,
        reason=reason,
        message=f"{check}: {status.value}",
    )


_PRESENT = _result(
    "outputs_present", CheckResultStatus.pass_, subject="project", milestone=CheckResultMilestone.release
)


def _facts(flow: str, build: list[CheckResult], save: list[CheckResult] | None = None) -> ReleaseFacts:
    return ReleaseFacts(
        save_results=save
        or [
            _result("schema", CheckResultStatus.pass_, subject="project", milestone=CheckResultMilestone.save)
        ],
        build_results=[*build, _PRESENT],
        expected=[(each.check, each.subject) for each in build],
        requirements=None,
        parts={"LMP-0004": _part()},
        flow=_flow(flow),
        machines={"fdm": _SNAPSHOT},
        snapshots={"fdm": _SNAPSHOT},
    )


def _by_check(results: list[ReleaseResult]) -> dict[str, tuple[CheckResultStatus, str | None]]:
    return {each.check.value: (each.status, each.reason) for each in results}


def test_an_empty_release_list_still_runs_all_six_checks_and_each_is_unknown_with_check_excluded() -> None:
    build = [_result("readback", CheckResultStatus.pass_)]
    results = release_checks(_facts("[release]\nchecks = []\n", build))

    assert [each.check.value for each in results] == _SIX
    assert {each.check.value: each.reason for each in results} == dict.fromkeys(_SIX, "check.excluded")
    assert {each.status for each in results} == {CheckResultStatus.unknown}
    waivable = {(pair.check, pair.subject) for pair in sort_pairs(results).waivable}
    assert waivable >= {(check, "project") for check in _SIX if check != "machine_resolved"} | {
        ("machine_resolved", "fdm")
    }


def test_a_check_its_list_leaves_out_that_fails_stays_a_fail_and_is_never_waivable() -> None:
    build = [_result("fdm.enclosure", CheckResultStatus.fail, "enclosure.missing")]
    results = release_checks(_facts("[release]\nchecks = []\n", build))

    assert _by_check(results)["build_checks"] == (CheckResultStatus.fail, None)
    pairs = sort_pairs(results)
    assert ("fdm.enclosure", "LMP-0004") in {(pair.check, pair.subject) for pair in pairs.failed}
    assert ("fdm.enclosure", "LMP-0004") not in {(pair.check, pair.subject) for pair in pairs.waivable}


def test_a_sampled_and_an_indeterminate_wall_and_an_unread_print_file_each_need_a_waiver() -> None:
    build = [
        _result("fdm.min_feature", CheckResultStatus.unknown, "wall.sampled"),
        _result("fdm.min_feature", CheckResultStatus.unknown, "wall.indeterminate", subject="LMP-0001"),
        _result("fdm.print_readback", CheckResultStatus.unknown, "print.lib3mf_missing"),
    ]
    results = release_checks(_facts(_FULL_FLOW, build))

    assert _by_check(results)["build_checks"][0] is CheckResultStatus.unknown
    waivable = {(pair.check, pair.subject): pair.reasons for pair in sort_pairs(results).waivable}
    assert waivable[("fdm.min_feature", "LMP-0004")] == ["wall.sampled"]
    assert waivable[("fdm.min_feature", "LMP-0001")] == ["wall.indeterminate"]
    assert waivable[("fdm.print_readback", "LMP-0004")] == ["print.lib3mf_missing"]


def test_a_pair_the_receipt_expected_with_no_result_is_missing_and_needs_a_waiver() -> None:
    facts = _facts(_FULL_FLOW, [_result("readback", CheckResultStatus.pass_)])
    facts = ReleaseFacts(**{**facts.__dict__, "expected": [*facts.expected, ("mass_target", "LMP-0004")]})
    results = release_checks(facts)

    waivable = {
        (pair.check, pair.subject): (pair.status, pair.reasons) for pair in sort_pairs(results).waivable
    }
    assert waivable[("mass_target", "LMP-0004")] == ("missing", ["check.not_run"])


def test_a_save_failure_blocks_the_release_as_a_failed_pair() -> None:
    save = [
        _result(
            "references",
            CheckResultStatus.fail,
            "requirement.check_mismatch",
            subject="project",
            milestone=CheckResultMilestone.save,
        )
    ]
    results = release_checks(_facts(_FULL_FLOW, [], save))

    assert _by_check(results)["save_checks"][0] is CheckResultStatus.fail
    assert [(pair.check, pair.subject) for pair in sort_pairs(results).failed] == [("references", "project")]


def test_a_machine_snapshot_the_version_doesn_t_hold_leaves_machine_resolved_unknown() -> None:
    facts = _facts(_FULL_FLOW, [])
    facts = ReleaseFacts(**{**facts.__dict__, "snapshots": {"fdm": None}})

    found = [each for each in release_checks(facts) if each.check.value == "machine_resolved"]
    assert [(each.subject, each.status, each.reason) for each in found] == [
        ("fdm", CheckResultStatus.unknown, "machine.missing")
    ]


def test_a_receipt_part_key_that_doesn_t_recompute_fails_outputs_present() -> None:
    facts = _facts(_FULL_FLOW, [])
    facts = ReleaseFacts(
        **{**facts.__dict__, "reuse_unbound": "its part row LMP-0004 names a key the source doesn't give"}
    )

    found = _by_check(release_checks(facts))
    assert found["outputs_present"] == (CheckResultStatus.fail, "output.reuse_unbound")


def test_a_version_with_no_save_result_never_reads_save_checks_as_a_pass() -> None:
    facts = _facts(_FULL_FLOW, [])
    facts = ReleaseFacts(**{**facts.__dict__, "save_results": []})
    results = release_checks(facts)

    assert _by_check(results)["save_checks"] == (CheckResultStatus.unknown, "check.not_run")
    assert ("save_checks", "project") in {(pair.check, pair.subject) for pair in sort_pairs(results).waivable}


def test_each_unknown_tool_reach_needs_a_waiver_and_a_collision_never_gets_one() -> None:
    """``release.prepare`` lists every ``unknown`` pair of the kept build for a waiver, the ``assembly.tool_reach`` of a
    step with a tool the kernel couldn't bound, one known by name only, or one nothing placed among them (bead
    bhn-bn3w.9.21). A step whose reach collides is failed, and no waiver names it."""
    build = [
        _result(
            "assembly.tool_reach", CheckResultStatus.unknown, "reach.clearance_unbounded", subject="fasten"
        ),
        _result("assembly.tool_reach", CheckResultStatus.unknown, "reach.envelope_missing", subject="seat"),
        _result("assembly.tool_reach", CheckResultStatus.unknown, "reach.unplaced", subject="mount"),
        _result("assembly.tool_reach", CheckResultStatus.fail, "reach.collision", subject="close"),
        _result("assembly.tool_reach", CheckResultStatus.pass_, subject="pass"),
    ]
    pairs = sort_pairs(release_checks(_facts(_FULL_FLOW, build)))

    waivable = {(pair.check, pair.subject): pair.reasons for pair in pairs.waivable}
    assert {key: reasons for key, reasons in waivable.items() if key[0] == "assembly.tool_reach"} == {
        ("assembly.tool_reach", "fasten"): ["reach.clearance_unbounded"],
        ("assembly.tool_reach", "seat"): ["reach.envelope_missing"],
        ("assembly.tool_reach", "mount"): ["reach.unplaced"],
    }
    assert {(pair.check, pair.subject) for pair in pairs.failed} >= {("assembly.tool_reach", "close")}


def test_drift_accepted_is_the_build_s_own_drift_result_and_unknown_only_for_a_build_that_holds_none() -> (
    None
):
    """The build computes ``drift_accepted`` (M4.4), so the release reads it as it reads ``outputs_present``: a first
    build's ``not_applicable`` needs no waiver, a measured drift's ``warn`` needs one, and a build that holds no drift
    result, made before drift was built, is ``unknown`` with ``check.not_built`` (M4.R, on the gate-test record)."""

    def drift(status: CheckResultStatus, reason: str | None) -> CheckResult:
        return _result(
            "drift_accepted", status, reason, subject="project", milestone=CheckResultMilestone.release
        )

    readback = _result("readback", CheckResultStatus.pass_)
    first = release_checks(
        _facts(_FULL_FLOW, [readback, drift(CheckResultStatus.not_applicable, "drift.first_build")])
    )
    measured = release_checks(_facts(_FULL_FLOW, [readback, drift(CheckResultStatus.warn, "drift.measured")]))
    old = release_checks(_facts(_FULL_FLOW, [readback]))

    assert _by_check(first)["drift_accepted"] == (CheckResultStatus.not_applicable, "drift.first_build")
    assert ("drift_accepted", "project") not in {(p.check, p.subject) for p in sort_pairs(first).waivable}
    assert _by_check(measured)["drift_accepted"] == (CheckResultStatus.warn, "drift.measured")
    assert ("drift_accepted", "project") in {(p.check, p.subject) for p in sort_pairs(measured).waivable}
    assert _by_check(old)["drift_accepted"] == (CheckResultStatus.unknown, "check.not_built")
    assert ("drift_accepted", "project") in {(p.check, p.subject) for p in sort_pairs(old).waivable}
