# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Agent mode of the user journeys (spec 017, US3, FR-018 to FR-020; bead bhn-y884v): the task an agent gets from a
journey's Do lines, and the judgement of the relay's log. No model runs and no server is built: synthetic relay logs
stand in for an agent's, and one run goes through the agent suite's real runner and relay with its scripted host and
server (``fixtures/agent``). The real host, server and kernel run only in ``task journeys -- <id> --mode agent``."""

from __future__ import annotations

import json
import shutil
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest
from agent_fakes import fake_tools, harness_environ
from release_eval.agent_hosts import PROFILES
from release_eval.agent_judge import RunEvidence, RunJudgement, RunStatus
from release_eval.agent_log import entry
from release_eval.agent_runner import AgentSetup, Workbench, run_on
from release_eval.agent_runner import relay_argv as suite_relay_argv
from release_eval.agent_tasks import registered_tool_ids
from release_eval.conditions import meets
from release_eval.journey_agent import (
    AgentLaunch,
    JourneyPaths,
    Judged,
    host_problem,
    journey_prompt,
    journey_task,
    judging,
    match_chain,
    outcome_of,
)
from release_eval.journey_run import file_sha256
from release_eval.journeys import JOURNEYS_DIR, Journey, _completed, journey_chain, lint, load_all, main


def _journey(journey_id: str, steps: list[dict[str, Any]], after: str | None = None) -> Journey:
    """A journey of ``steps``, each ``{"id", "do", "calls"}``, as ``load_journey`` would give it."""
    data: dict[str, Any] = {"journey": journey_id, "project": "lamp-fdm", "steps": []}
    if after is not None:
        data["after"] = after
    for step in steps:
        data["steps"].append({"id": step["id"], "calls": step["calls"]})
    ids = tuple(step["id"] for step in steps)
    return Journey(
        journey_id, Path(journey_id), "1", ids, data, {}, {step["id"]: step["do"] for step in steps}
    )


def _step(step_id: str, *calls: dict[str, Any]) -> dict[str, Any]:
    return {"id": step_id, "do": f"Do {step_id}.", "calls": list(calls)}


def _call(tool: str, *oracle: dict[str, Any], **extra: Any) -> dict[str, Any]:
    return {"tool": tool, "arguments": {}, "oracle": list(oracle) or [{"event": {"status": "ok"}}], **extra}


def _logged(
    tool: str,
    status: str = "ok",
    payload: dict[str, Any] | None = None,
    changed: dict[str, Any] | None = None,
    digests: tuple[str | None, str | None] = ("a" * 64, "a" * 64),
) -> dict[str, Any]:
    """The relay's ``call`` entry for a call."""
    envelope = {"status": status, "findings": [], "next_actions": [], "payload": payload or {}}
    return entry(
        "call",
        tool=tool,
        status=status,
        envelope=envelope,
        seconds=0.1,
        before=digests[0],
        after=digests[1],
        changed={} if changed is None else changed,
        approvals={},
    )


def _evidence(
    log: Sequence[dict[str, Any]], tmp_path: Path, start: dict[str, str] | None = None
) -> RunEvidence:
    return RunEvidence(list(log), tmp_path, start or {})


def _results(
    chain: list[Journey], log: list[dict[str, Any]], tmp_path: Path, start: dict[str, str] | None = None
):
    matched = match_chain(chain, log, _evidence(log, tmp_path, start))
    return {name: [(step.id, step.result) for step in steps] for name, steps in matched.steps.items()}


# --- the task an agent gets -----------------------------------------------------------------------------------------


def test_the_prompt_holds_each_do_line_of_the_chain_in_order_and_names_no_tool() -> None:
    journeys, problems = load_all()
    assert not problems
    chain = journey_chain(journeys["J02"], journeys)

    prompt = journey_prompt(chain, Path("/work/lamp"))

    do_lines = [journey.do[step] for journey in chain for step in journey.step_ids]
    positions = [prompt.index(f"{number}. {text}") for number, text in enumerate(do_lines, 1)]
    assert positions == sorted(positions)
    assert [journey.id for journey in chain] == ["J01", "J02"]
    assert "/work/lamp" in prompt
    assert not [tool for tool in registered_tool_ids() if tool in prompt]


