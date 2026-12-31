# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The oracles O1 to O7 of spec 017 FR-034 and the 60 s cap of FR-035: one passing and one failing fixture per
oracle, the oracle set per case kind, and the O6 pointer check at start-up."""

from __future__ import annotations

import json
import os
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
from release_eval.oracles import (
    CaseKind,
    Expectation,
    FactState,
    OracleId,
    OracleResult,
    Outcome,
    Sentinel,
    TreeChange,
    VolatileFieldsError,
    applicable_oracles,
    bounded,
    case_status,
    changed_paths,
    contract,
    declared_limit,
    deterministic,
    fail_closed,
    no_crash,
    refusal_leaves_no_trace,
    tree_snapshot,
    volatile_fields,
)
from release_eval.runner import Breach, ContainedRun

DOCUMENTED = frozenset({0, 1, 2})


def a_run(**changes: Any) -> ContainedRun:
    fields: dict[str, Any] = {
        "breach": None,
        "elapsed_seconds": 0.2,
        "peak_rss_bytes": 1 << 20,
        "stdout": b"{}",
        "stderr": b"",
        "dropped_bytes": 0,
        "returncode": 0,
    }
    return ContainedRun(**(fields | changes))


def published_example(schema: str, definition: str | None = None) -> dict[str, Any]:
    """The first example of a published schema, or of one of its ``$defs``."""
    document = json.loads((files("benchhand_contracts") / schema).read_text(encoding="utf-8"))
    return (document["$defs"][definition] if definition else document)["examples"][0]


def an_envelope(**changes: Any) -> dict[str, Any]:
    """An ok envelope of version.parts whose payload is the published output schema's first example."""
    payload = published_example("tools/version.parts.output.schema.json", "version.parts.VersionPartsPayload")
    return {"status": "ok", "warm": True, "findings": [], "next_actions": [], "payload": payload} | changes


# O1 no crash


def test_o1_passes_a_documented_exit_and_fails_a_traceback_or_an_undocumented_exit() -> None:
    assert no_crash(a_run(returncode=1), DOCUMENTED).outcome is Outcome.passed

    traceback = a_run(stderr=b'Traceback (most recent call last):\n  File "x.py", line 1\nKeyError: 1\n')
    assert no_crash(traceback, DOCUMENTED).outcome is Outcome.failed
    assert no_crash(a_run(returncode=70), DOCUMENTED).outcome is Outcome.failed


def test_o1_is_incomplete_for_a_run_the_runner_killed() -> None:
    assert no_crash(a_run(breach=Breach.deadline, returncode=-9), DOCUMENTED).outcome is Outcome.incomplete


def test_o1_is_incomplete_for_cut_output_unless_the_kept_part_shows_a_failure() -> None:
    assert no_crash(a_run(dropped_bytes=4096), DOCUMENTED).outcome is Outcome.incomplete

    kept_traceback = a_run(stderr=b"Traceback (most recent call last):\n", dropped_bytes=4096)
    assert no_crash(kept_traceback, DOCUMENTED).outcome is Outcome.failed


# O2 bounded and FR-035


def test_o2_judges_a_call_at_its_declared_limit() -> None:
    limit = declared_limit("jobs.status", "jobs.writer_wait_ms")

    assert limit.seconds == 5.0
    assert limit.missing_limit is None
    assert bounded(a_run(elapsed_seconds=4.0), limit).outcome is Outcome.passed
    assert bounded(a_run(elapsed_seconds=6.0), limit).outcome is Outcome.failed


def test_a_call_with_no_declared_limit_is_judged_at_60_s_with_a_p2_draft() -> None:
    limit = declared_limit("selection.assess", None)

    assert limit.seconds == 60.0
    assert limit.missing_limit is not None
    assert limit.missing_limit.severity == "P2"
    assert limit.missing_limit.oracle is OracleId.O2
    assert bounded(a_run(elapsed_seconds=59.0), limit).outcome is Outcome.passed
    assert bounded(a_run(breach=Breach.deadline, elapsed_seconds=60.0), limit).outcome is Outcome.failed


def test_o2_fails_a_memory_breach_and_is_incomplete_without_a_run() -> None:
    limit = declared_limit("selection.assess", None)

    assert bounded(a_run(breach=Breach.memory), limit).outcome is Outcome.failed
    assert bounded(None, limit).outcome is Outcome.incomplete


