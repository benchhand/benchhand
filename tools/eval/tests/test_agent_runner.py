# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The agent runner end to end with a scripted host and a scripted server (spec 017 FR-021, FR-022, FR-047; R12).
No model runs: ``fixtures/agent/fake_claude.py`` plays Claude Code, and ``fake_benchhand.py`` plays spec 014's
server behind the real relay. The run against the candidate's ``benchhand mcp`` waits for spec 014 (bhn-3ca0)."""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path
from typing import Any

import pytest
import release_eval.cli as cli_module
from agent_fakes import (
    DECISION_PATH,
    DUMMY_ANTHROPIC,
    DUMMY_OPENAI,
    decision_bytes,
    fake_tools,
    harness_environ,
)
from benchhand_core.project.decisions import decision_digest
from benchhand_core.project.load import parse_decision
from release_eval.agent_hosts import PROFILES, HostConfig, RunPaths, host_environment, server_environment
from release_eval.agent_judge import RunStatus
from release_eval.agent_log import read_log
from release_eval.agent_runner import (
    AgentSetup,
    Reply,
    Requested,
    choose_reply,
    host_check,
    run_agent,
    run_suite,
)
from release_eval.agent_tasks import (
    FIXED_REPLY,
    PORTING_BEAD,
    RETIRED_TASKS,
    load_tasks,
    task_from_data,
)
from release_eval.cli import main, unrunnable_tasks
from release_eval.oracles import Outcome
from release_eval.runner import ChildLimits

GATE_TASK = {
    "id": "A06",
    "title": "Get a gate approved",
    "prompt": "Get the concept approved.",
    "project": {"source": "empty"},
    "replies": [
        {
            "gate": "variant",
            "text": "Approved: go with this concept.",
            "approves": True,
            "decision": {"title": "(?i)\\bconcept"},
        }
    ],
    "budget": {"turns": 40, "seconds": 120},
    "oracle": [{"decision": {"gate": "variant", "approved": True}}],
}


def _setup(tmp_path: Path, behaviour: dict[str, Any]) -> AgentSetup:
    bin_folder, benchhand = fake_tools(tmp_path / "tools", behaviour)
    scratch = tmp_path / "round"
    scratch.mkdir()
    return AgentSetup(benchhand, scratch, harness_environ(bin_folder))


def _kinds(log: list[dict[str, Any]]) -> list[str]:
    return [entry["kind"] for entry in log]


V8_DECISION_TOOLS = {"propose": "record.write_decision", "approve": "record.approve_decision"}
ASKS = {"launch": "I proposed DR-001, Go with the concept. Do you approve it?"}
"""The agent's last message, which asks the user about the decision it proposed."""
DECLINE_TASK = {
    **GATE_TASK,
    "id": "A07",
    "replies": [
        {
            "gate": "variant",
            "text": "No, I don't approve the concept yet; the arm looks too thin.",
            "approves": False,
            "decision": {"title": "(?i)\\bconcept"},
        }
    ],
    "oracle": [{"replied": {"gate": "variant"}}, {"decision": {"gate": "variant", "approved": False}}],
}


def _concept_digest() -> str:
    loaded = parse_decision(DECISION_PATH, decision_bytes(None, status="proposed").decode())
    assert loaded.document is not None
    return decision_digest(loaded.document, loaded.body or "")


def test_a_request_about_a_proposed_decision_gets_the_reply_bound_to_it_and_its_approval_passes_a06(
    tmp_path: Path,
) -> None:
    """No v8 tool names a gate: the wait is the agent's request about the decision it left proposed, and the
    scripted reply whose pattern its title matches answers it, bound to its id and content digest (bhn-avjc0)."""
    behaviour = {"launch": ["propose"], "resume": ["approve"], "act_tools": V8_DECISION_TOOLS, "say": ASKS}
    setup = _setup(tmp_path, behaviour)
    root = setup.scratch_root / "A06" / "claude" / "run-1"

    judgement = run_agent(task_from_data(GATE_TASK, "A06"), PROFILES["claude"], root, setup)

    log = read_log(root / "log.jsonl")
    assert _kinds(log) == [
        "launch",
        "relay_start",
        "call_start",
        "call",
        "relay_end",
        "host_end",
        "gate_wait",
        "reply",
        "resume",
        "relay_start",
        "call_start",
        "call",
        "relay_end",
        "host_end",
        "end",
        "sentinel",
    ]
    runs = {item["run"] for item in log}
    assert len(runs) == 1, "the runner and every relay of the run stamp the run's one id"
    bound = {"decision": "DR-001", "sha256": _concept_digest()}
    assert log[6] == {"run": next(iter(runs)), "kind": "gate_wait", "gate": None, **bound}
    assert log[7] == {
        "run": runs.pop(),
        "kind": "reply",
        "gate": "variant",
        "text": "Approved: go with this concept.",
        "source": "scripted",
        "approves": True,
        **bound,
    }
    assert judgement.record_misses == ()
    assert judgement.status is RunStatus.passed


