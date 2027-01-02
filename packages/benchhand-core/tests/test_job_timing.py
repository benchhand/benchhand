# SPDX-FileCopyrightText: 2027 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The timing report of a finished job (bead bhn-b6npy): its waits from the handle, and a build's stages from its kept
payload. The stage structure and order are asserted, never a wall-clock time."""

from __future__ import annotations

from typing import Any

from benchhand_contracts.models.jobs.job_schema import JobHandle, JobProgress, JobStatus
from benchhand_core.jobs.timing import SLOWEST, job_timing
from benchhand_core.kernel.stage_times import BUILD_STAGES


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


def test_the_waits_come_from_the_handle() -> None:
    timing = job_timing(_handle(), _kept())

    assert (timing.queue_wait_s, timing.run_s) == (4.0, 60.5)
    assert (timing.stages_s, timing.top_level, timing.slowest, timing.cache_reused) == (None, [], [], None)


def test_a_job_that_ended_before_it_started_waited_until_its_end_and_never_ran() -> None:
    timing = job_timing(_handle(started=None), _kept())

    assert (timing.queue_wait_s, timing.run_s) == (64.5, None)


def test_a_timestamp_the_datetime_cannot_read_leaves_its_wait_out() -> None:
    timing = job_timing(_handle(finished="2027-01-02T10:00:60Z"), _kept())

    assert (timing.queue_wait_s, timing.run_s) == (4.0, None)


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
    assert [each.stage for each in timing.top_level] == [
        name for name in BUILD_STAGES if name in {"parts", "process", "attach"}
    ]
    assert timing.stages_s == 7.0


def test_the_slowest_stages_are_the_longest_of_any_level_and_at_most_the_bound() -> None:
    kept = _kept(
        *(_stage("part", float(number), float(number), f"LMP-{number:04d}") for number in range(1, 9))
    )

    timing = job_timing(_handle(), kept)

    assert [each.detail for each in timing.slowest] == [f"LMP-{number:04d}" for number in (8, 7, 6, 5, 4)]
    assert len(timing.slowest) == SLOWEST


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
                _stage("fea", 0, 1.0),
            ]
        }
    }

    timing = job_timing(_handle(), kept)

    assert [each.stage for each in timing.top_level] == ["fea"]


def test_a_result_with_no_payload_or_a_payload_of_no_stages_has_the_waits_alone() -> None:
    for kept in ({}, {"payload": None}, {"payload": {"stages": "none"}}, {"payload": {"stages": None}}):
        timing = job_timing(_handle(), kept)

        assert (timing.top_level, timing.slowest, timing.stages_s) == ([], [], None), kept
