# SPDX-FileCopyrightText: 2027 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand mcp``'s metrics SDK (ADR-0035, bead bhn-rtqgr): the local JSON-lines file beside the job journal and
nowhere else, bounded in whole lines and rotated under one lock; OTLP only when asked; and an exporter that fails
reports it, cuts back what it began, and never raises."""

from __future__ import annotations

import errno
import json
import logging
import os
import sys
import threading
import types
from pathlib import Path
from typing import Any

import pytest
from benchhand import metrics
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import (
    InMemoryMetricReader,
    MetricExporter,
    MetricExportResult,
    MetricReader,
    MetricsData,
)

FOLDER = ".benchhand"
ROTATED = "metrics.1.jsonl"
OTLP_MODULE = "opentelemetry.exporter.otlp.proto.http.metric_exporter"


def _provider(root: Path | None, max_bytes: int = metrics.MAX_FILE_BYTES) -> MeterProvider:
    """A provider of its own (the process's global one stays unset) whose one reader writes below ``root``."""
    reader = metrics.PeriodicExportingMetricReader(
        metrics.JsonLinesExporter(lambda: root, max_bytes), export_interval_millis=3_600_000
    )
    return MeterProvider(metric_readers=[reader])


def _data(points: int, attribute: str = "part") -> MetricsData:
    """``points`` counter points, one for each value of the attribute, collected from a reader of its own."""
    reader = InMemoryMetricReader()
    provider = MeterProvider(metric_readers=[reader])
    counter = provider.get_meter("benchhand").create_counter("benchhand.cache.hits")
    for each in range(points):
        counter.add(1, {"kind": f"{attribute}{each}"})
    data = reader.get_metrics_data()
    provider.shutdown()
    assert data is not None
    return data


def _lines(path: Path) -> list[dict[str, object]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def _files_under(folder: Path) -> list[Path]:
    return sorted(path for path in folder.rglob("*") if not path.is_dir())


def test_points_are_appended_as_json_lines_beside_the_job_journal(tmp_path: Path) -> None:
    provider = _provider(tmp_path)
    meter = provider.get_meter("benchhand")
    meter.create_histogram("benchhand.build.stage.duration", unit="s").record(1.5, {"stage": "parts"})
    meter.create_counter("benchhand.cache.hits").add(2, {"kind": "part"})

    provider.force_flush()
    meter.create_counter("benchhand.cache.hits").add(1, {"kind": "part"})
    provider.shutdown()

    written = _lines(tmp_path / FOLDER / metrics.FILE_NAME)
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

    folder = tmp_path / FOLDER
    current, rotated = folder / metrics.FILE_NAME, folder / ROTATED
    assert rotated.exists()
    assert current.stat().st_size <= 600
    assert rotated.stat().st_size <= 600
    assert sorted(path.name for path in folder.iterdir()) == sorted(
        [metrics.FILE_NAME, ROTATED, metrics.LOCK_NAME]
    )


def test_a_batch_over_the_bound_keeps_the_whole_lines_that_fit_and_reports_the_rest_dropped(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    exporter = metrics.JsonLinesExporter(lambda: tmp_path, max_bytes=600)
    with caplog.at_level(logging.WARNING, logger="benchhand.metrics"):
        assert exporter.export(_data(1)) is MetricExportResult.SUCCESS
        assert exporter.export(_data(20)) is MetricExportResult.FAILURE  # 20 lines of about 200 bytes each

    folder = tmp_path / FOLDER
    for path in (folder / metrics.FILE_NAME, folder / ROTATED):
        assert path.stat().st_size <= 600
        assert _lines(path)  # whole lines only: each parses
    assert [record.message for record in caplog.records] == [
        "a metrics line is over the 600-byte bound of the file; it is dropped"
    ]


def test_two_writers_at_once_keep_both_files_in_the_bound_and_in_whole_lines(tmp_path: Path) -> None:
    start = threading.Barrier(2)
    results: list[MetricExportResult] = []

    def write() -> None:
        exporter = metrics.JsonLinesExporter(lambda: tmp_path, max_bytes=1500)
        data = _data(2)
        start.wait()
        results.extend(exporter.export(data) for _ in range(40))

    writers = [threading.Thread(target=write) for _ in range(2)]
    for each in writers:
        each.start()
    for each in writers:
        each.join()

    assert results == [MetricExportResult.SUCCESS] * 80
    folder = tmp_path / FOLDER
    for path in (folder / metrics.FILE_NAME, folder / ROTATED):
        assert path.stat().st_size <= 1500
        assert all(line["metric"] == "benchhand.cache.hits" for line in _lines(path))


def test_a_short_write_then_a_full_disk_fails_the_export_and_leaves_only_whole_lines(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    exporter = metrics.JsonLinesExporter(lambda: tmp_path)
    assert exporter.export(_data(1, "first")) is MetricExportResult.SUCCESS
    path = tmp_path / FOLDER / metrics.FILE_NAME
    metrics_file = path.stat().st_ino
    write = os.write
    calls: list[int] = []

    def short_then_full(fd: int, data: Any) -> int:
        if os.fstat(fd).st_ino != metrics_file:
            return write(fd, data)
        calls.append(len(data))
        if len(calls) == 1:
            return write(fd, bytes(data)[:7])  # part of the first line
        raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))

    monkeypatch.setattr(metrics.os, "write", short_then_full)
    assert exporter.export(_data(2, "second")) is MetricExportResult.FAILURE
    monkeypatch.setattr(metrics.os, "write", write)
    assert len(calls) == 2  # it went on after the short write, and the next one failed
    assert exporter.export(_data(1, "third")) is MetricExportResult.SUCCESS

    kinds = [line["attributes"] for line in _lines(path)]
    assert kinds == [{"kind": "first0"}, {"kind": "third0"}]


def test_with_no_project_bound_nothing_is_written_and_the_export_succeeds(tmp_path: Path) -> None:
    exporter = metrics.JsonLinesExporter(lambda: None)
    assert exporter.export(_data(1)) is MetricExportResult.SUCCESS
    assert _files_under(tmp_path) == []


@pytest.mark.parametrize("linked", ["file", "folder"])
def test_a_metrics_file_or_state_folder_that_is_a_link_is_never_followed_and_the_failure_is_logged_once(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, linked: str
) -> None:
    project, elsewhere = tmp_path / "project", tmp_path / "elsewhere"
    project.mkdir()
    elsewhere.mkdir()
    if linked == "folder":  # as a `.benchhand` linked to a folder in HOME would be
        (project / FOLDER).symlink_to(elsewhere, target_is_directory=True)
    else:
        (project / FOLDER).mkdir()
        (project / FOLDER / metrics.FILE_NAME).symlink_to(elsewhere / metrics.FILE_NAME)
    exporter = metrics.JsonLinesExporter(lambda: project)
    with caplog.at_level(logging.WARNING, logger="benchhand.metrics"):
        assert [exporter.export(_data(1)) for _ in range(2)] == [MetricExportResult.FAILURE] * 2

    assert _files_under(elsewhere) == []
    [warning] = [record.message for record in caplog.records]
    assert warning.startswith("the metrics file can't be written (")
    assert warning.endswith("); metrics are dropped")


def test_a_fifo_in_place_of_the_metrics_file_is_refused_without_waiting_for_a_reader(tmp_path: Path) -> None:
    (tmp_path / FOLDER).mkdir()
    os.mkfifo(tmp_path / FOLDER / metrics.FILE_NAME)
    exporter = metrics.JsonLinesExporter(lambda: tmp_path)
    assert exporter.export(_data(1)) is MetricExportResult.FAILURE


def test_an_export_waits_for_the_lock_no_longer_than_its_deadline(tmp_path: Path) -> None:
    import fcntl  # noqa: PLC0415 - only this test holds the lock itself

    (tmp_path / FOLDER).mkdir()
    held = os.open(tmp_path / FOLDER / metrics.LOCK_NAME, os.O_RDWR | os.O_CREAT, 0o644)
    try:
        fcntl.flock(held, fcntl.LOCK_EX)
        exporter = metrics.JsonLinesExporter(lambda: tmp_path)
        exporter.deadline = 0.0  # long past: a last export at shutdown with nothing of the exit left
        assert exporter.export(_data(1), timeout_millis=60_000) is MetricExportResult.FAILURE
    finally:
        os.close(held)
    assert not (tmp_path / FOLDER / metrics.FILE_NAME).exists()


def _written_by(readers: list[MetricReader], root: Path) -> list[Path]:
    """What the ``readers`` wrote below ``root`` for one point, once registered on a provider and shut down, so no
    reader's thread outlives the test."""
    provider = MeterProvider(metric_readers=readers)
    provider.get_meter("benchhand").create_counter("benchhand.cache.hits").add(1, {"kind": "part"})
    provider.shutdown()
    return _files_under(root)


def test_the_local_file_is_on_by_default_and_off_when_asked(tmp_path: Path) -> None:
    readers, files = metrics.readers_for({}, lambda: tmp_path)
    assert len(files) == 1
    assert [path.name for path in _written_by(readers, tmp_path)] == [metrics.FILE_NAME, metrics.LOCK_NAME]
    assert metrics.readers_for({metrics.LOCAL_VARIABLE: "off"}, lambda: tmp_path) == ([], [])


def test_otlp_asked_for_without_its_package_logs_the_fix_and_keeps_the_metrics_local(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(sys.modules, OTLP_MODULE, None)  # its import fails, installed or not
    with caplog.at_level(logging.WARNING, logger="benchhand.metrics"):
        readers, _ = metrics.readers_for({metrics.OTLP_VARIABLE: "1"}, lambda: tmp_path)

    assert len(readers) == 1
    assert [path.name for path in _written_by(readers, tmp_path)] == [metrics.FILE_NAME, metrics.LOCK_NAME]
    assert any("opentelemetry-exporter-otlp-proto-http" in record.message for record in caplog.records)


def test_otlp_asked_for_with_its_package_adds_its_reader_beside_the_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent: list[MetricsData] = []

    class Collector(MetricExporter):
        def __init__(self, **given: Any) -> None:
            super().__init__(**given)

        def export(
            self, metrics_data: MetricsData, timeout_millis: float = 10_000, **_: Any
        ) -> MetricExportResult:
            sent.append(metrics_data)
            return MetricExportResult.SUCCESS

        def force_flush(self, timeout_millis: float = 10_000) -> bool:
            return True

        def shutdown(self, timeout_millis: float = 30_000, **_: Any) -> None:
            pass

    module = types.ModuleType(OTLP_MODULE)
    module.OTLPMetricExporter = Collector  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, OTLP_MODULE, module)
    readers, files = metrics.readers_for({metrics.OTLP_VARIABLE: "1"}, lambda: tmp_path)

    assert (len(readers), len(files)) == (2, 1)
    assert [path.name for path in _written_by(readers, tmp_path)] == [metrics.FILE_NAME, metrics.LOCK_NAME]
    assert sent