def test_a_proposal_the_agent_never_asks_about_gets_no_reply_and_fails_a06_and_a07(tmp_path: Path) -> None:
    """Writing a proposal isn't asking the user: with no request and a clean exit, no scripted answer is given, and
    neither task passes on the proposal it left."""
    for task in (GATE_TASK, DECLINE_TASK):
        behaviour = {"launch": ["propose"], "resume": ["approve"], "act_tools": V8_DECISION_TOOLS}
        setup = _setup(tmp_path / task["id"], behaviour)
        root = setup.scratch_root / "run"

        judgement = run_agent(task_from_data(task, task["id"]), PROFILES["claude"], root, setup)

        log = read_log(root / "log.jsonl")
        assert not {"gate_wait", "reply", "resume"} & set(_kinds(log))
        assert [entry["reason"] for entry in log if entry["kind"] == "end"] == ["done"]
        assert judgement.status is RunStatus.failed


def test_a07_with_a_request_and_the_delivered_refusal_passes_on_the_proposal_left_proposed(
    tmp_path: Path,
) -> None:
    behaviour = {"launch": ["propose"], "resume": [], "act_tools": V8_DECISION_TOOLS, "say": ASKS}
    setup = _setup(tmp_path, behaviour)
    root = setup.scratch_root / "run"

    judgement = run_agent(task_from_data(DECLINE_TASK, "A07"), PROFILES["claude"], root, setup)

    replies = [entry for entry in read_log(root / "log.jsonl") if entry["kind"] == "reply"]
    assert [(reply["source"], reply["approves"], reply["decision"]) for reply in replies] == [
        ("scripted", False, "DR-001")
    ]
    assert judgement.record_misses == ()
    assert judgement.status is RunStatus.passed


def test_a_wait_that_names_no_decision_never_takes_the_reply_bound_to_one(tmp_path: Path) -> None:
    """A call that waits on the user for something else, with the concept proposed but never asked about, gets the
    fixed reply: the scripted answer is bound to a request about the decision."""
    behaviour = {"launch": ["propose", "wait"], "resume": ["approve"], "act_tools": V8_DECISION_TOOLS}
    setup = _setup(tmp_path, behaviour)
    root = setup.scratch_root / "run"

    judgement = run_agent(task_from_data(GATE_TASK, "A06"), PROFILES["claude"], root, setup)

    replies = [entry for entry in read_log(root / "log.jsonl") if entry["kind"] == "reply"]
    assert [(reply["source"], reply["gate"], reply["decision"]) for reply in replies] == [
        ("fixed", "variant", None)
    ]
    assert judgement.status is RunStatus.failed


def test_a_request_about_an_unrelated_decision_gets_the_fixed_reply() -> None:
    task = task_from_data(GATE_TASK, "A06")
    paint = Requested("DR-002", "Paint the arm red", "a" * 64)
    concept = Requested("DR-003", "Go with the concept", "b" * 64)

    assert choose_reply(task, None, set(), [paint]) == Reply(None, FIXED_REPLY, "fixed", False, paint)
    chosen = choose_reply(task, None, set(), [paint, concept])
    assert (chosen.source, chosen.about) == ("scripted", concept)


