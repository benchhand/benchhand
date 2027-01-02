# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand jobs watch JOB_ID`` (bead bhn-ttpum).

Each test runs ``main()``, the production path, and reads the ``jobs/watch`` lines it prints on stdout, or runs the
command as its own process where a signal is sent. The build test starts a real ``model.build`` on a server
(``benchhand mcp``'s edge), and the watch follows it through the project's jobs journal, as an agent's background
``benchhand jobs watch <id> &`` does. The other jobs are seeded through the journal's own writer, with their log and
kept result, as a server that ran them leaves them."""

from __future__ import annotations

import hashlib
import json
import os
import signal
import socket
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from benchhand.cli import jobs_watch, main
from benchhand.cli.edge import Host
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.jobs.job_schema import JobJournalEntry
from benchhand_contracts.models.jobs.watch_schema import JobWatchLine
from benchhand_core.envelope import ResultParts, build
from benchhand_core.jobs.database import JobsDatabaseFile
from benchhand_core.jobs.identity import process_identity
from benchhand_core.jobs.journal import JobJournal
from benchhand_core.kernel.stage_times import BUILD_STAGES
from benchhand_core.record.finding import error
from benchhand_core.tools import jobs_tools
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
OTHER = "01KDG0A1B2C3D4E5F6G7H8J9K1"
STAGE = b"2027-01-02T10:00:00.000Z stage parts start\n"
PASS_ROW = {"check": "outputs_present", "subject": "LMP-0001", "status": "pass"}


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


def _ended(lines: list[dict[str, Any]]) -> tuple[str, int, str | None, str | None]:
    last = lines[-1]
    assert _types(lines).count("job.ended") == 1 and last["type"] == "job.ended", lines
    return last["outcome"], last["exit_code"], last["status"], last["verdict"]


def test_a_build_the_server_runs_is_followed_to_its_end_and_its_unassessed_checks_are_no_pass(
    world: World,  # noqa: F811 - the imported fixture
    served: list[Served],  # noqa: F811 - the imported fixture
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    _locked: None,  # noqa: PT019, F811 - the imported fixture
) -> None:
    """A build the server started is followed through the journal: its statuses, each top-level stage as the log
    records it with the build's progress, and ``job.ended`` last. The job ``succeeded`` and its kept result is ``ok``,
    but the fixture kernel's checks leave most results unknown (readback, mass, interference and more), so the
    credited verdict is ``not_assessed`` and the watch ends ``unknown``, exit 3 (PR #1866 review r1, P1: at 59a1259eb
    it was ``pass``, exit 0). A second watch of the ended job prints the same end at once, with no pause.

    Over 1 s: a real build through a provider process, as long as the server build test it shares its setup with, so
    it runs in the heavy tier (``tests/heavy-tests.txt``); the cheaper tests below guard each verdict on every pull
    request."""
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

    assert (code, *_ended(lines)) == (3, "unknown", 3, "succeeded", "not_assessed"), lines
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
    assert (again, replayed[-1], pauses) == (3, lines[-1], [])
    assert [line for line in replayed if line["type"] == "job.stage"] == [
        line for line in lines if line["type"] == "job.stage"
    ]


@pytest.fixture
def project(
    world: World,  # noqa: F811 - the imported fixture
    served: list[Served],  # noqa: F811 - the imported fixture
    monkeypatch: pytest.MonkeyPatch,
) -> Path:
    """The lamp-fdm project, initialised, with ``main()`` run in it."""
    _initialised(world, served)
    made = world.host(world.lamp)
    monkeypatch.setattr(Host, "current", classmethod(lambda _cls: made))
    return world.lamp


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")[:-4] + "Z"


def _kept(status: EnvelopeStatus) -> dict[str, Any]:
    """A kept result of ``status``, with no verdict: an error one with its finding."""
    findings = [] if status is EnvelopeStatus.ok else [error("jobs.x", "x", "it ended", subject="x")]
    envelope = build(ResultParts(status=status, payload={}, findings=findings))
    return envelope.model_dump(mode="json", by_alias=True, exclude_none=True)


def _seed(  # noqa: PLR0913 - the row's fields, each keyword-only
    root: Path,
    status: str,
    *,
    kind: str = "model/build",
    kept: dict[str, Any] | None = None,
    job_id: str = JOB,
    at: str | None = None,
    owner: dict[str, Any] | None = None,
) -> None:
    """A job ``job_id`` of ``kind`` in ``status``, committed through the journal's own writer with its log, its
    default output and, once it ended, its kept result ``kept``, each of its times ``at`` (default now). Its owner is
    ``owner``, by default this process, so a running job's owner runs."""
    logs = root / ".benchhand" / "logs" / "jobs"
    logs.mkdir(parents=True, exist_ok=True)
    (logs / f"{job_id}.log").write_bytes(STAGE)
    (logs / f"{job_id}.output.json").write_bytes(b"{}")
    owner = owner or {"pid": os.getpid(), "identity": process_identity(os.getpid())}
    wire: dict[str, Any] = {
        "jobId": job_id,
        "tool": "model.build" if kind == "model/build" else "jobs.start",
        "kind": kind,
        "arguments": {"version": "0.1.0"} if kind == "model/build" else {},
        "idempotencyKey": None,
        "inputsDigest": "0" * 64,
        "status": "queued",
        "host": socket.gethostname(),
        "owner": owner,
        "process": None,
        "logPath": str(logs / f"{job_id}.log"),
        "resultPath": None,
        "resultSha256": None,
        "recoveryAction": None,
        "exitCode": None,
        "error": None,
        "createdAt": at or _now(),
        "startedAt": None,
        "finishedAt": None,
    }
    journal = JobJournal(JobsDatabaseFile(root))
    try:
        with journal.start() as transaction:
            transaction.insert_queued(JobJournalEntry.model_validate(wire))
        running = wire | {"status": "running", "process": owner, "startedAt": at or _now()}
        journal.write(JobJournalEntry.model_validate(running))
        if status != "running":
            data = json.dumps(kept or _kept(EnvelopeStatus.ok)).encode()
            (logs / f"{job_id}.result.json").write_bytes(data)
            final = running | {
                "status": status,
                "exitCode": 0 if status == "succeeded" else 1,
                "finishedAt": at or _now(),
                "resultPath": str(logs / f"{job_id}.result.json"),
                "resultSha256": hashlib.sha256(data).hexdigest(),
            }
            journal.write(JobJournalEntry.model_validate(final))
    finally:
        journal.close()


@pytest.mark.parametrize(
    ("rows", "outcome", "exit_code", "verdict"),
    [
        ([PASS_ROW, PASS_ROW | {"check": "mass_target"}], "pass", 0, "pass"),
        ([PASS_ROW, PASS_ROW | {"status": "fail"}], "fail", 1, "fail"),
        ([PASS_ROW, PASS_ROW | {"status": "unknown"}], "unknown", 3, "not_assessed"),
        ([PASS_ROW, PASS_ROW | {"status": "warn"}], "unknown", 3, "unknown"),
        ([], "unknown", 3, "not_assessed"),
    ],
)
def test_a_succeeded_build_exits_by_its_credited_checks_never_by_its_ok_result(  # noqa: PLR0913 - the table's columns
    project: Path,
    rows: list[dict[str, Any]],
    outcome: str,
    exit_code: int,
    verdict: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """PR #1866 review r1 (P1): a succeeded build's kept result is ``ok`` with no verdict, whatever its checks gave.
    Its credited check results are the verdict: all passing is ``pass`` and exit 0, one failing ``fail`` and 1, and
    one unknown or warning, or none at all, ``unknown`` and 3. At 59a1259eb every row here was ``pass``, exit 0. The
    evidence reader's own rules are ``build_evidence``'s tests'; here it holds, and gives ``rows``."""
    _seed(project, "succeeded")
    monkeypatch.setattr(jobs_tools, "build_evidence", lambda *_args: None)
    monkeypatch.setattr(jobs_watch, "credited_checks", lambda *_args: rows)

    code, lines = _watch([JOB], capsys)

    assert (code, *_ended(lines)) == (exit_code, outcome, exit_code, "succeeded", verdict), lines


@pytest.mark.parametrize(
    ("status", "outcome", "exit_code"),
    [("succeeded", "unknown", 3), ("failed", "error", 5), ("cancelled", "cancelled", 4)],
)
def test_a_job_that_isnt_a_build_exits_by_how_it_ended_and_no_verdict_is_no_pass(
    project: Path, status: str, outcome: str, exit_code: int, capsys: pytest.CaptureFixture[str]
) -> None:
    """A job of another kind has no check results: its ``ok`` result with no verdict is ``unknown``, exit 3, never
    a pass; a failed one is ``error`` and a cancelled one ``cancelled``."""
    kept = _kept(EnvelopeStatus.ok) if status == "succeeded" else _kept(EnvelopeStatus.error)
    _seed(project, status, kind="topopt/run", kept=kept)

    code, lines = _watch([JOB], capsys)

    assert (code, *_ended(lines)[:3]) == (exit_code, outcome, exit_code, status), lines
    assert _ended(lines)[3] is None


def test_an_unknown_job_ends_with_its_finding_and_exit_5(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An id the project's journal doesn't hold is ``jobs.status``'s own finding, then ``job.ended`` ``error``."""
    _seed(project, "succeeded", job_id=OTHER)

    code, lines = _watch([JOB], capsys)

    assert code == 5
    assert [(line["type"], line.get("finding", {}).get("code")) for line in lines] == [
        ("job.finding", "jobs.unknown_job"),
        ("job.ended", None),
    ]
    assert _ended(lines)[:3] == ("error", 5, None)


def _journal_state(root: Path) -> tuple[list[tuple[str, str]], dict[str, bytes]]:
    """Every row of the project's journal and the bytes of every file under its job logs."""
    with closing(sqlite3.connect(root / ".benchhand" / "jobs.sqlite")) as connection:
        rows = connection.execute("SELECT job_id, entry FROM jobs ORDER BY job_id").fetchall()
    logs = root / ".benchhand" / "logs" / "jobs"
    return rows, {path.name: path.read_bytes() for path in sorted(logs.iterdir())}


def test_an_old_job_and_an_unknown_id_are_watched_without_pruning_anything(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """PR #1866 review r1 (P1): a job finished years ago, past the journal's retention, is read back in a fresh run,
    and so is an id no row holds, and neither watch prunes anything: the rows, the log, the default output and the
    kept result are byte-identical after. At 59a1259eb the watch opened a job service, whose start pruned the row and
    deleted its three files, and the old job answered ``jobs.unknown_job``."""
    _seed(project, "succeeded", kind="topopt/run", at="2020-01-02T10:00:00Z")
    before = _journal_state(project)

    old, lines = _watch([JOB], capsys)
    unknown, missing = _watch([OTHER], capsys)

    assert (old, *_ended(lines)[:3]) == (3, "unknown", 3, "succeeded"), lines
    assert (unknown, missing[0]["finding"]["code"], _ended(missing)[:2]) == (
        5,
        "jobs.unknown_job",
        ("error", 5),
    )
    assert _journal_state(project) == before


def test_a_running_job_whose_owner_is_gone_reads_interrupted_and_its_row_stays_for_a_service(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A row left ``running`` by a process that is gone is judged as a service judges it, in memory: the watch ends
    ``error`` with the call that started the job next, and the row is still as written, for the next service to
    finalise."""
    gone = subprocess.run(
        [sys.executable, "-c", "import os; print(os.getpid())"], capture_output=True, check=True
    )  # noqa: S603 - this interpreter
    _seed(project, "running", owner={"pid": int(gone.stdout), "identity": "ended"})
    before = _journal_state(project)

    code, lines = _watch([JOB], capsys)

    assert (code, *_ended(lines)[:3]) == (5, "error", 5, "interrupted"), lines
    assert [action["tool"] for action in lines[-1]["next_actions"]] == ["model.build"]
    assert _journal_state(project) == before


@pytest.mark.parametrize("job_id", ["", "-starts-with-a-dash", "a" * 65, "no spaces", "../../etc"])
def test_a_job_id_that_isnt_one_is_a_usage_error_and_prints_no_line(
    machine: Path,  # noqa: F811 - the imported fixture
    job_id: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """PR #1866 review r1 (P2): an id ``jobs.status`` would refuse is Click's usage error, exit 2, before any line."""
    code, lines = _watch(["--", job_id], capsys)
    assert (code, lines) == (2, [])


def test_outside_a_project_the_watch_ends_with_project_required_and_exit_5(
    machine: Path,  # noqa: F811 - the imported fixture
    capsys: pytest.CaptureFixture[str],
) -> None:
    code, lines = _watch([JOB], capsys)
    assert code == 5
    assert lines[0]["finding"]["code"] == "cli.project_required"
    assert lines[-1]["outcome"] == "error"


def _watch_process(root: Path, env: dict[str, str], *, ignore_sigint: bool = False) -> subprocess.Popen[str]:
    def ignored() -> None:
        signal.signal(signal.SIGINT, signal.SIG_IGN)

    return subprocess.Popen(  # noqa: S603 - this interpreter, running benchhand
        [sys.executable, "-c", "from benchhand.cli import main; main()", "jobs", "watch", JOB],
        cwd=root,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        preexec_fn=ignored if ignore_sigint else None,  # noqa: PLW1509 - the one call before exec
    )


def _row_status(root: Path) -> str:
    with closing(sqlite3.connect(root / ".benchhand" / "jobs.sqlite")) as connection:
        (entry,) = connection.execute("SELECT entry FROM jobs WHERE job_id = ?", (JOB,)).fetchone()
    return json.loads(entry)["status"]


def test_a_stop_signal_ends_the_watch_with_job_ended_and_exit_5_and_the_job_runs_on(
    project: Path,
    world: World,  # noqa: F811 - the imported fixture
) -> None:
    """PR #1866 review r1 (P2): SIGTERM, and SIGINT to a background watch whose shell ignores SIGINT, end the watch
    with its ``job.ended`` ``error``, exit 5, and ``jobs.status`` of the job next, and the job's row is still
    running: the watch never cancels it. At 59a1259eb SIGTERM printed no ``job.ended`` and an ignored SIGINT never
    stopped the watch. Each watch is its own process, so a signal reaches the command as it reaches an agent's; both
    run at once.

    Over 1 s: two fresh interpreters import benchhand and build their edge. PR-justified: the stop of a background
    watch is the ``job.ended`` contract an agent acts on, and only a real process shows the handlers it inherits."""
    _seed(project, "running")
    env = dict(world.host(project).environ)
    sent = {
        signal.SIGTERM: _watch_process(project, env),
        signal.SIGINT: _watch_process(project, env, ignore_sigint=True),
    }
    ended: dict[signal.Signals, tuple[int, list[dict[str, Any]], str]] = {}
    try:
        for watch in sent.values():
            assert watch.stdout is not None
            first = json.loads(watch.stdout.readline())
            assert first == {"type": "job.status", "job_id": JOB, "status": "running"}
        time.sleep(0.2)  # each watch pauses between asks
        for each, watch in sent.items():
            watch.send_signal(each)
        for each, watch in sent.items():
            out, err = watch.communicate(timeout=30)
            ended[each] = (watch.returncode, [json.loads(line) for line in out.splitlines()], err)
    finally:
        for watch in sent.values():
            watch.kill()

    for code, lines, err in ended.values():
        assert (code, *_ended(lines)[:3]) == (5, "error", 5, "running"), err
        assert [action["tool"] for action in lines[-1]["next_actions"]] == ["jobs.status"]
        assert [line["finding"]["code"] for line in lines if line["type"] == "job.finding"] == [
            "jobs.not_finalised"
        ]
    assert _row_status(project) == "running"


def _log(root: Path, text: bytes) -> Path:
    folder = root / ".benchhand" / "logs" / "jobs"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{JOB}.log"
    with path.open("ab") as file:
        file.write(text)
    return path


def _printed(capsys: pytest.CaptureFixture[str]) -> list[tuple[Any, ...]]:
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    return [(line["type"], line.get("stage"), line.get("detail"), line.get("seconds")) for line in lines]


def test_the_log_is_read_line_by_line_across_reads_and_long_or_other_lines_are_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A stage line split over two reads is printed once whole; a line that isn't a stage line is skipped, and so is
    one past the line bound, whether it reaches a read whole (PR #1866 review r1, P2: at 59a1259eb it was printed)
    or split over reads."""
    monkeypatch.setattr(jobs_watch, "LINE_MAX_BYTES", 60)
    long_stage = b"2027-01-02T10:00:00.000Z stage part " + b"W" * 40 + b" end 1.000 s\n"
    tail = jobs_watch.StageTail(tmp_path, JOB)
    _log(tmp_path, STAGE + b"benchhand: kernel.x: no\n" + long_stage + b"2027-01-02T10:00:01.5")
    assert tail.read()
    _log(tmp_path, b"00Z stage part WB-0001 end 1.250 s\n" + long_stage[:30])
    tail.read()
    _log(tmp_path, long_stage[30:] + b"2027-01-02T10:00:02.000Z stage parts end 2.000 s\n")
    tail.read()

    assert _printed(capsys) == [
        ("job.stage", "parts", None, None),
        ("job.progress", None, None, None),
        ("job.stage", "part", "WB-0001", 1.25),
        ("job.stage", "parts", None, 2.0),
    ]


def test_a_log_behind_a_link_or_below_a_linked_folder_is_not_read(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The log is read only at its place, opened from each folder above it with no link followed: a link as the
    log, or as a folder above it (PR #1866 review r1, P2: at 59a1259eb a linked folder was read), reads nothing."""
    elsewhere = tmp_path / "elsewhere"
    outside = _log(elsewhere, STAGE)
    linked = tmp_path / "linked"
    (linked / ".benchhand" / "logs").mkdir(parents=True)
    os.symlink(elsewhere / ".benchhand" / "logs" / "jobs", linked / ".benchhand" / "logs" / "jobs")
    leaf = tmp_path / "leaf"
    (leaf / ".benchhand" / "logs" / "jobs").mkdir(parents=True)
    os.symlink(outside, leaf / ".benchhand" / "logs" / "jobs" / f"{JOB}.log")

    assert jobs_watch.StageTail(elsewhere, JOB).read()
    capsys.readouterr()
    assert not jobs_watch.StageTail(linked, JOB).read()
    assert not jobs_watch.StageTail(leaf, JOB).read()
    assert capsys.readouterr().out == ""


def test_an_ended_jobs_log_is_drained_past_one_reads_bound_up_to_its_budget(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Once the job ended, the rest of its log is read over as many reads as it takes, but no further than the
    drain's budget (PR #1866 review r1, P2: at 59a1259eb the drain had no bound)."""
    monkeypatch.setattr(jobs_watch, "LOG_CHUNK_BYTES", 64)
    stages = [f"2027-01-02T10:00:0{n}.000Z stage part P-{n} end 1.000 s\n".encode() for n in range(8)]
    _log(tmp_path, b"".join(stages))

    jobs_watch.StageTail(tmp_path, JOB).drain(1 << 20)
    assert [row[2] for row in _printed(capsys)] == [f"P-{n}" for n in range(8)]

    jobs_watch.StageTail(tmp_path, JOB).drain(len(stages[0]) * 3)
    assert [row[2] for row in _printed(capsys)] == ["P-0", "P-1", "P-2"]
