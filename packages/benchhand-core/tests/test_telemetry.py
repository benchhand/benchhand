# SPDX-FileCopyrightText: 2027 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The core's metrics (ADR-0035, bead bhn-rtqgr): a job that ends is counted once, a failed launch too, and an
attribute holds only a name the code fixes. A build's stage and cache metrics are checked with the build itself
(``kernel/test_build_reuse.py``), and the result cache's with its lookups (``kernel/test_result_cache.py``)."""

from __future__ import annotations

import pytest
from benchhand_contracts.models.jobs.job_schema import JobStatus
from benchhand_core import telemetry
from benchhand_core.jobs import JobService, JobSpec
from benchhand_core.kernel import part_cache, result_cache  # noqa: F401 - each closes its kinds as it loads
from job_support import python, unkeyed
from metrics_support import collected, drained, reader
from wait_support import wait_until


def test_a_job_that_ends_is_counted_by_its_kind_and_status(service: JobService) -> None:
    reader()
    drained()
    handle = service.start(unkeyed(JobSpec("kernel/build", python("import sys; sys.exit(3)"))))
    wait_until(
        lambda: service.status(handle.job_id).status == JobStatus.failed,
        120,
        what="the job to fail",
    )

    ended = [point for point in collected() if point.metric == "benchhand.jobs.ended"]

    assert [(point.attributes, point.amount) for point in ended] == [
        ({"kind": "kernel.build", "status": "failed"}, 1)
    ]


def test_a_job_whose_launch_fails_is_counted_failed_once(service: JobService) -> None:
    reader()
    drained()
    with pytest.raises(FileNotFoundError):  # the launcher's OSError
        service.start(unkeyed(JobSpec("kernel/build", ["benchhand-no-such-program"])))
    [handle] = service.list_jobs()
    assert (
        service.status(handle.job_id).status == JobStatus.failed
    )  # a read after the end counts nothing more

    ended = [point for point in collected() if point.metric == "benchhand.jobs.ended"]

    assert [(point.attributes, point.amount) for point in ended] == [
        ({"kind": "kernel.build", "status": "failed"}, 1)
    ]


def test_an_attribute_that_isn_t_a_plain_name_is_recorded_as_other() -> None:
    assert [
        telemetry.label(each) for each in ("kernel-cadquery", "/home/me/lamp", "0.2.0 draft", "LMP-0004")
    ] == [
        "kernel-cadquery",
        telemetry.OTHER,
        telemetry.OTHER,
        telemetry.OTHER,
    ]


def test_a_closed_attribute_records_a_plain_name_it_doesnt_list_as_other() -> None:
    """A lowercase word such as a project's folder name passes :data:`telemetry.LABEL`; a stage, a cache kind or a
    job status still records only the names its owner listed."""
    reader()
    drained()
    telemetry.stage_seconds("lamp", 1.0)
    telemetry.stage_seconds("parts", 1.0)
    telemetry.cache_lookup("repo", hit=True)
    telemetry.cache_lookup("sweep", hit=True)
    telemetry.job_ended("model/build", "v0.2.0")

    recorded = sorted((point.metric, sorted(point.attributes.items())) for point in collected())

    assert recorded == [
        ("benchhand.build.stage.duration", [("stage", "other")]),
        ("benchhand.build.stage.duration", [("stage", "parts")]),
        ("benchhand.cache.hits", [("kind", "other")]),
        ("benchhand.cache.hits", [("kind", "sweep")]),
        ("benchhand.jobs.ended", [("kind", "model.build"), ("status", "other")]),
    ]
