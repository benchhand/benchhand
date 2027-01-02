# SPDX-FileCopyrightText: 2027 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The metrics SDK of ``benchhand mcp``: where the core's metrics go (ADR-0035, bead bhn-rtqgr).

:mod:`benchhand_core.telemetry` records on the OpenTelemetry API. :func:`start` sets the SDK up behind it, once per
process:

- **The local file, by default.** Every :data:`EXPORT_INTERVAL_S`, and at shutdown, each metric point of the interval
  is appended as one JSON line to ``.benchhand/metrics.jsonl`` of the project the session is bound to, beside the job
  journal, and nowhere else: the folder and the file are opened with no link followed, and a file that isn't a
  regular one is refused. The points are deltas: each line holds what the interval recorded. A file that the next
  lines would take past :data:`MAX_FILE_BYTES` is renamed to ``metrics.1.jsonl``, replacing the one before, so each
  holds at most that, in whole lines; a line that doesn't fit an empty file is dropped. One writer at a time, across
  processes, holds ``metrics.lock`` for the size check, the rotation and the write; a write that fails part way is cut
  back to where it began, so the file holds only whole lines. With no project bound the points are dropped.
  ``BENCHHAND_METRICS=off`` turns the file off.
- **OTLP, only when asked.** ``BENCHHAND_METRICS_OTLP=1`` adds an OTLP over HTTP exporter, configured by the standard
  ``OTEL_EXPORTER_OTLP_*`` variables. Its package, ``opentelemetry-exporter-otlp-proto-http``, isn't a dependency:
  without it the server logs how to add it and goes on. Nothing leaves the machine unless both are there.

An exporter that fails logs a warning, once, and the build goes on: no metric ever fails a call. Every export, the
last one at shutdown too, waits for the lock only as long as its timeout, and that one takes only what is left of the
server's exit deadline: a final export that can't have the lock in time is dropped, and the server exits anyway.

The points carry a fixed resource, ``service.name=benchhand``: ``OTEL_RESOURCE_ATTRIBUTES`` and ``OTEL_SERVICE_NAME``
are not read, so no host, user or process detail goes to an OTLP collector either."""

from __future__ import annotations

import errno
import fcntl
import json
import logging
import os
import stat
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from benchhand_core.jobs.paths import STATE_FOLDER
from benchhand_core.storage.inside import open_folder_below
from opentelemetry import metrics
from opentelemetry.sdk.metrics import (
    Counter,
    Histogram,
    MeterProvider,
    ObservableCounter,
    ObservableGauge,
    ObservableUpDownCounter,
    UpDownCounter,
)
from opentelemetry.sdk.metrics.export import (
    AggregationTemporality,
    HistogramDataPoint,
    MetricExporter,
    MetricExportResult,
    MetricReader,
    MetricsData,
    NumberDataPoint,
    PeriodicExportingMetricReader,
)
from opentelemetry.sdk.metrics.view import ExplicitBucketHistogramAggregation, View
from opentelemetry.sdk.resources import Resource

__all__ = [
    "FILE_NAME",
    "LOCAL_VARIABLE",
    "MAX_FILE_BYTES",
    "OTLP_VARIABLE",
    "JsonLinesExporter",
    "Metrics",
    "start",
]

log = logging.getLogger(__name__)

FILE_NAME = "metrics.jsonl"
"""The local metrics file, in the project's ``.benchhand`` folder beside ``jobs.sqlite``."""
ROTATED_NAME = "metrics.1.jsonl"
LOCK_NAME = "metrics.lock"
"""The lock file beside it: whoever holds its ``flock`` checks the size, rotates and writes."""
LOCK_POLL_S = 0.01
MAX_FILE_BYTES = 4 << 20
"""The most bytes of the local file before it is rotated: 4 MiB, so the two files hold at most 8 MiB."""
EXPORT_INTERVAL_S = 30
EXPORT_TIMEOUT_S = 5
"""The longest one export, or the flush at shutdown, may wait for the lock."""
RESOURCE = Resource({"service.name": "benchhand"})
"""The points' resource, fixed: made without the SDK's detectors, so no environment variable adds to it."""
_FILE_FLAGS = os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
_LOCK_FLAGS = os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
LOCAL_VARIABLE = "BENCHHAND_METRICS"
"""``off`` turns the local file off."""
OTLP_VARIABLE = "BENCHHAND_METRICS_OTLP"
"""``1`` adds the OTLP exporter."""
OTLP_PACKAGE = "opentelemetry-exporter-otlp-proto-http==1.46.2"
SECONDS_BOUNDS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 25, 50, 100, 250, 500, 1000, 2500)
"""The histogram buckets, in seconds: a stage or a request takes from milliseconds to tens of minutes."""
_DELTA = {
    kind: AggregationTemporality.DELTA
    for kind in (
        Counter,
        UpDownCounter,
        Histogram,
        ObservableCounter,
        ObservableUpDownCounter,
        ObservableGauge,
    )
}