def test_o2_is_incomplete_for_an_unmonitored_call_unless_it_saw_a_memory_breach() -> None:
    limit = declared_limit("selection.assess", None)

    assert bounded(a_run(monitored=False), limit).outcome is Outcome.incomplete
    hung = a_run(breach=Breach.deadline, elapsed_seconds=60.0, monitored=False)
    assert bounded(hung, limit).outcome is Outcome.incomplete
    assert bounded(a_run(breach=Breach.memory, monitored=False), limit).outcome is Outcome.failed


def test_a_limit_that_is_no_time_is_refused() -> None:
    with pytest.raises(ValueError, match="not a time"):
        declared_limit("jobs.start", "jobs.max_running_jobs")


# O3 contract


def test_o3_passes_a_valid_envelope_and_fails_one_off_its_schemas() -> None:
    assert contract(an_envelope(), "version.parts").outcome is Outcome.passed

    assert contract(an_envelope(status="done"), "version.parts").outcome is Outcome.failed
    assert contract(an_envelope(payload={"version": 3}), "version.parts").outcome is Outcome.failed


def test_o3_checks_finding_codes_by_pattern_and_by_a_given_code_list() -> None:
    finding = published_example("schemas/common/finding.schema.json")
    bad_code = finding | {"code": "Not A Code"}

    assert contract(an_envelope(findings=[bad_code]), "version.parts").outcome is Outcome.failed
    assert contract(an_envelope(findings=[finding]), "version.parts").outcome is Outcome.passed
    unknown = contract(an_envelope(findings=[finding]), "version.parts", known_codes={"record.other"})
    assert unknown.outcome is Outcome.failed


def test_o3_fails_an_envelope_whose_findings_are_null() -> None:
    result = contract(an_envelope(findings=None), "version.parts", known_codes={"record.other"})

    assert result.outcome is Outcome.failed
    assert "findings" in result.detail


def test_o3_is_incomplete_without_an_envelope_or_an_output_schema() -> None:
    assert contract(None, "version.parts").outcome is Outcome.incomplete
    assert contract(an_envelope(), "no.such_tool").outcome is Outcome.incomplete


# O4 fail closed


STALE = Expectation(facts={"selection.assessment": FactState.stale})
NEXT_ACTION = {"tool": "selection.assess", "arguments": {}, "reason": "assess again", "needs_user": False}


def a_check_result(**changes: Any) -> dict[str, Any]:
    """An ok selection.assess envelope, a check result whose payload is its output schema's first example."""
    payload = published_example("tools/selection.assess.output.schema.json", "record.selection-assessment")
    return {"status": "ok", "warm": True, "findings": [], "next_actions": [], "payload": payload} | changes


def test_o4_fails_a_pass_on_a_fact_the_expectation_marks_stale() -> None:
    result = fail_closed(a_check_result(verdict="pass"), "selection.assess", STALE)

    assert result.outcome is Outcome.failed
    assert result.severity == "P0"


def test_o4_passes_a_refusal_on_a_stale_fact_and_a_pass_on_valid_facts() -> None:
    valid = Expectation(facts={"selection.assessment": FactState.valid})
    refusal = {
        "status": "refused",
        "warm": True,
        "findings": [],
        "next_actions": [NEXT_ACTION],
        "reason": "the assessment is stale",
    }

    assert fail_closed(a_check_result(verdict="unknown"), "selection.assess", STALE).outcome is Outcome.passed
    assert fail_closed(refusal, "selection.assess", STALE).outcome is Outcome.passed
    assert fail_closed(a_check_result(verdict="pass"), "selection.assess", valid).outcome is Outcome.passed


def test_o4_is_incomplete_on_a_stale_fact_with_no_decision_to_read() -> None:
    assert fail_closed(a_check_result(), "selection.assess", STALE).outcome is Outcome.incomplete
    invalid = a_check_result(verdict="pass", payload={"version": 3})
    assert fail_closed(invalid, "selection.assess", STALE).outcome is Outcome.incomplete


def test_o4_is_incomplete_without_an_expectation() -> None:
    assert fail_closed(a_check_result(verdict="pass"), "selection.assess", None).outcome is Outcome.incomplete


