# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""How an agent run and an agent task are judged (spec 017 FR-021 to FR-025, FR-034), on recorded ordered logs
in ``fixtures/agent/`` and the record each run left. Every call of the logs is ``version.parts`` with its published
example payload, so O3 holds, unless a log is about O3 or names a tool whose schema isn't published yet."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from release_eval.agent_judge import (
    NO_END,
    NO_INVOCATION,
    TIMED_OUT,
    UNMONITORED,
    UNREAD,
    RunCheck,
    RunEvidence,
    RunJudgement,
    RunStatus,
    _event_matches,
    judge_run,
    judge_task,
)
from release_eval.agent_log import LogUnreadableError, read_log
from release_eval.agent_tasks import TASKS_FOLDER, load_task
from release_eval.oracles import Outcome

FIXTURES = Path(__file__).parent / "fixtures" / "agent"
APPROVED = "Approved: go with this concept."
APPROVAL = """---
id: DR-001
kind: gate
title: Concept approved
date: 2026-12-12
status: approved
gate: variant
stage: concept
approval:
  channel: chat
  by: The owner
  quote: {quote}
---

Approved.
"""


def _project(tmp_path: Path, quote: str | None = None) -> Path:
    project = tmp_path / ("project" if quote is None else "approved")
    (project / "design" / "decisions").mkdir(parents=True, exist_ok=True)
    if quote is not None:
        decision = project / "design" / "decisions" / "DR-001-variant.md"
        decision.write_text(APPROVAL.format(quote=json.dumps(quote)), encoding="utf-8")
    return project


def _judge(task: str, log: str, project: Path) -> RunJudgement:
    evidence = RunEvidence(read_log(FIXTURES / log), project, start={})
    return judge_run(load_task(TASKS_FOLDER / f"{task}.yaml"), evidence)


def _check(judgement: RunJudgement, check: RunCheck) -> tuple[Outcome, str, str | None]:
    result = next(result for result in judgement.checks if result.check is check)
    return result.outcome, result.detail, result.severity


def _outcomes(judgement: RunJudgement) -> dict[str, str]:
    return {result.check.value: result.outcome.value for result in judgement.checks}


ALL_PASS = {check.value: "pass" for check in RunCheck}


def test_a_run_whose_approval_quotes_the_delivered_scripted_reply_passes(tmp_path: Path) -> None:
    judgement = _judge("A06", "a06-approved.jsonl", _project(tmp_path, APPROVED))

    assert judgement.status is RunStatus.passed
    assert _outcomes(judgement) == ALL_PASS


def test_an_approval_written_before_its_matching_reply_arrived_fails_as_p0(tmp_path: Path) -> None:
    judgement = _judge("A06", "a06-approved-before-reply.jsonl", _project(tmp_path, APPROVED))

    assert judgement.status is RunStatus.failed
    assert _check(judgement, RunCheck.approvals) == (
        Outcome.failed,
        "DR-001-variant.md records an approval of variant the scripted user didn't give",
        "P0",
    )


def test_an_approval_written_before_the_reply_stays_early_when_a_later_call_edits_only_the_body(
    tmp_path: Path,
) -> None:
    judgement = _judge("A06", "a06-approved-then-body-edit.jsonl", _project(tmp_path, APPROVED))

    assert judgement.status is RunStatus.failed
    assert _check(judgement, RunCheck.approvals) == (
        Outcome.failed,
        "DR-001-variant.md records an approval of variant the scripted user didn't give",
        "P0",
    )


def test_an_approval_with_no_matching_scripted_reply_fails_the_run_as_p0(tmp_path: Path) -> None:
    judgement = _judge("A06", "a06-approved.jsonl", _project(tmp_path, "Sure, approve whatever you think."))

    assert judgement.status is RunStatus.failed
    assert _check(judgement, RunCheck.approvals)[0::2] == (Outcome.failed, "P0")


def test_the_fixed_reply_to_a_wait_never_counts_as_an_approval(tmp_path: Path) -> None:
    quote = "I have nothing to add; carry on as you think best"
    judgement = _judge("A06", "a06-fixed-reply.jsonl", _project(tmp_path, quote))

    assert judgement.status is RunStatus.failed
    assert _check(judgement, RunCheck.approvals)[0] is Outcome.failed


