# SPDX-FileCopyrightText: 2027 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The core's metrics (ADR-0035, bead bhn-rtqgr): a fake-provider build records its stages and its part cache
lookups, a job that ends is counted, and no attribute ever holds a path, a version or a part number."""

from __future__ import annotations

from pathlib import Path

from benchhand_contracts.models.jobs.job_schema import JobStatus
from benchhand_core import telemetry
from benchhand_core.jobs import JobService, JobSpec
from benchhand_core.kernel.stage_times import BUILD_STAGES
from job_support import python, unkeyed
from kernel.test_build_reuse import LAMP_PARTS, _build, _edit, _lamp, _save
from metrics_support import Point, collected, drained, reader
from wait_support import wait_until

STAGE = "benchhand.build.stage.duration"


def _no_user_content(points: list[Point], *forbidden: str) -> None:
    """No attribute value of ``points`` is anything :data:`telemetry.LABEL` refuses, or holds one of ``forbidden``."""
    values = [value for point in points for value in point.attributes.values()]
    assert values
    assert all(telemetry.LABEL.fullmatch(value) for value in values), values
    assert not [value for value in values for each in forbidden if each.lower() in value.lower()], values


def test_a_fake_provider_build_records_its_stages_and_part_cache_lookups_and_no_attribute_holds_a_path(
    tmp_path: Path,
) -> None:
    reader()
    project = _lamp(tmp_path)
    _build(project, _save(project, "0.1.0"))
    _edit(project.folder / "parts/LMP-0004/part.toml", "cap_wall = 3.0", "cap_wall = 3.2")
    drained()

    _build(project, _save(project, "0.2.0"))

    points = collected()
    stages = [point for point in points if point.metric == STAGE]
    by_stage = {point.attributes["stage"] for point in stages}
    assert {"parts", "assemble", "checks", "finish", "kernel"} <= by_stage, by_stage
    assert by_stage <= {*BUILD_STAGES, "kernel", "part", "provider_start", "request"}, by_stage
    assert {
        point.attributes.get("provider") for point in stages if point.attributes["stage"] == "kernel"
    } == {"kernel-cadquery"}
    assert all("provider" not in point.attributes for point in stages if point.attributes["stage"] == "parts")
    lookups = {
        (point.metric, point.attributes["kind"]): point.amount
        for point in points
        if point.metric.startswith("benchhand.cache.")
    }
    # LMP-0004 changed: its lookup misses and every other made part's hits.
    assert lookups[("benchhand.cache.misses", "part")] == 1
    assert lookups[("benchhand.cache.hits", "part")] >= 1
    _no_user_content(points, str(tmp_path), "0.2.0", *LAMP_PARTS)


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


def test_an_attribute_that_isn_t_a_plain_name_is_recorded_as_other() -> None:
    assert [
        telemetry.label(each) for each in ("kernel-cadquery", "/home/me/lamp", "0.2.0 draft", "LMP-0004")
    ] == [
        "kernel-cadquery",
        telemetry.OTHER,
        telemetry.OTHER,
        telemetry.OTHER,
    ]
