# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The Phase 3 setup step sources (spec 009, B5; research R8; FR-039).

Two sources plan steps for ``SetupPlanner``, with its step and source types:

- :class:`UvSource` plans a manual step to install uv when no ``uv`` is on the absolute ``PATH`` entries: the
  provider environments are built with it, and setup doesn't install it.
- :class:`StorageSource` plans the managed files and the main line through spec 003's ``storage.setup(layout)``
  entry point (FR-039), for a project on the old layout, which ``design/`` marks, alone: a project on the v8 layout
  has no product record, so it plans no step there and never fails on one. Outside git it plans no main-line step
  and its managed-files step says why.

Setup installs no system libraries or browser (design-v8.7 section 13, ``env/``). A refusal names the
:class:`NotBuilt` exception, never a path or a value read from the host."""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.env.setup_schema import SetupStep

from benchhand_core.env.probe import resolve_program
from benchhand_core.env.setup import (
    MAIN_LINE_STEP,
    SetupContext,
    StepDone,
    StepFailed,
    StepOutcome,
    StepSkipped,
)
from benchhand_core.providers.environments.builder import GET_UV
from benchhand_core.record import documents
from benchhand_core.record.errors import RecordMissingError, RecordTooLargeError
from benchhand_core.record.store import (
    byte_limit,
    decoded_text,
    document_from_text,
    read_text,
    settled_transaction_state,
)
from benchhand_core.storage.git import NOT_A_REPOSITORY, current_branch
from benchhand_core.storage.ignores import IgnoresRefused, stale_managed_files
from benchhand_core.storage.inside import PathOutsideRootError, inside
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.project_setup import (
    SETUP_CHANGED,
    NoBranch,
    SetupIntent,
    SetupRefused,
    SetupResult,
    setup,
)

__all__ = [
    "MANAGED_FILES_STEP",
    "NotBuilt",
    "StorageSource",
    "UvSource",
]

UV_STEP = "uv.install"
"""The manual step that installs uv, planned when no uv is on ``PATH``."""
MANAGED_FILES_STEP = "storage.managed_files"
"""The managed-files step's id."""

_NO_MAIN_LINE_CODE = "setup.no_main_line"
_REFUSED_FIX = "Run benchhand doctor to find what is missing, then run benchhand setup again."


class NotBuilt(RuntimeError):  # noqa: N818 - named for what it says, not as an error suffix.
    """A step that can't run here was run: a manual step is never run, so the step refuses (fail closed)."""


class UvSource:
    """The uv step: a manual step when no ``uv`` is on the absolute ``PATH`` entries of ``environ``, the caller's
    environment, and none when one is. benchhand builds every provider environment with uv and doesn't ship it, so
    the user installs it."""

    name = UV_STEP

    def __init__(self, environ: Mapping[str, str] | None = None) -> None:
        self._environ = os.environ if environ is None else environ

    def plan(self, context: SetupContext) -> Sequence[SetupStep]:  # noqa: ARG002 - the protocol's signature.
        if resolve_program("uv", self._environ) is not None:
            return []
        reason = (
            f"benchhand builds provider environments with uv, and no uv is on PATH: {GET_UV}, then run "
            "benchhand setup again."
        )
        return [
            SetupStep.model_validate(
                {
                    "id": UV_STEP,
                    "title": "Install uv yourself",
                    "reason": reason,
                    "kind": "manual",
                    "needs_freecad": False,
                    "state": "planned",
                }
            )
        ]

    def run(self, step: SetupStep, context: SetupContext) -> StepOutcome:
        # A manual step is never run (env/setup.py): reaching here is a bug, so it refuses.
        raise NotBuilt


@dataclass(frozen=True)
class _Planned:
    """What one plan of the storage source consented to, kept on the plan's context: the intent the storage
    call is held to, and the note on why no main line is planned, when no step says so."""

    intent: SetupIntent
    note: Finding | None


_PLANNED = "record.storage.planned"
_CALL = "record.storage.call"


