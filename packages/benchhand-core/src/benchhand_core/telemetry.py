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
(``benchhand.metrics``) the instruments made here record to it. An attribute holds only a name the code fixes, never
project data:

- A stage's ``stage`` and a cache lookup's ``kind`` take only the names their module lists with :func:`bound`
  (:data:`STAGE`, :data:`CACHE_KIND`), and a job's ``status`` only a job status; any other value is recorded as
  ``other``.
- ``provider``, ``hook`` and a job's ``kind`` are names a provider's manifest or a job's registered tool declares, so
  the set isn't closed here: each is checked against :data:`LABEL`, and one that doesn't match, such as a path or a
  user's text, is recorded as ``other``. A lowercase word passes that check; it is the callers that pass only
  declared names, never a part number, a version name or a folder.
- An attribute whose value is None, such as the provider of a stage that ran on none, is left out.

Recording never raises: a metric is worth less than the work it measures."""

from __future__ import annotations

import functools
import re
from collections.abc import Iterable
from contextlib import suppress

from benchhand_contracts.models.jobs.job_schema import JobStatus
from opentelemetry import metrics

__all__ = [
    "LABEL",
    "OTHER",
    "CACHE_KIND",
    "STAGE",
    "bound",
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


STAGE = "stage"
"""The closed set of a build stage's names, which :mod:`~benchhand_core.kernel.stage_times` gives."""
CACHE_KIND = "cache_kind"
"""The closed set of the cache kinds, which the part and result caches give."""
_STATUS = "status"
_BOUNDED: dict[str, frozenset[str]] = {_STATUS: frozenset(status.value for status in JobStatus)}
"""The closed sets, each with every value an attribute of it may hold; :func:`bound` adds to them."""


def bound(name: str, values: Iterable[str]) -> None:
    """Close the set ``name`` (:data:`STAGE`, :data:`CACHE_KIND`) to ``values``, with what earlier calls gave: any
    other value is recorded as ``other``. The module that owns the names calls it as it is imported."""
    _BOUNDED[name] = _BOUNDED.get(name, frozenset()) | frozenset(values)
    _attributes.cache_clear()


def label(value: str | None) -> str | None:
    """``value`` as an attribute: itself when :data:`LABEL` takes it, ``other`` when not, None for None."""
    if value is None:
        return None
    return value if LABEL.fullmatch(value) else OTHER


def _kept(value: str, closed: str | None) -> str:
    if closed is not None:
        return value if value in _BOUNDED.get(closed, frozenset()) else OTHER
    return label(value) or OTHER


@functools.lru_cache(maxsize=512)
def _attributes(*given: tuple[str, str | None, str | None]) -> dict[str, str]:
    """The attributes of ``given``'s ``(key, value, closed set or None)``, made once for each set of values: a build
    records the same few on every stage and lookup. The dict is shared, so no caller changes it."""
    return {key: _kept(value, closed) for key, value, closed in given if value is not None}


def stage_seconds(stage: str, seconds: float, provider: str | None = None) -> None:
    """One build stage of ``seconds``, run on ``provider`` when it names one."""
    with suppress(Exception):  # a metric never fails the build
        _stage.record(max(seconds, 0.0), _attributes(("stage", stage, STAGE), ("provider", provider, None)))


def cache_lookup(kind: str, *, hit: bool) -> None:
    """One lookup of a ``kind`` entry (``part``, ``sweep``, ``pair``, ``fea``): a hit or a miss."""
    with suppress(Exception):
        (_hits if hit else _misses).add(1, _attributes(("kind", kind, CACHE_KIND)))


def provider_request(provider: str, hook: str, *, wait_s: float, duration_s: float) -> None:
    """One request of ``hook`` (``<kind>/<id>``) to ``provider`` that was sent: its wait for a slot and the write
    lock before its first byte, and its time from that byte to its end."""
    with suppress(Exception):  # a metric never fails a request
        attributes = _attributes(("provider", provider, None), ("hook", hook.replace("/", "."), None))
        _wait.record(max(wait_s, 0.0), attributes)
        _request.record(max(duration_s, 0.0), attributes)


def job_ended(kind: str, status: str) -> None:
    """One job of ``kind`` that ended with ``status``."""
    with suppress(Exception):
        _jobs.add(1, _attributes(("kind", kind.replace("/", "."), None), ("status", status, _STATUS)))
