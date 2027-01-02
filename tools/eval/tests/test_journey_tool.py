# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The user journeys' lint and scripted runner (spec 017, US3, FR-019, FR-020; bead bhn-y884v): the lint keeps each
``journey.md`` and its ``steps.yaml`` in step, and the runner gives no step a pass it didn't earn. A fake client
stands in for the relay: it appends the ``call`` entry the relay would log, or none, to the run's log. The real
relay and server run only in ``task journeys`` (tests/test_journeys.py)."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import release_eval.journeys as journeys_module
import yaml
from release_eval.agent_log import append
from release_eval.journey_run import JourneyRun, RunFolder, StepResult, judge, run_journey, run_result
from release_eval.journeys import JOURNEYS_DIR, Journey, JourneyError, lint, load_journey, main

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
    run = JourneyRun(client, client.log, project)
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


# --- an ok envelope is never a pass; an oracle reads real evidence ----------------------------------------------------

J02 = "J02-lamp-change-after-release"
ZIP_SHA = "ab" * 32


def _oracle(folder: str, step: str, tool: str, nth: int = 0) -> list[dict[str, Any]]:
    """The oracle of the ``nth`` call of ``tool`` in step ``step`` of a committed journey."""
    steps = load_journey(JOURNEYS_DIR / folder).steps["steps"]
    (found,) = [step_ for step_ in steps if step_["id"] == step]
    return [call for call in found["calls"] if call["tool"] == tool][nth]["oracle"]


def _verified(**changes: Any) -> dict[str, Any]:
    """The envelope version.verify gives a sound release of 0.1.0, changed by ``changes``."""
    rows = ["manifest", "machines", "build", "reuse", "release_tag", "zip", "entries"]
    payload: dict[str, Any] = {
        "version": "0.1.0",
        "checks": [{"check": name, "verdict": "pass"} for name in rows],
        "findings": [],
        "untagged": [],
        "zip": {"name": "lamp-fdm-v0.1.0-abababab.zip", "present": True, "sha256": ZIP_SHA},
    }
    envelope = {"status": "ok", "verdict": "pass", "payload": payload, "findings": []}
    for name, value in changes.items():
        if name in payload:
            payload[name] = value
        else:
            envelope[name] = value
    return envelope


def _logged(envelope: dict[str, Any], tool: str = "version.verify") -> dict[str, Any]:
    return {"tool": tool, "status": envelope["status"], "envelope": envelope}


def _judge_verify(
    envelope: dict[str, Any], tmp_path: Path, folder: str = J01, step: str = "S12", nth: int = 0
) -> list[str]:
    oracle = _oracle(folder, step, "version.verify", nth)
    # the oracle's own text, with the bindings a run holds at that step
    text = json.dumps(oracle)
    for name in ("version", "retargeted"):
        text = text.replace(f"${{{name}}}", "0.1.0")
    for name in ("zip_sha256", "retargeted_zip_sha256"):
        text = text.replace(f"${{{name}}}", ZIP_SHA)
    return judge(json.loads(text), _logged(envelope), tmp_path, {})


def test_a_sound_verification_passes_the_verify_oracle(tmp_path: Path) -> None:
    assert _judge_verify(_verified(), tmp_path) == []


def _row(name: str, verdict: str) -> list[dict[str, str]]:
    rows = _verified()["payload"]["checks"]
    return [{**row, "verdict": verdict} if row["check"] == name else row for row in rows]


@pytest.mark.parametrize(
    "envelope",
    [
        _verified(checks=_row("zip", "fail"), verdict="fail"),  # a corrupted zip: ok envelope, failed row
        _verified(checks=_row("zip", "fail")),  # only the zip row failed: the verdict still says pass
        _verified(checks=_row("entries", "not_assessed")),
        _verified(checks=[row for row in _verified()["payload"]["checks"] if row["check"] != "release_tag"]),
        _verified(checks=_row("release_tag", "fail")),
        _verified(version="0.1.1"),
        _verified(zip={"name": "other.zip", "present": False, "sha256": ZIP_SHA}),
        _verified(zip={"name": "other.zip", "present": True, "sha256": "cd" * 32}),
        _verified(verdict="fail"),
    ],
    ids=[
        "corrupt-zip",
        "failed-zip-row",
        "unassessed-entries",
        "no-release-tag-row",
        "failed-tag",
        "version",
        "zip-absent",
        "zip-other",
        "verdict",
    ],
)
def test_an_ok_verification_with_a_failed_or_missing_row_fails_the_verify_oracle(
    tmp_path: Path, envelope: dict[str, Any]
) -> None:
    assert envelope["status"] == "ok"
    assert _judge_verify(envelope, tmp_path), envelope


