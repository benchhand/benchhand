# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The job service: long jobs as supervised process groups, held in memory and journaled, with progress and
cancellation."""

from benchhand_contracts.models.jobs.job_schema import JobHandle

from benchhand_core.jobs.checkpoints import (
    Checkpoints,
    CheckpointScope,
    CheckpointStore,
    MemoryCheckpointStore,
)
from benchhand_core.jobs.errors import (
    ExecutableNotApproved,
    JobError,
    JobNotSucceeded,
    JobUnverifiable,
    KindRequiresOwnTool,
    LaunchFailed,
    OwnedElsewhere,
    ProviderNotApproved,
    RecordError,
    TooManyRunning,
    UnknownJob,
    UnknownKind,
)
from benchhand_core.jobs.identity import Unsupported, process_identity
from benchhand_core.jobs.keys import JournalUnavailableRefusal, KeyConflict
from benchhand_core.jobs.kinds import JobKind, JobKinds
from benchhand_core.jobs.operations import (
    Answered,
    Delivered,
    JobOutcome,
    Refused,
    Replayed,
    ResultOutcome,
    Started,
    StartOutcome,
    Unknown,
    Unverifiable,
    cancel_job,
    job_result,
    job_status,
    start_job,
    start_kind_job,
)
from benchhand_core.jobs.service import (
    JobService,
    JobSpec,
    JobStart,
    LegacyRunFolder,
    StartReport,
    WorkSpec,
)
from benchhand_core.jobs.staging import StagingState, UnjudgedStaging, staging_state
from benchhand_core.jobs.work import JobWork, WaitTimedOut, WorkLaunch, WorkLauncher

__all__ = [
    "Answered",
    "CheckpointScope",
    "CheckpointStore",
    "Checkpoints",
    "Delivered",
    "ExecutableNotApproved",
    "JobError",
    "JobHandle",
    "JobKind",
    "JobKinds",
    "JobNotSucceeded",
    "JobOutcome",
    "JobService",
    "JobSpec",
    "JobStart",
    "JobUnverifiable",
    "JobWork",
    "JournalUnavailableRefusal",
    "KeyConflict",
    "KindRequiresOwnTool",
    "LaunchFailed",
    "LegacyRunFolder",
    "MemoryCheckpointStore",
    "OwnedElsewhere",
    "ProviderNotApproved",
    "RecordError",
    "Refused",
    "Replayed",
    "ResultOutcome",
    "StagingState",
    "StartOutcome",
    "StartReport",
    "Started",
    "TooManyRunning",
    "UnjudgedStaging",
    "Unknown",
    "UnknownJob",
    "UnknownKind",
    "Unsupported",
    "Unverifiable",
    "WaitTimedOut",
    "WorkLaunch",
    "WorkLauncher",
    "WorkSpec",
    "cancel_job",
    "job_result",
    "job_status",
    "process_identity",
    "staging_state",
    "start_job",
    "start_kind_job",
]
