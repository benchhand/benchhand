# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``record.write_decision`` tool body on the v8 layout (design-v8.7 §5 Decisions; O18; bead bhn-gp6tx.13)
[INV-1].

It creates ``decisions/DR-nnn-<slug>.md`` (:func:`~benchhand_core.project.decision_write.create_decision`), or
updates and retitles the decision ``decision_id`` names
(:func:`~benchhand_core.project.decision_rename.update_decision`), and returns the decision as it wrote it. It
writes only ``proposed``: a call that sets ``accepted`` or ``rejected`` is refused with
``decision.approval_missing`` before anything is read, since only ``record.approve_decision`` sets those. A retry
with the same ``op_id`` returns the first reply. A refusal of the arguments or of the file on disk is ``refused``
with its findings and the call to make again; a held lock, a record benchhand can't read, or a call with no
project is an ``error``. Nothing is written by either."""

from __future__ import annotations

import datetime
from collections.abc import Callable, Sequence
from pathlib import Path

from benchhand_contracts import Finding
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction, EnvelopeStatus
from benchhand_contracts.models.project.decision_schema import ProjectDisposition
from benchhand_contracts.models.record.write_decision_schema import RecordWriteDecisionArguments as Arguments

from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.middleware import CallState, Envelope, ProjectSession, ToolBody
from benchhand_core.project.decision_rename import update_decision
from benchhand_core.project.decision_write import (
    DecisionChange,
    DecisionSite,
    NewDecision,
    Written,
    create_decision,
)
from benchhand_core.project.decisions import APPROVAL_MISSING, APPROVED
from benchhand_core.project.job import VERSION_UNKNOWN, saved_commit
from benchhand_core.project.load import DECISIONS_DIR
from benchhand_core.project.open import Opened, inspect_project
from benchhand_core.project.plan_records import PlanSite
from benchhand_core.project.refs import WorktreeState
from benchhand_core.project.stage_behind import CRITIQUE, RECONCILE, Behind, stage_behind
from benchhand_core.project.store import Store, find_store
from benchhand_core.record.finding import error
from benchhand_core.tools.op_ids import op_id_of
from benchhand_core.tools.write_replay import bound_project, stale_binding

__all__ = ["NO_PROJECT", "TOOL", "answer", "decision_site", "record_write_decision_body"]

TOOL = "record.write_decision"
NO_PROJECT = "decision.no_project"
REVIEW_UNSAVED = "decision.review_unsaved"

_NO_PROJECT = "the call names no open project, so there is no decisions/ folder to write"
_REFUSED = "The decision wasn't written; the finding says why"
_AGAIN = "Call again once the finding is resolved: change the arguments, or read the decision file again"
_APPROVAL = (
    "record.write_decision writes only proposed; accepted and rejected need the user's approval through "
    "record.approve_decision, so nothing was written"
)
_APPROVE = "Ask the user, then record their answer with record.approve_decision"
_UNSAVED = "the verdict names {version} at {commit}, and {why}, so no review of it can be recorded and nothing was written"
_RESAVE = "Name the version and the version_commit its version.save returned, the ones the reviewer reviewed"
_ERROR_CODES = frozenset(
    {
        "storage.busy",
        "store.format_unknown",
        "store.sync_failed",
        "write.record_invalid",
        "write.cross_device",
        "record.unreadable",
        NO_PROJECT,
    }
)
"""The codes of a result that is no refusal of the call: it can't run, or benchhand can't read its own record."""


def decision_site(root: Path | None, session: ProjectSession | None = None) -> DecisionSite | Finding:
    """The open project in ``root``, read without writing; the finding of a call with none, and
    ``project.stale_open`` when ``root`` is ``session``'s folder and now holds another project or worktree than the
    session bound, such as another worktree added at its path, so no write reaches it."""
    opened = None if root is None else inspect_project(root)
    if not isinstance(opened, Opened):
        return error(NO_PROJECT, DECISIONS_DIR, _NO_PROJECT)
    bound = None if session is None or root is None else bound_project(session, root)
    if (stale := stale_binding(opened, bound)) is not None:
        return stale
    store = find_store(opened.folder)
    if not isinstance(store, Store):
        return error(NO_PROJECT, DECISIONS_DIR, _NO_PROJECT)
    state = WorktreeState(opened.project_id, opened.worktree_id)
    return DecisionSite(opened, PlanSite(store, state, opened.folder, opened.project_path))


def answer(
    written: Written,
    tool: str,
    again: str = _AGAIN,
    then: Sequence[EnvelopeNextAction] = (),
    behind: Behind | None = None,
) -> Envelope:
    """The envelope of a decision write: ``ok`` with the reply and the next actions ``then``, and ``behind``'s
    warning and next action when the write did a later stage's work, else ``refused`` or ``error``."""
    if written.reply is not None:
        payload = written.reply.model_dump(mode="json", exclude_none=True)
        findings = [*written.findings, *([] if behind is None else [behind.finding])]
        actions = [*then, *([] if behind is None else [behind.action])]
        parts = ResultParts(
            status=EnvelopeStatus.ok, payload=payload, findings=findings, next_actions=actions
        )
        return build(parts)
    return _failed(written.findings, tool, again)