@pytest.mark.parametrize("nth", [0, 1])
def test_each_j02_verify_oracle_needs_the_release_rows_and_the_composed_zip(tmp_path: Path, nth: int) -> None:
    def judged(envelope: dict[str, Any]) -> list[str]:
        return _judge_verify(envelope, tmp_path, J02, "S11", nth)

    assert judged(_verified()) == []
    for rows in (_row("release_tag", "fail"), _row("zip", "fail"), _row("entries", "not_assessed")):
        assert judged(_verified(checks=rows)), rows
    assert judged(_verified(zip={**_verified()["payload"]["zip"], "sha256": "cd" * 32}))


def test_an_event_oracle_with_no_condition_refuses_at_load(journeys: Path) -> None:
    _edit_steps(
        journeys / J01,
        lambda steps: steps["steps"][1]["calls"][0]["oracle"].__setitem__(0, {"event": {"where": []}}),
    )

    with pytest.raises(JourneyError, match="breaks the schema"):
        load_journey(journeys / J01, journeys)


def test_a_record_oracle_with_an_empty_where_refuses_at_load(journeys: Path) -> None:
    def change(steps: dict[str, Any]) -> None:
        steps["steps"][1]["calls"][0]["oracle"] = [{"record": {"glob": "benchhand.toml", "where": []}}]

    _edit_steps(journeys / J01, change)

    with pytest.raises(JourneyError, match="breaks the schema"):
        load_journey(journeys / J01, journeys)


ERRORED = {"tool": "flow.guide", "status": "error", "envelope": {"status": "error", "findings": []}}


@pytest.mark.parametrize(
    "oracle",
    [
        [{"event": {"where": []}}],
        [{"event": {}}],
        [{"record": {"glob": "benchhand.toml"}}],
        [{"unchanged": "benchhand.toml"}],
        [{"event": {"finding": {"code": "x"}}}],
    ],
    ids=["empty-where", "empty-event", "record-only", "unchanged-only", "no-status"],
)
def test_an_oracle_that_names_no_status_fails_a_tool_error(
    tmp_path: Path, oracle: list[dict[str, Any]]
) -> None:
    (tmp_path / "benchhand.toml").write_text("a = 1\n", encoding="utf-8")

    problems = judge(oracle, ERRORED, tmp_path, {"benchhand.toml": b"a = 1\n"})

    assert problems


def test_a_named_status_still_lets_an_expected_error_pass(tmp_path: Path) -> None:
    assert judge([{"event": {"status": "error"}}], ERRORED, tmp_path, {}) == []


def test_a_root_pointer_does_not_meet_a_record_that_doesnt_parse(tmp_path: Path) -> None:
    (tmp_path / "broken.toml").write_text("a = = 1\n", encoding="utf-8")
    (tmp_path / "empty.yaml").write_text("", encoding="utf-8")
    check = {"record": {"glob": "broken.toml", "where": [{"pointer": ""}]}}

    assert judge([check], LOGGED, tmp_path, {}) != []
    parsed_null = {"record": {"glob": "empty.yaml", "where": [{"pointer": "", "equals": None}]}}
    assert judge([parsed_null], LOGGED, tmp_path, {}) == []


# --- J02 proves its two stated expectations --------------------------------------------------------------------------


def _change(key: str, before: int, after: int) -> dict[str, Any]:
    return {"key": key, "before": before, "after": after}


def _diff(*changes: dict[str, Any]) -> dict[str, Any]:
    return {"status": "ok", "payload": {"bump": "patch", "changes": list(changes)}, "findings": []}


def test_the_diff_of_j02_holds_exactly_the_one_change(tmp_path: Path) -> None:
    oracle = _oracle(J02, "S3", "version.diff")
    one = _diff(_change("LMP-0001/radius", 80, 85))
    two = _diff(_change("LMP-0001/radius", 80, 85), _change("LMP-0002/radius", 40, 41))

    assert judge(oracle, _logged(one, "version.diff"), tmp_path, {}) == []
    assert judge(oracle, _logged(two, "version.diff"), tmp_path, {}) != []


def _prepared(waivable: list[dict[str, str]], failed: list[dict[str, str]] | None = None) -> dict[str, Any]:
    view = {"version": "0.1.1", "failed": failed or [], "waivable": waivable}
    return {"status": "ok", "payload": {"view": view, "view_sha256": "n" * 64}, "findings": []}


