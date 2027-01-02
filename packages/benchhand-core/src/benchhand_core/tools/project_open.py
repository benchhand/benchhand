# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``project.open`` tool body (spec 014, FR-027 to FR-029; design-v8.7 §§1, 5 Open; bead bhn-yxm1r.6).

Without ``folder`` it opens the session's bound project. With none bound it is refused with ``project.not_bound``,
whose next action asks the user for the folder (bead bhn-2dij7): an ``ok`` that opened nothing reads as an open that
worked. With ``folder`` it opens that folder and binds the session to it when none is bound. A session holds one project: a folder other than the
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

A server's session creates a project only on the user's word (bead bhn-4qttp). ``init`` in a folder that holds no
project is refused with ``project.init_unconfirmed`` unless the call carries ``init_confirmation``, the token
:class:`~benchhand_core.project.init_gate.InitGate` gives for that folder, which only a refusal of a ``project.open`` returns as part of its next
action, so an agent that reads the refusal's ``needs_user`` asks before it calls again. ``InitGate`` is the server's:
a run of one command, ``benchhand init``, is the user's own call and needs none.

``read_only`` is the calling client's sandbox state, which the run's ``ClientState`` gives: for ``benchhand mcp``
the profile of the client that made the call (spec 014, FR-029), and false for a run of one command. It is reported,
never enforced: a write tool isn't refused for it."""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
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
from benchhand_core.project.init_gate import InitGate
from benchhand_core.project.open import (
    NOT_FOUND,
    Opened,
    Refused,
    SettingsWrite,
    SettingsWritten,
    inspect_project,
    open_project,
)

__all__ = [
    "INIT_UNCONFIRMED",
    "NOT_BOUND",
    "SESSION_BOUND",
    "TOOL",
    "NewBinding",
    "needs_user",
    "project_open_body",
]

TOOL = "project.open"
SESSION_BOUND = "project.session_bound"
NOT_BOUND = "project.not_bound"
INIT_UNCONFIRMED = "project.init_unconfirmed"
_NOT_BOUND_MESSAGE = (
    "no project is bound to this session, so there is nothing to open without a folder; ask the user for the "
    "absolute path of the project's folder, then call project.open with it as folder"
)
_INIT_MESSAGE = (
    "this folder holds no project, and creating one needs the user's yes; ask the user whether to create a project "
    "in it, and only when they say yes call project.open again with the arguments of this next action, whose "
    "init_confirmation confirms it"
)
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


def _not_bound() -> Envelope:
    finding = Finding(code=NOT_BOUND, severity=Severity.error, subject="project", message=_NOT_BOUND_MESSAGE)
    action = _action({}, _NOT_BOUND_MESSAGE, needs_user=True)
    return build(
        ResultParts(
            status=EnvelopeStatus.refused,
            findings=[finding],
            reason=_NOT_BOUND_MESSAGE,
            next_actions=[action],
        )
    )


def _refused(refused: Refused, gate: InitGate | None = None, folder: Path | None = None) -> Envelope:
    finding = refused.finding
    findings = [finding, *refused.settled]
    if refused.next_arguments is None:
        return build(ResultParts(status=EnvelopeStatus.error, findings=findings))
    arguments = dict(
        refused.next_arguments
        if gate is None or folder is None
        else gate.confirmed(refused.next_arguments, folder)
    )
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
    binding: ProjectBinding,
    opened: Opened,
    *,
    read_only: bool,
    builds: Mapping[str, str] | None = None,
) -> Envelope:
    """The open's ``ok`` envelope; ``builds`` is the job of each version whose build the open started by itself, or
    follows, so the agent sees them (bead bhn-2folh)."""
    fields: dict[str, object] = {
        "root": str(binding.root),
        "source": binding.source,
        "project_id": opened.project_id,
        "read_only": read_only,
    }
    if builds:
        fields["builds"] = [{"version": version, "job_id": job_id} for version, job_id in builds.items()]
    payload = ProjectOpenPayload.model_validate(fields)
    return build(
        ResultParts(
            status=EnvelopeStatus.ok,
            payload=payload.model_dump(mode="json", exclude_none=True),
            findings=list(opened.findings),
        )
    )


def _folder(
    arguments: ProjectOpenInput, session: ProjectSession, binding: ProjectBinding | None
) -> Path | Envelope:
    """The folder the call opens: the one it names, or the one ``binding``, the session's, binds; or the envelope
    of a call that opens none: with none bound and no folder named, the refusal ``project.not_bound``."""
    if arguments.folder is None:
        return _not_bound() if binding is None else binding.root
    folder = Path(os.path.realpath(arguments.folder))
    if binding is not None and folder != binding.root:
        return _session_bound(_BOUND_MESSAGE)
    if binding is None and not session.accepts(folder):
        return _session_bound(_UNBOUND_MESSAGE)
    return folder