def _behind(site: DecisionSite, arguments: Arguments) -> Behind | None:
    """The warning of a write that records a later stage's work: a review's findings are the critique's, and their
    dispositions the reconcile's (bead bhn-i7kb7), and so is a reviewer's verdict (bead bhn-khv8h)."""
    opened = site.opened
    if arguments.dispositions:
        return stage_behind(opened.folder, opened.stage, RECONCILE, "recording dispositions of findings")
    if arguments.findings:
        return stage_behind(opened.folder, opened.stage, CRITIQUE, "recording a review's findings")
    if arguments.review is not None:
        return stage_behind(opened.folder, opened.stage, CRITIQUE, "recording a reviewer's verdict")
    return None


def _failed(findings: Sequence[Finding], tool: str, again: str) -> Envelope:
    if any(finding.code in _ERROR_CODES for finding in findings):
        return build(ResultParts(status=EnvelopeStatus.error, findings=findings))
    action = EnvelopeNextAction(tool=tool, reason=again, needs_user=False)
    return build(
        ResultParts(status=EnvelopeStatus.refused, findings=findings, reason=_REFUSED, next_actions=[action])
    )


def _change(arguments: Arguments, decision_id: str) -> DecisionChange:
    return DecisionChange(
        op_id=op_id_of(arguments),
        decision_id=decision_id,
        sha256=arguments.sha256 or "",
        title=arguments.title,
        body=arguments.body,
        supersedes=arguments.supersedes,
        affects=arguments.affects,
        findings=arguments.findings,
        dispositions=None if arguments.dispositions is None else _dispositions(arguments.dispositions),
        review=_review(arguments),
        slug=arguments.slug,
    )


def _review(arguments: Arguments) -> dict[str, str] | None:
    given = arguments.review
    return None if given is None else given.model_dump(mode="json", exclude_none=True)


def _unsaved_review(site: DecisionSite, arguments: Arguments) -> Finding | None:
    """The refusal of a verdict whose ``review`` isn't a version this project saved at the commit it names: the pair
    binds the verdict to the bytes the reviewer saw, so neither a version not saved yet nor another commit saved
    under the same name, such as a colliding tag from another clone, takes it (bead bhn-khv8h). A project whose
    versions can't be read gives its own finding."""
    review = arguments.review
    if review is None:
        return None
    commit = saved_commit(site.opened, review.version)
    if isinstance(commit, Finding):
        if commit.code != VERSION_UNKNOWN:
            return commit
        why = "this project saved no single mainline version of that name"
    elif commit != review.version_commit:
        why = f"this project's tag of {review.version} names the commit {commit}"
    else:
        return None
    message = _UNSAVED.format(version=review.version, commit=review.version_commit, why=why)
    return error(REVIEW_UNSAVED, DECISIONS_DIR, message, subject=review.version, pointer="/review")


def _dispositions(given: Sequence[ProjectDisposition]) -> list[dict[str, str]]:
    return [each.model_dump(mode="json", exclude_none=True) for each in given]


def _new(arguments: Arguments, today: datetime.date) -> NewDecision:
    if arguments.title is None:
        raise TypeError("a new decision has the title its contract requires")
    return NewDecision(
        op_id=op_id_of(arguments),
        title=arguments.title,
        today=today,
        body=arguments.body or "",
        supersedes=arguments.supersedes or (),
        affects=arguments.affects or (),
        findings=arguments.findings or (),
        dispositions=_dispositions(arguments.dispositions or ()),
        review=_review(arguments),
    )


def record_write_decision_body(
    session: ProjectSession | None = None, today: Callable[[], datetime.date] = datetime.date.today
) -> ToolBody:
    """The body of ``record.write_decision``, dating a new decision with the day ``today`` gives; a session's
    folder that holds another project or worktree than ``session`` bound is ``project.stale_open``."""

    def body(call: CallState) -> Envelope:
        arguments = call.input
        if not isinstance(arguments, Arguments):
            raise TypeError("record.write_decision runs only on its validated arguments")
        if arguments.status is not None and arguments.status.value in APPROVED:
            refusal = error(APPROVAL_MISSING, DECISIONS_DIR, _APPROVAL, pointer="/status")
            return _failed([refusal], "record.approve_decision", _APPROVE)
        site = decision_site(call.context.project_root, session)
        if isinstance(site, Finding):
            return _failed([site], TOOL, _AGAIN)
        if (unsaved := _unsaved_review(site, arguments)) is not None:
            return _failed([unsaved], TOOL, _RESAVE)
        if arguments.decision_id is None:
            written = create_decision(site, _new(arguments, today()))
        else:
            written = update_decision(site, _change(arguments, arguments.decision_id))
        return answer(written, TOOL, behind=_behind(site, arguments) if written.reply is not None else None)

    return body
