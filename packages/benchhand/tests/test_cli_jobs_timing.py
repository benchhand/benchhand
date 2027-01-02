# SPDX-FileCopyrightText: 2027 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand jobs timing <id>`` (bead bhn-b6npy): where a finished job's time went, read from the project's journal by
a run that is not the one that wrote it. The tests run ``main()``, the production path, over a journal and a kept
result seeded through the journal's own writer, so the read changes nothing and only recorded times are reported."""

from __future__ import annotations

import hashlib
import json
import socket
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from benchhand.cli.jobs import timing_envelope, timing_text
from benchhand_contracts import Envelope
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.jobs.job_schema import JobJournalEntry
from benchhand_core.envelope import ResultParts, build
from benchhand_core.jobs.database import JobsDatabaseFile
from benchhand_core.jobs.journal import JobJournal
from benchhand_core.record.finding import error
from test_cli_debug_call import (  # noqa: F401 - the fixtures of the project the tests read
    _run,
    lamp_project,
    machine,
)
from test_server_build import (  # noqa: F401 - `_locked`, `served` and `world` are fixtures
    World,
    _locked,
    _no_freecad,
    served,
    world,
)

JOB_ID = "01MB5YRPYTR9BBVJJGK5MQNTR3"
AGED = ("2020-01-02T10:00:00Z", "2020-01-02T10:00:04Z", "2020-01-02T10:01:04Z")
"""A job's createdAt, startedAt and finishedAt, years past any retention the journal keeps."""

TIMING: dict[str, Any] = {
    "created_to_started_s": 1.0,
    "started_to_finished_s": 12.5,
    "stages_s": 12.0,
    "top_level": [{"stage": "parts", "seconds": 3.0}, {"stage": "process", "seconds": 8.0}],
    "slowest": [
        {"stage": "process", "offset_s": 3.1, "seconds": 8.0},
        {"stage": "request", "detail": "kernel-cadquery kernel/build", "offset_s": 0.1, "seconds": 2.5},
    ],
}


def _result(**timing: Any) -> Envelope:
    job = {"jobId": "job-01", "kind": "model/build", "status": "succeeded"}
    payload = {"job": job, "result": {"big": "x" * 1000}, "timing": {**TIMING, **timing}}
    return build(ResultParts(status=EnvelopeStatus.ok, payload=payload))


def test_the_printed_envelope_holds_the_handle_and_the_timing_and_no_kept_result() -> None:
    shown = timing_envelope(_result())

    assert shown.payload == {"job": _result().payload["job"], "timing": TIMING}  # type: ignore[index]


def test_a_refusal_prints_as_jobs_result_gave_it() -> None:
    refused = build(
        ResultParts(
            status=EnvelopeStatus.error, findings=[error("jobs.unknown_job", "jobs.result", "no such job")]
        )
    )

    assert timing_envelope(refused) is refused


def test_the_text_lists_the_waits_each_stage_and_says_the_cache_is_not_reported() -> None:
    lines = timing_text(timing_envelope(_result())).splitlines()

    assert lines == [
        "job job-01 (model/build, succeeded)",
        "created to started (recorded): 1.0 s",
        "started to finished (recorded, reap included): 12.5 s",
        "timed stages span: 12.0 s",
        "top-level stages:",
        "  parts: 3.0 s",
        "  process: 8.0 s",
        "slowest stages:",
        "  process: 8.0 s, from 3.1 s",
        "  request kernel-cadquery kernel/build: 2.5 s, from 0.1 s",
        "cache reused: not reported",
    ]


def test_a_wait_the_job_never_had_prints_a_dash_and_what_the_cache_reused_prints_when_reported() -> None:
    shown = timing_envelope(_result(cache_reused=[{"stage": "part", "detail": "LMP-0001"}]))
    payload: Any = shown.payload
    del payload["timing"]["started_to_finished_s"]

    text = timing_text(shown)

    assert "started to finished (recorded, reap included): -\n" in text and text.endswith(
        "cache reused: part LMP-0001\n"
    )


def test_outside_a_project_the_command_is_refused_and_no_job_is_read(
    machine: Path,  # noqa: F811 - the imported fixture
    capsys: pytest.CaptureFixture[str],
) -> None:
    code, out, _err = _run(["jobs", "timing", "job-01", "--json"], capsys)

    envelope = json.loads(out)
    assert (code, envelope["status"], envelope["findings"][0]["code"]) == (
        1,
        "refused",
        "cli.project_required",
    )


def _seed(
    root: Path, stages: list[Any], times: tuple[str, str, str] = AGED, *, ended: bool = True
) -> dict[str, bytes]:
    """A failed build of ``JOB_ID`` committed through the journal's own writer, with its log and its kept result,
    whose payload lists ``stages``: the bytes of each file the job left, by name. A failed build is served without
    the evidence a succeeded one needs in its job directory. Not ``ended``, the row is left ``running`` by an
    owner that is gone."""
    logs = root / ".benchhand" / "logs" / "jobs"
    logs.mkdir(parents=True, exist_ok=True)
    kept = json.dumps({"status": "error", "payload": {"stages": stages}, "findings": []}).encode()
    (logs / f"{JOB_ID}.result.json").write_bytes(kept)
    (logs / f"{JOB_ID}.log").write_bytes(b"2020-01-02T10:00:04.000Z stage parts start\n")
    created, started, finished = times
    wire = {
        "jobId": JOB_ID,
        "tool": "model.build",
        "kind": "model/build",
        "arguments": {"version": "0.1.0"},
        "idempotencyKey": None,
        "inputsDigest": "0" * 64,
        "status": "queued",
        "host": socket.gethostname(),
        "owner": {"pid": 1, "identity": "ended"},
        "process": None,
        "logPath": str(logs / f"{JOB_ID}.log"),
        "resultPath": None,
        "resultSha256": None,
        "recoveryAction": None,
        "exitCode": None,
        "error": None,
        "createdAt": created,
        "startedAt": None,
        "finishedAt": None,
    }
    queued = JobJournalEntry.model_validate(wire)
    journal = JobJournal(JobsDatabaseFile(root))
    try:
        with journal.start() as transaction:
            transaction.insert_queued(queued)
        running = wire | {"status": "running", "process": wire["owner"], "startedAt": started}
        journal.write(JobJournalEntry.model_validate(running))
        if not ended:
            return _files(root)
        final = running | {
            "status": "failed",
            "exitCode": 1,
            "finishedAt": finished,
            "resultPath": str(logs / f"{JOB_ID}.result.json"),
            "resultSha256": hashlib.sha256(kept).hexdigest(),
        }
        journal.write(JobJournalEntry.model_validate(final))
    finally:
        journal.close()
    return _files(root)