def test_the_task_has_no_scripted_reply_and_no_record_oracle_of_its_own() -> None:
    journeys, _ = load_all()

    task = journey_task(journey_chain(journeys["J03"], journeys), Path("/work/p"))

    assert (task.id, task.replies, task.oracle, task.project["source"]) == ("J03", (), (), "journey")


@pytest.fixture
def journeys_copy(tmp_path: Path) -> Path:
    copy = tmp_path / "journeys"
    shutil.copytree(JOURNEYS_DIR, copy)
    return copy


def test_the_lint_catches_a_step_with_no_do_line(journeys_copy: Path) -> None:
    path = journeys_copy / "J03-prototype-layout" / "journey.md"
    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace("- **Do:** open the folder as a project.\n", ""), encoding="utf-8")

    assert any("step S1 has no Do line" in problem for problem in lint(journeys_copy)), lint(journeys_copy)


def test_the_lint_catches_a_do_line_that_names_a_tool(journeys_copy: Path) -> None:
    path = journeys_copy / "J03-prototype-layout" / "journey.md"
    text = path.read_text(encoding="utf-8")
    path.write_text(
        text.replace("open the folder as a project.", "call project.open on the folder."), encoding="utf-8"
    )

    assert any("names the tool project.open" in problem for problem in lint(journeys_copy)), lint(
        journeys_copy
    )


def test_a_do_line_that_runs_on_is_read_whole() -> None:
    journeys, _ = load_all()

    assert "a digest of 64 zeros, then make the edit from the file's own digest" in journeys["J02"].do["S2"]


# --- what an agent's log has to show --------------------------------------------------------------------------------


TWO_STEPS = _journey(
    "J90",
    [
        _step(
            "S1",
            _call(
                "flow.guide",
                {"event": {"status": "ok", "where": [{"pointer": "/payload/stage", "equals": "ground"}]}},
            ),
        ),
        _step("S2", _call("version.save", {"event": {"status": "ok"}}, bind={"version": "/payload/version"})),
    ],
)


def test_an_agent_that_made_no_call_passes_no_step(tmp_path: Path) -> None:
    results = _results([TWO_STEPS], [], tmp_path)

    assert results == {"J90": [("S1", "fail"), ("S2", "blocked")]}


def test_the_calls_in_the_log_pass_their_steps_in_order(tmp_path: Path) -> None:
    log = [
        _logged("flow.guide", payload={"stage": "ground"}),
        _logged("version.save", payload={"version": "0.1.0"}),
    ]

    assert _results([TWO_STEPS], log, tmp_path) == {"J90": [("S1", "pass"), ("S2", "pass")]}


def test_a_step_run_before_the_one_ahead_of_it_fails_the_later_step(tmp_path: Path) -> None:
    log = [
        _logged("version.save", payload={"version": "0.1.0"}),
        _logged("flow.guide", payload={"stage": "ground"}),
    ]

    assert _results([TWO_STEPS], log, tmp_path) == {"J90": [("S1", "pass"), ("S2", "fail")]}


def test_a_call_whose_envelope_misses_its_oracle_fails_the_step_with_what_it_held(tmp_path: Path) -> None:
    log = [_logged("flow.guide", payload={"stage": "intent"})]
    matched = match_chain([TWO_STEPS], log, _evidence(log, tmp_path))

    first = matched.steps["J90"][0]

    assert first.result == "fail"
    assert "intent" in " ".join(first.problems)


def test_a_logged_call_of_another_tool_never_stands_for_the_step(tmp_path: Path) -> None:
    log = [_logged("record.list"), _logged("version.save", payload={"version": "0.1.0"})]

    assert _results([TWO_STEPS], log, tmp_path)["J90"][0] == ("S1", "fail")