def test_the_waivable_row_of_j02_names_the_check_its_subject_and_its_status_together(tmp_path: Path) -> None:
    oracle = json.loads(
        json.dumps(_oracle(J02, "S7", "release.prepare"))
        .replace("${changed}", "0.1.1")
        .replace("${view_sha256}", "o" * 64)
    )
    row = {"check": "mass_target", "subject": "LMP-0001", "status": "unknown"}
    same = _prepared([row])
    split = _prepared(
        [{**row, "subject": "LMP-0009"}, {"check": "other", "subject": "LMP-0001", "status": "unknown"}]
    )
    failed = _prepared([row], [{"check": "mass_target", "subject": "LMP-0001", "status": "fail"}])

    assert judge(oracle, _logged(same, "release.prepare"), tmp_path, {}) == []
    assert judge(oracle, _logged(split, "release.prepare"), tmp_path, {}) != []
    assert judge(oracle, _logged(failed, "release.prepare"), tmp_path, {}) != []


# --- the lint reads both files of a journey ---------------------------------------------------------------------------


def test_the_lint_catches_a_steps_file_whose_journey_md_is_gone(journeys: Path) -> None:
    (journeys / J02 / "journey.md").unlink()

    problems = lint(journeys)

    assert any(f"{J02}: no journey.md beside steps.yaml" in problem for problem in problems), problems


def test_the_lint_catches_a_journey_md_whose_steps_file_is_gone(journeys: Path) -> None:
    (journeys / J02 / "steps.yaml").unlink()

    assert any("no steps.yaml beside journey.md" in problem for problem in lint(journeys))


# --- a job that can't be polled is no job that finished ---------------------------------------------------------------