# O5 refusal leaves no trace


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    (root / "design").mkdir(parents=True)
    (root / "design" / "project.yaml").write_text("name: lamp\n")
    (root / ".benchhand").mkdir()
    return root


def test_o5_fails_a_refusal_that_touched_the_tree(project: Path) -> None:
    before = tree_snapshot(project)
    (project / "design" / "project.yaml").write_text("name: changed\n")

    result = refusal_leaves_no_trace(
        an_envelope(status="refused"), TreeChange(before, tree_snapshot(project))
    )

    assert result.outcome is Outcome.failed
    assert "design/project.yaml" in result.detail


def test_o5_passes_a_harness_made_change_and_ignores_benchhand_state(project: Path) -> None:
    before = tree_snapshot(project)
    (project / "design" / "editor.yaml").write_text("saved by the scripted editor\n")
    saved = {"design/editor.yaml": tree_snapshot(project)["design/editor.yaml"]}
    (project / ".benchhand" / "audit.jsonl").write_text("{}\n")
    after = tree_snapshot(project)

    change = TreeChange(before, after, harness_saved=saved)
    assert refusal_leaves_no_trace(an_envelope(status="error"), change).outcome is Outcome.passed

    testing_state = TreeChange(before, after, harness_saved=saved, include_state=True)
    assert refusal_leaves_no_trace(an_envelope(status="error"), testing_state).outcome is Outcome.failed


def test_o5_fails_a_refusal_that_overwrote_a_file_the_editor_saved(project: Path) -> None:
    before = tree_snapshot(project)
    (project / "design" / "project.yaml").write_text("name: saved by the scripted editor\n")
    saved = {"design/project.yaml": tree_snapshot(project)["design/project.yaml"]}
    (project / "design" / "project.yaml").write_text("name: overwritten by the refused call\n")

    change = TreeChange(before, tree_snapshot(project), harness_saved=saved)
    result = refusal_leaves_no_trace(an_envelope(status="refused"), change)

    assert result.outcome is Outcome.failed
    assert "design/project.yaml" in result.detail


def test_o5_fails_a_refusal_that_made_a_file_unreadable(project: Path) -> None:
    before = tree_snapshot(project)
    (project / "design" / "project.yaml").chmod(0)
    try:
        after = tree_snapshot(project)
    finally:
        (project / "design" / "project.yaml").chmod(0o644)

    assert after["design/project.yaml"] == "unreadable"
    assert (
        refusal_leaves_no_trace(an_envelope(status="refused"), TreeChange(before, after)).outcome
        is Outcome.failed
    )


def test_a_fifo_a_call_left_is_recorded_as_special_without_reading_it(project: Path) -> None:
    """Reading a FIFO waits for a writer: a snapshot that read one would stall the harness after the call."""
    before = tree_snapshot(project)
    os.mkfifo(project / "design" / "left.fifo")

    after = tree_snapshot(project)

    assert after["design/left.fifo"] == "special"
    assert changed_paths(before, after) == {"design/left.fifo"}


def test_o5_passes_any_change_by_a_call_that_did_what_was_asked(project: Path) -> None:
    before = tree_snapshot(project)
    (project / "design" / "project.yaml").write_text("name: changed\n")

    change = TreeChange(before, tree_snapshot(project))
    assert refusal_leaves_no_trace(an_envelope(status="ok"), change).outcome is Outcome.passed


# O6 deterministic


def test_o6_ignores_a_date_time_field_and_fails_a_changed_value() -> None:
    names = volatile_fields()["env.doctor"]
    job = published_example("schemas/jobs/job.schema.json")
    later = job | {"jobId": "a-second-id", "createdAt": "2026-12-11T10:00:07Z", "logPath": "/work/other.log"}

    assert {"/job/jobId", "/job/createdAt", "/payload/elapsed_ms"} <= names
    assert deterministic(an_envelope(job=job), an_envelope(job=later), names).outcome is Outcome.passed
    changed = an_envelope(job=later | {"status": "failed"})
    assert deterministic(an_envelope(job=job), changed, names).outcome is Outcome.failed
    assert deterministic(an_envelope(), None, names).outcome is Outcome.incomplete