class StorageSource:
    """The managed-files and main-line steps, through spec 003's ``storage.setup`` (FR-039), of a project on the old
    layout alone: one with no ``design/`` folder, a v8 project, gets no step, and nothing of it is read.

    The plan reads the product record, once and through the context's opener in a tool call so the stamp names
    the bytes it planned from, the two managed files and the git branch, and writes nothing. It refuses a
    record with an unsettled journal. Running either step calls ``storage.setup`` once for both, held to what the
    plan named: the branch to record, or none, and the managed files to restore, which the managed-files step
    names in its destination so that the plan digest binds them. The whole outcome of that one call, a refusal or
    an error as much as a result, is kept on the context of the apply that made it, so the second step reports
    it and a later apply starts again. A project that changed since the review gets
    ``storage.setup_changed`` from storage before it writes, and both steps are skipped with that cause. Outside
    git, or on a detached ``HEAD``, no main-line step is planned (the bead's option 1, which needs no contract
    change), and the plan says why, in the managed-files step's reason or, with no such step, in a note. A project
    with no readable product record, or whose git can't answer, fails the plan, never reads as nothing
    missing."""

    name = "record.storage"

    def plan(self, context: SetupContext) -> Sequence[SetupStep]:
        layout = ProjectLayout(context.root)
        if not layout.design.is_dir():
            return []  # a v8 project: the storage steps are the old layout's, and it has no product record
        settled_transaction_state(layout.root)
        product = document_from_text(documents.PRODUCT, _product_text(layout, context))
        storage = product.storage
        stale = stale_managed_files(
            layout, storage.sealed_binaries if storage else None, reads=context.reported
        )
        if isinstance(stale, IgnoresRefused):
            raise PathOutsideRootError(stale.finding.code)
        now = NoBranch.RECORDED if storage and storage.main_line else _branch_now(layout)
        branch = now if isinstance(now, str) else None
        missing = _no_main_line(now) if isinstance(now, NoBranch) and now is not NoBranch.RECORDED else None
        context.state[_PLANNED] = _Planned(SetupIntent(branch, tuple(stale)), None if stale else missing)
        steps: list[SetupStep] = []
        if stale:
            note = "" if missing is None else f" {missing.message}"
            steps.append(_managed_files(context, layout, stale, note))
        if branch:
            steps.append(_main_line(context, layout, branch))
        return steps

    def notes(self, context: SetupContext) -> Sequence[Finding]:
        planned = context.state.get(_PLANNED)
        return [planned.note] if isinstance(planned, _Planned) and planned.note else []

    def run(self, step: SetupStep, context: SetupContext) -> StepOutcome:
        if step.id not in (MANAGED_FILES_STEP, MAIN_LINE_STEP):
            raise ValueError(step.id)
        layout = ProjectLayout(context.root)
        outcome = self._call(layout, context)
        if isinstance(outcome, SetupRefused):
            return _refused_step(outcome, step.id, lambda name: context.display(layout.machine / name))
        if step.id == MANAGED_FILES_STEP:
            return StepDone(tuple(context.display(layout.machine / name) for name in outcome.restored))
        if outcome.main_line is None:
            raise RuntimeError("storage.setup recorded no main line for a planned main-line step")
        return StepDone((context.display(layout.root / documents.PRODUCT.path),))

    @staticmethod
    def _call(layout: ProjectLayout, context: SetupContext) -> SetupResult | SetupRefused:
        """The one ``storage.setup`` call of this apply, made on first need, with whatever it gave."""
        if _CALL not in context.state:
            planned = context.state.get(_PLANNED)
            if not isinstance(planned, _Planned):
                raise ValueError("the storage source has no plan on this context")
            try:
                context.state[_CALL] = setup(layout, planned.intent)
            except Exception as error:  # Kept, so the other step reports it and storage isn't called again.
                context.state[_CALL] = error
        kept = context.state[_CALL]
        if isinstance(kept, Exception):
            raise kept
        if not isinstance(kept, SetupResult | SetupRefused):
            raise TypeError(type(kept).__name__)
        return kept


def _product_text(layout: ProjectLayout, context: SetupContext) -> str:
    """The product record's text, read once: through the context's opener when the plan runs in a tool call, so
    the stamp names the bytes the plan was made from (FR-058), else by the record's own bounded read. A record
    outside the project, past its byte bound or missing raises, which fails the plan."""
    path = documents.PRODUCT.path
    file = inside(layout.root, path)
    if context.opener is None:
        return read_text(layout.root, path)
    limit = byte_limit(path)
    try:
        with context.opener(file) as handle:
            data = handle.read(limit.value + 1)
    except FileNotFoundError:
        raise RecordMissingError(path) from None
    if len(data) > limit.value:
        raise RecordTooLargeError(path, limit)
    return decoded_text(path, data)


def _branch_now(layout: ProjectLayout) -> str | NoBranch:
    """The branch git reports, or why there is none. A git that can't answer raises ``GitUnavailable``, so the
    project is never taken for one outside git."""
    branch = current_branch(layout.root)
    if branch is NOT_A_REPOSITORY:
        return NoBranch.OUTSIDE_GIT
    return NoBranch.DETACHED if branch is None else branch


def _no_main_line(cause: NoBranch) -> Finding:
    """The note that no main line can be recorded, with its one cause."""
    return Finding.model_validate(
        {
            "code": _NO_MAIN_LINE_CODE,
            "severity": Severity.info,
            "message": f"No main line is recorded: the project is {cause.value}.",
            "action": "Put the project in a git repository on a branch, then run benchhand setup again.",
            "subject": MAIN_LINE_STEP,
        }
    )


def _managed_files(
    context: SetupContext, layout: ProjectLayout, stale: Sequence[str], note: str
) -> SetupStep:
    names = ", ".join(stale)
    return SetupStep.model_validate(
        {
            "id": MANAGED_FILES_STEP,
            "title": "Restore the managed files",
            "reason": f"The managed file {names} is missing or differs from its managed content.{note}",
            "destination": ", ".join(context.display(layout.machine / name) for name in stale),
            "kind": "automatic",
            "needs_freecad": False,
            "state": "planned",
        }
    )


def _main_line(context: SetupContext, layout: ProjectLayout, branch: str) -> SetupStep:
    return SetupStep.model_validate(
        {
            "id": MAIN_LINE_STEP,
            "title": "Record the main line",
            "reason": "The record names no branch to seal versions on.",
            "destination": context.display(layout.root / documents.PRODUCT.path),
            "branch": branch,
            "kind": "automatic",
            "needs_freecad": False,
            "state": "planned",
        }
    )


def _refused_step(refused: SetupRefused, step_id: str, display: Callable[[str], str]) -> StepOutcome:
    """A project that changed since the review is a skip with its cause; any other refusal is a failure. The
    managed-files step still reports the files storage restored before a later write refused: they were written,
    so the result names them (FR-039)."""
    if step_id == MANAGED_FILES_STEP and refused.restored:
        return StepDone(tuple(display(name) for name in refused.restored))
    finding = refused.findings[0]
    if finding.code == SETUP_CHANGED:
        return StepSkipped(finding.message)
    return StepFailed(finding.code, finding.action or _REFUSED_FIX)
