# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``project.open`` tool body (spec 014, FR-027 to FR-029; design-v8.7 §§1, 5 Open; bead bhn-yxm1r.6).

Without ``folder`` it opens the session's bound project, or reports that none is bound. With ``folder`` it opens
that folder and binds the session to it when none is bound. A session holds one project: a folder other than the
bound one is refused with ``project.session_bound`` before anything is opened, and the session keeps its project.
The open holds the session's first binding for its folder from before its first write until it has bound
(``ProjectSession.reserved``): a root the server's discovery binds meanwhile waits for it, and a folder that bound
before the hold refuses the open with ``project.session_bound``, nothing written (spec 014, FR-026).

:func:`~benchhand_core.project.open.open_project` does the opening. A refusal it gives with a call that goes on,
``project.not_found``'s ``init``, ``git.enclosing_repo``'s ``adopt_repository``,
``project.identity_conflict``'s ``allow_new_identity``, and the plain open of
``project.pending_recovery`` and ``project.changed``, is the envelope's ``refused`` with that call as its next
action; every other one is ``error`` with its finding. A refused open writes nothing. The warnings of an open's
recovery and its own writes, ``write.conflict`` and ``write.recovered``, are the ok envelope's findings.

A session that takes no binding after start, a run of one command, refuses another folder before anything is
opened, as a bound session does. A refused open sets ``CallState.refused_folder``, a refused reservation's
included, so the call's audit entry and chain log go to the user state directory, never into the folder it
refused.

An open that succeeds hands the versions it queued (``Opened.queued``, design-v8.7 §5 Open step 5) to the run's
``QueuedBuilds`` once the open returned, so after the project lock is released: the server starts a ``model.build``
job of each, and the payload's ``builds`` names the job of each, so the agent follows it rather than build the
version again (bead bhn-2folh). A run of one command dispatches nothing.

A session that binds after start reads the folder's settings as its binding's snapshot (``settle``, spec 014,
FR-040, FR-056) twice under the hold: before the open's first write, so a folder whose settings can't be applied is
refused with their findings, nothing written and the session unbound; and once the open wrote, just before it binds,
so the snapshot holds the bytes the open left. A warning, such as ``settings.retired_key``, binds.

An open that wrote ``benchhand.toml``, an ``init``'s ``[project] id`` or a new repository's ``[git] branch``, tells the
run so (``settings_written``, with the folder and the digests of the bytes the write started from and installed), so
a server's provider host that read the file before takes exactly that edit and keeps its providers usable without a
restart (bead bhn-9v7xw).

``read_only`` is the calling client's sandbox state, which the run's ``ClientState`` gives: for ``benchhand mcp``
the profile of the client that made the call (spec 014, FR-029), and false for a run of one command. It is reported,
never enforced: a write tool isn't refused for it."""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from itertools import islice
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
    ClientState,
    Envelope,
    NoClientState,
    NoQueuedBuilds,
    ProjectBinding,
    ProjectSession,
    QueuedBuilds,
    ToolBody,
    failures,
)
from benchhand_core.project.open import Opened, Refused, SettingsWrite, SettingsWritten, open_project

__all__ = ["SESSION_BOUND", "TOOL", "needs_user", "project_open_body"]

TOOL = "project.open"
SESSION_BOUND = "project.session_bound"
_BOUND_MESSAGE = (
    "this session works on another project, and keeps it; start a new session in this folder to work on it"
)
_UNBOUND_MESSAGE = "this session takes no project after it started; start it in this folder to work on it"
_REPORT_REASON = "report the project this session works on"
_MAX_BUILDS = next(
    each.max_length
    for each in ProjectOpenPayload.model_fields["builds"].metadata
    if getattr(each, "max_length", None) is not None
)
"""The most builds an open starts by itself: the most its payload's ``builds`` names (``server/project-open``)."""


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
    findings = [finding, *refused.settled]
    if refused.next_arguments is None:
        return build(ResultParts(status=EnvelopeStatus.error, findings=findings))
    arguments = dict(refused.next_arguments)
    action = _action(arguments, finding.message, needs_user=needs_user(arguments))
    return build(
        ResultParts(
            status=EnvelopeStatus.refused, findings=findings, reason=finding.message, next_actions=[action]
        )
    )


