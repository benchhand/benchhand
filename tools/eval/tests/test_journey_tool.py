# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The user journeys' lint and scripted runner (spec 017, US3, FR-019, FR-020; bead bhn-y884v): the lint keeps each
``journey.md`` and its ``steps.yaml`` in step, and the runner gives no step a pass it didn't earn. A fake client
stands in for the relay: it appends the ``call`` entry the relay would log, or none, to the run's log. The real
relay and server run only in ``task journeys`` (tests/test_journeys.py)."""

from __future__ import annotations

import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml
from release_eval.agent_log import append
from release_eval.journey_run import JourneyRun, StepResult, judge, run_result
from release_eval.journeys import JOURNEYS_DIR, Journey, lint, load_journey, main

J01 = "J01-lamp-release"


@pytest.fixture
def journeys(tmp_path: Path) -> Path:
    """A copy of the committed journeys directory, to break."""
    copy = tmp_path / "journeys"
    shutil.copytree(JOURNEYS_DIR, copy)
    return copy


def _edit_steps(folder: Path, change: Callable[[dict[str, Any]], None]) -> None:
    path = folder / "steps.yaml"
    steps = yaml.safe_load(path.read_text(encoding="utf-8"))
    change(steps)
    path.write_text(yaml.safe_dump(steps, sort_keys=False), encoding="utf-8")


def test_the_committed_journeys_lint_clean() -> None:
    assert lint() == []


def _rename_s3(steps: dict[str, Any]) -> None:
    steps["steps"][2]["id"] = "S3a"


def _drop_s3(steps: dict[str, Any]) -> None:
    del steps["steps"][2]


def _swap_s2_s3(steps: dict[str, Any]) -> None:
    steps["steps"][1], steps["steps"][2] = steps["steps"][2], steps["steps"][1]


def _unknown_tool(steps: dict[str, Any]) -> None:
    steps["steps"][0]["calls"][0]["tool"] = "project.opens"


def _no_oracle(steps: dict[str, Any]) -> None:
    steps["steps"][0]["calls"][0]["oracle"] = []


def _no_fixture(steps: dict[str, Any]) -> None:
    steps["project"] = "lamp-gone"


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        (_rename_s3, "step S3a isn't a step of journey.md"),
        (_drop_s3, "no calls for journey.md step S3"),
        (_swap_s2_s3, "in another order"),
        (_unknown_tool, "project.opens is no registered tool"),
        (_no_oracle, "breaks the schema"),
        (_no_fixture, "project lamp-gone is no folder of tests/fixtures/"),
    ],
)
def test_the_lint_catches_a_steps_file_out_of_step(
    journeys: Path, change: Callable[[dict[str, Any]], None], expected: str
) -> None:
    _edit_steps(journeys / J01, change)

    assert any(expected in problem for problem in lint(journeys)), lint(journeys)


def test_the_lint_catches_a_journey_step_heading_renamed_without_its_steps(journeys: Path) -> None:
    path = journeys / J01 / "journey.md"
    path.write_text(path.read_text(encoding="utf-8").replace("{#S3}", "{#S3b}"), encoding="utf-8")

    problems = lint(journeys)

    assert any("heading id S3 != anchor S3b" in problem for problem in problems), problems


def test_the_lint_catches_an_after_cycle(journeys: Path) -> None:
    _edit_steps(journeys / J01, lambda steps: steps.update(after="J02"))

    assert any("after comes back" in problem for problem in lint(journeys))


def test_a_lint_over_no_journey_never_passes(tmp_path: Path) -> None:
    empty = tmp_path / "journeys"
    empty.mkdir()
    for name in ("journeys.py", "steps.schema.json", "FORMAT.md"):
        shutil.copyfile(JOURNEYS_DIR / name, empty / name)

    assert lint(empty) == ["journeys/ holds no journey"]


def test_agent_mode_is_refused(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["run", "J01", "--mode", "agent"]) == 2
    assert "agent mode isn't built yet" in capsys.readouterr().err


# --- the runner, against a fake relay -----------------------------------------------------------------------------


class FakeClient:
    """Logs each call as the relay would, with the envelope ``replies`` gives the tool, unless ``unlogged`` names it."""

    def __init__(
        self, log: Path, replies: dict[str, dict[str, Any]], unlogged: frozenset[str] = frozenset()
    ) -> None:
        self.log, self.replies, self.unlogged = log, replies, unlogged
        self.made: list[tuple[str, dict[str, Any]]] = []
        append(log, "relay_start", relay="fake")

    def call(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        self.made.append((tool, arguments))
        envelope = self.replies[tool]
        if tool not in self.unlogged:
            append(
                self.log,
                "call",
                tool=tool,
                status=envelope["status"],
                envelope=envelope,
                before="a",
                after="b",
            )
        return envelope

    def close(self) -> None:
        pass

    def kill(self) -> None:
        pass


def _journey(tmp_path: Path, steps: list[dict[str, Any]]) -> Journey:
    return Journey(
        "J9", tmp_path, "1", tuple(step["id"] for step in steps), {"journey": "J9", "steps": steps}
    )


def _ok(tool: str, **payload: Any) -> dict[str, Any]:
    return {tool: {"status": "ok", "payload": payload, "findings": []}}


def _run(tmp_path: Path, client: FakeClient, steps: list[dict[str, Any]]) -> list[tuple[str, str, list[str]]]:
    project = tmp_path / "project"
    project.mkdir(exist_ok=True)
    run = JourneyRun(lambda: client, client.log, project)
    return [(step.id, step.result, step.problems) for step in run.run_steps(_journey(tmp_path, steps))]


GUIDE = {"tool": "flow.guide", "arguments": {}, "oracle": [{"event": {"status": "ok"}}]}


def test_a_call_the_relay_never_logged_fails_its_step_and_blocks_the_rest(tmp_path: Path) -> None:
    client = FakeClient(
        tmp_path / "relay.jsonl", _ok("flow.guide") | _ok("version.list"), frozenset({"flow.guide"})
    )
    listed = {"tool": "version.list", "arguments": {}, "oracle": [{"event": {"status": "ok"}}]}

    results = _run(tmp_path, client, [{"id": "S1", "calls": [GUIDE]}, {"id": "S2", "calls": [listed]}])

    assert [(step, result) for step, result, _ in results] == [("S1", "fail"), ("S2", "blocked")]
    assert results[0][2] == ["the relay logged 0 calls after the client made 1"]
    assert [tool for tool, _ in client.made] == ["flow.guide"]


def test_bindings_carry_a_value_to_a_later_call_and_its_oracle(tmp_path: Path) -> None:
    replies = _ok("version.save", version="0.1.0") | _ok("version.verify", version="0.1.0")
    client = FakeClient(tmp_path / "relay.jsonl", replies)
    save = {
        "tool": "version.save",
        "arguments": {"op_id": "${ulid}"},
        "bind": {"version": "/payload/version"},
        "oracle": [{"event": {"status": "ok"}}],
    }
    verify = {
        "tool": "version.verify",
        "arguments": {"version": "${version}", "folder": "${project}"},
        "oracle": [{"event": {"where": [{"pointer": "/payload/version", "equals": "${version}"}]}}],
    }

    results = _run(tmp_path, client, [{"id": "S1", "calls": [save, verify]}])

    assert results == [("S1", "pass", [])]
    assert client.made[1][1] == {"version": "0.1.0", "folder": str(tmp_path / "project")}
    assert len(client.made[0][1]["op_id"]) == 26


def test_a_binding_nothing_bound_fails_the_call_before_it_is_made(tmp_path: Path) -> None:
    client = FakeClient(tmp_path / "relay.jsonl", _ok("version.verify"))
    verify = {
        "tool": "version.verify",
        "arguments": {"version": "${version}"},
        "oracle": [{"event": {"status": "ok"}}],
    }

    assert _run(tmp_path, client, [{"id": "S1", "calls": [verify]}]) == [
        ("S1", "fail", ["nothing bound ${version}"])
    ]
    assert client.made == []


def test_a_bind_pointer_the_envelope_lacks_fails_the_call(tmp_path: Path) -> None:
    client = FakeClient(tmp_path / "relay.jsonl", _ok("version.save"))
    save = {
        "tool": "version.save",
        "arguments": {},
        "bind": {"v": "/payload/version"},
        "oracle": [{"event": {"status": "ok"}}],
    }

    assert _run(tmp_path, client, [{"id": "S1", "calls": [save]}]) == [
        ("S1", "fail", ["version.save: nothing at /payload/version to bind v"])
    ]


LOGGED = {
    "tool": "flow.guide",
    "status": "ok",
    "envelope": {"status": "ok", "payload": {"stage": "ground"}, "findings": []},
}


@pytest.mark.parametrize(
    ("check", "expected"),
    [
        ({"record": {"glob": "parts/*/part.toml"}}, "no project file parts/*/part.toml meets []"),
        ({"record": {"glob": "../outside.toml"}}, "no project file ../outside.toml meets []"),
        ({"unchanged": "benchhand.toml"}, "benchhand.toml wasn't a file before the call"),
        ({"event": {"where": [{"pointer": "/payload/version"}]}}, "it holds nothing"),
        ({"event": {"finding": {"code": "flow.no_transition"}}}, "gave no finding"),
        ({"event": {"status": "refused"}}, "flow.guide is ok, not refused"),
    ],
)
def test_an_oracle_that_reads_nothing_fails(tmp_path: Path, check: dict[str, Any], expected: str) -> None:
    project = tmp_path / "project"
    project.mkdir()
    (tmp_path / "outside.toml").write_text("a = 1\n", encoding="utf-8")

    (problem,) = judge([check], LOGGED, project, {"benchhand.toml": None})

    assert expected in problem


def test_an_event_oracle_fails_without_a_logged_envelope(tmp_path: Path) -> None:
    assert judge(
        [{"event": {"status": "error"}}], {"tool": "x.y", "status": "error", "envelope": None}, tmp_path, {}
    ) == ["the relay logged no envelope for x.y"]


def test_a_record_oracle_reads_toml(tmp_path: Path) -> None:
    (tmp_path / "benchhand.toml").write_text('[flow]\nstage = "release"\n', encoding="utf-8")
    check = {"record": {"glob": "benchhand.toml", "where": [{"pointer": "/flow/stage", "equals": "release"}]}}

    assert judge([check], LOGGED, tmp_path, {}) == []


def test_a_journey_whose_steps_file_misses_a_step_never_passes() -> None:
    passed = [StepResult("S1", "pass")]

    assert run_result(passed, ["S1", "S2"], []) == "fail"
    assert run_result(passed, [], []) == "fail"
    assert run_result(passed, ["S1"], ["the relay logged 3 calls; the client made 4"]) == "fail"
    assert run_result(passed, ["S1"], []) == "pass"


def test_the_committed_steps_files_load() -> None:
    for name in (J01, "J02-lamp-change-after-release"):
        journey = load_journey(JOURNEYS_DIR / name)
        assert [step["id"] for step in journey.steps["steps"]] == list(journey.step_ids)
