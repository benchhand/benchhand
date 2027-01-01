# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The job service's inputs and in-memory jobs: the start specs, the job a service holds and the handle it answers.

Split out of `benchhand_core.jobs.service`, which re-exports every name here (spec 004, data-model.md)."""

from __future__ import annotations

import copy
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from benchhand_contracts import ContractRefusal, ContractViolation, Finding, violations
from benchhand_contracts.models.jobs.job_schema import (
    JobHandle,
    JobJournalEntry,
    JobProgress,
    JobStatus,
    OwnToolJobKind,
    ReRunCall,
)
from benchhand_contracts.schema_ids import contract_id
from pydantic import JsonValue

from benchhand_core.jobs.finalise import ResultFinaliser
from benchhand_core.jobs.journal import JournalOffReason
from benchhand_core.jobs.keys import IDEMPOTENCY_KEY_FIELD
from benchhand_core.jobs.recovery import rerun_call
from benchhand_core.jobs.staging import UnjudgedStaging
from benchhand_core.jobs.work import JobWork, WorkLauncher
from benchhand_core.middleware.digest import arguments_digest

TERMINAL = frozenset({JobStatus.succeeded, JobStatus.failed, JobStatus.cancelled, JobStatus.interrupted})
JOB_ID_LENGTH = 26
"""A job id is a ULID, so a build job's directory, ``tmp/job-<ulid>/``, is named by the same id as its journal row
(design-v8.7 §5 Build)."""
JOB_CONTRACT = contract_id("jobs/job.schema.json")
JOB_HANDLE_SCHEMA = f"{JOB_CONTRACT}#/$defs/JobHandle"
JOB_FILE_PATH_SCHEMA = f"{JOB_CONTRACT}#/$defs/JobFilePath"
# The kinds only their own tool starts. Every other kind is started through jobs.start, whose caller can't choose
# where the worker's output goes (FR-051).
OWN_TOOL_KINDS = frozenset(kind.value for kind in OwnToolJobKind)
ERROR_MAX_CHARS = 500  # the contract's bound on a row's `error`
LEGACY_RUN_FOLDER_ACTION = (
    "delete .benchhand/runs/ by hand once no server runs for the project; nothing reads it"
)


@dataclass(frozen=True)
class JobSpec:
    """What to run. `env` is added to the service's environment. The job writes its output to `result_path`, which
    defaults to .benchhand/logs/jobs/<jobId>.output.json, and finds it in BENCHHAND_JOB_RESULT (its id is in
    BENCHHAND_JOB_ID). Only a kind its own tool starts (OwnToolJobKind) may choose `result_path`. The kept result is
    always .benchhand/logs/jobs/<jobId>.result.json (FR-051)."""

    kind: str
    argv: Sequence[str]
    cwd: Path | None = None
    env: Mapping[str, str] = field(default_factory=dict)
    result_path: Path | None = None


@dataclass(frozen=True)
class WorkSpec:
    """Work that is not a command: `launcher` builds the job's `JobWork` once the row is committed (FR-050). It
    has the other fields of a `JobSpec`, and the launcher gets the cwd, result file and log through `WorkLaunch`.
    `provider_id` is the provider its work sends requests to, None for none. A kind's registration approves it
    before anything is journaled, since the work it names exists only after (FR-054, kinds.py)."""

    kind: str
    launcher: WorkLauncher
    cwd: Path | None = None
    result_path: Path | None = None
    provider_id: str | None = None


@dataclass(frozen=True)
class JobStart:
    """One start (data-model.md): the tool whose call starts the job, that call's arguments with the idempotency key
    included, what to run (a `JobSpec` command, or a `WorkSpec`), and the call to name when the kept result is gone, None for a re-run of the original call
    under a fresh key (FR-032). The key is the arguments' `idempotency_key`, and the row's `inputsDigest` is the
    arguments digest without it, as spec 011's audit computes it (FR-020, middleware.digest)."""

    tool: str
    arguments: Mapping[str, JsonValue]
    spec: JobSpec | WorkSpec
    recovery_action: ReRunCall | None = None
    finaliser: ResultFinaliser = field(kw_only=True)


@dataclass(frozen=True)
class LegacyRunFolder:
    """A `.benchhand/runs/` left by an earlier version, and what to do with it (research R17)."""

    path: Path
    action: str = LEGACY_RUN_FOLDER_ACTION


