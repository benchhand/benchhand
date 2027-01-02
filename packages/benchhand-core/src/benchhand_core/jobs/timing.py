# SPDX-FileCopyrightText: 2027 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The timing report of a finished job: its recorded lifecycle times and where a build's time went (bead bhn-b6npy).

``jobs.result`` serves it as ``timing``, beside the job's handle and its kept result, and ``benchhand jobs timing`` prints
it. It is read, never stored, and it reports only what was recorded, each field named by what it measures:

- ``created_to_started_s`` and ``started_to_finished_s`` are the handle's ``createdAt``, ``startedAt`` and
  ``finishedAt``, whole seconds. ``startedAt`` is written once the work was launched and ``finishedAt`` once the service
  reaped the job, which may be after its work exited, so neither is the work's own run time. An interval whose end reads
  before its start, or that the datetime can't read, is absent, never 0.
- The stages are the ``stages`` a ``model/build`` job's kept payload lists (bead bhn-u5t3d,
  :mod:`benchhand_core.kernel.stage_times`), which a build writes only for a stage that did its work. A row that fails
  the contract's ``TimedStage`` schema, such as a boolean or string duration or an explicit null detail, is left out, so
  it is never summed or ranked, and a kept result from another version never fails the read.

``cache_reused`` is the contract's place for what a build's cache supplied instead of doing; no build reports it yet, so
it is never set here."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any

from benchhand_contracts import ContractViolation, validate
from benchhand_contracts.models.jobs.job_schema import JobHandle
from benchhand_contracts.models.jobs.tools_schema import JobTiming, StageTotal, TimedStage
from benchhand_contracts.schema_ids import contract_id

from benchhand_core.kernel.stage_times import BUILD_STAGES

__all__ = ["SLOWEST", "job_timing"]

SLOWEST = 5
"""How many of the slowest stages the report lists, the contract's bound."""
_STAGE_SCHEMA = f"{contract_id('jobs/tools.schema.json')}#/$defs/TimedStage"


def job_timing(handle: JobHandle, kept: Mapping[str, Any]) -> JobTiming:
    """The timing of the finished job ``handle``, whose kept result is ``kept`` (the finalised envelope)."""
    stages = _stages(kept)
    ends = [each.offset_s + each.seconds for each in stages]
    report: dict[str, Any] = {
        "created_to_started_s": _between(handle.created_at, handle.started_at),
        "started_to_finished_s": _between(handle.started_at, handle.finished_at),
        "stages_s": round(max(ends), 3) if ends else None,
    }
    report = {name: value for name, value in report.items() if value is not None}  # an unset field is absent
    report["top_level"] = _top_level(stages)
    report["slowest"] = sorted(stages, key=lambda each: (-each.seconds, each.offset_s))[:SLOWEST]
    return JobTiming.model_validate(report)


def _between(first: str | None, last: str | None) -> float | None:
    """The seconds from the timestamp ``first`` to ``last``, None when either is missing or unreadable, or when
    ``last`` reads before ``first``: a clock that went back measured nothing, and 0 would claim it did."""
    if first is None or last is None:
        return None
    try:
        seconds = (datetime.fromisoformat(last) - datetime.fromisoformat(first)).total_seconds()
    except ValueError:  # a leap second, which the timestamp pattern admits and datetime doesn't
        return None
    return seconds if seconds >= 0 else None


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
    """``row`` once it passes the contract's ``TimedStage`` schema, which the lax model alone doesn't check: it would
    read ``true`` as 1.0 s and take an explicit null detail."""
    try:
        validate(_STAGE_SCHEMA, row)
    except ContractViolation:
        return None
    return TimedStage.model_validate(row)


def _top_level(stages: list[TimedStage]) -> list[StageTotal]:
    """Each top-level stage the build timed as run, its runs summed, in the order a build runs them (``BUILD_STAGES``)."""
    totals: dict[str, float] = {}
    for each in stages:
        if each.stage in BUILD_STAGES:
            totals[each.stage] = totals.get(each.stage, 0.0) + each.seconds
    return [StageTotal(stage=name, seconds=round(totals[name], 3)) for name in BUILD_STAGES if name in totals]
