# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The idempotency key of a keyed start (spec 004 FR-019 to FR-028, research R4, R5; critique C1; security review
S6).

A start's key is its arguments' `idempotency_key`. Inside the start transaction the service reads the row that holds
the key's claim, and `key_outcome` looks up what the start does with it in research R5's table. A replay needs the
same tool and the same inputs digest (`same_request`). A fresh run moves only the claim: the old row keeps the
request key in its entry and answers its final status, and the new row takes the claim (FR-028, critique C1).

A keyed start never runs from memory: with the journal unavailable, nothing could hold the key's claim, so the start
is refused with `jobs.journal_unavailable` rather than risk a second run (FR-025, S6). So is an unkeyed ordered
start, a `model.build` of a version: no reader would see its admission (M3.8, bhn-0yt90).
"""

from __future__ import annotations

import copy
from collections.abc import Mapping
from enum import StrEnum
from pathlib import Path

from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction
from benchhand_contracts.models.jobs.job_schema import JobJournalEntry, JobStatus
from pydantic import JsonValue

from benchhand_core.jobs.errors import JOURNAL_UNAVAILABLE, JobError
from benchhand_core.jobs.journal import JournalOffReason, same_request

IDEMPOTENCY_KEY_FIELD = "idempotency_key"  # the jobs.start descriptor's key field (contracts/jobs/tools.tsp)
JOBS_STATUS_TOOL = "jobs.status"


class KeyOutcome(StrEnum):
    """What a keyed start does with the row that holds its key's claim (research R5)."""

    start = "start"  # no row holds the claim: insert the new row with it
    replay = "replay"  # answer the holder's handle and start nothing (FR-021)
    fresh_run = "fresh_run"  # clear the holder's claim, then insert the new row with it (FR-028, C1)
    conflict = "conflict"  # another tool or inputs digest holds the claim: jobs.key_conflict (FR-022)


# Research R5's table: the claim holder's status, and whether it is the same request, give the outcome.
KEY_TABLE: Mapping[tuple[JobStatus, bool], KeyOutcome] = {
    **{
        (status, True): KeyOutcome.replay
        for status in (JobStatus.queued, JobStatus.running, JobStatus.succeeded)
    },
    **{
        (status, True): KeyOutcome.fresh_run
        for status in (JobStatus.failed, JobStatus.cancelled, JobStatus.interrupted)
    },
    **{(status, False): KeyOutcome.conflict for status in JobStatus},
}


def key_outcome(holder: JobJournalEntry | None, entry: JobJournalEntry) -> KeyOutcome:
    """The outcome of starting `entry` when `holder` holds its key's claim, None for no row. A key with no row,
    pruned or lost with a rebuilt database, starts a new job (FR-027)."""
    if holder is None:
        return KeyOutcome.start
    return KEY_TABLE[holder.status, same_request(holder, entry)]


class KeyConflict(JobError):
    """A refusal: the key's claim is held by a job of another tool or other inputs (FR-022, SC-003). Nothing is
    journaled or started. `next_actions` asks for the status of the job that holds the claim."""

    code = "jobs.key_conflict"

    def __init__(self, holder: JobJournalEntry) -> None:
        key = holder.idempotency_key  # the holder's request key, which its claim holds
        self.key = key
        self.job_id = holder.job_id
        super().__init__(
            f"the idempotency key {key} belongs to job {holder.job_id}, a {holder.tool} call with other inputs; "
            "a start with other inputs needs a key of its own"
        )
        self.next_actions: tuple[EnvelopeNextAction, ...] = (
            EnvelopeNextAction(
                tool=JOBS_STATUS_TOOL,
                arguments={"job_id": holder.job_id},
                reason=f"see job {holder.job_id}, which holds the idempotency key {key}",
                needs_user=False,
            ),
        )


class JournalUnavailableRefusal(JobError):
    """A refusal: a keyed start while the job journal is unavailable, so nothing can hold the key's claim (FR-025,
    security review S6), or an unkeyed ordered start (`model.build` of a version), whose admission no reader of
    another session could see (bhn-0yt90). Nothing is started. An unkeyed one has the first next action only,
    the same start once the cause is fixed and a new session is open.

    For a keyed start, `next_actions` holds, in order: the same start with the same key, once the cause the journal at `database`
    reports is fixed and a new session is open, since this session's journal stays off; `jobs.status` of
    `held_job_id`, a running job of this session started with the key, when there is one; and, as a separate
    choice, the start without the key, which can run the work twice."""

    code = JOURNAL_UNAVAILABLE

    def __init__(
        self,
        tool: str,
        arguments: Mapping[str, JsonValue],
        *,
        database: Path,
        reason: JournalOffReason,
        held_job_id: str | None,
    ) -> None:
        key = arguments.get(IDEMPOTENCY_KEY_FIELD)
        self.reason = reason
        if key is None:
            super().__init__(
                f"the job journal at {database} is unavailable ({reason}), so this {tool} start can't be admitted "
                "where every session orders its builds; it is refused rather than run unseen"
            )
            self.next_actions: tuple[EnvelopeNextAction, ...] = (
                EnvelopeNextAction(
                    tool=tool,
                    arguments=copy.deepcopy(dict(arguments)),
                    reason=f"fix the cause the job journal at {database} reports ({reason}), open a new session, "
                    "then make this start again",
                    needs_user=True,
                ),
            )
            return
        super().__init__(
            f"the job journal at {database} is unavailable ({reason}), so the idempotency key {key} can't be "
            "claimed; a keyed start is refused rather than run the work twice"
        )
        keyed = EnvelopeNextAction(
            tool=tool,
            arguments=copy.deepcopy(dict(arguments)),
            reason=f"fix the cause the job journal at {database} reports ({reason}), open a new session, then make "
            f"this start again with the same idempotency key {key}",
            needs_user=True,
        )
        status = EnvelopeNextAction(
            tool=JOBS_STATUS_TOOL,
            arguments={"job_id": held_job_id},
            reason=f"see job {held_job_id}, which this session started with the idempotency key {key} and still runs",
            needs_user=False,
        )
        keyless = EnvelopeNextAction(
            tool=tool,
            arguments={
                name: copy.deepcopy(value)
                for name, value in arguments.items()
                if name != IDEMPOTENCY_KEY_FIELD
            },
            reason="start without the idempotency key: nothing then checks for an earlier start of this work, so "
            "it can run the work twice",
            needs_user=True,
        )
        self.next_actions = (keyed, keyless) if held_job_id is None else (keyed, status, keyless)