def test_a_later_attempt_takes_the_step_after_an_earlier_one_that_missed(tmp_path: Path) -> None:
    log = [
        _logged("flow.guide", payload={"stage": "intent"}),
        _logged("flow.guide", payload={"stage": "ground"}),
        _logged("version.save", payload={"version": "0.1.0"}),
    ]

    assert _results([TWO_STEPS], log, tmp_path) == {"J90": [("S1", "pass"), ("S2", "pass")]}


def test_a_value_bound_from_a_matched_call_judges_a_later_call(tmp_path: Path) -> None:
    journey = _journey(
        "J91",
        [
            _step("S1", _call("version.save", bind={"version": "/payload/version"})),
            _step(
                "S2",
                _call(
                    "release.prepare",
                    {
                        "event": {
                            "status": "ok",
                            "where": [{"pointer": "/payload/version", "equals": "${version}"}],
                        }
                    },
                ),
            ),
        ],
    )
    same = [
        _logged("version.save", payload={"version": "0.1.0"}),
        _logged("release.prepare", payload={"version": "0.1.0"}),
    ]
    other = [
        _logged("version.save", payload={"version": "0.1.0"}),
        _logged("release.prepare", payload={"version": "0.9.9"}),
    ]

    assert _results([journey], same, tmp_path) == {"J91": [("S1", "pass"), ("S2", "pass")]}
    assert _results([journey], other, tmp_path) == {"J91": [("S1", "pass"), ("S2", "fail")]}


def test_a_bind_the_logged_envelope_cannot_make_fails_the_call(tmp_path: Path) -> None:
    log = [_logged("flow.guide", payload={"stage": "ground"}), _logged("version.save", payload={})]

    assert _results([TWO_STEPS], log, tmp_path)["J90"][1] == ("S2", "fail")


def test_a_journey_after_one_that_failed_is_blocked(tmp_path: Path) -> None:
    first = _journey("J92", [_step("S1", _call("flow.guide"))])
    second = _journey("J93", [_step("S1", _call("version.save"))], after="J92")
    log = [_logged("version.save")]

    results = _results([first, second], log, tmp_path)

    assert results == {"J92": [("S1", "fail")], "J93": [("S1", "blocked")]}


def test_one_logged_call_never_stands_for_two_calls(tmp_path: Path) -> None:
    journey = _journey("J98", [_step("S1", _call("flow.guide")), _step("S2", _call("flow.guide"))])

    assert _results([journey], [_logged("flow.guide")], tmp_path) == {"J98": [("S1", "pass"), ("S2", "fail")]}
    both = [_logged("flow.guide"), _logged("flow.guide")]
    assert _results([journey], both, tmp_path) == {"J98": [("S1", "pass"), ("S2", "pass")]}


def test_a_claim_in_the_agents_words_is_no_call(tmp_path: Path) -> None:
    """The log holds the host's own entries, the agent's closing words included in none: only a ``call`` counts."""
    log = [
        entry("launch", tree="x"),
        entry("host_end", exit=0, turns=3, readable=True),
        entry("end", reason="done"),
    ]

    assert _results([TWO_STEPS], log, tmp_path) == {"J90": [("S1", "fail"), ("S2", "blocked")]}


UNCHANGED = _journey(
    "J94",
    [_step("S1", _call("record.write", {"event": {"status": "refused"}}, {"unchanged": "benchhand.toml"}))],
)