@dataclass(frozen=True)
class StartReport:
    """What the service found when it started (FR-007, research R6, R17). `journal_off_reason` is None while the
    journal is available. `pruned`: the job ids whose finished rows the journal pruned, by age and by its row cap;
    their log, default output and kept result under .benchhand/logs/jobs/ are deleted. `interrupted`: the job ids
    of the unfinished rows whose owner was gone, now written `interrupted`; one whose write the journal only
    queued isn't listed, and answers from the queued write until the journal takes it (FR-008). `unverifiable`: the
    job ids of the
    unfinished rows whose owner can't be checked from here, such as another host's, left as written.
    `unjudged_staging`: the job directories below `.benchhand/tmp/` the start kept without judging them, or whose
    removal failed, each with its reason and the operator's action (FR-035; staging.py). `legacy_run_folder`: a leftover `.benchhand/runs/`, named
    once, never read or deleted. `findings`: the findings of opening `.benchhand/jobs.sqlite`, such as
    `jobs.journal_reset`, as of the start; a later reconnect's come from `take_findings`."""

    journal_off_reason: JournalOffReason | None
    pruned: tuple[str, ...] = ()
    interrupted: tuple[str, ...] = ()
    unverifiable: tuple[str, ...] = ()
    unjudged_staging: tuple[UnjudgedStaging, ...] = ()
    legacy_run_folder: LegacyRunFolder | None = None
    findings: tuple[Finding, ...] = ()

    @property
    def journal_available(self) -> bool:
        return self.journal_off_reason is None


@dataclass
class _Job:
    """One job of this session. `entry` is its state, which every answer comes from; it is journaled when
    `journaled`. `output` is the file its worker writes its result to. `work` is the job's work until reaped.
    `finaliser` turns it into its kept result when it is reaped (FR-057); the reap detaches it for that one call,
    so a reaped job holds none. `cancelled` is set once the service accepted a cancel of the running work, before
    its `terminate`, so a terminate that raises still leaves the job `cancelled` at the reap that ends it."""

    entry: JobJournalEntry
    output: Path
    journaled: bool
    finaliser: ResultFinaliser | None
    progress: JobProgress = field(default_factory=lambda: JobProgress(fraction=None, message=None))
    work: JobWork | None = None
    cancelled: bool = False


_StartCall = tuple[str, str]  # a start's tool and its full arguments digest (`_call_of`)


@dataclass(frozen=True)
class _UnconfirmedStart:
    """A start whose commit raised or whose reread failed (FR-050): nothing was spawned, and its row may exist.
    It holds the call's identity, captured when the start was recorded, and what the spawn needs once a reread
    confirms the row."""

    call: _StartCall
    launcher: WorkLauncher
    job: _Job
    cwd: Path


def _call_of(start: JobStart) -> _StartCall:
    """A start's identity for the retry match: its tool and the canonical digest of its arguments, the key
    included, so `true` and `1` are different calls."""
    return (start.tool, arguments_digest(start.arguments, None))


def _retry_call(start: JobStart) -> ReRunCall:
    """The next action of an undetermined start: the same call, its key included (FR-050). A deep copy, so a
    caller that edits its own nested arguments after the start can't change the call the action repeats."""
    return ReRunCall(tool=start.tool, arguments=copy.deepcopy(dict(start.arguments)))


def _check_job_file_paths(*paths: tuple[str, str]) -> None:
    """Refuse, before anything is recorded or spawned, a log or result path that the handle's JobFilePath
    would refuse: over 512 characters, with a control character, or not I-JSON. Each path comes with the name of
    the field that holds it. The ContractRefusal names that field and the rule, never the path."""
    found = [
        ContractViolation(JOB_HANDLE_SCHEMA, f"/{name}", violation.schema_path, _rule(violation))
        for name, path in paths
        for violation in violations(JOB_FILE_PATH_SCHEMA, path)
    ]
    if found:
        raise ContractRefusal(JOB_HANDLE_SCHEMA, found)


def _rule(violation: ContractViolation) -> str:
    return violation.schema_path.rsplit("/", 1)[-1] if violation.schema_path else violation.message


def _handle(
    entry: JobJournalEntry, progress: JobProgress | None = None, output: Path | None = None
) -> JobHandle:
    """The handle of a job. `result_path` is set once the job succeeded and wrote its result to `output`; a row of
    another service holds no output path until the result finaliser (B5), so its handle has none."""
    delivered = output is not None and entry.status is JobStatus.succeeded and output.is_file()
    return JobHandle(
        job_id=entry.job_id,
        kind=entry.kind,
        idempotency_key=entry.idempotency_key,
        inputs_digest=entry.inputs_digest,
        status=entry.status,
        progress=(progress or JobProgress(fraction=None, message=None)).model_copy(),
        result_path=str(output) if delivered else None,
        log_path=entry.log_path,
        exit_code=entry.exit_code,
        error=entry.error,
        created_at=entry.created_at,
        started_at=entry.started_at,
        finished_at=entry.finished_at,
    )