def _admitted(
    call: CallState,
    arguments: ProjectOpenInput,
    session: ProjectSession,
    bound: ProjectBinding | None,
    gate: InitGate | None,
) -> Path | Envelope:
    """The folder the call goes on to open, or the refusal that ends it: a folder the session takes no binding of
    (``call.refused_folder`` says so when the session is unbound), or an ``init`` that lacks the user's yes."""
    folder = _folder(arguments, session, bound)
    if isinstance(folder, Envelope):
        if bound is None and arguments.folder is not None:  # a session that takes no folder refused it
            call.refused_folder = Path(os.path.realpath(arguments.folder))
        return folder
    unconfirmed = _unconfirmed(call, arguments, folder, gate)
    return folder if unconfirmed is None else unconfirmed


def project_open_body(
    session: ProjectSession,
    builds: QueuedBuilds | None = None,
    client: ClientState | None = None,
    settings_written: SettingsWritten | None = None,
    binding: NewBinding | None = None,
) -> ToolBody:
    """The body of ``project.open`` over the session's project binding ``session``, handing the versions an open
    queued to ``builds``, reporting the calling client's sandbox state from ``client`` and the folder and the write of
    an open that wrote ``benchhand.toml`` to ``settings_written``, and reading a new binding's settings with
    the ``binding`` hooks of a session that binds after start: none for one that binds nothing, and then no ``init``
    needs a token (bead bhn-4qttp)."""
    runner = builds if builds is not None else NoQueuedBuilds()
    settled = _settled if binding is None or binding.settle is None else binding.settle
    gate = None if binding is None else binding.init_gate
    caller = client if client is not None else NoClientState()
    written = settings_written if settings_written is not None else _unwatched

    def body(call: CallState) -> Envelope:
        arguments = call.input
        if not isinstance(arguments, ProjectOpenInput):
            raise TypeError("project.open runs only on its validated arguments")
        bound = session.binding()
        folder = _admitted(call, arguments, session, bound, gate)
        if isinstance(folder, Envelope):
            return folder
        held = _held_open(call, arguments, (session, settled, gate), bound, folder)
        if isinstance(held, Envelope):
            return held
        opened, bound_now = held
        call.refused_folder = None  # the open admitted its folder, a provisional root included
        started = _after_open(call, opened, runner, written)
        return _payload(bound_now, opened, read_only=caller.read_only(), builds=started)

    return body


def _unconfirmed(
    call: CallState, arguments: ProjectOpenInput, folder: Path, gate: InitGate | None
) -> Envelope | None:
    """The refusal ``project.init_unconfirmed`` of an ``init`` that would create a project in ``folder`` without the
    token ``gate`` gives for it, with the call that carries the token as its next action, for the user's yes; None
    when the call isn't such an init. A folder that holds a project, or that the open would refuse anyway, is left
    to the open: ``init`` there creates nothing. The check reads and writes nothing
    (:func:`~benchhand_core.project.open.inspect_project`)."""
    if gate is None or not arguments.init or gate.accepts(folder, arguments.init_confirmation):
        return None
    found = inspect_project(folder)
    if not isinstance(found, Refused) or found.finding.code != NOT_FOUND:
        return None
    call.refused_folder = folder
    finding = Finding(
        code=INIT_UNCONFIRMED, severity=Severity.error, subject="project", message=_INIT_MESSAGE
    )
    call_arguments = gate.confirmed({"folder": str(folder), "init": True}, folder)
    return build(
        ResultParts(
            status=EnvelopeStatus.refused,
            findings=[finding],
            reason=_INIT_MESSAGE,
            next_actions=[_action(call_arguments, _INIT_MESSAGE, needs_user=True)],
        )
    )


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


@dataclass(frozen=True)
class NewBinding:
    """What a session that binds after start gives ``project.open``: how it reads a new binding's settings, and the
    gate that confirms an ``init`` (a server's, so a run of one command has neither)."""

    settle: Settle | None = None
    init_gate: InitGate | None = None


def _settled(_folder: Path) -> Sequence[Finding]:
    """A session whose binding publishes no settings of its own: nothing refuses it."""
    return ()


def _held_open(
    call: CallState,
    arguments: ProjectOpenInput,
    over: tuple[ProjectSession, Settle, InitGate | None],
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
        return _refused(opened, over[2], folder)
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
    over: tuple[ProjectSession, Settle, InitGate | None],
    bound: ProjectBinding | None,
    folder: Path,
) -> Refused | _SettingsRefused | tuple[Opened, ProjectBinding | Envelope]:
    """Open ``folder`` and bind the session to it, while the session holds its first binding for ``folder``: the
    refusal of the open or of the folder's settings, or what it opened and the binding, or the envelope of a session
    that takes no binding. A new binding's settings are read before the open writes anything and again just before
    it binds (``settle``). An ``init`` that ``gate`` doesn't confirm opens without ``init``, whatever the check before
    the open found: a folder whose project id an editor removed since is then refused as ``project.not_found``, with
    the token in its next action, rather than made a project without the user's yes."""
    session, settle, gate = over
    if bound is None and (refusals := _errors(settle(folder))):
        return _SettingsRefused(refusals)
    confirmed = gate is None or gate.accepts(folder, arguments.init_confirmation)
    opened = open_project(
        folder,
        init=bool(arguments.init) and confirmed,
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