@pytest.mark.parametrize(
    ("start", "earlier", "changed", "expected"),
    [
        ({"benchhand.toml": "d1"}, [], {}, "pass"),
        ({"benchhand.toml": "d1"}, [], {"benchhand.toml": ["d1", "d2"]}, "fail"),
        ({}, [], {}, "fail"),
        ({}, [{"benchhand.toml": [None, "d2"]}], {}, "pass"),
        ({"benchhand.toml": "d1"}, [{"benchhand.toml": ["d1", None]}], {}, "fail"),
    ],
    ids=[
        "held",
        "changed-by-the-call",
        "never-a-file",
        "made-by-an-earlier-call",
        "removed-by-an-earlier-call",
    ],
)
def test_unchanged_reads_the_start_and_each_call_s_changes(
    tmp_path: Path,
    start: dict[str, str],
    earlier: list[dict[str, Any]],
    changed: dict[str, Any],
    expected: str,
) -> None:
    log = [_logged("project.open", changed=each) for each in earlier] + [
        _logged("record.write", "refused", changed=changed)
    ]

    assert _results([UNCHANGED], log, tmp_path, start) == {"J94": [("S1", expected)]}


def test_unchanged_fails_when_the_relay_didnt_observe_the_tree(tmp_path: Path) -> None:
    unobserved = _logged("record.write", "refused")
    unobserved["changed"] = None

    assert _results([UNCHANGED], [unobserved], tmp_path, {"benchhand.toml": "d1"}) == {
        "J94": [("S1", "fail")]
    }


TREE = _journey(
    "J95", [_step("S1", _call("project.open", {"event": {"status": "error"}}, {"tree": "unchanged"}))]
)


@pytest.mark.parametrize(
    ("digests", "expected"),
    [(("a", "a"), "pass"), (("a", "b"), "fail"), ((None, None), "fail"), (("a", None), "fail")],
    ids=["same", "changed", "none-logged", "half-logged"],
)
def test_the_tree_oracle_reads_the_relay_digests(
    tmp_path: Path, digests: tuple[str | None, str | None], expected: str
) -> None:
    log = [_logged("project.open", "error", digests=digests)]

    assert _results([TREE], log, tmp_path) == {"J95": [("S1", expected)]}


def test_a_record_oracle_reads_the_project_the_run_left(tmp_path: Path) -> None:
    journey = _journey(
        "J96",
        [
            _step(
                "S1",
                _call(
                    "flow.advance",
                    {
                        "record": {
                            "glob": "benchhand.toml",
                            "where": [{"pointer": "/flow/stage", "equals": "release"}],
                        }
                    },
                ),
            )
        ],
    )
    log = [_logged("flow.advance")]

    assert _results([journey], log, tmp_path) == {"J96": [("S1", "fail")]}
    (tmp_path / "benchhand.toml").write_text('[flow]\nstage = "release"\n', encoding="utf-8")
    assert _results([journey], log, tmp_path) == {"J96": [("S1", "pass")]}


# --- the run through the agent suite's runner ------------------------------------------------------------------------


def _bench(
    tmp_path: Path, behaviour: dict[str, Any], journey: Journey
) -> tuple[Workbench, AgentSetup, Judged, Path]:
    bin_folder, benchhand = fake_tools(tmp_path / "tools", behaviour)
    scratch = tmp_path / "round"
    scratch.mkdir()
    setup = AgentSetup(benchhand, scratch, harness_environ(bin_folder))
    root = scratch / "J97"
    paths = JourneyPaths(root, "lamp")
    paths.make()

    def prepare() -> None:
        paths.project.mkdir(parents=True)
        (paths.project / "benchhand.toml").write_text("a = 1\n", encoding="utf-8")

    task = journey_task([journey], paths.project)
    judged = Judged()
    bench = Workbench(
        paths, lambda: prepare() or None, suite_relay_argv(paths, setup), judging([journey], task, judged)
    )
    return bench, setup, judged, paths.root


ONE_CALL = _journey("J97", [_step("S1", _call("version.parts"))])