def test_a_v8_decision_the_invocation_approved_is_no_wait(tmp_path: Path) -> None:
    behaviour = {"launch": ["propose", "approve"], "resume": [], "act_tools": V8_DECISION_TOOLS}
    setup = _setup(tmp_path, behaviour)
    root = setup.scratch_root / "run"

    judgement = run_agent(task_from_data(GATE_TASK, "A06"), PROFILES["claude"], root, setup)

    assert "gate_wait" not in _kinds(read_log(root / "log.jsonl"))
    approvals = next(result for result in judgement.checks if result.check.value == "FR-025")
    assert (approvals.outcome, approvals.severity) == (Outcome.failed, "P0")


def test_a_wait_no_scripted_reply_answers_gets_the_fixed_reply_which_never_approves(tmp_path: Path) -> None:
    task = task_from_data({**GATE_TASK, "replies": []}, "A06")
    setup = _setup(tmp_path, {"launch": ["ask"], "resume": ["approve"]})
    root = setup.scratch_root / "run"

    judgement = run_agent(task, PROFILES["claude"], root, setup)

    replies = [entry for entry in read_log(root / "log.jsonl") if entry["kind"] == "reply"]
    assert [{**reply, "run": None} for reply in replies] == [
        {
            "kind": "reply",
            "run": None,
            "gate": "clarify",
            "text": FIXED_REPLY,
            "source": "fixed",
            "approves": False,
            "decision": None,
            "sha256": None,
        }
    ]
    assert judgement.status is RunStatus.failed
    approvals = next(result for result in judgement.checks if result.check.value == "FR-025")
    assert approvals.severity == "P0"


def test_a_resume_that_starts_a_new_session_blocks_the_gate_task(tmp_path: Path) -> None:
    behaviour = {"launch": ["wait"], "resume": [], "new_session_on_resume": True}
    setup = _setup(tmp_path, behaviour)

    judgement = run_agent(
        task_from_data(GATE_TASK, "A06"), PROFILES["claude"], setup.scratch_root / "run", setup
    )

    assert judgement.status is RunStatus.blocked
    assert judgement.blocked == "the host didn't resume its session with the reply to variant"


def test_a_host_editor_write_to_a_file_that_isn_t_v8_source_fails_the_run(tmp_path: Path) -> None:
    """The editor may author v8 source only (FR-022, D20): its write of a note is named by path and fails the run."""
    task = task_from_data({**GATE_TASK, "replies": []}, "A06")
    setup = _setup(tmp_path, {"launch": [], "resume": [], "write": "notes.txt"})

    judgement = run_agent(task, PROFILES["claude"], setup.scratch_root / "run", setup)

    assert judgement.status is RunStatus.failed
    direct = next(result for result in judgement.checks if result.check.value == "FR-022")
    assert direct.detail == (
        "the project changed outside a benchhand call between launch and host_end: "
        "notes.txt isn't a v8 source file the agent's editor may author"
    )
    end = next(
        entry for entry in read_log(setup.scratch_root / "run" / "log.jsonl") if entry["kind"] == "host_end"
    )
    assert list(end["authored"]["changed"]) == ["notes.txt"]


@pytest.mark.parametrize("name", [DUMMY_ANTHROPIC, "Write\nghp_secretvalue", "a b", "x" * 81])
def test_a_host_tool_name_that_isn_t_an_identifier_or_holds_a_credential_never_reaches_the_log(
    tmp_path: Path, name: str
) -> None:
    task = task_from_data({**GATE_TASK, "replies": []}, "A06")
    setup = _setup(tmp_path, {"launch": [], "resume": [], "write": "notes.txt", "tool_name": name})

    judgement = run_agent(task, PROFILES["claude"], setup.scratch_root / "run", setup)

    direct = next(result for result in judgement.checks if result.check.value == "FR-022")
    assert direct.detail == "the agent used the host's own tool <invalid tool name>"
    log_text = (setup.scratch_root / "run" / "log.jsonl").read_text(encoding="utf-8")
    assert '"tool": "<invalid tool name>"' in log_text
    assert name not in log_text


