# SPDX-FileCopyrightText: 2027 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The SDK behind the core's metrics in a test: one in-memory reader for the process (ADR-0035).

The API's meter provider can be set once per process, so the first :func:`reader` call sets it, and every later call
gets the same reader. Its points are deltas: :func:`collected` gives what was recorded since the previous collect, so
a test drains the reader first and reads only its own points."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from opentelemetry import metrics
from opentelemetry.sdk.metrics import Counter, Histogram, MeterProvider
from opentelemetry.sdk.metrics.export import AggregationTemporality, InMemoryMetricReader

_READERS: list[InMemoryMetricReader] = []


@dataclass(frozen=True)
class Point:
    """One collected point: its metric, attributes, and its count (a histogram's) or value (a counter's)."""

    metric: str
    attributes: dict[str, Any]
    amount: float


def reader() -> InMemoryMetricReader:
    """The process's in-memory reader, set up as the meter provider's on the first call."""
    if not _READERS:
        made = InMemoryMetricReader(
            preferred_temporality={
                Counter: AggregationTemporality.DELTA,
                Histogram: AggregationTemporality.DELTA,
            }
        )
        metrics.set_meter_provider(MeterProvider(metric_readers=[made]))
        _READERS.append(made)
    return _READERS[0]


def collected() -> list[Point]:
    """Every point recorded since the last collect."""
    data = reader().get_metrics_data()
    if data is None:
        return []
    return [
        Point(
            metric.name,
            dict(point.attributes or {}),
            getattr(point, "count", None) or getattr(point, "value", 0),
        )
        for resource in data.resource_metrics
        for scope in resource.scope_metrics
        for metric in scope.metrics
        for point in metric.data.data_points
    ]


def drained() -> None:
    """Drop what was recorded so far, so the next :func:`collected` holds only what follows."""
    collected()