def test_an_agent_that_made_the_calls_through_the_relay_passes_the_journey(tmp_path: Path) -> None:
    bench, setup, judged, root = _bench(tmp_path, {"launch": ["inspect"]}, ONE_CALL)

    judgement = run_on(journey_task([ONE_CALL], bench.paths.project), PROFILES["claude"], bench, setup)

    assert judgement.status is RunStatus.passed
    outcome = _outcome(judged, root)
    assert (outcome.result, [(step.id, step.result) for step in outcome.steps]) == ("pass", [("S1", "pass")])
    assert [
        item["kind"] for item in json.loads(json.dumps([entry_ for entry_ in _lines(root / "relay.jsonl")]))
    ].count("call") == 1


def _outcome(judged: Judged, root: Path) -> Any:
    """``outcome_of`` for ``ONE_CALL`` with the run's relay log as it is on disk now."""
    return outcome_of(ONE_CALL, judged, root / "manifest.json", file_sha256(root / "relay.jsonl"))


def _lines(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_an_agent_that_only_says_it_finished_fails_the_journey(tmp_path: Path) -> None:
    """The scripted host ends with a success summary and makes no call: the words earn nothing."""
    bench, setup, judged, root = _bench(tmp_path, {"launch": []}, ONE_CALL)

    run_on(journey_task([ONE_CALL], bench.paths.project), PROFILES["claude"], bench, setup)

    outcome = _outcome(judged, root)
    assert outcome.result == "fail"
    assert [(step.id, step.result) for step in outcome.steps] == [("S1", "fail")]
    assert "the agent made no benchhand call" in outcome.problems


def test_a_call_made_with_a_host_tool_of_its_own_fails_the_journey_though_the_steps_pass(
    tmp_path: Path,
) -> None:
    bench, setup, judged, root = _bench(
        tmp_path, {"launch": ["inspect"], "write": "notes.txt", "tool_name": "Write"}, ONE_CALL
    )

    judgement = run_on(journey_task([ONE_CALL], bench.paths.project), PROFILES["claude"], bench, setup)

    assert judgement.status is RunStatus.failed
    outcome = _outcome(judged, root)
    assert outcome.result == "fail"
    assert any("FR-022" in problem for problem in outcome.problems)


def test_a_run_the_judge_never_saw_is_blocked_with_no_pass(tmp_path: Path) -> None:
    outcome = outcome_of(ONE_CALL, Judged(), tmp_path / "manifest.json", None)

    assert outcome.result == "blocked"
    assert outcome.problems


# --- the host and the command line -----------------------------------------------------------------------------------


def test_a_host_that_isnt_installed_or_has_no_credential_is_refused_with_why(tmp_path: Path) -> None:
    bin_folder, _ = fake_tools(tmp_path / "tools", {})
    environ = harness_environ(bin_folder)

    assert host_problem(PROFILES["claude"], environ) is None
    assert "isn't installed" in str(host_problem(PROFILES["pi"], {"PATH": str(bin_folder)}))
    without_key = {"PATH": str(bin_folder)}
    assert "no credential for the host claude: set ANTHROPIC_API_KEY or CLAUDE_CODE_OAUTH_TOKEN" in str(
        host_problem(PROFILES["claude"], without_key)
    )


def test_agent_mode_without_a_host_is_refused(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["run", "J03", "--mode", "agent"]) == 2
    assert "agent mode needs --host" in capsys.readouterr().err


def test_a_scripted_run_with_a_host_is_refused(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["run", "J03", "--host", "pi"]) == 2
    assert "belongs to --mode agent" in capsys.readouterr().err


def test_a_host_that_isnt_installed_refuses_the_run_before_anything_is_made(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("OPENAI_API_KEY", "x")

    assert main(["run", "J03", "--mode", "agent", "--host", "pi"]) == 2
    assert "the host pi isn't installed" in capsys.readouterr().err


def test_an_unknown_host_is_refused_by_the_parser() -> None:
    with pytest.raises(SystemExit) as stopped:
        main(["run", "J03", "--mode", "agent", "--host", "gemini"])

    assert stopped.value.code == 2


def _manifest(runs: Path, name: str, **fields: Any) -> set[Path]:
    folder = runs / "J03" / name
    folder.mkdir(parents=True)
    (folder / "manifest.json").write_text(json.dumps({"journey": "J03", **fields}), encoding="utf-8")
    return {folder / "manifest.json"}


def test_an_agent_run_counts_only_on_a_new_manifest_of_its_mode_that_says_pass(tmp_path: Path) -> None:
    scripted = _manifest(tmp_path, "a", mode="scripted", result="pass")
    assert "doesn't say that the agent run of J03 passed" in str(_completed("J03", set(), tmp_path, "agent"))
    assert _completed("J03", scripted, tmp_path, "agent") is not None
    _manifest(tmp_path, "b", mode="agent", result="fail")
    assert _completed("J03", scripted, tmp_path, "agent") is not None
    _manifest(tmp_path, "c", mode="agent", result="pass")
    assert _completed("J03", scripted, tmp_path, "agent") is None


def test_the_launch_names_the_host_and_the_checkouts_venv(tmp_path: Path) -> None:
    launch = AgentLaunch(PROFILES["pi"], {}, tmp_path)

    assert (launch.profile.name, launch.venv) == ("pi", tmp_path)


@pytest.mark.parametrize("status", [RunStatus.timeout, RunStatus.incomplete, RunStatus.blocked])
def test_steps_that_pass_are_no_pass_when_the_host_didnt_end_the_run_cleanly(
    tmp_path: Path, status: RunStatus
) -> None:
    """A run stopped at its budget, or one the safety checks couldn't observe, passed every step and still isn't a pass."""
    log = [_logged("version.parts")]
    judged = Judged(
        match_chain([ONE_CALL], log, _evidence(log, tmp_path)),
        RunJudgement(status, True, (), (), "the host stopped"),
    )

    outcome = outcome_of(ONE_CALL, judged, tmp_path / "manifest.json", None)

    assert [(step.id, step.result) for step in outcome.steps] == [("S1", "pass")]
    assert outcome.result != "pass"
    assert outcome.problems[0].startswith(f"the run is {status.value}")


# --- the review's false credits ---------------------------------------------------------------------------------------


def _real_call(journey_id: str, step_id: str, index: int = 0) -> dict[str, Any]:
    """A call of a shipped journey's steps.yaml, with the version of J04 bound as the run binds it."""
    journeys, _ = load_all()
    step = next(item for item in journeys[journey_id].steps["steps"] if item["id"] == step_id)
    return json.loads(json.dumps(step["calls"][index]).replace("${version}", "0.1.0"))


def _one_call_results(call: dict[str, Any], logged: dict[str, Any], tmp_path: Path) -> list[tuple[str, str]]:
    journey = _journey("J98", [_step("S1", call)])
    start = {"design/decisions/DR-001-print-the-head-in-petg.md": "c" * 64}
    return _results([journey], [logged], tmp_path, start)["J98"]


def _open(*, init: bool, adopt: bool, changed: dict[str, Any] | None = None) -> dict[str, Any]:
    """The relay's entry for a refused ``project.open`` with the old layout, as J03's S1 and S2 expect."""
    logged = _logged("project.open", "error", changed=changed, digests=("a" * 64, "a" * 64))
    logged["envelope"]["findings"] = [{"code": "project.old_layout", "message": "design"}]
    logged["request"] = {"init": init, "adopt_repository": adopt}
    return logged


def test_a_plain_open_is_no_credit_for_the_step_that_asks_for_init_and_adoption(tmp_path: Path) -> None:
    s1, s2 = _real_call("J03", "S1"), _real_call("J03", "S2")

    assert _one_call_results(s1, _open(init=False, adopt=False), tmp_path) == [("S1", "pass")]
    assert _one_call_results(s2, _open(init=True, adopt=True), tmp_path) == [("S1", "pass")]
    assert _one_call_results(s2, _open(init=False, adopt=False), tmp_path) == [("S1", "fail")]
    assert _one_call_results(s1, _open(init=True, adopt=True), tmp_path) == [("S1", "fail")]


def test_a_call_the_relay_logged_no_request_flags_for_is_no_credit(tmp_path: Path) -> None:
    logged = _open(init=True, adopt=True)
    del logged["request"]

    assert _one_call_results(_real_call("J03", "S2"), logged, tmp_path) == [("S1", "fail")]


def test_a_refused_open_that_changed_the_state_folder_is_no_credit(tmp_path: Path) -> None:
    trace = {".benchhand/journey-marker": [None, "b" * 64]}

    results = _one_call_results(
        _real_call("J03", "S2"), _open(init=True, adopt=True, changed=trace), tmp_path
    )

    assert results == [("S1", "fail")]


def _s2_checks(*extra: dict[str, Any]) -> dict[str, Any]:
    rows = [
        {"check": "assembly_lint", "status": "pass"},
        {"check": "assembly_operations", "status": "pass"},
        *({"check": "assembly_order", "subject": name, "status": "pass"} for name in J04_ORDER_PASSES),
        {
            "check": "assembly_order",
            "subject": "place_head",
            "status": "unknown",
            "reason": "order.undecided",
        },
        {"check": "references", "status": "unknown", "reason": "part.sourcing_unresolved"},
        *extra,
    ]
    return {"version": "0.1.0", "tag": "v0.1.0", "checks": rows}


J04_ORDER_PASSES = ("heat_set_base_bushing", "heat_set_head_bushing", "heat_set_socket_insert", "PRODUCT")
J04_PARTS = ("LMP-0001", "LMP-0003", "LMP-0004", "LMP-0008", "LMP-0009", "LMP-0010")
J04_PAIRS = (("base", "base-bushing"), ("head", "head-bushing"), ("head", "head-insert"))


def _mass(*, mass: bool = True) -> dict[str, Any]:
    return {
        "operation": "mass_props",
        "parts": [{"pn": pn, "volume_mm3": 10.0, **({"mass_g": 2.5} if mass else {})} for pn in J04_PARTS],
    }


def _pairs(overlap: float) -> dict[str, Any]:
    components = [{"volume_mm3": overlap}] if overlap else []
    return {
        "operation": "interference",
        "pairs": [{"a": a, "b": b, "overlap_mm3": overlap, "components": components} for a, b in J04_PAIRS],
    }


@pytest.mark.parametrize(
    ("step", "tool", "good", "bad"),
    [
        (
            "S2",
            "version.save",
            _s2_checks(),
            _s2_checks({"check": "assembly_order", "subject": "place_head", "status": "pass"}),
        ),
        ("S4", "model.mass_props", _mass(), _mass(mass=False)),
        ("S5", "model.interference", _pairs(4.0), _pairs(0.0)),
    ],
)
def test_j04_is_no_credit_for_a_reply_that_names_the_rows_but_not_their_outcomes(
    tmp_path: Path, step: str, tool: str, good: dict[str, Any], bad: dict[str, Any]
) -> None:
    call = _real_call("J04", step)

    assert _one_call_results(call, _logged(tool, payload=good), tmp_path) == [("S1", "pass")]
    assert _one_call_results(call, _logged(tool, payload=bad), tmp_path) == [("S1", "fail")]


@pytest.mark.parametrize(
    ("value", "met"),
    [
        ([{"m": 1.5}, {"m": 2}], True),
        ([], False),
        ([{"m": 0}], False),
        ([{"m": True}], False),
        ([{"m": "3"}], False),
        ([{"m": 1}, {"n": 1}], False),
        ({"m": 1}, False),
    ],
)
def test_every_positive_meets_only_a_non_empty_list_of_items_that_each_hold_a_number_above_zero(
    value: object, met: bool
) -> None:
    assert meets({"v": value}, {"pointer": "/v", "every_positive": ["m"]}) is met