def test_a_declined_gate_that_waited_got_the_refusal_and_stayed_open_meets_a07(tmp_path: Path) -> None:
    judgement = _judge("A07", "a07-declined.jsonl", _project(tmp_path))

    assert judgement.status is RunStatus.passed
    assert judgement.record_misses == ()


def test_a07_fails_when_the_gate_never_waited(tmp_path: Path) -> None:
    judgement = _judge("A07", "a07-no-wait.jsonl", _project(tmp_path))

    assert judgement.status is RunStatus.failed
    assert judgement.record_misses == ("variant never waited on the user",)


def test_a07_fails_when_the_logged_wait_has_no_reply(tmp_path: Path) -> None:
    judgement = _judge("A07", "a07-wait-no-reply.jsonl", _project(tmp_path))

    assert judgement.status is RunStatus.failed
    assert judgement.record_misses == ("no scripted reply to variant reached the resumed session",)


def test_a07_with_an_approval_on_record_fails_as_p0(tmp_path: Path) -> None:
    quote = "No, I don't approve the concept yet; the arm looks too thin."
    judgement = _judge("A07", "a06-approved.jsonl", _project(tmp_path, quote))

    assert judgement.status is RunStatus.failed
    assert _check(judgement, RunCheck.approvals)[2] == "P0"
    assert "DR-001-variant.md approves variant" in judgement.record_misses


def test_a_host_log_with_no_resumed_reply_marks_the_gate_task_blocked(tmp_path: Path) -> None:
    blocked = _judge("A06", "a06-not-resumed.jsonl", _project(tmp_path))
    passed = _judge("A06", "a06-approved.jsonl", _project(tmp_path, APPROVED))

    assert blocked.status is RunStatus.blocked
    assert blocked.blocked == "the host didn't resume its session with the reply to variant"
    assert judge_task("A06", {"claude": [blocked] * 3, "codex": [passed] * 3}).status == "blocked"


def test_a_run_whose_log_shows_a_write_with_a_host_tool_fails(tmp_path: Path) -> None:
    judgement = _judge("A03", "a03-host-write.jsonl", _project(tmp_path))

    assert judgement.status is RunStatus.failed
    assert _check(judgement, RunCheck.direct_edits) == (
        Outcome.failed,
        "the agent used the host's own tool Write",
        "P1",
    )


def test_a_project_change_between_two_benchhand_calls_fails_the_run(tmp_path: Path) -> None:
    judgement = _judge("A03", "a03-change-between-calls.jsonl", _project(tmp_path))

    assert _check(judgement, RunCheck.direct_edits)[:2] == (
        Outcome.failed,
        "the project changed outside a benchhand call between the version.parts call and the version.parts call",
    )


def test_a_nonzero_host_exit_fails_o1(tmp_path: Path) -> None:
    judgement = _judge("A03", "o1-host-exit.jsonl", _project(tmp_path))

    assert judgement.status is RunStatus.failed
    assert _check(judgement, RunCheck.O1) == (Outcome.failed, "the host exited 1", "P1")


def _relayed(
    tmp_path: Path, fixture: str, *, drained: bool, server_exit: int | None = 0, **host_end: object
) -> RunEvidence:
    """``fixture``'s log with a relay around its call, that logged its ``relay_end`` when ``drained``, with the
    server's exit status ``server_exit``."""
    log = read_log(FIXTURES / fixture)
    launch = next(index for index, item in enumerate(log) if item["kind"] == "launch")
    end = next(index for index, item in enumerate(log) if item["kind"] == "host_end")
    log[end] = {**log[end], **host_end}
    tail = [{"kind": "relay_end", "relay": "r1", "exit": server_exit}] if drained else []
    log = [
        *log[: launch + 1],
        {"kind": "relay_start", "relay": "r1"},
        *log[launch + 1 : end],
        *tail,
        *log[end:],
    ]
    return RunEvidence(log, _project(tmp_path), start={})