def _stamp(nanos: int) -> str:
    return datetime.fromtimestamp(nanos / 1e9, UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _lines(data: MetricsData) -> Iterator[dict[str, Any]]:
    """Each point of ``data`` as the JSON object of its line."""
    for resource in data.resource_metrics:
        for scope in resource.scope_metrics:
            for metric in scope.metrics:
                for point in metric.data.data_points:
                    yield {
                        "at": _stamp(point.time_unix_nano),
                        "start": _stamp(point.start_time_unix_nano),
                        "metric": metric.name,
                        "unit": metric.unit,
                        "attributes": dict(point.attributes or {}),
                        **_values(point),
                    }


def _values(point: NumberDataPoint | HistogramDataPoint | Any) -> dict[str, Any]:
    if isinstance(point, HistogramDataPoint):
        return {
            "count": point.count,
            "sum": round(point.sum, 6),
            "min": None if point.min is None else round(point.min, 6),
            "max": None if point.max is None else round(point.max, 6),
            "bounds": list(point.explicit_bounds),
            "counts": list(point.bucket_counts),
        }
    return {"value": point.value}


class JsonLinesExporter(MetricExporter):
    """Append each export's points to ``<root>/.benchhand/metrics.jsonl`` of the project ``root_of`` names then;
    drop them when it names none. A failed write is logged once, cut back, and reported as a failure."""

    def __init__(self, root_of: Callable[[], Path | None], max_bytes: int = MAX_FILE_BYTES) -> None:
        super().__init__(preferred_temporality=_DELTA)
        self._root_of = root_of
        self._max_bytes = max_bytes
        self._warned = False
        self.deadline: float | None = None
        """The monotonic instant no export may wait past, set for the last one at shutdown (:meth:`Metrics.shutdown`)."""

    def export(
        self, metrics_data: MetricsData, timeout_millis: float = 10_000, **_: Any
    ) -> MetricExportResult:
        """Append ``metrics_data``'s points, waiting for the lock no longer than ``timeout_millis`` or the deadline."""
        lines = [(json.dumps(each, separators=(",", ":")) + "\n").encode() for each in _lines(metrics_data)]
        root = self._root_of()
        if not lines or root is None:
            return MetricExportResult.SUCCESS
        wait_s = timeout_millis / 1000
        if self.deadline is not None:
            wait_s = min(wait_s, self.deadline - time.monotonic())
        try:
            dropped = _append(root, lines, self._max_bytes, max(wait_s, 0.0))
        except OSError as failure:
            self._warn(
                f"the metrics file can't be written ({failure.strerror or failure}); metrics are dropped"
            )
            return MetricExportResult.FAILURE
        if dropped:
            self._warn(f"a metrics line is over the {self._max_bytes}-byte bound of the file; it is dropped")
            return MetricExportResult.FAILURE
        return MetricExportResult.SUCCESS

    def _warn(self, message: str) -> None:
        if not self._warned:
            self._warned = True
            log.warning("%s", message)

    def force_flush(self, timeout_millis: float = 10_000) -> bool:
        """Nothing is buffered here: each export is written at once."""
        del timeout_millis
        return True

    def shutdown(self, timeout_millis: float = 30_000, **_: Any) -> None:
        """Nothing to close: each export opens and closes the file."""
        del timeout_millis


def _append(root: Path, lines: Sequence[bytes], max_bytes: int, wait_s: float) -> int:
    """Append the ``lines`` that fit to the metrics file of ``root``'s state folder, under its lock, rotated first when
    they would take it past ``max_bytes``. The number of lines dropped: those past ``max_bytes`` of an empty file.
    Raises OSError when the folder or a file is a link or not what it should be, the lock isn't free within
    ``wait_s``, or the write fails; a failed write is cut back to where it began."""
    kept = _fitting(lines, max_bytes)
    folder = open_folder_below(root, (STATE_FOLDER,), create=True)
    if folder is None:  # made and gone at once: nothing to write to
        raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), STATE_FOLDER)
    try:
        with _locked(folder, wait_s):
            body = b"".join(kept)
            fd = _opened(folder)
            try:
                size = os.fstat(fd).st_size
                if size and size + len(body) > max_bytes:
                    os.replace(FILE_NAME, ROTATED_NAME, src_dir_fd=folder, dst_dir_fd=folder)
                    closing, fd = fd, -1  # never closed twice, though the open below fails
                    os.close(closing)
                    fd = _opened(folder)
                    size = 0
                _write_whole(fd, body, size)
            finally:
                if fd >= 0:
                    os.close(fd)
    finally:
        os.close(folder)
    return len(lines) - len(kept)