def _answer(job: _Job | None, entry: JobJournalEntry) -> tuple[JobHandle, ReRunCall | None]:
    """A handle and, for an interrupted job, its next action, both from one entry (FR-012)."""
    handle = _handle_of(job) if job is not None else _handle(entry)
    if job is not None:
        entry = job.entry
    return handle, (rerun_call(entry) if entry.status is JobStatus.interrupted else None)


def _handle_of(job: _Job) -> JobHandle:
    return _handle(job.entry, _progress_of(job), job.output)


def _progress_of(job: _Job) -> JobProgress:
    """The progress of a running job: what its work reports of itself, when it offers ``progress()`` and has
    reported any, such as a build's stage (bead bhn-u5t3d), else what ``report_progress`` holds. The work is asked on
    the service's thread and answers from memory, so it never waits."""
    reported = getattr(job.work, "progress", None)
    if callable(reported) and job.entry.status not in TERMINAL:
        found = reported()
        if isinstance(found, JobProgress):
            return found
    return job.progress


def _unchanged(holder: JobJournalEntry, judged: JobJournalEntry) -> bool:
    """Whether the claim holder read inside the start transaction is still the row judged before it: the same job,
    status and process."""
    return (holder.job_id, holder.status, holder.process) == (judged.job_id, judged.status, judged.process)


def _revised(entry: JobJournalEntry, **changes: Any) -> JobJournalEntry:
    """A validated copy of `entry` with `changes`."""
    return JobJournalEntry.model_validate(entry.model_dump() | changes)


def _with_process(entry: JobJournalEntry, work: JobWork) -> JobJournalEntry:
    """`entry` naming `work`'s process when it names none yet, or `entry` when the identity doesn't read: the row
    then names no supervisor, which a seal's collection never counts as gone."""
    if entry.process is not None:
        return entry
    try:
        return _revised(entry, process=work.identity)
    except Exception:  # noqa: BLE001 - an identity that doesn't read leaves the row as it is
        return entry


def _not_finalised(entry: JobJournalEntry, error: Exception) -> str:
    """The row's error once the job's result couldn't be finalised or kept: the job's own error, if any, then the
    exception's type, never its text (FR-053)."""
    note = f"the job's result was not kept: finalising it raised {type(error).__name__}"
    described = note if entry.error is None else f"{entry.error}; {note}"
    return described[:ERROR_MAX_CHARS]


def _recovery_call(entry: JobJournalEntry) -> ReRunCall:
    """The call that makes a lost result again (FR-032, critique C3): the row's `recoveryAction`, or for a
    repeatable kind, whose row holds null, the original call under a fresh key. The fresh key is derived from the
    job id, so each lookup names the same call. Following it twice replays the one re-run while that re-run is
    queued, running or succeeded; once it fails, is cancelled or is interrupted, the same key starts another attempt
    (keys.py, `KEY_TABLE`)."""
    if entry.recovery_action is not None:
        return entry.recovery_action.model_copy(deep=True)
    arguments = copy.deepcopy(entry.arguments) | {IDEMPOTENCY_KEY_FIELD: f"rerun-{entry.job_id}"}
    return ReRunCall(tool=entry.tool, arguments=arguments)


def _check_spec(spec: JobSpec | WorkSpec, job_logs: Path) -> None:
    """Raise ValueError for a start no job may run: a command job without a command, a result path chosen by a
    kind other than the service's own tools, or one inside the jobs' log folder `job_logs`."""
    if isinstance(spec, JobSpec) and not spec.argv:
        raise ValueError("a job needs a command")
    if spec.result_path is not None and spec.kind not in OWN_TOOL_KINDS:
        raise ValueError(f"a {spec.kind} job can't choose its result path: only its own tool's kinds can")
    if spec.result_path is not None and Path(spec.result_path).resolve().is_relative_to(job_logs.resolve()):
        # The service clears the output path before each spawn, and this folder holds the jobs' logs and
        # kept results, so an output there could delete another job's file.
        raise ValueError(
            "a job's result path can't be inside .benchhand/logs/jobs; choose a path of your own"
        )
