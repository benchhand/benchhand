# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand jobs watch JOB_ID`` (bead bhn-ttpum).

Each test runs ``main()``, the production path, and reads the ``jobs/watch`` lines it prints on stdout. The build test
starts a real ``model.build`` on a server (``benchhand mcp``'s edge), and the watch follows it through the project's
jobs journal, as an agent's background ``benchhand jobs watch <id> &`` does."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest
from benchhand.cli import jobs_watch, main
from benchhand.cli.edge import Host
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction, EnvelopeStatus, Verdict
from benchhand_contracts.models.jobs.job_schema import JobStatus
from benchhand_contracts.models.jobs.watch_schema import JobWatchLine
from benchhand_core.envelope import ResultParts, build
from benchhand_core.kernel.stage_times import BUILD_STAGES
from benchhand_core.record.finding import error
from test_cli_debug_call import machine  # noqa: F401 - a fixture
from test_server_build import (  # noqa: F401 - `_locked`, `served` and `world` are fixtures
    Served,
    World,
    _initialised,
    _locked,
    _no_freecad,
    _save,
    _serve,
    served,
    world,
)

JOB = "01KDG0A1B2C3D4E5F6G7H8J9K0"


def _watch(args: list[str], capsys: pytest.CaptureFixture[str]) -> tuple[int, list[dict[str, Any]]]:
    """Run ``benchhand jobs watch`` with ``args``: its exit code and its stdout lines, each checked against
    ``jobs/watch``."""
    code = 0
    try:
        main(["jobs", "watch", *args])
    except SystemExit as leave:
        code = leave.code if isinstance(leave.code, int) else 1
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    for line in lines:
        JobWatchLine.model_validate(line)
    return code, lines


def _types(lines: list[dict[str, Any]]) -> list[str]:
    return [line["type"] for line in lines]


def test_a_build_the_server_runs_is_followed_to_its_end_and_a_finished_one_is_read_at_once(
    world: World,  # noqa: F811 - the imported fixture
    served: list[Served],  # noqa: F811 - the imported fixture
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    _locked: None,  # noqa: PT019, F811 - the imported fixture
) -> None:
    """A build the server started is followed through the journal: its statuses, each top-level stage as the log
    records it with the build's progress, and ``job.ended`` last with outcome ``pass`` and exit 0. A second watch of
    the ended job prints the same end at once, with no pause.

    Over 1 s: a real build through a provider process, as long as the server build test it shares its setup with, so
    it runs in the heavy tier (``tests/heavy-tests.txt``); the cheaper tests below guard the end and the log on every
    pull request."""
    _initialised(world, served)
    server = _serve(world, world.lamp, served)
    assert server.call("project.open", {})["status"] == "ok"
    version = _save(server)
    started = server.call("model.build", {"version": version})
    assert started["status"] == "pending", started
    job_id = started["job"]["jobId"]
    made = world.host(world.lamp)
    monkeypatch.setattr(Host, "current", classmethod(lambda _cls: made))

    code, lines = _watch([job_id], capsys)

    assert (code, lines[-1]["outcome"], lines[-1]["status"]) == (0, "pass", "succeeded")
    assert _types(lines).count("job.ended") == 1
    statuses = [line["status"] for line in lines if line["type"] == "job.status"]
    assert statuses[-1] == "succeeded"
    assert len(statuses) == len(set(statuses))
    started_stages = [
        line["stage"] for line in lines if line["type"] == "job.stage" and line["state"] == "started"
    ]
    assert {"parts", "checks"} <= set(started_stages)
    progress = [line["progress"] for line in lines if line["type"] == "job.progress"]
    assert [each["message"] for each in progress] == [
        f"{stage} running" for stage in started_stages if stage in BUILD_STAGES
    ]
    assert progress[0]["fraction"] == 0.0

    pauses: list[float] = []
    monkeypatch.setattr(jobs_watch, "_pause", pauses.append)
    again, replayed = _watch([job_id], capsys)
    assert (again, replayed[-1], pauses) == (0, lines[-1], [])
    assert [line for line in replayed if line["type"] == "job.stage"] == [
        line for line in lines if line["type"] == "job.stage"
    ]


def test_an_unknown_job_ends_with_its_finding_and_exit_5(
    world: World,  # noqa: F811 - the imported fixture
    served: list[Served],  # noqa: F811 - the imported fixture
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An id the journal doesn't hold is ``jobs.status``'s own finding, then ``job.ended`` with outcome ``error``."""
    _initialised(world, served)
    made = world.host(world.lamp)
    monkeypatch.setattr(Host, "current", classmethod(lambda _cls: made))

    code, lines = _watch([JOB], capsys)

    assert code == 5
    assert [(line["type"], line.get("finding", {}).get("code")) for line in lines] == [
        ("job.finding", "jobs.unknown_job"),
        ("job.ended", None),
    ]
    assert (lines[-1]["outcome"], lines[-1]["status"]) == ("error", None)


def test_outside_a_project_the_watch_ends_with_project_required_and_exit_5(
    machine: Path,  # noqa: F811 - the imported fixture
    capsys: pytest.CaptureFixture[str],
) -> None:
    code, lines = _watch([JOB], capsys)
    assert code == 5
    assert lines[0]["finding"]["code"] == "cli.project_required"
    assert lines[-1]["outcome"] == "error"


@pytest.mark.parametrize(
    ("status", "envelope_status", "verdict", "outcome", "exit_code"),
    [
        (JobStatus.succeeded, EnvelopeStatus.ok, None, "pass", 0),
        (JobStatus.succeeded, EnvelopeStatus.ok, Verdict.pass_, "pass", 0),
        (JobStatus.succeeded, EnvelopeStatus.ok, Verdict.fail, "fail", 1),
        (JobStatus.succeeded, EnvelopeStatus.ok, Verdict.unknown, "unknown", 3),
        (JobStatus.succeeded, EnvelopeStatus.ok, Verdict.not_assessed, "unknown", 3),
        (JobStatus.cancelled, EnvelopeStatus.error, None, "cancelled", 4),
        (JobStatus.failed, EnvelopeStatus.error, None, "error", 5),
        (JobStatus.interrupted, EnvelopeStatus.refused, None, "error", 5),
        (JobStatus.succeeded, EnvelopeStatus.error, None, "error", 5),
    ],
)
def test_the_exit_code_is_the_outcome_of_the_jobs_end(  # noqa: PLR0913 - the table's columns
    status: JobStatus,
    envelope_status: EnvelopeStatus,
    verdict: Verdict | None,
    outcome: str,
    exit_code: int,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The documented table: the job's last status and its final result's verdict give the outcome and the exit."""
    watch = jobs_watch.Watch(None, JOB)  # type: ignore[arg-type] - the end reads no edge
    watch._status = status  # noqa: SLF001 - the status the watch last read
    failed = (
        []
        if envelope_status is EnvelopeStatus.ok
        else [error("jobs.x", "jobs.result", "it ended", subject="x")]
    )
    refused = envelope_status is EnvelopeStatus.refused
    again = [EnvelopeNextAction(tool="model.build", arguments={}, reason="run it again", needs_user=False)]
    ended = build(
        ResultParts(
            status=envelope_status,
            findings=failed,
            check=None if verdict is None else [verdict],
            reason="it was interrupted" if refused else None,
            next_actions=again if refused else [],
        )
    )

    assert watch._end(ended) == exit_code  # noqa: SLF001 - the end of the watch alone
    last = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert (last["outcome"], last["exit_code"], last["status"]) == (outcome, exit_code, status.value)
    assert [action["tool"] for action in last["next_actions"]] == (["model.build"] if refused else [])


def _log(folder: Path, text: bytes) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{JOB}.log"
    with path.open("ab") as file:
        file.write(text)
    return path


def test_the_log_is_read_line_by_line_across_reads_and_other_lines_are_skipped(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A stage line split over two reads is printed once whole; a line that isn't a stage line, or is past the line
    bound, is skipped."""
    logs = tmp_path / "logs"
    tail = jobs_watch.StageTail(logs, JOB)
    path = _log(
        logs, b"2027-01-02T10:00:00.000Z stage parts start\nbenchhand: kernel.x: no\n2027-01-02T10:00:01.5"
    )
    assert tail.read(str(path))
    _log(logs, b"00Z stage part WB-0001 end 1.250 s\n" + b"x" * (jobs_watch.LINE_MAX_BYTES + 1))
    tail.read(str(path))
    _log(logs, b"\n2027-01-02T10:00:02.000Z stage parts end 2.000 s\n")
    tail.read(str(path))

    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [(line["type"], line.get("stage"), line.get("detail"), line.get("seconds")) for line in lines] == [
        ("job.stage", "parts", None, None),
        ("job.progress", None, None, None),
        ("job.stage", "part", "WB-0001", 1.25),
        ("job.stage", "parts", None, 2.0),
    ]


def test_a_log_outside_the_logs_folder_or_behind_a_link_is_not_read(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    logs = tmp_path / "logs"
    outside = _log(tmp_path / "elsewhere", b"2027-01-02T10:00:00.000Z stage parts start\n")
    logs.mkdir()
    link = logs / f"{JOB}.log"
    os.symlink(outside, link)
    tail = jobs_watch.StageTail(logs, JOB)

    assert not tail.read(str(outside))
    assert not tail.read(str(link))
    assert capsys.readouterr().out == ""


def test_an_ended_jobs_log_is_read_to_its_end_past_one_reads_bound(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Once the job ended, the rest of its log is read whole, however many of a pause's reads it takes."""
    monkeypatch.setattr(jobs_watch, "LOG_CHUNK_BYTES", 64)
    logs = tmp_path / "logs"
    stages = [f"2027-01-02T10:00:0{n}.000Z stage part P-{n} end 1.000 s\n" for n in range(8)]
    path = _log(logs, "".join(stages).encode())

    jobs_watch.StageTail(logs, JOB).drain(str(path))

    printed = [json.loads(line)["detail"] for line in capsys.readouterr().out.splitlines()]
    assert printed == [f"P-{n}" for n in range(8)]