def _fitting(lines: Sequence[bytes], max_bytes: int) -> list[bytes]:
    """The first of ``lines`` that fit ``max_bytes`` together: a batch over the bound keeps what an empty file holds."""
    kept: list[bytes] = []
    total = 0
    for line in lines:
        if total + len(line) > max_bytes:
            break
        kept.append(line)
        total += len(line)
    return kept


@contextmanager
def _locked(folder: int, wait_s: float) -> Iterator[None]:
    """Hold the ``flock`` of the lock file in ``folder``, waited for at most ``wait_s``; TimeoutError past that."""
    fd = os.open(LOCK_NAME, _LOCK_FLAGS, 0o644, dir_fd=folder)
    try:
        _regular(fd)
        until = time.monotonic() + wait_s
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= until:
                    raise TimeoutError(errno.ETIMEDOUT, "another writer holds the metrics lock") from None
                time.sleep(LOCK_POLL_S)
        yield
    finally:
        os.close(fd)  # which lets the lock go


def _opened(folder: int) -> int:
    """The metrics file in ``folder``, opened to append with no link followed; OSError when it isn't a regular
    file. The open doesn't block, so a FIFO in its place can't hold the export."""
    fd = os.open(FILE_NAME, _FILE_FLAGS, 0o644, dir_fd=folder)
    try:
        _regular(fd)
    except BaseException:
        os.close(fd)
        raise
    return fd


def _regular(fd: int) -> None:
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        raise OSError(errno.EINVAL, "not a regular file")


def _write_whole(fd: int, body: bytes, start: int) -> None:
    """Write ``body`` whole to ``fd``, which is ``start`` bytes long. A write that takes part of it goes on with the
    rest; one that fails, or takes nothing, cuts the file back to ``start`` and raises, so no part of a line stays."""
    view = memoryview(body)
    try:
        while view:
            written = os.write(fd, view)
            if not written:
                raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))
            view = view[written:]
    except OSError:
        with suppress(OSError):
            os.ftruncate(fd, start)
        raise


