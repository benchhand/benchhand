# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``release.prepare``, ``release.approve``, ``release.compose`` and ``release.withdraw`` tool bodies (design-v8.7
§5 Release, steps 1 to 4, and Delete; M4.5, M4.6 and M5.3).

``release.prepare`` returns the gate view and its digest (:func:`~benchhand_core.release.view.prepare`) and writes
nothing; beside the view it names the approver ``release.approve`` records for a call that omits ``by``
(:mod:`~benchhand_core.project.approver`), so the agent confirms the name with the user instead of asking; a ``release.approve`` call that omits ``by`` echoes it as ``approver`` and is refused, writing nothing, when the name in force has changed since.
``release.approve`` stores the user's approval with the exact ``manifest.json`` bytes
(:func:`~benchhand_core.release.approve.approve`); on the MCP surface only a digest whose view this session was served
whole may be approved, else ``release.view_unserved``. ``release.compose`` writes the zip and the release tag
(:func:`~benchhand_core.release.compose.compose`); a failed signing is ``error`` with ``release.compose`` as the next
step, and an unsigned tag is ``ok`` with the warning ``release.unsigned``. Each runs at any flow stage: no release check reads the stage or a
flow condition (design-v8.7 §5 Flow graph, O3). A ``release.prepare`` at a stage before the flow's ``release`` stage
is ``ok`` with the warning ``project.stage_behind`` and a ``flow.advance`` next action, since the flow record is
behind the work (:mod:`~benchhand_core.project.stage_behind`; bead bhn-i7kb7). A version whose decisions record a
reviewer finding with no disposition the user accepted is ``ok`` too, with the gate view and the warning
``release.findings_open``, so its checks stay readable as evidence; ``release.approve`` refuses it with the same code
(:mod:`~benchhand_core.release.findings`; bead bhn-q0dy6). A refusal of the release, such as ``release.stale``,
``release.blocked`` or ``waiver.on_fail``, is ``refused`` with the next step; a record that can't be read, a busy
lock or a failed sync is ``error``. A compose that an ENOSPC, an EIO or a failed sync stopped is ``error`` with the
payload ``ReleaseComposeStopped``, whose ``publication`` says whether the release tag is in place: ``published``, ``not_published``, or ``unknown`` when libgit2 couldn't read it. ``release.withdraw`` deletes a pending release
(:func:`~benchhand_core.release.withdraw.withdraw`); each refusal, such as nothing pending, is ``error``."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction, EnvelopeStatus
from benchhand_contracts.models.project.decision_schema import ProjectApprovalBySource
from benchhand_contracts.models.release.approve_schema import ReleaseApproveArguments
from benchhand_contracts.models.release.compose_schema import ReleaseComposeArguments
from benchhand_contracts.models.release.prepare_schema import ReleasePrepareArguments
from benchhand_contracts.models.release.withdraw_schema import ReleaseWithdrawArguments

from benchhand_core.envelope.bounded import process_store
from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.middleware import CallState, Envelope, ProjectSession, ToolBody
from benchhand_core.middleware.step import Surface
from benchhand_core.project.approver import Approver, resolve_approver
from benchhand_core.project.open import Opened, handle_site, inspect_project
from benchhand_core.project.stage_behind import RELEASE, stage_behind
from benchhand_core.project.write_stop import SYNC_FAILED, WRITE_FAILED, WriteStopped
from benchhand_core.record.finding import error
from benchhand_core.release.approve import Approval, Approved, Serving, approve
from benchhand_core.release.compose import EXPORTS_UNUSABLE, SIGN_FAILED, Composed, compose
from benchhand_core.release.view import RECORD_UNREADABLE, Prepared, prepare
from benchhand_core.release.withdraw import Withdrawn, withdraw
from benchhand_core.tools.write_replay import bound_project, stale_binding

__all__ = [
    "NO_PROJECT",
    "release_approve_body",
    "release_compose_body",
    "release_prepare_body",
    "release_withdraw_body",
]

NO_PROJECT = "release.no_project"
_NO_PROJECT = "the call names no open project, so there is no version to release"
_REFUSED = "The release wasn't approved; the finding says why"
_PREPARE_AGAIN = (
    "Read the gate view again with release.prepare, show it to the user, and ask for their approval"
)
_ERRORS = frozenset(
    {
        NO_PROJECT,
        RECORD_UNREADABLE,
        "storage.busy",
        SYNC_FAILED,
        WRITE_FAILED,
        "project.stale_open",
        EXPORTS_UNUSABLE,
    }
)
_COMPOSE_AGAIN = "Fix what the finding names, then run release.compose again; the approval stays pending"