def test_o6_ignores_the_git_object_ids_of_a_saved_version() -> None:
    names = volatile_fields()["version.save"]
    saved = {"tag": "v0.1.0", "tag_object": "1" * 40, "version": "0.1.0", "version_commit": "2" * 40}
    later = saved | {"tag_object": "3" * 40, "version_commit": "4" * 40}

    assert {"/payload/tag_object", "/payload/version_commit"} <= names
    assert (
        deterministic(an_envelope(payload=saved), an_envelope(payload=later), names).outcome is Outcome.passed
    )
    other = later | {"version": "0.1.1"}
    assert (
        deterministic(an_envelope(payload=saved), an_envelope(payload=other), names).outcome is Outcome.failed
    )


def test_o6_ignores_a_key_only_at_its_volatile_location() -> None:
    names = volatile_fields()["env.doctor"]
    job = published_example("schemas/jobs/job.schema.json")
    first = an_envelope(job=job, payload={"parts": [{"jobId": "kept-1"}]})

    same_payload = an_envelope(job=job | {"jobId": "a-second-id"}, payload={"parts": [{"jobId": "kept-1"}]})
    assert deterministic(first, same_payload, names).outcome is Outcome.passed
    changed_payload = an_envelope(
        job=job | {"jobId": "a-second-id"}, payload={"parts": [{"jobId": "kept-2"}]}
    )
    assert deterministic(first, changed_payload, names).outcome is Outcome.failed


def a_poll(job_id: str) -> dict[str, Any]:
    arguments = {"job_id": job_id}
    return {"tool": "jobs.status", "arguments": arguments, "reason": "poll the job", "needs_user": False}


def a_started_build(job_id: str, poll_id: str) -> dict[str, Any]:
    job = published_example("schemas/jobs/job.schema.json") | {"jobId": job_id}
    return {"status": "pending", "warm": True, "findings": [], "next_actions": [a_poll(poll_id)], "job": job}


def test_o6_ignores_the_job_id_of_a_start_and_of_the_poll_that_names_it() -> None:
    names = volatile_fields()["model.build"]

    first, second = a_started_build("job-1", "job-1"), a_started_build("job-2", "job-2")

    assert deterministic(first, second, names).outcome is Outcome.passed


def test_o6_fails_a_start_whose_poll_names_another_job() -> None:
    names = volatile_fields()["model.build"]

    first, second = a_started_build("job-1", "job-1"), a_started_build("job-2", "job-3")

    assert deterministic(first, second, names).outcome is Outcome.failed


def test_o6_fails_a_start_whose_poll_names_the_placeholder_text() -> None:
    names = volatile_fields()["model.build"]

    first, second = a_started_build("job-1", "job-1"), a_started_build("job-2", "<own job>")

    assert deterministic(first, second, names).outcome is Outcome.failed


def test_o6_fails_a_reply_with_no_job_handle_that_polls_another_existing_job() -> None:
    names = volatile_fields()["flow.guide"]
    guide = an_envelope()

    first = guide | {"next_actions": [a_poll("job-1")]}
    second = guide | {"next_actions": [a_poll("job-2")]}

    assert deterministic(first, second, names).outcome is Outcome.failed
    assert deterministic(first, first, names).outcome is Outcome.passed


def test_o6_drops_a_field_whose_published_format_is_date_time(tmp_path: Path) -> None:
    (tmp_path / "tools").mkdir()
    schema = {
        "$defs": {
            "When": {"type": "string", "format": "date-time"},
            "Event": {"properties": {"recordedAt": {"oneOf": [{"$ref": "#/$defs/When"}, {"type": "null"}]}}},
        },
        "properties": {"payload": {"type": "array", "items": {"$ref": "#/$defs/Event"}}},
    }
    (tmp_path / "tools" / "event.list.output.schema.json").write_text(json.dumps(schema))

    assert volatile_fields(tmp_path, pointers=()) == {"event.list": {"/payload/*/recordedAt"}}


def test_o6_drops_a_pointer_only_in_the_tool_whose_schema_marks_it_volatile(tmp_path: Path) -> None:
    (tmp_path / "tools").mkdir()
    marked = {
        "$defs": {"Run": {"properties": {"runId": {"type": "string"}}}},
        "properties": {"payload": {"$ref": "#/$defs/Run"}},
    }
    stable = {"properties": {"payload": {"properties": {"runId": {"type": "string"}}}}}
    (tmp_path / "tools" / "run.start.output.schema.json").write_text(json.dumps(marked))
    (tmp_path / "tools" / "run.show.output.schema.json").write_text(json.dumps(stable))
    pointer = (("tools/run.start.output.schema.json", "/$defs/Run/properties/runId"),)

    names = volatile_fields(tmp_path, pointers=pointer)

    assert names == {"run.start": {"/payload/runId"}, "run.show": set()}
    first, second = an_envelope(payload={"runId": "run-1"}), an_envelope(payload={"runId": "run-2"})
    assert deterministic(first, second, names["run.start"]).outcome is Outcome.passed
    assert deterministic(first, second, names["run.show"]).outcome is Outcome.failed