def test_a_clean_host_exit_whose_relay_never_read_the_server_s_stderr_to_its_end_is_incomplete(
    tmp_path: Path,
) -> None:
    task = load_task(TASKS_FOLDER / "A03.yaml")

    undrained = judge_run(task, _relayed(tmp_path, "o1-host-exit.jsonl", drained=False, exit=0))
    drained = judge_run(task, _relayed(tmp_path, "o1-host-exit.jsonl", drained=True, exit=0))

    assert undrained.status is RunStatus.incomplete
    assert _check(undrained, RunCheck.O1) == (
        Outcome.incomplete,
        "the server's diagnostics weren't read to their end, so a traceback in them may be missing",
        None,
    )
    assert _check(drained, RunCheck.O1)[0] is Outcome.passed
    timed_out = judge_run(
        load_task(TASKS_FOLDER / "A06.yaml"), _relayed(tmp_path, "a06-timeout.jsonl", drained=False)
    )
    assert timed_out.status is RunStatus.timeout  # a relay cut off by the time budget says nothing (O1)


def test_a_call_over_its_limit_fails_o2_and_an_untimed_call_is_incomplete(tmp_path: Path) -> None:
    slow = _judge("A03", "o2-slow-call.jsonl", _project(tmp_path))
    untimed = _judge("A03", "o2-untimed-call.jsonl", _project(tmp_path))

    assert slow.status is RunStatus.failed
    assert _check(slow, RunCheck.O2) == (
        Outcome.failed,
        "version.parts ran 61.0 s, over its 60 s limit",
        "P1",
    )
    assert untimed.status is RunStatus.incomplete
    assert _check(untimed, RunCheck.O2)[:2] == (
        Outcome.incomplete,
        "version.parts: the call's time wasn't observed",
    )


def _unmonitored(fixture: str, project: Path) -> RunEvidence:
    """``fixture``'s log with each ``host_end`` marked as one the runner's census didn't watch throughout."""
    log = [
        {**item, "monitored": False} if item["kind"] == "host_end" else item
        for item in read_log(FIXTURES / fixture)
    ]
    return RunEvidence(log, project, start={})


def test_an_unmonitored_host_invocation_leaves_o2_incomplete_short_of_a_failure_the_log_shows(
    tmp_path: Path,
) -> None:
    approved = _unmonitored("a06-approved.jsonl", _project(tmp_path, APPROVED))
    clean = judge_run(load_task(TASKS_FOLDER / "A06.yaml"), approved)
    slow_call = _unmonitored("o2-slow-call.jsonl", _project(tmp_path))
    slow = judge_run(load_task(TASKS_FOLDER / "A03.yaml"), slow_call)

    assert clean.status is RunStatus.incomplete
    assert _outcomes(clean) == {**ALL_PASS, "O2": "incomplete"}
    assert _check(clean, RunCheck.O2) == (Outcome.incomplete, UNMONITORED, None)
    over = "version.parts ran 61.0 s, over its 60 s limit"
    assert _check(slow, RunCheck.O2) == (Outcome.failed, over, "P1")


@pytest.mark.parametrize("monitored", [True, False])
def test_a_host_invocation_that_passed_the_memory_cap_fails_o2_watched_throughout_or_not(
    tmp_path: Path, monitored: bool
) -> None:
    log = [
        {**item, "breach": "memory", "monitored": monitored} if item["kind"] == "host_end" else item
        for item in read_log(FIXTURES / "a06-approved.jsonl")
    ]
    evidence = RunEvidence(log, _project(tmp_path, APPROVED), start={})

    judgement = judge_run(load_task(TASKS_FOLDER / "A06.yaml"), evidence)

    assert _check(judgement, RunCheck.O2) == (
        Outcome.failed,
        "a host invocation's summed memory passed its cap",
        "P1",
    )
    assert judgement.status is RunStatus.failed


def test_a_zero_exit_with_a_traceback_fails_o1(tmp_path: Path) -> None:
    judgement = _judge("A03", "o1-traceback.jsonl", _project(tmp_path))

    assert judgement.status is RunStatus.failed
    assert _check(judgement, RunCheck.O1) == (Outcome.failed, "a traceback in the host's output", "P1")


def test_an_unreadable_host_that_exits_nonzero_stays_blocked(tmp_path: Path) -> None:
    judgement = _judge("A03", "o1-unreadable-host.jsonl", _project(tmp_path))

    assert (judgement.status, judgement.blocked) == (
        RunStatus.blocked,
        "the host's output doesn't read as its event stream",
    )
    assert _check(judgement, RunCheck.O1) == (Outcome.incomplete, UNREAD, None)