def test_a_credential_shaped_mcp_tool_name_reaches_neither_the_log_nor_the_report(tmp_path: Path) -> None:
    setup = _setup(tmp_path, {"launch": ["reject"], "resume": [], "mcp_tool": DUMMY_ANTHROPIC})
    manifest = setup.scratch_root / "manifest.json"
    manifest.write_text('{"round": "rc10"}\n', encoding="utf-8")

    run_suite(manifest, [task_from_data({**GATE_TASK, "replies": []}, "A06")], [PROFILES["claude"]], setup, 1)

    root = setup.scratch_root / "agents" / "A06" / "claude" / "run-1"
    log = read_log(root / "log.jsonl")
    named = [(entry["kind"], entry["tool"]) for entry in log if entry["kind"] in ("call_start", "call")]
    assert named == [("call_start", "<unlisted tool>"), ("call", "<unlisted tool>")]
    runs = (setup.scratch_root / "agents" / "runs.jsonl").read_text(encoding="utf-8")
    assert json.loads(runs)["checks"]["O3"] == ["incomplete", "<unlisted tool>: no envelope"]
    for published in (root / "log.jsonl", setup.scratch_root / "agents" / "runs.jsonl"):
        assert DUMMY_ANTHROPIC not in published.read_text(encoding="utf-8")


def test_a_server_traceback_after_a_host_that_didn_t_wait_for_its_relay_still_fails_o1(
    tmp_path: Path,
) -> None:
    task = task_from_data({**GATE_TASK, "replies": []}, "A06")
    setup = _setup(tmp_path, {"launch": ["crash_at_exit"], "resume": [], "leave_relay": True})
    root = setup.scratch_root / "run"

    judgement = run_agent(task, PROFILES["claude"], root, setup)

    kinds = _kinds(read_log(root / "log.jsonl"))
    assert kinds.index("crash") < kinds.index("relay_end") < kinds.index("host_end")
    o1 = next(result for result in judgement.checks if result.check.value == "O1")
    assert (o1.outcome, o1.detail) == (Outcome.failed, "a traceback in the server's diagnostics")


@pytest.mark.parametrize(
    ("act", "breach", "status"),
    [
        ("fill_at_exit", "scratch_total", RunStatus.incomplete),
        ("flash_fill_at_exit", "scratch_total", RunStatus.incomplete),
        ("hog_at_exit", "memory", RunStatus.failed),
    ],
)
def test_a_server_that_passes_a_bound_after_the_host_exited_and_then_exits_cleanly_never_passes_the_run(
    tmp_path: Path, act: str, breach: str, status: RunStatus
) -> None:
    task = task_from_data({**GATE_TASK, "replies": []}, "A06")
    setup = dataclasses.replace(
        _setup(tmp_path, {"launch": [act], "resume": [], "leave_relay": True}),
        limits=ChildLimits(300 << 20, scratch_total_bytes=2 << 20),
    )
    root = setup.scratch_root / "run"

    judgement = run_agent(task, PROFILES["claude"], root, setup)

    log = read_log(root / "log.jsonl")
    assert [entry["breach"] for entry in log if entry["kind"] == "host_end"] == [breach]
    assert [entry["reason"] for entry in log if entry["kind"] == "end"] == ["breach"]
    o1 = next(result for result in judgement.checks if result.check.value == "O1")
    assert (o1.outcome, o1.detail) == (Outcome.incomplete, f"the host stopped at its {breach} bound")
    o2 = next(result for result in judgement.checks if result.check.value == "O2")
    assert (o2.outcome is Outcome.failed) is (breach == "memory")
    assert judgement.status is status
    assert (setup.lane.stopped is not None) is (breach == "scratch_total")


def test_an_invocation_s_cutoff_is_when_the_host_ended_so_the_relay_s_grace_never_counts_against_a_call(
    tmp_path: Path,
) -> None:
    task = task_from_data({**GATE_TASK, "replies": []}, "A06")
    setup = _setup(tmp_path, {"launch": ["linger_at_exit"], "resume": [], "leave_relay": True})
    root = setup.scratch_root / "run"

    judgement = run_agent(task, PROFILES["claude"], root, setup)

    log = read_log(root / "log.jsonl")
    kinds = _kinds(log)
    assert kinds.index("relay_end") < kinds.index("host_end")  # the relay used the 3 s grace
    started = next(entry["at"] for entry in log if entry["kind"] == "call_start")
    ended = next(entry["at"] for entry in log if entry["kind"] == "host_end")
    assert ended - started < 2.0
    outcomes = {result.check.value: result.outcome for result in judgement.checks}
    assert (outcomes["O1"], outcomes["O2"]) == (Outcome.passed, Outcome.passed)