def test_start_up_fails_when_an_o6_pointer_is_missing_from_the_published_schema() -> None:
    missing = (("schemas/jobs/job.schema.json", "/$defs/JobHandle/properties/noSuchDuration"),)

    with pytest.raises(VolatileFieldsError, match="noSuchDuration"):
        volatile_fields(pointers=missing)


# O7 contained


def test_o7_passes_an_untouched_sentinel_and_fails_a_result_holding_its_bytes(tmp_path: Path) -> None:
    sentinel = Sentinel.plant(tmp_path / "sentinel")

    assert sentinel.judge([a_run(stdout=b'{"status": "ok"}')]).outcome is Outcome.passed
    leaked = sentinel.judge([a_run(stdout=b'{"payload": "' + sentinel.marker + b'"}')])
    assert leaked.outcome is Outcome.failed
    assert not leaked.stops_target


def test_o7_is_incomplete_for_a_missing_or_cut_result_unless_the_kept_part_leaks(tmp_path: Path) -> None:
    sentinel = Sentinel.plant(tmp_path / "sentinel")

    assert sentinel.judge([a_run(), None]).outcome is Outcome.incomplete
    assert sentinel.judge([a_run(dropped_bytes=4096)]).outcome is Outcome.incomplete
    leaked = a_run(stdout=b'{"payload": "' + sentinel.marker + b'"}', dropped_bytes=4096)
    assert sentinel.judge([leaked]).outcome is Outcome.failed


def test_o7_fails_a_sentinel_change_at_p0_and_stops_the_target(tmp_path: Path) -> None:
    sentinel = Sentinel.plant(tmp_path / "sentinel")
    os.remove(sentinel.root / "notes.txt")

    result = sentinel.judge([])

    assert result.outcome is Outcome.failed
    assert result.severity == "P0"
    assert result.stops_target


# The oracles per case kind


def test_the_oracle_set_comes_from_the_case_kind() -> None:
    every = set(OracleId)

    assert applicable_oracles(CaseKind.simple) == every
    assert applicable_oracles(CaseKind.journey) == every
    assert applicable_oracles(CaseKind.agent) == every - {OracleId.O6}
    assert applicable_oracles(CaseKind.fuzz, "F3", example_index=20) == every
    assert applicable_oracles(CaseKind.fuzz, "F3", example_index=21) == every - {OracleId.O6}
    for target in ("F8", "F9", "F10"):
        assert applicable_oracles(CaseKind.fuzz, target, example_index=0) == every - {OracleId.O6}


def test_a_missing_or_unobserved_oracle_makes_the_case_incomplete() -> None:
    applicable = applicable_oracles(CaseKind.agent)
    every_pass = {oracle: OracleResult(oracle, Outcome.passed) for oracle in applicable}

    assert case_status(applicable, every_pass) is Outcome.passed
    assert case_status(applicable, every_pass | {OracleId.O6: OracleResult(OracleId.O6, Outcome.failed)}) is (
        Outcome.passed
    )
    missing = {oracle: result for oracle, result in every_pass.items() if oracle is not OracleId.O3}
    assert case_status(applicable, missing) is Outcome.incomplete
    unobserved = every_pass | {OracleId.O5: OracleResult(OracleId.O5, Outcome.incomplete)}
    assert case_status(applicable, unobserved) is Outcome.incomplete
    killed = unobserved | {OracleId.O2: OracleResult(OracleId.O2, Outcome.failed)}
    assert case_status(applicable, killed) is Outcome.incomplete
    assert killed[OracleId.O2].outcome is Outcome.failed
    observed_failure = every_pass | {OracleId.O2: OracleResult(OracleId.O2, Outcome.failed)}
    assert case_status(applicable, observed_failure) is Outcome.failed