def _opened(call: CallState, session: ProjectSession | None = None) -> Opened | Finding:
    root = call.context.project_root
    opened = None if root is None else inspect_project(root)
    if not isinstance(opened, Opened):
        return error(NO_PROJECT, ".", _NO_PROJECT)
    bound = None if session is None or root is None else bound_project(session, root)
    stale = stale_binding(opened, bound)
    return stale if stale is not None else opened


def _failed(findings: Sequence[Finding], tool: str) -> Envelope:
    if any(finding.code == SIGN_FAILED for finding in findings):
        action = EnvelopeNextAction(tool="release.compose", reason=_COMPOSE_AGAIN, needs_user=True)
        return build(ResultParts(status=EnvelopeStatus.error, findings=list(findings), next_actions=[action]))
    if tool == "release.withdraw" or any(finding.code in _ERRORS for finding in findings):
        return build(ResultParts(status=EnvelopeStatus.error, findings=list(findings)))
    action = EnvelopeNextAction(tool="release.prepare", reason=_PREPARE_AGAIN, needs_user=True)
    reason = {
        "release.approve": _REFUSED,
        "release.compose": "The release wasn't composed or tagged; the finding says why",
    }.get(tool, "The gate view wasn't formed; the finding says why")
    return build(
        ResultParts(
            status=EnvelopeStatus.refused, findings=list(findings), reason=reason, next_actions=[action]
        )
    )


def _ok(
    payload: dict[str, Any], findings: Sequence[Finding] = (), actions: Sequence[EnvelopeNextAction] = ()
) -> Envelope:
    return build(
        ResultParts(
            status=EnvelopeStatus.ok, payload=payload, findings=list(findings), next_actions=list(actions)
        )
    )


def _approver(opened: Opened, configured_by: str | None) -> dict[str, str] | None:
    """The approver ``release.approve`` records for a call that omits ``by``, or None when neither the configured
    name nor git's ``user.name`` is set, or the project's repository can't be reached (the approval then refuses)."""
    site = handle_site(opened)
    found = None if isinstance(site, Finding) else resolve_approver(configured_by, site.store.repo)
    return None if found is None else {"name": found.name, "source": found.source.value}


def _prepared(prepared: Prepared, approver: dict[str, str] | None) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "view_sha256": prepared.view_sha256,
        "view": prepared.view.model_dump(mode="json", by_alias=True, exclude_none=True),
    }
    if approver is not None:
        payload["approver"] = approver
    return payload


def release_prepare_body(configured_by: str | None = None) -> ToolBody:
    """The body of ``release.prepare``; ``configured_by`` is the user's configured name (``[user] name``), which
    the payload's ``approver`` names before git's ``user.name``."""

    def body(call: CallState) -> Envelope:
        arguments = call.input
        if not isinstance(arguments, ReleasePrepareArguments):
            raise TypeError("release.prepare runs only on its validated arguments")
        opened = _opened(call)
        if isinstance(opened, Finding):
            return _failed([opened], "release.prepare")
        prepared = prepare(opened, arguments.version)
        if isinstance(prepared, Finding):
            return _failed([prepared], "release.prepare")
        payload = _prepared(prepared, _approver(opened, configured_by))
        findings: list[Finding] = []
        actions: list[EnvelopeNextAction] = []
        if prepared.unanswered is not None:  # release.approve refuses it; the view stays readable as evidence
            findings.append(prepared.unanswered.model_copy(update={"severity": Severity.warning}))
        behind = stage_behind(opened.folder, opened.stage, RELEASE, "a release's gate view and its approval")
        if behind is not None:
            findings.append(behind.finding)
            actions.append(behind.action)
        return _ok(payload, findings, actions)

    return body


def _approved(approved: Approved) -> dict[str, Any]:
    return {
        "version": approved.version,
        "pending_ref": approved.ref,
        "pending_commit": str(approved.commit),
        "manifest_sha256": approved.manifest_sha256,
        "approval": approved.approval.model_dump(mode="json", by_alias=True, exclude_none=True),
    }