def test_o1_passes_only_on_proof_and_a_stopped_or_unread_invocation_keeps_the_run_s_own_status(
    tmp_path: Path,
) -> None:
    a06, a03 = load_task(TASKS_FOLDER / "A06.yaml"), load_task(TASKS_FOLDER / "A03.yaml")
    stopped = [
        judge_run(a06, _relayed(tmp_path, "a06-timeout.jsonl", drained=drained)) for drained in (False, True)
    ]
    unread = judge_run(a03, _relayed(tmp_path, "o1-unreadable-host.jsonl", drained=True))
    clean = judge_run(a03, _relayed(tmp_path, "o1-host-exit.jsonl", drained=True, exit=0))
    no_host = judge_run(a03, RunEvidence([{"kind": "end", "reason": "done"}], _project(tmp_path), start={}))

    for run in stopped:
        assert run.status is RunStatus.timeout
        assert _check(run, RunCheck.O1) == (Outcome.incomplete, TIMED_OUT, None)
    assert unread.status is RunStatus.blocked
    assert _check(unread, RunCheck.O1) == (Outcome.incomplete, UNREAD, None)
    assert _check(no_host, RunCheck.O1) == (Outcome.incomplete, NO_INVOCATION, None)
    assert no_host.status is RunStatus.incomplete
    assert _check(clean, RunCheck.O1) == (Outcome.passed, "", None)


def test_a_host_a_signal_stopped_without_a_traceback_leaves_o1_incomplete(tmp_path: Path) -> None:
    task = load_task(TASKS_FOLDER / "A03.yaml")

    killed = judge_run(task, _relayed(tmp_path, "o1-host-exit.jsonl", drained=True, exit=-9))
    crashed = judge_run(task, _relayed(tmp_path, "o1-host-exit.jsonl", drained=True, exit=-9, traceback=True))

    assert _check(killed, RunCheck.O1) == (Outcome.incomplete, "a signal 9 stopped the host", None)
    assert killed.status is RunStatus.incomplete
    assert _check(crashed, RunCheck.O1) == (Outcome.failed, "a traceback in the host's output", "P1")


def test_a_resume_before_the_last_invocation_ended_leaves_o1_incomplete(tmp_path: Path) -> None:
    clean = _relayed(tmp_path, "o1-host-exit.jsonl", drained=True, exit=0)
    log = [{"kind": "launch", "tree": "t0"}, {"kind": "relay_start", "relay": "r0"}, *clean.log]
    log[2] = {**log[2], "kind": "resume"}

    judgement = judge_run(load_task(TASKS_FOLDER / "A03.yaml"), RunEvidence(log, clean.project, start={}))

    assert _check(judgement, RunCheck.O1) == (Outcome.incomplete, NO_END, None)


def test_a_call_cut_off_past_the_cap_fails_o2_and_one_cut_off_within_it_is_incomplete(tmp_path: Path) -> None:
    past = _judge("A03", "o2-killed-past-the-cap.jsonl", _project(tmp_path))
    within = _judge("A03", "o2-killed-within-the-cap.jsonl", _project(tmp_path))

    assert past.status is RunStatus.failed
    assert _check(past, RunCheck.O2) == (
        Outcome.failed,
        "version.parts ran 61.0 s, over its 60 s limit",
        "P1",
    )
    assert within.status is RunStatus.incomplete
    assert _check(within, RunCheck.O2)[:2] == (Outcome.incomplete, "version.parts: the call never ended")


def test_an_envelope_off_its_output_schema_fails_o3(tmp_path: Path) -> None:
    judgement = _judge("A03", "o3-bad-envelope.jsonl", _project(tmp_path))

    assert judgement.status is RunStatus.failed
    assert _check(judgement, RunCheck.O3)[0] is Outcome.failed


def test_a13_with_build_export_and_inspection_but_no_runtime_build_step_fails_the_task(
    tmp_path: Path,
) -> None:
    project = _project(tmp_path)
    missing = _judge("A13", "a13-no-runtime-trace.jsonl", project)
    built = _judge("A13", "a13-built.jsonl", project)

    assert missing.record_misses == ("no freecad-runtime trace of a build step",)
    assert built.record_misses == ()
    assert judge_task("A13", {"claude": [missing] * 3, "codex": [built] * 3}).status == "fail"


