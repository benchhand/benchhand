# SPDX-FileCopyrightText: 2027 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand mcp``'s metrics SDK (ADR-0035, bead bhn-rtqgr): the local JSON-lines file beside the job journal,
bounded and rotated; OTLP only when asked; and an exporter that fails never raises."""

from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest
from benchhand import metrics
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import MetricReader, PeriodicExportingMetricReader


def _provider(root: Path | None, max_bytes: int = metrics.MAX_FILE_BYTES) -> MeterProvider:
    """A provider of its own (the process's global one stays unset) whose one reader writes below ``root``."""
    reader = PeriodicExportingMetricReader(
        metrics.JsonLinesExporter(lambda: root, max_bytes), export_interval_millis=3_600_000
    )
    return MeterProvider(metric_readers=[reader])


def _lines(path: Path) -> list[dict[str, object]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_points_are_appended_as_json_lines_beside_the_job_journal(tmp_path: Path) -> None:
    provider = _provider(tmp_path)
    meter = provider.get_meter("benchhand")
    meter.create_histogram("benchhand.build.stage.duration", unit="s").record(1.5, {"stage": "parts"})
    meter.create_counter("benchhand.cache.hits").add(2, {"kind": "part"})

    provider.force_flush()
    meter.create_counter("benchhand.cache.hits").add(1, {"kind": "part"})
    provider.shutdown()

    written = _lines(tmp_path / ".benchhand" / metrics.FILE_NAME)
    stage = next(line for line in written if line["metric"] == "benchhand.build.stage.duration")
    assert (stage["attributes"], stage["count"], stage["sum"], stage["unit"]) == (
        {"stage": "parts"},
        1,
        1.5,
        "s",
    )
    # Deltas: each export holds what its interval recorded, so the second line of the counter is 1, not 3.
    assert [line["value"] for line in written if line["metric"] == "benchhand.cache.hits"] == [2, 1]


def test_a_file_past_its_bound_is_rotated_so_the_two_stay_bounded(tmp_path: Path) -> None:
    provider = _provider(tmp_path, max_bytes=600)
    counter = provider.get_meter("benchhand").create_counter("benchhand.cache.misses")
    for _ in range(12):
        counter.add(1, {"kind": "part"})
        provider.force_flush()
    provider.shutdown()

    folder = tmp_path / ".benchhand"
    current, rotated = folder / metrics.FILE_NAME, folder / "metrics.1.jsonl"
    assert rotated.exists()
    assert current.stat().st_size <= 600
    assert rotated.stat().st_size <= 600
    assert sorted(path.name for path in folder.iterdir()) == sorted([metrics.FILE_NAME, "metrics.1.jsonl"])


def test_with_no_project_bound_nothing_is_written_and_the_export_succeeds(tmp_path: Path) -> None:
    provider = _provider(None)
    provider.get_meter("benchhand").create_counter("benchhand.jobs.ended").add(1, {"status": "succeeded"})
    provider.shutdown()
    assert list(tmp_path.iterdir()) == []


def test_a_metrics_file_that_is_a_link_is_never_followed_and_the_failure_is_logged_once(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    folder = tmp_path / ".benchhand"
    folder.mkdir()
    target = tmp_path / "elsewhere.jsonl"
    (folder / metrics.FILE_NAME).symlink_to(target)
    provider = _provider(tmp_path)
    counter = provider.get_meter("benchhand").create_counter("benchhand.cache.hits")
    with caplog.at_level(logging.WARNING, logger="benchhand.metrics"):
        for _ in range(2):
            counter.add(1, {"kind": "part"})
            provider.force_flush()  # a failed export returns; it never raises into the caller
    provider.shutdown()

    assert not target.exists()
    assert [record.message for record in caplog.records if "metrics file" in record.message] == [
        "the metrics file can't be written (Too many levels of symbolic links); metrics are dropped"
    ]


def _kinds(readers: list[MetricReader]) -> list[type]:
    """The exporter class of each reader, once the readers are registered on a provider and shut down, so no
    reader's thread outlives the test."""
    kinds = [type(each.__dict__.get("_exporter")) for each in readers]
    MeterProvider(metric_readers=readers).shutdown()
    return kinds


def test_the_local_file_is_on_by_default_and_off_when_asked(tmp_path: Path) -> None:
    assert _kinds(metrics.readers_for({}, lambda: tmp_path)) == [metrics.JsonLinesExporter]
    assert metrics.readers_for({metrics.LOCAL_VARIABLE: "off"}, lambda: tmp_path) == []


def test_otlp_asked_for_without_its_package_logs_the_fix_and_keeps_the_metrics_local(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING, logger="benchhand.metrics"):
        readers = metrics.readers_for({metrics.OTLP_VARIABLE: "1"}, lambda: tmp_path)

    assert _kinds(readers) == [metrics.JsonLinesExporter]
    assert any("opentelemetry-exporter-otlp-proto-http" in record.message for record in caplog.records)
