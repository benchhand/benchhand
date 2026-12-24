# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``project.open`` tool body (spec 014, FR-027 to FR-029; design-v8.7 §§1, 5 Open; bead bhn-yxm1r.6).

Without ``folder`` it opens the session's bound project, or reports that none is bound. With ``folder`` it opens
that folder and binds the session to it when none is bound. A session holds one project: a folder other than the
bound one is refused with ``project.session_bound`` before anything is opened, and the session keeps its project.

:func:`~benchhand_core.project.open.open_project` does the opening. A refusal it gives with a call that goes on,
``project.not_found``'s ``init``, ``git.enclosing_repo``'s ``adopt_repository``, and the plain open of
``project.pending_recovery`` and ``project.changed``, is the envelope's ``refused`` with that call as its next
action; every other one is ``error`` with its finding. A refused open writes nothing. The warnings of an open's
recovery and its own writes, ``write.conflict`` and ``write.recovered``, are the ok envelope's findings.

A session that takes no binding after start, a run of one command, refuses another folder before anything is
opened, as a bound session does. A refused open sets ``CallState.refused_folder``, so the call's audit entry and
chain log go to the user state directory, never into the folder it refused.

STUB(bhn-5c5i7): ``read_only`` is the calling client's sandbox state, which the MCP server's client profiles give
(spec 014, FR-029); ``benchhand mcp`` (M1.7) doesn't read them yet, so it is false."""

from __future__ import annotations

import os
from pathlib import Path

from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction, EnvelopeStatus
from benchhand_contracts.models.server.project_open_schema import ProjectOpenInput, ProjectOpenPayload

from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.middleware import (
    BindRefused,
    BoundProject,
    CallState,
    Envelope,
    ProjectBinding,
    ProjectSession,
    ToolBody,
)
from benchhand_core.project.open import Opened, Refused, open_project

__all__ = ["SESSION_BOUND", "TOOL", "needs_user", "project_open_body"]

TOOL = "project.open"
SESSION_BOUND = "project.session_bound"
_BOUND_MESSAGE = (
    "this session works on another project, and keeps it; start a new session in this folder to work on it"
)
_UNBOUND_MESSAGE = "this session takes no project after it started; start it in this folder to work on it"
_REPORT_REASON = "report the project this session works on"


def _action(arguments: dict[str, object], reason: str, *, needs_user: bool) -> EnvelopeNextAction:
    return EnvelopeNextAction(tool=TOOL, arguments=arguments, reason=reason, needs_user=needs_user)


def _session_bound(message: str) -> Envelope:
    finding = Finding(code=SESSION_BOUND, severity=Severity.error, subject="project", message=message)
    action = _action({}, _REPORT_REASON, needs_user=False)
    return build(
        ResultParts(status=EnvelopeStatus.refused, findings=[finding], reason=message, next_actions=[action])
    )


def _refused(refused: Refused) -> Envelope:
    finding = refused.finding
    if refused.next_arguments is None:
        return build(ResultParts(status=EnvelopeStatus.error, findings=[finding]))
    arguments = dict(refused.next_arguments)
    action = _action(arguments, finding.message, needs_user=needs_user(arguments))
    return build(
        ResultParts(
            status=EnvelopeStatus.refused, findings=[finding], reason=finding.message, next_actions=[action]
        )
    )


def needs_user(arguments: dict[str, object]) -> bool:
    """Whether the ``project.open`` call ``arguments`` is the user's choice: creating a project and adopting a
    repository whose root lies above the folder are; going on with an open of the same folder isn't."""
    return bool(arguments.get("init") or arguments.get("adopt_repository"))


def _payload(binding: ProjectBinding | None, opened: Opened | None) -> Envelope:
    if binding is None or opened is None:
        payload = ProjectOpenPayload(read_only=False)
    else:
        payload = ProjectOpenPayload.model_validate(
            {
                "root": str(binding.root),
                "source": binding.source,
                "project_id": opened.project_id,
                "read_only": False,
            }
        )
    findings = [] if opened is None else list(opened.findings)
    return build(
        ResultParts(
            status=EnvelopeStatus.ok,
            payload=payload.model_dump(mode="json", exclude_none=True),
            findings=findings,
        )
    )


def project_open_body(session: ProjectSession) -> ToolBody:
    """The body of ``project.open`` over the session's project binding ``session``."""

    def body(call: CallState) -> Envelope:
        arguments = call.input
        if not isinstance(arguments, ProjectOpenInput):
            raise TypeError("project.open runs only on its validated arguments")
        binding = session.binding()
        if arguments.folder is None:
            if binding is None:
                return _payload(None, None)
            folder = binding.root
        else:
            folder = Path(os.path.realpath(arguments.folder))
            if binding is not None and folder != binding.root:
                return _session_bound(_BOUND_MESSAGE)
            if binding is None and not session.accepts(folder):
                return _session_bound(_UNBOUND_MESSAGE)
        opened = open_project(
            folder, init=bool(arguments.init), adopt_repository=bool(arguments.adopt_repository)
        )
        if isinstance(opened, Refused):
            call.refused_folder = folder
            return _refused(opened)
        project = BoundProject(opened.project_id, opened.worktree_id)
        if binding is not None:
            return _payload(_recorded(session, binding, project), opened)
        try:
            binding = session.bind(folder, project)
        except BindRefused:
            return _session_bound(_UNBOUND_MESSAGE)
        return _payload(binding, opened)

    return body


def _recorded(session: ProjectSession, binding: ProjectBinding, project: BoundProject) -> ProjectBinding:
    """The session's binding once it records ``project``, what this open found in its folder, if it has none yet. A
    session that takes no new binding keeps the one it has: the open itself is unchanged."""
    if binding.project is not None:
        return binding
    try:
        return session.bind(binding.root, project)
    except BindRefused:
        return binding
