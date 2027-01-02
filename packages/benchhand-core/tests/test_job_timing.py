# SPDX-FileCopyrightText: 2027 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The timing report of a finished job (bead bhn-b6npy): its recorded lifecycle intervals from the handle, and a build's stages from its kept
payload. The stage structure and order are asserted, never a wall-clock time."""

from __future__ import annotations

import hashlib
import json
import socket
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from benchhand_contracts.models.jobs.job_schema import JobHandle, JobJournalEntry, JobProgress, JobStatus
from benchhand_core.jobs.database import JobsDatabaseFile
from benchhand_core.jobs.journal import JobJournal
from benchhand_core.jobs.service import JobService
from benchhand_core.jobs.timing import job_timing

JOB_ID = "01MB5YRPYTR9BBVJJGK5MQNTR3"


def _handle(
    created: str = "2027-01-02T10:00:00Z",
    started: str | None = "2027-01-02T10:00:04Z",
    finished: str | None = "2027-01-02T10:01:04.500Z",
) -> JobHandle:
    return JobHandle(
        job_id="job-01",
        kind="model/build",
        idempotency_key=None,
        inputs_digest="0" * 64,
        status=JobStatus.succeeded,
        progress=JobProgress(fraction=1.0, message=None),
        result_path=None,
        log_path="/tmp/job-01.log",
        exit_code=0,
        error=None,
        created_at=created,
        started_at=started,
        finished_at=finished,
    )


def _stage(stage: str, offset: float, seconds: float, detail: str | None = None) -> dict[str, Any]:
    row: dict[str, Any] = {"stage": stage, "offset_s": offset, "seconds": seconds}
    if detail is not None:
        row["detail"] = detail
    return row


def _kept(*stages: dict[str, Any]) -> dict[str, Any]:
    return {"status": "ok", "payload": {"stages": list(stages)}}


def test_the_lifecycle_fields_are_the_recorded_times_named_for_what_they_measure() -> None:
    timing = job_timing(_handle(), _kept())

    assert (timing.created_to_started_s, timing.started_to_finished_s) == (4.0, 60.5)
    assert (timing.stages_s, timing.top_level, timing.slowest, timing.cache_reused) == (None, [], [], None)


def test_a_reap_long_after_the_work_exited_is_reported_as_start_to_finish_never_as_a_run_time() -> None:
    """r1 (P1): the work was launched at 10:00:04 and exited at 10:00:10 (a time no journal field holds); the service
    reaped it at 10:05:04. The report gives the recorded interval under its own name and no run time at all."""
    timing = job_timing(_handle(finished="2027-01-02T10:05:04Z"), _kept())

    assert timing.started_to_finished_s == 300.0
    assert "run_s" not in timing.model_dump(exclude_unset=True)
    assert not hasattr(timing, "run_s")


def test_times_that_read_backwards_leave_their_interval_out_never_zero() -> None:
    timing = job_timing(
        _handle(
            started="2027-01-02T10:00:10Z", finished="2027-01-02T10:00:05Z", created="2027-01-02T10:00:20Z"
        ),
        _kept(),
    )

    assert (timing.created_to_started_s, timing.started_to_finished_s) == (None, None)
    assert timing.model_dump(exclude_unset=True) == {"top_level": [], "slowest": []}


def test_a_job_that_never_started_has_neither_lifecycle_interval() -> None:
    timing = job_timing(_handle(started=None), _kept())

    assert (timing.created_to_started_s, timing.started_to_finished_s) == (None, None)


def test_a_timestamp_the_datetime_cannot_read_leaves_its_interval_out() -> None:
    timing = job_timing(_handle(finished="2027-01-02T10:00:60Z"), _kept())

    assert (timing.created_to_started_s, timing.started_to_finished_s) == (4.0, None)


def test_top_level_stages_are_summed_and_listed_in_the_order_a_build_runs_them() -> None:
    """The payload lists stages in the order each ended, and a nested stage ends before its parent."""
    kept = _kept(
        _stage("request", 0.1, 3.0, "kernel-cadquery kernel/build"),
        _stage("parts", 0.0, 3.5),
        _stage("process", 3.5, 2.0),
        _stage("parts", 5.5, 1.0),
        _stage("attach", 6.5, 0.5),
    )

    timing = job_timing(_handle(), kept)

    assert [(each.stage, each.seconds) for each in timing.top_level] == [
        ("parts", 4.5),
        ("process", 2.0),
        ("attach", 0.5),
    ]
    assert timing.stages_s == 7.0


def test_the_slowest_stages_are_the_longest_of_any_level_and_at_most_the_bound() -> None:
    kept = _kept(
        *(_stage("part", float(number), float(number), f"LMP-{number:04d}") for number in range(1, 9))
    )

    timing = job_timing(_handle(), kept)

    assert [each.detail for each in timing.slowest] == [f"LMP-{number:04d}" for number in (8, 7, 6, 5, 4)]


def test_equal_stages_are_listed_by_when_they_started() -> None:
    kept = _kept(_stage("part", 2.0, 1.0, "B"), _stage("part", 1.0, 1.0, "A"))

    assert [each.detail for each in job_timing(_handle(), kept).slowest] == ["A", "B"]


def test_a_row_of_another_shape_is_left_out_and_the_rest_is_read() -> None:
    kept = {
        "payload": {
            "stages": [
                "process",
                {"stage": "process"},
                {"stage": 3, "offset_s": 0, "seconds": 1},
                {"stage": "parts", "offset_s": 0, "seconds": True},
                {"stage": "parts", "offset_s": 0, "seconds": "9"},
                {"stage": "parts", "offset_s": False, "seconds": 9.0},
                {"stage": "checks", "detail": None, "offset_s": 0, "seconds": 9.0},
                {"stage": "checks", "offset_s": 0, "seconds": -1.0},
                _stage("fea", 0, 1.0),
            ]
        }
    }

    timing = job_timing(_handle(), kept)

    assert [(each.stage, each.seconds) for each in timing.top_level] == [("fea", 1.0)]
    assert [(each.stage, each.seconds) for each in timing.slowest] == [("fea", 1.0)]
    assert timing.stages_s == 1.0


def test_a_result_with_no_payload_or_a_payload_of_no_stages_has_the_waits_alone() -> None:
    for kept in ({}, {"payload": None}, {"payload": {"stages": "none"}}, {"payload": {"stages": None}}):
        timing = job_timing(_handle(), kept)

        assert (timing.top_level, timing.slowest, timing.stages_s) == ([], [], None), kept


def test_jobs_result_of_a_service_reports_the_valid_stage_rows_of_a_kept_result_and_credits_no_malformed_one(
    tmp_path: Path,
) -> None:
    """PR #1859 review r1 (P1): the lax model read ``seconds: true`` as 1 s and took an explicit null detail, so a
    malformed kept row changed the totals and the ranking. A job service's ``kept_result`` of a finished job whose
    kept payload holds one valid row among malformed ones reports that row alone."""
    stamp = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    logs = tmp_path / ".benchhand" / "logs" / "jobs"
    logs.mkdir(parents=True)
    stages = [
        {"stage": "parts", "offset_s": 0.0, "seconds": 2.0},
        {"stage": "process", "offset_s": 2.0, "seconds": True},
        {"stage": "checks", "offset_s": 2.0, "seconds": "7"},
        {"stage": "fea", "detail": None, "offset_s": 2.0, "seconds": 7.0},
    ]
    kept = json.dumps({"status": "error", "payload": {"stages": stages}}).encode()
    (logs / f"{JOB_ID}.result.json").write_bytes(kept)
    wire: dict[str, Any] = {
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
        "createdAt": stamp,
        "startedAt": None,
        "finishedAt": None,
    }
    journal = JobJournal(JobsDatabaseFile(tmp_path))
    try:
        with journal.start() as transaction:
            transaction.insert_queued(JobJournalEntry.model_validate(wire))
        final = wire | {
            "status": "failed",
            "process": wire["owner"],
            "startedAt": stamp,
            "finishedAt": stamp,
            "exitCode": 1,
            "resultPath": str(logs / f"{JOB_ID}.result.json"),
            "resultSha256": hashlib.sha256(kept).hexdigest(),
        }
        journal.write(
            JobJournalEntry.model_validate(
                wire | {"status": "running", "process": wire["owner"], "startedAt": stamp}
            )
        )
        journal.write(JobJournalEntry.model_validate(final))
    finally:
        journal.close()

    service = JobService(tmp_path)
    try:
        timing = service.kept_result(JOB_ID).timing
    finally:
        service.close()

    assert [(each.stage, each.seconds) for each in timing.top_level] == [("parts", 2.0)]
    assert [(each.stage, each.seconds) for each in timing.slowest] == [("parts", 2.0)]