@dataclass
class Metrics:
    """The SDK :func:`start` set up: its readers, flushed and stopped by :meth:`shutdown`."""

    provider: MeterProvider | None
    readers: Sequence[MetricReader] = field(default_factory=tuple)
    files: Sequence[JsonLinesExporter] = field(default_factory=tuple)
    """The local file's exporter, when it is on: its last export waits no longer than the shutdown may."""

    def shutdown(self, budget_s: float | None = None) -> None:
        """Export what is left and stop, in at most :data:`EXPORT_TIMEOUT_S`, or ``budget_s`` when that is less (what
        is left of the server's exit deadline); never raises. A last export that can't be made in time is dropped."""
        if self.provider is None:
            return
        seconds = max(0.0, EXPORT_TIMEOUT_S if budget_s is None else min(budget_s, EXPORT_TIMEOUT_S))
        deadline = time.monotonic() + seconds
        for exporter in self.files:
            exporter.deadline = deadline
        try:
            self.provider.shutdown(timeout_millis=seconds * 1000)
        except Exception as failure:  # noqa: BLE001 - a metric never fails the server's exit
            log.warning("the metrics could not be flushed at shutdown: %s", type(failure).__name__)


def _otlp_reader() -> MetricReader | None:
    """The OTLP reader, or None, with the fix logged, when its exporter package isn't installed."""
    try:  # the optional, opt-in exporter: imported only when asked, and absent from the dev environment
        from opentelemetry.exporter.otlp.proto.http.metric_exporter import (  # noqa: PLC0415  # pyright: ignore[reportMissingImports]
            OTLPMetricExporter,
        )
    except ImportError:
        log.warning(
            "%s=1 asks for OTLP metrics, but %s isn't installed: add it, as with "
            "`uv tool install benchhand --with %s`; metrics stay local",
            OTLP_VARIABLE,
            OTLP_PACKAGE.partition("==")[0],
            OTLP_PACKAGE,
        )
        return None
    return PeriodicExportingMetricReader(
        OTLPMetricExporter(preferred_temporality=_DELTA),
        export_interval_millis=EXPORT_INTERVAL_S * 1000,
        export_timeout_millis=EXPORT_TIMEOUT_S * 1000,
    )


def readers_for(
    environ: Mapping[str, str], root_of: Callable[[], Path | None]
) -> tuple[list[MetricReader], list[JsonLinesExporter]]:
    """The readers the variables of ``environ`` ask for, and the local file's exporter among them: the local file
    unless ``BENCHHAND_METRICS=off``, and OTLP only with ``BENCHHAND_METRICS_OTLP=1``."""
    readers: list[MetricReader] = []
    files: list[JsonLinesExporter] = []
    if environ.get(LOCAL_VARIABLE, "").strip().lower() != "off":
        files.append(JsonLinesExporter(root_of))
        readers.append(
            PeriodicExportingMetricReader(
                files[0],
                export_interval_millis=EXPORT_INTERVAL_S * 1000,
                export_timeout_millis=EXPORT_TIMEOUT_S * 1000,
            )
        )
    if environ.get(OTLP_VARIABLE, "").strip() == "1" and (otlp := _otlp_reader()) is not None:
        readers.append(otlp)
    return readers, files


def start(root_of: Callable[[], Path | None], environ: Mapping[str, str] | None = None) -> Metrics:
    """Set the SDK up as the process's meter provider, with the readers ``environ`` (the process's by default) asks
    for; none set up nothing. A provider that can't be made is logged, and the server runs with no metrics."""
    try:
        readers, files = readers_for(os.environ if environ is None else environ, root_of)
        if not readers:
            return Metrics(None)
        provider = MeterProvider(
            resource=RESOURCE,
            metric_readers=readers,
            views=[
                View(
                    instrument_type=Histogram, aggregation=ExplicitBucketHistogramAggregation(SECONDS_BOUNDS)
                )
            ],
        )
        metrics.set_meter_provider(provider)
    except Exception as failure:  # noqa: BLE001 - a metric never fails the server's start
        log.warning("metrics are off: the SDK could not be set up (%s)", type(failure).__name__)
        return Metrics(None)
    return Metrics(provider, tuple(readers), tuple(files))
