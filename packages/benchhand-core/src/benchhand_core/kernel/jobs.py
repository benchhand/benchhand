# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The three job kinds of a build and the checks before a child starts (spec 016, FR-060, FR-061; research R16,
R18).

``model/build`` is the parent build, and ``kernel/build_parts`` and ``kernel/build_assemble`` are its child kinds.
All three are spec 004 own-tool kinds, members of ``OwnToolJobKind`` as ``version/seal`` is, so ``jobs.start``
refuses each with ``jobs.kind_requires_own_tool`` before anything is journaled, and ``JobKinds`` registers none of
them. Each kind's tool is the kind with ``/`` read as ``.``, so a child names its private descriptor.

``parent_start`` is the ``JobStart`` the ``model.build`` body runs: the call's own arguments, checked against
``BuildInput`` and journaled as they came, and work that sends no provider request itself. Its recovery action is
the ``model.build`` call under a fresh key, spec 004's rule for a ``JobStart`` that names none.

``child_start`` is the ``JobStart`` a running parent's coordinator runs for one child of its work's kind, with the
child's generated argument contract, ``PartsJobInput`` or ``AssembleJobInput``, journaled as the coordinator built it. Before
anything is journaled it checks that the arguments are the kind's stage, that they name the coordinator's own
parent, that the parent is a ``model/build`` job that this service started and that is running, and that the
work's provider is the provider the arguments name; a failed check raises ``BuildJobMismatch``,
``kernel.build_job_mismatch``. Work for a provider that isn't one of the two kernel providers raises spec 004's
``ProviderNotApproved``, ``jobs.provider_not_approved`` (004 FR-054). A child's recovery action is its parent's
``model.build`` call with its original arguments, read from the parent's own row by the checked parent id, so it
can't name another build's call. Once interrupted, a child answers that action, not its private tool
(``jobs.recovery.rerun_call``), so the agent never re-runs a child by itself. Nothing here holds an admission field:
the journal holds only the call's arguments.

The private descriptors ``kernel.build_parts`` and ``kernel.build_assemble`` are generated into the internal tool
registry, ``benchhand_contracts/internal_tools/``, apart from the public one that every surface's view comes from
(FR-060).
"""

from __future__ import annotations

import copy
from collections.abc import Mapping

from benchhand_contracts.models.jobs.job_schema import JobStatus, ReRunCall
from benchhand_contracts.models.kernel.build_jobs_schema import (
    AssembleJobInput,
    KernelProvider,
    PartsJobInput,
)
from benchhand_contracts.models.model.build_schema import BuildInput
from pydantic import JsonValue

from benchhand_core.jobs import (
    JobError,
    JobService,
    JobStart,
    ProviderNotApproved,
    UnknownJob,
    WorkLauncher,
    WorkSpec,
)
from benchhand_core.jobs.finalise import ResultFinaliser

__all__ = [
    "ASSEMBLE_KIND",
    "BUILD_JOB_MISMATCH",
    "BUILD_TOOL",
    "KERNEL_PROVIDERS",
    "PARENT_KIND",
    "PARTS_KIND",
    "BuildJobMismatch",
    "child_start",
    "parent_start",
]

PARENT_KIND, PARTS_KIND, ASSEMBLE_KIND = "model/build", "kernel/build_parts", "kernel/build_assemble"
BUILD_TOOL = "model.build"
KERNEL_PROVIDERS = frozenset(provider.value for provider in KernelProvider)
"""The provider ids a child's work may send its request to (004 FR-054)."""
BUILD_JOB_MISMATCH = "kernel.build_job_mismatch"

_CHILD_INPUTS: Mapping[str, type[PartsJobInput | AssembleJobInput]] = {
    PARTS_KIND: PartsJobInput,
    ASSEMBLE_KIND: AssembleJobInput,
}
_STAGE_INPUTS: Mapping[str | None, type[PartsJobInput | AssembleJobInput]] = {
    "parts": PartsJobInput,
    "assemble": AssembleJobInput,
}