def _poll_run(tmp_path: Path, replies: list[dict[str, Any]]) -> list[tuple[str, str, list[str]]]:
    class Polled(FakeClient):
        def call(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
            self.made.append((tool, arguments))
            envelope = replies.pop(0) if tool == "jobs.status" else self.replies[tool]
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

    client = Polled(tmp_path / "relay.jsonl", _ok("jobs.result", job={"status": "succeeded"}))
    result = {
        "tool": "jobs.result",
        "arguments": {"job_id": "J"},
        "wait_job": 5,
        "oracle": [{"event": {"status": "ok"}}],
    }
    return _run(tmp_path, client, [{"id": "S1", "calls": [result]}])


def _state(state: str) -> dict[str, Any]:
    return {"status": "ok", "payload": {"status": state}, "findings": []}


def test_a_job_poll_that_errors_fails_the_wait_even_when_the_result_is_ok(tmp_path: Path) -> None:
    errored = {"status": "error", "findings": [{"code": "jobs.not_found"}]}

    ((_, result, problems),) = _poll_run(tmp_path, [errored])

    assert result == "fail"
    assert "jobs.status of J is error" in problems[0]


def test_a_job_poll_with_no_state_or_an_unknown_one_fails_the_wait(tmp_path: Path) -> None:
    (tmp_path / "other").mkdir()

    assert _poll_run(tmp_path, [{"status": "ok", "payload": {}, "findings": []}])[0][1] == "fail"
    assert _poll_run(tmp_path / "other", [_state("vanished")])[0][1] == "fail"


def test_a_job_poll_that_reads_a_final_state_lets_the_result_judge(tmp_path: Path) -> None:
    assert _poll_run(tmp_path, [_state("succeeded")]) == [("S1", "pass", [])]


# --- a server that dies after its last reply is no pass ---------------------------------------------------------------


def _relay(tmp_path: Path, *extra: str) -> subprocess.CompletedProcess[bytes]:
    log, project, raw, env = (
        tmp_path / "log.jsonl",
        tmp_path / "project",
        tmp_path / "raw",
        tmp_path / "env.json",
    )
    project.mkdir()
    raw.mkdir()
    env.write_text("{}", encoding="utf-8")
    server = [sys.executable, "-c", "import sys; sys.stdin.read(); sys.exit(3)"]
    return subprocess.run(  # noqa: S603 - the harness's own relay over a stub server
        [sys.executable, "-m", "release_eval.agent_relay", "--log", str(log), "--project", str(project),
         "--raw", str(raw), "--server-env", str(env), *extra, "--", *server],
        input=b"", capture_output=True, timeout=60, check=False,
        env={"PYTHONPATH": str(Path(__file__).resolve().parents[1]), "PATH": "/usr/bin:/bin"},
    )  # fmt: skip


def test_a_relay_propagates_a_server_that_exited_nonzero_only_when_asked(tmp_path: Path) -> None:
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()

    plain = _relay(tmp_path / "a")
    asked = _relay(tmp_path / "b", "--propagate-exit")

    assert plain.returncode == 0, plain.stderr
    assert asked.returncode == 1, asked.stderr


def test_a_client_that_fails_to_close_fails_the_run_with_a_problem(tmp_path: Path) -> None:
    class Dies(FakeClient):
        def close(self) -> None:
            raise AssertionError("exit status 3")

    client = Dies(tmp_path / "relay.jsonl", {})
    run = JourneyRun(client, client.log, tmp_path)

    run.stop()

    assert run.problems == ["the relay didn't stop cleanly: exit status 3"]
    assert run_result([StepResult("S1", "pass")], ["S1"], run.problems) == "fail"


# --- task journeys never exits 0 without a completed run --------------------------------------------------------------


class _Pytest:
    """Stands in for the pytest child: records its command and environment, exits ``status``, and writes the manifest
    ``manifest`` gives of the run folder, when it does."""

    def __init__(self, runs: Path, status: int = 0, manifest: dict[str, Any] | None = None) -> None:
        self.runs, self.status, self.manifest, self.seen = runs, status, manifest, []

    def __call__(self, command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        self.seen.append((command, kwargs["env"]))
        if self.manifest is not None:
            folder = self.runs / "J01" / "2026-01-01T00-00-00Z-aaaaaa"
            folder.mkdir(parents=True)
            (folder / "manifest.json").write_text(json.dumps(self.manifest), encoding="utf-8")
        return subprocess.CompletedProcess(command, self.status)


def _journeys_run(monkeypatch: pytest.MonkeyPatch, child: _Pytest) -> int:
    monkeypatch.setattr(journeys_module.subprocess, "run", child)
    return journeys_module._run("J01", "scripted", child.runs)  # noqa: SLF001


def test_a_pytest_that_exits_zero_without_a_run_is_no_pass(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("PYTEST_ADDOPTS", "--collect-only")
    child = _Pytest(tmp_path)

    assert _journeys_run(monkeypatch, child) == 1
    assert "no run of J01 wrote a manifest" in capsys.readouterr().err
    assert "PYTEST_ADDOPTS" not in child.seen[0][1]
    assert child.seen[0][1]["BENCHHAND_JOURNEY"] == "J01"


def test_a_run_whose_manifest_isnt_a_pass_is_no_pass(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    assert _journeys_run(monkeypatch, _Pytest(tmp_path, manifest={"journey": "J01", "result": "fail"})) == 1


def test_a_run_that_wrote_a_passing_manifest_exits_zero(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    assert (
        _journeys_run(
            monkeypatch, _Pytest(tmp_path, manifest={"journey": "J01", "mode": "scripted", "result": "pass"})
        )
        == 0
    )


def test_pytests_own_failure_is_passed_on(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    assert _journeys_run(monkeypatch, _Pytest(tmp_path, status=1)) == 1


def test_no_pytest_argument_passes_through_the_command_line(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ran = []
    monkeypatch.setattr(journeys_module.subprocess, "run", lambda *args, **kwargs: ran.append(args))

    with pytest.raises(SystemExit) as stopped:
        main(["run", "J01", "--", "--collect-only"])

    assert stopped.value.code == 2
    assert ran == []
    assert "unrecognized arguments: --collect-only" in capsys.readouterr().err


def _never_started(argv: list[str], folder: RunFolder) -> FakeClient:
    raise AssertionError("a cyclic chain starts no run")


def test_a_journey_chain_that_comes_back_on_itself_is_refused_before_it_runs(tmp_path: Path) -> None:
    loaded = {name: load_journey(JOURNEYS_DIR / folder) for name, folder in (("J01", J01), ("J02", J02))}
    cyclic = Journey(
        "J01", loaded["J01"].folder, "1", loaded["J01"].step_ids, {**loaded["J01"].steps, "after": "J02"}
    )

    with pytest.raises(JourneyError, match="comes back"):
        run_journey(cyclic, {"J01": cyclic, "J02": loaded["J02"]}, _never_started, tmp_path, tmp_path)


def test_a_calls_oracle_may_use_what_the_call_binds(tmp_path: Path) -> None:
    client = FakeClient(tmp_path / "relay.jsonl", _ok("release.compose", zip="exports/a.zip"))
    (tmp_path / "project" / "exports").mkdir(parents=True)
    (tmp_path / "project" / "exports" / "a.zip").write_bytes(b"zip")
    compose = {
        "tool": "release.compose",
        "arguments": {},
        "bind": {"zip": "/payload/zip"},
        "oracle": [{"event": {"status": "ok"}}, {"record": {"glob": "${zip}"}}],
    }

    assert _run(tmp_path, client, [{"id": "S1", "calls": [compose]}]) == [("S1", "pass", [])]
    (tmp_path / "project" / "exports" / "a.zip").unlink()
    again = FakeClient(tmp_path / "again.jsonl", _ok("release.compose", zip="exports/a.zip"))
    assert _run(tmp_path, again, [{"id": "S1", "calls": [compose]}])[0][1] == "fail"