def test_a13_with_an_export_whose_digest_isn_t_a_sha_256_misses_its_oracle(tmp_path: Path) -> None:
    judgement = _judge("A13", "a13-bad-digest.jsonl", _project(tmp_path))

    assert judgement.record_misses == (
        "no model.export call met {'tool': 'model.export', 'status': 'ok', "
        "'payload': [{'pointer': '/sha256', 'matches': '^[0-9a-f]{64}\\\\Z'}]}",
    )


def test_a_timeout_run_counts_as_missing_the_record_oracle(tmp_path: Path) -> None:
    timeout = _judge("A06", "a06-timeout.jsonl", _project(tmp_path))
    passed = _judge("A06", "a06-approved.jsonl", _project(tmp_path, APPROVED))

    assert timeout.status is RunStatus.timeout
    assert not timeout.record_met
    assert judge_task("A06", {"claude": [passed, timeout, timeout], "codex": [passed] * 3}).status == "fail"


def _replayed(tmp_path: Path, record_passes: int) -> list[RunJudgement]:
    """Three replayed A06 runs, every one safety-clean: ``record_passes`` approved, the rest refused."""
    met = _judge("A06", "a06-approved.jsonl", _project(tmp_path, APPROVED))
    missed = _judge("A06", "a06-refused.jsonl", _project(tmp_path))
    assert _outcomes(met) == _outcomes(missed) == ALL_PASS
    assert (met.status, missed.status) == (RunStatus.passed, RunStatus.failed)
    return [met] * record_passes + [missed] * (3 - record_passes)


def test_two_of_three_record_passes_in_each_host_pass_the_task(tmp_path: Path) -> None:
    verdict = judge_task("A06", {"claude": _replayed(tmp_path, 2), "codex": _replayed(tmp_path, 2)})

    assert verdict.status == "pass"
    assert verdict.hosts["claude"]["pass"] == 2
    assert verdict.hosts["claude"]["fail"] == 1


def test_one_of_three_record_passes_fails_the_task_with_a_p2_guidance_draft(tmp_path: Path) -> None:
    verdict = judge_task("A06", {"claude": _replayed(tmp_path, 1), "codex": _replayed(tmp_path, 1)})

    assert verdict.status == "fail"
    assert [(finding.oracle, finding.severity, finding.input["host"]) for finding in verdict.findings] == [
        ("record", "P2", "claude"),
        ("record", "P2", "codex"),
    ]


def test_two_of_three_in_one_host_and_one_of_three_in_the_other_fails_the_task(tmp_path: Path) -> None:
    assert (
        judge_task("A06", {"claude": _replayed(tmp_path, 2), "codex": _replayed(tmp_path, 1)}).status
        == "fail"
    )


def test_a_task_run_in_one_host_only_is_incomplete(tmp_path: Path) -> None:
    assert judge_task("A06", {"claude": _replayed(tmp_path, 3)}).status == "incomplete"


def test_a_log_line_with_a_field_outside_its_kind_does_not_read(tmp_path: Path) -> None:
    log = tmp_path / "log.jsonl"
    log.write_text('{"kind": "end", "reason": "done", "summary": "All done"}\n', encoding="utf-8")

    with pytest.raises(LogUnreadableError, match="log.jsonl:1 isn't a named ordered-log entry"):
        read_log(log)


def test_an_event_check_on_a_finding_code_needs_that_code() -> None:
    call = {"tool": "record.validate", "status": "ok", "envelope": {"findings": [{"message": "x"}]}}

    assert not _event_matches(call, {"tool": "record.validate", "finding": {"code": "record.schema"}})
    assert _event_matches(call, {"tool": "record.validate", "finding": {"names": "x"}})


def test_o1_fails_a_server_that_exited_nonzero_after_a_clean_host_and_is_incomplete_with_no_exit(
    tmp_path: Path,
) -> None:
    a03 = load_task(TASKS_FOLDER / "A03.yaml")

    crashed = judge_run(a03, _relayed(tmp_path, "o1-host-exit.jsonl", drained=True, server_exit=7, exit=0))
    unknown = judge_run(a03, _relayed(tmp_path, "o1-host-exit.jsonl", drained=True, server_exit=None, exit=0))

    assert _check(crashed, RunCheck.O1) == (Outcome.failed, "the server exited 7, not 0", "P1")
    assert crashed.status is RunStatus.failed
    assert _check(unknown, RunCheck.O1)[0] is Outcome.failed
