# SPDX-FileCopyrightText: 2027 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The metrics SDK of ``benchhand mcp``: where the core's metrics go (ADR-0035, bead bhn-rtqgr).

:mod:`benchhand_core.telemetry` records on the OpenTelemetry API. :func:`start` sets the SDK up behind it, once per
process:

- **The local file, by default.** Every :data:`EXPORT_INTERVAL_S`, and at shutdown, each metric point of the interval
  is appended as one JSON line to ``.benchhand/metrics.jsonl`` of the project the session is bound to, beside the job
  journal. The points are deltas: each line holds what the interval recorded. A file past :data:`MAX_FILE_BYTES` is
  renamed to ``metrics.1.jsonl``, replacing the one before, so the two hold at most twice that. With no project bound
  the points are dropped. ``BENCHHAND_METRICS=off`` turns the file off.
- **OTLP, only when asked.** ``BENCHHAND_METRICS_OTLP=1`` adds an OTLP over HTTP exporter, configured by the standard
  ``OTEL_EXPORTER_OTLP_*`` variables. Its package, ``opentelemetry-exporter-otlp-proto-http``, isn't a dependency:
  without it the server logs how to add it and goes on. Nothing leaves the machine unless both are there.

An exporter that fails logs a warning, once, and the build goes on: no metric ever fails a call."""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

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

STATE_FOLDER = ".benchhand"
FILE_NAME = "metrics.jsonl"
"""The local metrics file, in the project's ``.benchhand`` folder beside ``jobs.sqlite``."""
ROTATED_NAME = "metrics.1.jsonl"
MAX_FILE_BYTES = 4 << 20
"""The most bytes of the local file before it is rotated: 4 MiB, so the two files hold at most 8 MiB."""
EXPORT_INTERVAL_S = 30
EXPORT_TIMEOUT_S = 5
"""The longest one export, or the flush at shutdown, may take."""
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
    drop them when it names none. A failed write is logged once and dropped."""

    def __init__(self, root_of: Callable[[], Path | None], max_bytes: int = MAX_FILE_BYTES) -> None:
        super().__init__(preferred_temporality=_DELTA)
        self._root_of = root_of
        self._max_bytes = max_bytes
        self._warned = False

    def export(
        self, metrics_data: MetricsData, timeout_millis: float = 10_000, **_: Any
    ) -> MetricExportResult:
        """Append ``metrics_data``'s points; a local write takes no timeout of its own."""
        del timeout_millis
        body = "".join(
            json.dumps(each, separators=(",", ":")) + "\n" for each in _lines(metrics_data)
        ).encode()
        root = self._root_of()
        if not body or root is None:
            return MetricExportResult.SUCCESS
        try:
            _append(root / STATE_FOLDER, body, self._max_bytes)
        except OSError as failure:
            if not self._warned:
                self._warned = True
                log.warning("the metrics file can't be written (%s); metrics are dropped", failure.strerror)
            return MetricExportResult.FAILURE
        return MetricExportResult.SUCCESS

    def force_flush(self, timeout_millis: float = 10_000) -> bool:
        """Nothing is buffered here: each export is written at once."""
        del timeout_millis
        return True

    def shutdown(self, timeout_millis: float = 30_000, **_: Any) -> None:
        """Nothing to close: each export opens and closes the file."""
        del timeout_millis


def _append(folder: Path, body: bytes, max_bytes: int) -> None:
    """Append ``body`` to ``folder``'s metrics file, rotated first when it would pass ``max_bytes``. The file is opened
    with no link followed, and written whole in one call."""
    folder.mkdir(exist_ok=True)
    path = folder / FILE_NAME
    try:
        size = os.lstat(path).st_size
    except FileNotFoundError:
        size = 0
    if size and size + len(body) > max_bytes:
        os.replace(path, folder / ROTATED_NAME)
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o644)
    try:
        os.write(fd, body)
    finally:
        os.close(fd)


@dataclass
class Metrics:
    """The SDK :func:`start` set up: its readers, flushed and stopped by :meth:`shutdown`."""

    provider: MeterProvider | None
    readers: Sequence[MetricReader] = field(default_factory=tuple)

    def shutdown(self) -> None:
        """Export what is left and stop, in at most :data:`EXPORT_TIMEOUT_S`; never raises."""
        if self.provider is None:
            return
        try:
            self.provider.shutdown(timeout_millis=EXPORT_TIMEOUT_S * 1000)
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


def readers_for(environ: Mapping[str, str], root_of: Callable[[], Path | None]) -> list[MetricReader]:
    """The readers the variables of ``environ`` ask for: the local file unless ``BENCHHAND_METRICS=off``, and OTLP
    only with ``BENCHHAND_METRICS_OTLP=1``."""
    readers: list[MetricReader] = []
    if environ.get(LOCAL_VARIABLE, "").strip().lower() != "off":
        readers.append(
            PeriodicExportingMetricReader(
                JsonLinesExporter(root_of),
                export_interval_millis=EXPORT_INTERVAL_S * 1000,
                export_timeout_millis=EXPORT_TIMEOUT_S * 1000,
            )
        )
    if environ.get(OTLP_VARIABLE, "").strip() == "1" and (otlp := _otlp_reader()) is not None:
        readers.append(otlp)
    return readers


def start(root_of: Callable[[], Path | None], environ: Mapping[str, str] | None = None) -> Metrics:
    """Set the SDK up as the process's meter provider, with the readers ``environ`` (the process's by default) asks
    for; none set up nothing. A provider that can't be made is logged, and the server runs with no metrics."""
    try:
        readers = readers_for(os.environ if environ is None else environ, root_of)
        if not readers:
            return Metrics(None)
        provider = MeterProvider(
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
    return Metrics(provider, tuple(readers))
