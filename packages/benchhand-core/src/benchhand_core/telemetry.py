# SPDX-FileCopyrightText: 2027 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The core's metrics, on the OpenTelemetry API only (ADR-0035, bead bhn-rtqgr).

The core records at four boundaries that exist already, with no decorator on any function:

- the build's stage clock (:mod:`~benchhand_core.kernel.stage_times`): each stage's seconds, by stage and provider;
- the result and part caches: a hit or a miss of each lookup, by kind;
- the provider request path (:mod:`~benchhand_core.providers.connection`): the wait for a slot and the write lock
  before a request's first byte, and the time from that byte to its end, by provider and hook;
- the job service: each job that ends, by kind and status.

The API's meter is a proxy: without an SDK every call is a no-op, and once the app package sets one up
(``benchhand.metrics``) the instruments made here record to it. An attribute holds only a fixed name: each value is
checked against :data:`LABEL`, and one that doesn't match, such as a path, a version name or a user's text, is
recorded as ``other``. Recording never raises: a metric is worth less than the work it measures."""

from __future__ import annotations

import re
from collections.abc import Mapping
from contextlib import suppress

from opentelemetry import metrics

__all__ = [
    "LABEL",
    "OTHER",
    "cache_lookup",
    "job_ended",
    "label",
    "provider_request",
    "stage_seconds",
]

METER = "benchhand"
LABEL = re.compile(r"[a-z][a-z0-9_.-]{0,63}")
"""What an attribute value may be: a lowercase name of at most 64 characters, with no slash, space or colon, so no
path, URL or sentence passes."""
OTHER = "other"
"""The value recorded for one :data:`LABEL` refuses."""

_meter = metrics.get_meter(METER)
_stage = _meter.create_histogram(
    "benchhand.build.stage.duration", unit="s", description="The seconds of one stage of a build."
)
_hits = _meter.create_counter(
    "benchhand.cache.hits", unit="{lookup}", description="Cache lookups that found a reusable entry."
)
_misses = _meter.create_counter(
    "benchhand.cache.misses", unit="{lookup}", description="Cache lookups that found none."
)
_wait = _meter.create_histogram(
    "benchhand.provider.request.wait",
    unit="s",
    description="The seconds a provider request waited for a slot and the write lock before its first byte.",
)
_request = _meter.create_histogram(
    "benchhand.provider.request.duration",
    unit="s",
    description="The seconds from a provider request's first byte to its reply or its end.",
)
_jobs = _meter.create_counter("benchhand.jobs.ended", unit="{job}", description="Jobs that ended, by status.")


def label(value: str | None) -> str | None:
    """``value`` as an attribute: itself when :data:`LABEL` takes it, ``other`` when not, None for None."""
    if value is None:
        return None
    return value if LABEL.fullmatch(value) else OTHER


def _attributes(given: Mapping[str, str | None]) -> dict[str, str]:
    return {key: kept for key, value in given.items() if (kept := label(value)) is not None}


def stage_seconds(stage: str, seconds: float, provider: str | None = None) -> None:
    """One build stage of ``seconds``, run on ``provider`` when it names one."""
    with suppress(Exception):  # a metric never fails the build
        _stage.record(max(seconds, 0.0), _attributes({"stage": stage, "provider": provider}))


def cache_lookup(kind: str, *, hit: bool) -> None:
    """One lookup of a ``kind`` entry (``part``, ``sweep``, ``pair``, ``fea``): a hit or a miss."""
    with suppress(Exception):
        (_hits if hit else _misses).add(1, _attributes({"kind": kind}))


def provider_request(provider: str, hook: str, *, wait_s: float, duration_s: float) -> None:
    """One request of ``hook`` (``<kind>/<id>``) to ``provider`` that was sent: its wait for a slot and the write
    lock before its first byte, and its time from that byte to its end."""
    attributes = _attributes({"provider": provider, "hook": hook.replace("/", ".")})
    with suppress(Exception):  # a metric never fails a request
        _wait.record(max(wait_s, 0.0), attributes)
        _request.record(max(duration_s, 0.0), attributes)


def job_ended(kind: str, status: str) -> None:
    """One job of ``kind`` that ended with ``status``."""
    with suppress(Exception):
        _jobs.add(1, _attributes({"kind": kind.replace("/", "."), "status": status}))