def needs_user(arguments: dict[str, object]) -> bool:
    """Whether the ``project.open`` call ``arguments`` is the user's choice: creating a project and adopting a
    repository whose root lies above the folder, or a new project id in a folder whose history holds another's, are; going on with an open of the same folder isn't."""
    return bool(
        arguments.get("init") or arguments.get("adopt_repository") or arguments.get("allow_new_identity")
    )


def _payload(
    binding: ProjectBinding | None,
    opened: Opened | None,
    *,
    read_only: bool,
    builds: Mapping[str, str] | None = None,
) -> Envelope:
    """The open's ``ok`` envelope; ``builds`` is the job of each version whose build the open started by itself, or
    follows, so the agent sees them (bead bhn-2folh)."""
    if binding is None or opened is None:
        payload = ProjectOpenPayload(read_only=read_only)
    else:
        fields: dict[str, object] = {
            "root": str(binding.root),
            "source": binding.source,
            "project_id": opened.project_id,
            "read_only": read_only,
        }
        if builds:
            fields["builds"] = [{"version": version, "job_id": job_id} for version, job_id in builds.items()]
        payload = ProjectOpenPayload.model_validate(fields)
    findings = [] if opened is None else list(opened.findings)
    return build(
        ResultParts(
            status=EnvelopeStatus.ok,
            payload=payload.model_dump(mode="json", exclude_none=True),
            findings=findings,
        )
    )


def _folder(
    arguments: ProjectOpenInput, session: ProjectSession, binding: ProjectBinding | None, *, read_only: bool
) -> Path | Envelope:
    """The folder the call opens: the one it names, or the one ``binding``, the session's, binds; or the envelope
    of a call that opens none."""
    if arguments.folder is None:
        return _payload(None, None, read_only=read_only) if binding is None else binding.root
    folder = Path(os.path.realpath(arguments.folder))
    if binding is not None and folder != binding.root:
        return _session_bound(_BOUND_MESSAGE)
    if binding is None and not session.accepts(folder):
        return _session_bound(_UNBOUND_MESSAGE)
    return folder


def project_open_body(
    session: ProjectSession,
    builds: QueuedBuilds | None = None,
    client: ClientState | None = None,
    settings_written: SettingsWritten | None = None,
    settle: Settle | None = None,
) -> ToolBody:
    """The body of ``project.open`` over the session's project binding ``session``, handing the versions an open
    queued to ``builds``, reporting the calling client's sandbox state from ``client`` and the folder and the write of
    an open that wrote ``benchhand.toml`` to ``settings_written``, and reading a new binding's settings with
    ``settle``: none for a session that binds nothing after start."""
    runner = builds if builds is not None else NoQueuedBuilds()
    settled = settle if settle is not None else _settled
    caller = client if client is not None else NoClientState()
    written = settings_written if settings_written is not None else _unwatched

    def body(call: CallState) -> Envelope:
        arguments = call.input
        if not isinstance(arguments, ProjectOpenInput):
            raise TypeError("project.open runs only on its validated arguments")
        read_only = caller.read_only()
        bound = session.binding()
        folder = _folder(arguments, session, bound, read_only=read_only)
        if isinstance(folder, Envelope):
            if bound is None and arguments.folder is not None:  # a session that takes no folder refused it
                call.refused_folder = Path(os.path.realpath(arguments.folder))
            return folder
        held = _held_open(call, arguments, (session, settled), bound, folder)
        if isinstance(held, Envelope):
            return held
        opened, binding = held
        call.refused_folder = None  # the open admitted its folder, a provisional root included
        started = _after_open(call, opened, runner, written)
        return _payload(binding, opened, read_only=read_only, builds=started)

    return body


def _after_open(
    call: CallState, opened: Opened, runner: QueuedBuilds, settings_written: SettingsWritten
) -> Mapping[str, str]:
    """What follows an open that succeeded: the run is told when it wrote ``benchhand.toml``, then the versions it
    queued go to ``runner``. Gives the job that builds each version the runner started or followed."""
    if opened.settings_write is not None:
        settings_written(opened.folder, opened.settings_write)
    if not opened.queued:
        return {}
    # At most as many as the payload's builds can name: the rest stay queued, and the next open starts them.
    bounded = dict(islice(opened.queued_commits.items(), _MAX_BUILDS))
    return runner.dispatch(call.context, opened.folder, bounded)