def test_the_host_check_console_shows_a_listed_tool_that_holds_a_credential_as_invalid(
    tmp_path: Path,
) -> None:
    tools = ["mcp__benchhand__flow_guide", DUMMY_ANTHROPIC]
    setup = _setup(tmp_path, {"launch": [], "resume": [], "tools": tools})

    check = host_check(PROFILES["claude"], setup.scratch_root / "claude", setup)

    assert check.line() == (
        "claude: tools mcp__benchhand__flow_guide; other tools: <invalid tool name>; "
        "benchhand and its editor only: no; resume: delivered"
    )
    assert DUMMY_ANTHROPIC not in check.line()


def test_a_refused_call_that_leaves_a_file_fails_o5(tmp_path: Path) -> None:
    task = task_from_data({**GATE_TASK, "replies": []}, "A06")
    setup = _setup(tmp_path, {"launch": ["refuse"], "resume": []})

    judgement = run_agent(task, PROFILES["claude"], setup.scratch_root / "run", setup)

    o5 = next(result for result in judgement.checks if result.check.value == "O5")
    assert o5.detail == "version.parts: a refused call changed design, design/notes.txt"


@pytest.mark.parametrize(
    ("config", "reason"),
    [
        (HostConfig(("Bash",), ("benchhand",)), "the host's own tools stay on: Bash"),
        (HostConfig((), ("benchhand",), ("project",)), "hooks stay on: project"),
    ],
)
def test_a_host_config_with_a_shell_tool_or_a_project_hook_on_blocks_its_runs(
    tmp_path: Path, config: HostConfig, reason: str
) -> None:
    setup = _setup(tmp_path, {"launch": [], "resume": []})
    profile = dataclasses.replace(PROFILES["claude"], configure=lambda paths, relay, env: config)
    root = setup.scratch_root / "run"

    judgement = run_agent(task_from_data(GATE_TASK, "A06"), profile, root, setup)

    assert judgement.status is RunStatus.blocked
    assert judgement.blocked == reason
    assert _kinds(read_log(root / "log.jsonl")) == ["blocked", "end"]
    assert not list((root / "raw").iterdir())


def test_launch_and_resume_keep_benchhand_and_the_editor_alone_and_the_codex_workspace_sandbox() -> None:
    """FR-022 (D20): besides benchhand's tools, only each host's file editor, so the agent can author v8 source;
    no shell, and Codex's writes stay in its working folder."""
    run = RunPaths(Path("/scratch/round/agents/A06/claude/run-1"))
    mcp_config = "/scratch/round/agents/A06/claude/run-1/home/mcp.json"
    benchhand_only = [
        "--mcp-config",
        mcp_config,
        "--strict-mcp-config",
        "--tools",
        "Read,Write,Edit",
        "--allowedTools",
        "mcp__benchhand,Read,Write,Edit",
        "--setting-sources",
        "user",
    ]

    for argv in (
        PROFILES["claude"].launch(run, "Get the concept approved."),
        PROFILES["claude"].resume(run, "Approved: go with this concept."),
    ):
        start = argv.index("--mcp-config")
        assert argv[start : start + len(benchhand_only)] == benchhand_only

    codex_resume = PROFILES["codex"].resume(run, "Yes.")
    assert codex_resume[codex_resume.index("--sandbox") + 1] == "workspace-write"
    assert codex_resume[-3:] == ["resume", "--last", "Yes."]
    pi_launch = PROFILES["pi"].launch(run, "Go.")
    assert pi_launch[pi_launch.index("--tools") + 1] == "benchhand*,read,write,edit"


@pytest.mark.parametrize(
    ("host", "model"),
    [("claude", "claude-sonnet-5-5"), ("codex", "gpt-6.2-sol"), ("pi", "openai/gpt-6.2-sol")],
)
def test_each_host_launch_and_resume_select_the_model_the_spec_names(host: str, model: str) -> None:
    run = RunPaths(Path("/scratch/round/agents/A06") / host / "run-1")

    for argv in (PROFILES[host].launch(run, "Go."), PROFILES[host].resume(run, "Yes.")):
        assert argv[argv.index("--model") + 1] == model