class BuildJobMismatch(JobError):
    """A refusal before a child is journaled: its arguments aren't its kind's stage or name another parent than its
    coordinator's, its parent isn't a running build of this service, or its work's provider isn't the one its
    arguments name (FR-061)."""

    code = BUILD_JOB_MISMATCH

    def __init__(self, kind: str, reason: str) -> None:
        self.kind = kind
        super().__init__(f"a {kind} child job can't start: {reason}")


def parent_start(
    arguments: Mapping[str, JsonValue], launcher: WorkLauncher, *, finaliser: ResultFinaliser
) -> JobStart:
    """The parent build's start for the ``model.build`` call ``arguments``, whose work ``launcher`` builds. Raises
    pydantic's ValidationError for arguments ``BuildInput`` refuses."""
    BuildInput.model_validate(arguments)
    return JobStart(
        tool=BUILD_TOOL,
        arguments=copy.deepcopy(dict(arguments)),
        spec=WorkSpec(kind=PARENT_KIND, launcher=launcher),
        finaliser=finaliser,
    )


def child_start(
    service: JobService,
    arguments: Mapping[str, JsonValue],
    work: WorkSpec,
    *,
    parent_job_id: str,
    finaliser: ResultFinaliser,
) -> JobStart:
    """The start of a child of ``work``'s kind with ``arguments``, run as ``work``, by the coordinator of the parent
    build ``parent_job_id``, checked before anything is journaled. Its recovery action is the parent's
    ``model.build`` call as the parent's row holds it. Raises BuildJobMismatch for a failed check,
    ProviderNotApproved for work that names no kernel provider, and pydantic's ValidationError for arguments the
    kind's contract refuses."""
    kind = work.kind
    expected = _CHILD_INPUTS.get(kind)
    if expected is None:
        raise BuildJobMismatch(kind, f"its kind must be {PARTS_KIND} or {ASSEMBLE_KIND}")
    stage = _stage(arguments)
    if _STAGE_INPUTS.get(stage) is not expected:
        raise BuildJobMismatch(kind, f"its arguments are for the {stage} stage")
    child = expected.model_validate(arguments)
    if child.parent_job_id != parent_job_id:
        raise BuildJobMismatch(
            kind, f"its arguments name the parent {child.parent_job_id}, its coordinator's is {parent_job_id}"
        )
    build_call = _parent_call(service, kind, parent_job_id)
    if work.provider_id not in KERNEL_PROVIDERS:
        raise ProviderNotApproved(kind, work.provider_id)
    if work.provider_id != child.provider.value:
        raise BuildJobMismatch(
            kind, f"its work is for {work.provider_id}, its arguments name {child.provider.value}"
        )
    return JobStart(
        tool=kind.replace("/", "."),
        arguments=copy.deepcopy(dict(arguments)),
        spec=work,
        recovery_action=build_call,
        finaliser=finaliser,
    )


def _stage(arguments: Mapping[str, JsonValue]) -> str | None:
    """The stage ``arguments`` hold in ``params``, None for none."""
    params = arguments.get("params")
    stage = params.get("stage") if isinstance(params, Mapping) else None
    return stage if isinstance(stage, str) else None


def _parent_call(service: JobService, kind: str, parent_job_id: str) -> ReRunCall:
    """The ``model.build`` call that started ``parent_job_id``, read from its row. Raises BuildJobMismatch unless
    it is a running ``model/build`` job this service started."""
    try:
        parent = service.own_row(parent_job_id)
    except UnknownJob:
        raise BuildJobMismatch(kind, f"its parent {parent_job_id} isn't a job this server started") from None
    if parent.kind != PARENT_KIND or parent.tool != BUILD_TOOL or parent.status is not JobStatus.running:
        raise BuildJobMismatch(
            kind,
            f"its parent {parent_job_id} is a {parent.status.value} {parent.kind} job, not a running build",
        )
    return ReRunCall(tool=BUILD_TOOL, arguments=copy.deepcopy(parent.arguments))