def _unwatched(_folder: Path, _write: SettingsWrite) -> None:
    """A run with nothing that read ``benchhand.toml`` before an open wrote it."""


Settle = Callable[[Path], Sequence[Finding]]
"""Read a folder's settings as the snapshot its binding publishes: the errors that refuse its binding, or none; a
warning, such as a project value the snapshot ignored, doesn't refuse it, and is among the open's findings."""


def _settled(_folder: Path) -> Sequence[Finding]:
    """A session whose binding publishes no settings of its own: nothing refuses it."""
    return ()


def _held_open(
    call: CallState,
    arguments: ProjectOpenInput,
    over: tuple[ProjectSession, Settle],
    bound: ProjectBinding | None,
    folder: Path,
) -> Envelope | tuple[Opened, ProjectBinding]:
    """Open ``folder`` while the session holds its first binding for it (``ProjectSession.reserved``): what it
    opened and the binding, or the envelope of a refusal, which sets ``call.refused_folder`` when the folder was
    refused, at the reservation, by its settings or by the open."""
    session = over[0]
    try:
        with session.reserved(folder):
            opened = _opened(arguments, over, bound, folder)
    except BindRefused:
        call.refused_folder = folder
        return _session_bound(_BOUND_MESSAGE)
    if isinstance(opened, Refused):
        call.refused_folder = folder
        return _refused(opened)
    if isinstance(opened, _SettingsRefused):
        call.refused_folder = folder
        return failures.limits_refused(opened.findings)
    opened, binding = opened
    if isinstance(binding, Envelope):
        return binding
    return opened, binding


class _SettingsRefused:
    """The settings of a folder the session would newly bind can't be applied: ``findings`` say why."""

    def __init__(self, findings: Sequence[Finding]) -> None:
        self.findings = tuple(findings)


def _opened(
    arguments: ProjectOpenInput,
    over: tuple[ProjectSession, Settle],
    bound: ProjectBinding | None,
    folder: Path,
) -> Refused | _SettingsRefused | tuple[Opened, ProjectBinding | Envelope]:
    """Open ``folder`` and bind the session to it, while the session holds its first binding for ``folder``: the
    refusal of the open or of the folder's settings, or what it opened and the binding, or the envelope of a session
    that takes no binding. A new binding's settings are read before the open writes anything and again just before
    it binds (``settle``)."""
    session, settle = over
    if bound is None and (refusals := _errors(settle(folder))):
        return _SettingsRefused(refusals)
    opened = open_project(
        folder,
        init=bool(arguments.init),
        adopt_repository=bool(arguments.adopt_repository),
        allow_new_identity=bool(arguments.allow_new_identity),
    )
    if isinstance(opened, Refused):
        return opened
    found = () if bound is not None else settle(folder)
    if refusals := _errors(found):
        return _SettingsRefused(
            refusals
        )  # changed under the open: still unbound, and the next open reads it again
    opened = replace(
        opened, findings=(*opened.findings, *(each for each in found if each not in opened.findings))
    )
    return opened, _bind(session, bound, folder, BoundProject(opened.project_id, opened.worktree_id))


def _errors(found: Sequence[Finding]) -> tuple[Finding, ...]:
    """The findings of ``found`` that refuse a binding: its errors."""
    return tuple(each for each in found if each.severity == Severity.error)


def _bind(
    session: ProjectSession, binding: ProjectBinding | None, folder: Path, project: BoundProject
) -> ProjectBinding | Envelope:
    """The session's binding once it records ``project``: a bound session's ``binding`` (:func:`_recorded`), or an
    unbound session's new binding of ``folder``; or the envelope of a session that takes no binding."""
    if binding is not None:
        return _recorded(session, binding, project)
    try:
        return session.bind(folder, project)
    except BindRefused:
        return _session_bound(_UNBOUND_MESSAGE)


def _recorded(session: ProjectSession, binding: ProjectBinding, project: BoundProject) -> ProjectBinding:
    """The session's binding once it records ``project``, what this open found in its folder, if it has none yet. A
    session that takes no new binding keeps the one it has: the open itself is unchanged."""
    if binding.project is not None:
        return binding
    try:
        return session.bind(binding.root, project)
    except BindRefused:
        return binding