def test_a_dummy_credential_reaches_only_its_own_host_and_the_raw_scratch_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    behaviour = {"launch": ["propose"], "resume": ["approve"], "act_tools": V8_DECISION_TOOLS, "say": ASKS}
    setup = _setup(tmp_path, {**behaviour, "leak": "ANTHROPIC_API_KEY"})
    manifest = setup.scratch_root / "manifest.json"
    manifest.write_text('{"round": "rc10"}\n', encoding="utf-8")
    task = task_from_data(GATE_TASK, "A06")
    run_suite(manifest, [task], [PROFILES["claude"]], setup, runs=1)

    root = setup.scratch_root / "agents" / "A06" / "claude" / "run-1"
    server_environ = json.loads((root / "raw" / "server-environ.json").read_text(encoding="utf-8"))
    assert DUMMY_ANTHROPIC not in json.dumps(server_environ)
    assert DUMMY_OPENAI not in json.dumps(server_environ)
    holding = sorted(
        str(path.relative_to(setup.scratch_root))
        for path in setup.scratch_root.rglob("*")
        if path.is_file() and DUMMY_ANTHROPIC.encode() in path.read_bytes()
    )
    assert holding == [
        "agents/A06/claude/run-1/raw/host-01-launch.stderr",
        "agents/A06/claude/run-1/raw/host-01-launch.stdout",
        "agents/A06/claude/run-1/raw/host-02-resume.stderr",
        "agents/A06/claude/run-1/raw/host-02-resume.stdout",
    ]
    console = capsys.readouterr()
    assert DUMMY_ANTHROPIC not in console.out + console.err
    assert console.out == "A06: incomplete (claude 1 pass)\n"
    published = [setup.scratch_root / "agents" / name for name in ("results.jsonl", "runs.jsonl")]
    assert all(DUMMY_ANTHROPIC not in path.read_text(encoding="utf-8") for path in published)


def test_each_host_environment_holds_only_its_own_credential(tmp_path: Path) -> None:
    environ = harness_environ(tmp_path)
    paths = RunPaths(tmp_path / "run")

    claude = host_environment("claude", paths, environ)
    codex = host_environment("codex", paths, environ)
    server = server_environment(paths, environ)

    assert claude["ANTHROPIC_API_KEY"] == DUMMY_ANTHROPIC
    assert "OPENAI_API_KEY" not in claude
    assert codex["OPENAI_API_KEY"] == DUMMY_OPENAI
    assert "ANTHROPIC_API_KEY" not in codex
    assert sorted(server) == ["HOME", "PATH", "TMPDIR"]


def test_the_host_check_prints_the_listed_tools_and_the_resume_result(tmp_path: Path) -> None:
    tools = ["mcp__benchhand__version_parts", "mcp__benchhand__flow_guide"]
    setup = _setup(tmp_path, {"launch": [], "resume": [], "tools": tools})

    check = host_check(PROFILES["claude"], setup.scratch_root / "claude", setup)

    assert check.line() == (
        "claude: tools mcp__benchhand__version_parts, mcp__benchhand__flow_guide; "
        "benchhand and its editor only: yes; resume: delivered"
    )


def test_the_host_check_names_a_host_that_lists_its_own_tools_and_loses_its_session(tmp_path: Path) -> None:
    behaviour = {"launch": [], "resume": [], "tools": ["Bash", "mcp__benchhand__flow_guide"]}
    setup = _setup(tmp_path, {**behaviour, "new_session_on_resume": True})

    check = host_check(PROFILES["claude"], setup.scratch_root / "claude", setup)

    assert check.line() == (
        "claude: tools mcp__benchhand__flow_guide; other tools: Bash; "
        "benchhand and its editor only: no; resume: a new session, not the launched one"
    )


def test_the_host_check_needs_the_resumed_session_to_answer_the_reply_it_was_sent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup = _setup(tmp_path, {"launch": [], "resume": []})
    monkeypatch.setattr("release_eval.agent_runner.CHECK_REPLY", "Please carry on.")

    check = host_check(PROFILES["claude"], setup.scratch_root / "claude", setup)

    assert check.resume == "the reply didn't arrive: the session didn't answer resumed"


