# SPDX-FileCopyrightText: 2027 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The timing report of a finished job: its queue wait, its run and where a build's time went (bead bhn-b6npy).

``jobs.result`` serves it as ``timing``, beside the job's handle and its kept result, and ``benchhand jobs timing`` prints
it. It is read, never stored: the waits come from the handle's ``createdAt``, ``startedAt`` and ``finishedAt``, which are
whole seconds, and the stages from the ``stages`` that a ``model/build`` job's kept payload lists (bead bhn-u5t3d,
:mod:`benchhand_core.kernel.stage_times`). A job whose result lists none has the two waits and empty lists. A stage row
that isn't the shape the payload writes is left out, so a kept result from another version never fails the read.

``cache_reused`` is the contract's place for what a build's cache supplied instead of doing; no build reports it yet, so
it is never set here."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any

from benchhand_contracts.models.jobs.job_schema import JobHandle
from benchhand_contracts.models.jobs.tools_schema import JobTiming, StageTotal, TimedStage

from benchhand_core.kernel.stage_times import BUILD_STAGES

__all__ = ["SLOWEST", "job_timing"]

SLOWEST = 5
"""How many of the slowest stages the report lists, the contract's bound."""


def job_timing(handle: JobHandle, kept: Mapping[str, Any]) -> JobTiming:
    """The timing of the finished job ``handle``, whose kept result is ``kept`` (the finalised envelope)."""
    stages = _stages(kept)
    ends = [each.offset_s + each.seconds for each in stages]
    report: dict[str, Any] = {
        "queue_wait_s": _queue_wait(handle),
        "run_s": _between(handle.started_at, handle.finished_at),
        "stages_s": round(max(ends), 3) if ends else None,
    }
    report = {name: value for name, value in report.items() if value is not None}  # an unset field is absent
    report["top_level"] = _top_level(stages)
    report["slowest"] = sorted(stages, key=lambda each: (-each.seconds, each.offset_s))[:SLOWEST]
    return JobTiming.model_validate(report)


def _queue_wait(handle: JobHandle) -> float | None:
    """The seconds from creation to start; a job that ended before it started waited until its end."""
    return _between(handle.created_at, handle.started_at or handle.finished_at)


def _between(first: str | None, last: str | None) -> float | None:
    """The seconds from the timestamp ``first`` to ``last``, None when either is missing or unreadable."""
    if first is None or last is None:
        return None
    try:
        return max((datetime.fromisoformat(last) - datetime.fromisoformat(first)).total_seconds(), 0.0)
    except ValueError:  # a leap second, which the timestamp pattern admits and datetime doesn't
        return None


def _stages(kept: Mapping[str, Any]) -> list[TimedStage]:
    """The stages of the kept result's payload that have the shape the build writes, in the order it lists them."""
    payload = kept.get("payload")
    listed = payload.get("stages") if isinstance(payload, Mapping) else None
    found = []
    for row in listed if isinstance(listed, list) else ():
        stage = _stage(row)
        if stage is not None:
            found.append(stage)
    return found


def _stage(row: Any) -> TimedStage | None:
    if not isinstance(row, Mapping):
        return None
    try:
        return TimedStage.model_validate(row)
    except ValueError:
        return None


def _top_level(stages: list[TimedStage]) -> list[StageTotal]:
    """Each top-level stage the build ran, its runs summed, in the order a build runs them (``BUILD_STAGES``)."""
    totals: dict[str, float] = {}
    for each in stages:
        if each.stage in BUILD_STAGES:
            totals[each.stage] = totals.get(each.stage, 0.0) + each.seconds
    return [StageTotal(stage=name, seconds=round(totals[name], 3)) for name in BUILD_STAGES if name in totals]