def _rows(root: Path) -> list[tuple[str, str]]:
    with closing(sqlite3.connect(root / ".benchhand" / "jobs.sqlite")) as connection:
        return connection.execute("SELECT job_id, entry FROM jobs ORDER BY job_id").fetchall()


def _files(root: Path) -> dict[str, bytes]:
    logs = root / ".benchhand" / "logs" / "jobs"
    return {path.name: path.read_bytes() for path in sorted(logs.iterdir())}


def test_an_old_job_reads_back_in_a_fresh_run_and_its_row_log_and_result_stay_as_they_were(
    lamp_project: tuple[World, str],  # noqa: F811 - the imported fixture
    capsys: pytest.CaptureFixture[str],
) -> None:
    """PR #1859 review r1 (P1): a job finished years ago, past the journal's retention, reads back whole, as JSON and
    as text, and the read prunes nothing: its row, its log and its kept result are byte-identical after. At 464d0d6c
    the command opened a job service, whose start pruned the row and deleted both files, and answered
    ``jobs.unknown_job``. Valid and malformed stage rows: only the valid ones are reported (review r1, P1)."""
    project = lamp_project[0].lamp
    stages = [
        {"stage": "parts", "offset_s": 0.0, "seconds": 3.0},
        {"stage": "process", "offset_s": 3.0, "seconds": True},
        {"stage": "checks", "offset_s": 3.0, "seconds": "9"},
        {"stage": "fea", "detail": None, "offset_s": 3.0, "seconds": 9.0},
    ]
    files = _seed(project, stages)
    rows = _rows(project)

    code, out, err = _run(["jobs", "timing", JOB_ID, "--json"], capsys)

    envelope = json.loads(out)
    assert (code, envelope["status"], err) == (0, "ok", "jobs timing: ok\n"), out
    assert sorted(envelope["payload"]) == ["job", "timing"]
    assert envelope["payload"]["timing"] == {
        "created_to_started_s": 4.0,
        "started_to_finished_s": 60.0,
        "stages_s": 3.0,
        "top_level": [{"stage": "parts", "seconds": 3.0}],
        "slowest": [{"stage": "parts", "offset_s": 0.0, "seconds": 3.0}],
    }
    code, text, _err = _run(["jobs", "timing", JOB_ID], capsys)
    assert code == 0 and text.startswith(f"job {JOB_ID} (model/build, failed)\n"), text
    assert (_rows(project), _files(project)) == (rows, files)


def test_a_journal_that_isnt_a_database_is_unavailable_never_an_unknown_job_and_stays_in_place(
    lamp_project: tuple[World, str],  # noqa: F811 - the imported fixture
    capsys: pytest.CaptureFixture[str],
) -> None:
    """PR #1859 review r1 (P2): a damaged journal is told apart from a job that never existed, and the read-only
    lookup never moves the file aside, which a job service would (at 464d0d6c: moved, then ``jobs.unknown_job``)."""
    project = lamp_project[0].lamp
    database = project / ".benchhand" / "jobs.sqlite"
    database.parent.mkdir(exist_ok=True)
    database.write_bytes(b"not a database" * 512)

    code, out, _err = _run(["jobs", "timing", JOB_ID, "--json"], capsys)

    envelope = json.loads(out)
    assert (code, envelope["status"], [each["code"] for each in envelope["findings"]]) == (
        1,
        "error",
        ["jobs.journal_unavailable"],
    ), out
    assert database.read_bytes() == b"not a database" * 512
    assert sorted(path.name for path in database.parent.iterdir() if path.name.startswith("jobs.sqlite")) == [
        "jobs.sqlite"
    ]


def test_a_running_job_whose_owner_died_reads_interrupted_never_running_and_its_row_stays(
    lamp_project: tuple[World, str],  # noqa: F811 - the imported fixture
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Bead bhn-d71vv: a row left ``running`` by an owner that is gone is judged as ``jobs.status`` judges it, in
    memory: the refusal says the job is ``interrupted``, never ``running``, with the call that started it next, and
    the row stays as written for the next job service to finalise."""
    project = lamp_project[0].lamp
    files = _seed(project, [], ended=False)
    rows = _rows(project)

    code, out, _err = _run(["jobs", "timing", JOB_ID, "--json"], capsys)

    envelope = json.loads(out)
    (finding,) = envelope["findings"]
    assert (code, envelope["status"], finding["code"]) == (1, "refused", "jobs.not_finalised"), out
    assert "interrupted" in finding["message"] and "running" not in finding["message"], finding
    assert [action["tool"] for action in envelope["next_actions"]] == ["model.build"], envelope
    assert (_rows(project), _files(project)) == (rows, files)