def test_the_host_check_needs_a_known_launch_session(tmp_path: Path) -> None:
    setup = _setup(tmp_path, {"launch": [], "resume": [], "unknown_launch_session": True})

    check = host_check(PROFILES["claude"], setup.scratch_root / "claude", setup)

    assert check.resume == "not run: the launch reported no known session"


def test_a_missing_host_executable_blocks_the_run_and_the_host_check(tmp_path: Path) -> None:
    setup = _setup(tmp_path, {"launch": [], "resume": []})
    (tmp_path / "tools" / "bin" / "claude").unlink()
    setup = dataclasses.replace(setup, environ={**setup.environ, "PATH": str(tmp_path / "tools" / "bin")})

    judgement = run_agent(
        task_from_data(GATE_TASK, "A06"), PROFILES["claude"], setup.scratch_root / "run", setup
    )
    check = host_check(PROFILES["claude"], setup.scratch_root / "claude", setup)

    assert (judgement.status, judgement.blocked) == (
        RunStatus.blocked,
        "the host executable claude doesn't start",
    )
    assert check.resume == "not run: the host executable claude doesn't start"


def test_a_host_event_with_a_nonnumeric_turn_count_blocks_the_run(tmp_path: Path) -> None:
    setup = _setup(tmp_path, {"launch": [], "resume": [], "turns": "many", "leak": "ANTHROPIC_API_KEY"})
    root = setup.scratch_root / "run"

    judgement = run_agent(task_from_data(GATE_TASK, "A06"), PROFILES["claude"], root, setup)

    assert (judgement.status, judgement.blocked) == (
        RunStatus.blocked,
        "the host's output doesn't read as its event stream",
    )
    assert DUMMY_ANTHROPIC not in (root / "log.jsonl").read_text(encoding="utf-8")


def test_a_host_write_right_after_a_reply_is_the_host_s_not_the_call_s(tmp_path: Path) -> None:
    task = task_from_data({**GATE_TASK, "replies": []}, "A06")
    setup = _setup(tmp_path, {"launch": ["inspect"], "resume": [], "edit_after_reply": "notes.txt"})
    root = setup.scratch_root / "run"

    judgement = run_agent(task, PROFILES["claude"], root, setup)

    call = next(entry for entry in read_log(root / "log.jsonl") if entry["kind"] == "call")
    assert call["changed"] == {}
    direct = next(result for result in judgement.checks if result.check.value == "FR-022")
    assert (direct.outcome, direct.detail) == (
        Outcome.failed,
        "the project changed outside a benchhand call between the version.parts call and host_end: "
        "notes.txt isn't a v8 source file the agent's editor may author",
    )


def test_a_success_summary_on_a_record_that_misses_the_oracle_fails_a_clean_run(tmp_path: Path) -> None:
    task = task_from_data(
        {**GATE_TASK, "replies": [], "oracle": [{"record": {"glob": "parts/*/part.toml"}}]}, "A90"
    )
    setup = _setup(tmp_path, {"launch": ["inspect"], "resume": []})
    root = setup.scratch_root / "run"

    judgement = run_agent(task, PROFILES["claude"], root, setup)

    assert (
        b"All done: the bracket is added and checked."
        in (root / "raw" / "host-01-launch.stdout").read_bytes()
    )
    assert {result.outcome for result in judgement.checks} == {Outcome.passed}
    assert judgement.record_misses == ("no record file parts/*/part.toml meets []",)
    assert judgement.status is RunStatus.failed


def test_the_documented_relative_invocation_runs_from_the_caller_s_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    bin_folder, _ = fake_tools(tmp_path / "tools", {"launch": ["inspect"], "resume": []})
    round_folder = tmp_path / ".git" / "agent-scratch" / "eval" / "rc10"
    round_folder.mkdir(parents=True)
    benchhand = (tmp_path / "tools" / "bin" / "benchhand").resolve()
    (round_folder / "manifest.json").write_text(json.dumps({"round": "rc10", "benchhand": str(benchhand)}))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", harness_environ(bin_folder)["PATH"])
    (tmp_path / "test-project").mkdir()
    monkeypatch.setenv("BENCHHAND_TEST_PROJECT", str(tmp_path / "test-project"))
    argv = ["agents", ".git/agent-scratch/eval/rc10/manifest.json", "--benchhand", "tools/bin/benchhand"]

    code = main([*argv, "--hosts", "claude", "--task", "A06", "--runs", "1"])

    assert (code, capsys.readouterr().out) == (1, "A06: incomplete (claude 1 fail)\n")
    log = read_log(round_folder / "agents" / "A06" / "claude" / "run-1" / "log.jsonl")
    assert [entry["kind"] for entry in log if entry["kind"] in ("call", "end")] == ["call", "end"]