def _served_whole(call: CallState) -> Callable[[str], Serving] | None:
    """On the MCP surface, whether the call's project and session were served the gate view of a digest whole, as
    the chain noted it (``middleware.delivery``), and if not, whether it noted that a refit dropped findings; None
    elsewhere, where the view is printed whole."""
    if call.context.surface is not Surface.mcp:
        return None
    store = call.reply.store if call.reply is not None else None
    held = process_store() if store is None else store

    def served(digest: str) -> Serving:
        if held.delivered.served(call.context, "release.prepare", digest):
            return Serving.WHOLE
        if held.delivered.dropped(call.context, "release.prepare", digest):
            return Serving.REFIT_DROPPED
        return Serving.NOT_WHOLE

    return served


def _echoed(arguments: ReleaseApproveArguments) -> Approver | None:
    """The approver the call says the user confirmed, or None when it names none."""
    confirmed = arguments.approver
    if confirmed is None:
        return None
    return Approver(confirmed.name, ProjectApprovalBySource(confirmed.source.value))


def release_approve_body(session: ProjectSession | None = None, configured_by: str | None = None) -> ToolBody:
    """The body of ``release.approve``; a session's folder that holds another project or worktree than ``session``
    bound is ``project.stale_open``. A call that omits ``by`` takes ``configured_by``, the user's configured name,
    else git's ``user.name``."""

    def body(call: CallState) -> Envelope:
        arguments = call.input
        if not isinstance(arguments, ReleaseApproveArguments):
            raise TypeError("release.approve runs only on its validated arguments")
        opened = _opened(call, session)
        if isinstance(opened, Finding):
            return _failed([opened], "release.approve")
        approval = Approval(
            version=arguments.version,
            view_sha256=arguments.view_sha256,
            by=arguments.by,
            confirmed=_echoed(arguments),
            channel=arguments.channel.value,
            quote=arguments.quote,
            waivers=tuple(arguments.waivers or ()),
        )
        approved = approve(opened, approval, served=_served_whole(call), configured_by=configured_by)
        if isinstance(approved, Finding):
            return _failed([approved], "release.approve")
        return _ok(_approved(approved))

    return body


def _composed(composed: Composed) -> dict[str, Any]:
    return {
        "version": composed.version,
        "release_tag": composed.release_tag,
        "tag_object": str(composed.tag_object),
        "zip": composed.zip,
        "zip_sha256": composed.zip_sha256,
        "signed": composed.signed,
    }


def release_compose_body(session: ProjectSession | None = None) -> ToolBody:
    """The body of ``release.compose``; a session's folder that holds another project or worktree than ``session``
    bound is ``project.stale_open``."""

    def body(call: CallState) -> Envelope:
        arguments = call.input
        if not isinstance(arguments, ReleaseComposeArguments):
            raise TypeError("release.compose runs only on its validated arguments")
        opened = _opened(call, session)
        if isinstance(opened, Finding):
            return _failed([opened], "release.compose")
        composed = compose(opened, arguments.version)
        if isinstance(composed, WriteStopped):  # ReleaseComposeStopped: whether the release tag is in place
            payload = composed.payload()
            return build(
                ResultParts(status=EnvelopeStatus.error, payload=payload, findings=[composed.finding])
            )
        if isinstance(composed, Finding):
            return _failed([composed], "release.compose")
        return _ok(_composed(composed), composed.findings)

    return body


def _withdrawn(withdrawn: Withdrawn) -> dict[str, Any]:
    return {
        "version": withdrawn.version,
        "pending_ref": withdrawn.pending_ref,
        "pending_commit": str(withdrawn.pending_commit),
    }


def release_withdraw_body(session: ProjectSession | None = None) -> ToolBody:
    """The body of ``release.withdraw``; a session's folder that holds another project or worktree than ``session``
    bound is ``project.stale_open``."""

    def body(call: CallState) -> Envelope:
        arguments = call.input
        if not isinstance(arguments, ReleaseWithdrawArguments):
            raise TypeError("release.withdraw runs only on its validated arguments")
        opened = _opened(call, session)
        if isinstance(opened, Finding):
            return _failed([opened], "release.withdraw")
        withdrawn = withdraw(opened, arguments.version, arguments.pending_commit)
        if isinstance(withdrawn, Finding):
            return _failed([withdrawn], "release.withdraw")
        return _ok(_withdrawn(withdrawn))

    return body