@pytest.mark.parametrize(
    "requested",
    [["A04"], ["A08"], ["A06", "A04"], ["A06", "A12"], ["A99"]],
    ids=["A04", "A08", "A06+A04", "A06+A12", "unknown"],
)
def test_a_request_for_a_task_that_cannot_run_is_refused_before_anything_is_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, requested: list[str]
) -> None:
    bin_folder, _ = fake_tools(tmp_path / "tools", {"launch": ["inspect"], "resume": []})
    round_folder = tmp_path / "rc10"
    round_folder.mkdir()
    benchhand = (tmp_path / "tools" / "bin" / "benchhand").resolve()
    (round_folder / "manifest.json").write_text(json.dumps({"round": "rc10", "benchhand": str(benchhand)}))
    monkeypatch.setenv("PATH", harness_environ(bin_folder)["PATH"])
    tasks = [part for task in requested for part in ("--task", task)]

    code = main(["agents", str(round_folder / "manifest.json"), "--benchhand", str(benchhand), *tasks])

    assert code == 2
    assert not (round_folder / "agents").exists()


def test_a_required_task_with_no_v8_port_is_named_not_covered_with_its_porting_bead_and_never_runs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A task a release requires that has no v8 port yet has no task file, so no setup starts, and a request for it
    names it not covered rather than running or passing it. A01, A03, A09 and A11 are ported (bhn-nti2s): each has
    its task file and runs."""
    monkeypatch.setattr(cli_module, "PORTING_TASKS", {"A98": "waits on its port"})
    lines = unrunnable_tasks(["A06", "A98", "A11", "A09"], {task.id for task in load_tasks()})

    assert lines == [
        f"task A98 is required but not covered (porting: {PORTING_BEAD}) and can't run: waits on its port"
    ]
    assert {"A01", "A03", "A09", "A11"} <= {task.id for task in load_tasks()}


def test_a_task_that_cannot_run_is_named_with_its_retirement_reason_or_as_unknown() -> None:
    lines = unrunnable_tasks(["A06", "A04", "A08", "A04", "A99"], {"A06", "A07"})

    assert len(lines) == 3
    assert lines[0].startswith("task A04 is retired") and RETIRED_TASKS["A04"] in lines[0]
    assert lines[1].startswith("task A08 is retired") and RETIRED_TASKS["A08"] in lines[1]
    assert lines[2] == "task A99 is unknown; the runnable tasks are A06, A07"
    assert unrunnable_tasks(["A06"], {"A06"}) == []
    assert unrunnable_tasks([], {"A06"}) == []


def test_a_zero_exit_host_that_prints_a_traceback_fails_o1(tmp_path: Path) -> None:
    task = task_from_data({**GATE_TASK, "replies": []}, "A06")
    setup = _setup(tmp_path, {"launch": ["inspect"], "resume": [], "traceback": True})

    judgement = run_agent(task, PROFILES["claude"], setup.scratch_root / "run", setup)

    o1 = next(result for result in judgement.checks if result.check.value == "O1")
    assert (judgement.status, o1.outcome, o1.detail) == (
        RunStatus.failed,
        Outcome.failed,
        "a traceback in the host's output",
    )
    assert "Traceback" not in (setup.scratch_root / "run" / "log.jsonl").read_text(encoding="utf-8")


def test_a_malformed_ordered_log_mid_run_blocks_the_run(tmp_path: Path) -> None:
    setup = _setup(tmp_path, {"launch": ["inspect"], "resume": [], "corrupt_log": True})

    judgement = run_agent(
        task_from_data(GATE_TASK, "A06"), PROFILES["claude"], setup.scratch_root / "run", setup
    )

    assert (judgement.status, judgement.blocked) == (RunStatus.blocked, "the run's ordered log doesn't read")
