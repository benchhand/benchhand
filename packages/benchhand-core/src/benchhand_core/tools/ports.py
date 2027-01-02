# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ports a tool body may need from its edge (spec 014, research R3 and R4; data-model.md, ``ToolPorts``). Each
port is a protocol here, and the edge supplies an implementation on its ``RunInputs``, so a body factory binds it
like the run's configuration. The edge's state stays out of ``CallContext``, whose fields spec 011 fixes.

- ``ProjectSession``: the session's project binding, which ``project.open`` reads and sets.
- ``JobServicePort``: the process's job service. Each operation runs on the job thread that owns the service and its
  journal connection, so an SQLite connection is never used outside the thread that opened it (research R4).
- ``QueuedBuilds``: the runner of the versions Open queues (design-v8.7 §5 Open step 5). ``project.open`` hands it
  the queue once the open has released the project lock, and it starts a ``model.build`` job for each version.
- ``ClientState``: what the calling client's host reports, its read-only sandbox, which ``project.open`` reports
  (spec 014, FR-029). The server reads it from the profile of the client that makes each call.

``OneShotSession`` and ``NoJobService`` serve a run of one command, the command line's and ``debug call``'s
(spec 014, FR-019). That run's project is the one resolved at start, nothing binds after it, and no job thread
runs. ``ServerSession`` serves ``benchhand mcp``: bound at start or unbound, and bound once later by
``project.open`` (spec 014, FR-025 to FR-028).

An edge module reaches this module only through ``benchhand_core.middleware``, the gate, which re-exports it
(spec 011, FR-022; ``tests/test_call_path_imports.py``)."""

from __future__ import annotations

import contextlib
import os
import threading
from collections.abc import Callable, Iterator
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from benchhand_core.jobs.operations import KeptResults
    from benchhand_core.jobs.service import JobService
    from benchhand_core.middleware.step import CallContext


@dataclass(frozen=True)
class BoundProject:
    """The project and worktree a session's folder held when the session bound it, as an open of it found them."""

    project_id: str
    worktree_id: str


@dataclass(frozen=True)
class ProjectBinding:
    """The session's project (data-model.md, ``ProjectBinding``): its resolved folder and what bound it."""

    root: Path
    """The resolved project folder."""
    source: str
    """What bound it, in the vocabulary of ``project.open``'s payload ``source``: ``option``, ``root``,
    ``working_directory`` or ``project_open``. ``project.open``'s body checks it against that contract."""
    project: BoundProject | None = None
    """The project and worktree the folder held when the session bound it, once an open of it found them: at start
    when the folder was already opened, else at the first ``project.open``. A mutator that resolves the folder again
    and finds another project or worktree there is ``project.stale_open``. None until one is found."""


class BindRefused(Exception):
    """``ProjectSession.bind`` refused the folder, and the session keeps ``binding``: it is bound to another
    folder, or it takes no binding after start. The text names no path."""

    def __init__(self, binding: ProjectBinding | None) -> None:
        self.binding = binding
        super().__init__("the session keeps its project")


class ProjectSession(Protocol):
    """The session's project binding. Unbound to bound happens once; a bound session accepts only its own folder
    again, and nothing unbinds it (data-model.md, ``ProjectBinding``)."""

    def binding(self) -> ProjectBinding | None:
        """The binding in force, or None while no project is bound."""
        ...

    def bind(self, folder: Path, project: BoundProject | None = None) -> ProjectBinding:
        """Bind the session to ``folder``, an absolute path, and return the binding in force. Raises ``BindRefused``
        when the session keeps another binding or takes none. That the folder holds a record is the caller's
        check. ``project``, what an open of the folder found there, is recorded when the binding has none yet; one
        already recorded stays."""
        ...

    def accepts(self, folder: Path) -> bool:
        """Whether ``bind`` would take ``folder``, an absolute path, asked before anything is opened, so a folder
        the session refuses is never written. It changes nothing."""
        ...

    def reserved(self, folder: Path) -> contextlib.AbstractContextManager[None]:
        """Hold the session's first binding for ``folder``, an absolute path, for the block, in which an open of it
        writes and then binds it: until the block ends no other folder binds, so an open that started writing is
        never refused for a folder that bound meanwhile (spec 014, FR-026). Raises ``BindRefused`` on entry, before
        anything is written, when ``bind`` wouldn't take ``folder`` or another folder's open holds the binding."""
        ...

    @property
    def v8_layout(self) -> bool:
        """Whether the session binds only a project on the v8 layout, a folder with ``benchhand.toml``
        (design-v8.7 §1). ``benchhand mcp``'s registry then holds only the tools that work there (design-v8.7 §14,
        M1.7); a command's keeps the CLI's own tools as well (``middleware.build.build_chain``; M5.7 slice (f2))."""
        ...


class JobServiceUnavailable(RuntimeError):
    """The run has no job service: no job thread runs, so no job operation can be answered."""


class JobServiceShuttingDown(JobServiceUnavailable):
    """The ``shutting-down`` outcome (research R11): the job thread's queue closed at the first end signal before
    the operation started, so it never ran. The job body answers ``refused`` with its audit entry."""


class JobServicePort(Protocol):
    """The process's job service, reached only through the thread that owns it (research R4)."""

    def run[T](self, operation: Callable[[JobService], T], /) -> T:
        """Run ``operation`` on the job service on the job thread, wait for it and return its answer, or raise what
        it raised. Raises ``JobServiceUnavailable`` when the run has no job service, and its subclass
        ``JobServiceShuttingDown`` when shutdown closed the queue before the operation started."""
        ...


@dataclass(frozen=True)
class OneShotSession:
    """The session of a run of one command: bound at start or never, and ``bind`` changes nothing after start
    (FR-019). It accepts its own folder again, and refuses any other folder, and every folder while unbound."""

    start: ProjectBinding | None
    """The binding the run resolved at start, or None outside a project."""
    on_v8: bool = False
    """Whether ``start`` is a project on the v8 layout, a folder with ``benchhand.toml``, which every command binds
    (``benchhand.cli.edge.resolve_server_project``)."""

    def binding(self) -> ProjectBinding | None:
        return self.start

    def bind(self, folder: Path, project: BoundProject | None = None) -> ProjectBinding:
        del project  # a run of one command binds nothing after start
        if self.accepts(folder) and self.start is not None:
            return self.start
        raise BindRefused(self.start)

    def accepts(self, folder: Path) -> bool:
        return self.start is not None and Path(os.path.realpath(folder)) == self.start.root

    @contextlib.contextmanager
    def reserved(self, folder: Path) -> Iterator[None]:
        """Nothing binds after start, so the folder the session takes is its own, and nothing is held."""
        if not self.accepts(folder):
            raise BindRefused(self.start)
        yield

    @property
    def v8_layout(self) -> bool:
        """``on_v8``: a command binds only a v8 project, so it is False only outside a project."""
        return self.on_v8


Settled = tuple["Sequence[object]", "Callable[[], None] | None"]
"""What reading a folder's settings gives (``ServerSession.settle_with``): the findings that refuse the folder, or the
function that holds the snapshot read, once the folder's binding is the one that won."""


@dataclass(frozen=True)
class _Offer:
    """A binding the root discovery offered while an open of another folder held the session (FR-026), with the
    number of the discovery answer that made it: it binds only while no later answer superseded it."""

    root: Path
    recorded: Callable[[Path], BoundProject | None]
    source: str
    answer: int


@dataclass
class _Admission:
    """The binding one call of a server was admitted under (``ServerSession.admitted``): what every read of the
    session's ``binding`` in that call gives, changed only by that call's own bind."""

    session: ServerSession = field(repr=False)
    binding: ProjectBinding | None


_ADMITTED: ContextVar[_Admission | None] = ContextVar("benchhand_admitted_binding", default=None)


class ServerSession:
    """The one session of a server process (spec 014, FR-025 to FR-028): bound at start to ``start``, or unbound
    until a ``project.open`` or the root discovery binds it once. While unbound it accepts any folder; once bound only
    its own. The first bind is one atomic step, so of two racing calls one binding wins and stays (FR-026).

    An open holds the first binding for its folder from before its first write until it has bound
    (:meth:`reserved`), so a binding that races it can't make it write a folder the session then refuses. While an
    open holds it, another open's reservation and ``bind`` of another folder are refused, and the root discovery's
    :meth:`offer` waits: the last one made binds once the open's hold ends with nothing bound, as when the open was
    refused. Each discovery answer supersedes the offer before it, an answer that selects no project
    (:meth:`withdraw`) included, and an offer binds only while it is the latest answer's."""

    def __init__(self, start: ProjectBinding | None = None) -> None:
        self._binding = start
        self._settle: Callable[[Path], Settled] | None = None
        self._refusal: tuple[object, ...] = ()
        """The findings of the root discovery's latest refusal of a folder's settings, while nothing is bound and no
        later answer superseded it."""
        self._lock = threading.Lock()
        self._held: dict[Path, int] = {}
        """The folders open calls hold the first binding for, each with the number of calls holding it."""
        self._offer: _Offer | None = None
        self._answer = 0
        """The number of the root discovery's latest answer, an offer or a withdrawal."""

    def binding(self) -> ProjectBinding | None:
        """``ProjectSession.binding``; in a call held by ``admitted``, the binding it was admitted under."""
        admission = self._admission()
        if admission is not None:
            return admission.binding
        with self._lock:
            return self._binding

    @contextlib.contextmanager
    def admitted(self) -> Iterator[ProjectBinding | None]:
        """Hold the binding in force now as the one call's snapshot for the block: each read of ``binding`` in it gives
        that binding, so a call that a root discovery overtakes runs on the project it was admitted on throughout,
        and never mixes it with the one bound meanwhile (spec 014, FR-040). The call's own ``bind`` changes it. The
        block's context alone holds it: the root discovery and the job thread read the binding in force."""
        with self._lock:
            binding = self._binding
        token = _ADMITTED.set(_Admission(self, binding))
        try:
            yield binding
        finally:
            _ADMITTED.reset(token)

    def _admission(self) -> _Admission | None:
        admission = _ADMITTED.get()
        return admission if admission is not None and admission.session is self else None

    def settle_with(self, settle: Callable[[Path], Settled]) -> None:
        """Have each binding after start read its folder's settings first with ``settle``, which gives the findings
        that refuse the folder, or the function that holds the settings as the snapshot the binding publishes (spec
        014, FR-040, FR-056). Set once, by the edge that holds the snapshots, before the server serves. The ports know
        no finding's shape (task review T7): a refusal is any finding at all. The snapshot is held only by the
        binding that wins, or, for an open that hasn't bound yet, while nothing is bound."""
        self._settle = settle

    def settle(self, folder: Path) -> tuple[object, ...]:
        """Read ``folder``'s settings for an open that may bind it: the findings that keep it from binding, the
        session left unbound, or none, with the snapshot held unless a binding exists already, which keeps its own.
        With no ``settle_with``, none."""
        refusals, hold = self._read(Path(os.path.realpath(folder)))
        if refusals or hold is None:
            return refusals
        with self._lock:
            if self._binding is None:
                hold()
        return ()

    def _read(self, root: Path) -> tuple[tuple[object, ...], Callable[[], None] | None]:
        if self._settle is None:
            return (), None
        refusals, hold = self._settle(root)
        return tuple(refusals), hold

    def refusal(self) -> tuple[object, ...]:
        """The findings of the root discovery's latest refusal of a folder's settings that nothing superseded: the
        session stays unbound, and ``env.doctor`` reports them. None once a binding is made, or a later answer of
        the discovery comes."""
        with self._lock:
            return self._refusal

    def bind(
        self, folder: Path, project: BoundProject | None = None, *, source: str = "project_open"
    ) -> ProjectBinding:
        """``ProjectSession.bind``; an unbound session's new binding records ``source``, what bound it: ``project_open``
        for ``project.open``, ``root`` or ``working_directory`` for the server's root discovery (FR-026). A folder
        other than the one an open holds the binding for is refused while it holds it."""
        root = Path(os.path.realpath(folder))
        with self._lock:
            if self._binding is None:
                if self._held and root not in self._held:
                    raise BindRefused(None)
                self._binding = ProjectBinding(root, source, project)
                self._refusal = ()
            elif self._binding.root != root:
                raise BindRefused(self._binding)
            elif self._binding.project is None and project is not None:
                self._binding = replace(self._binding, project=project)
            bound = self._binding
        if (admission := self._admission()) is not None:
            admission.binding = bound  # the call's own bind is part of its snapshot
        return bound

    def accepts(self, folder: Path) -> bool:
        with self._lock:
            return self._binding is None or Path(os.path.realpath(folder)) == self._binding.root

    @contextlib.contextmanager
    def reserved(self, folder: Path) -> Iterator[None]:
        """``ProjectSession.reserved``. Opens of one folder may hold it together; an open of another folder is
        refused while they do. A bound session holds nothing: its binding never changes."""
        root = Path(os.path.realpath(folder))
        with self._lock:
            if self._binding is not None:
                if self._binding.root != root:
                    raise BindRefused(self._binding)
                held = False
            elif self._held and root not in self._held:
                raise BindRefused(None)
            else:
                self._held[root] = self._held.get(root, 0) + 1
                held = True
        try:
            yield
        finally:
            if held:
                self._release(root)

    def _release(self, root: Path) -> None:
        """End one open's hold of ``root``; once no open holds the session, bind the waiting offer if it is still
        unbound."""
        with self._lock:
            self._held[root] -= 1
            if self._held[root] == 0:
                del self._held[root]
            offer = None
            if not self._held:
                offer, self._offer = self._offer, None
        if offer is not None:
            self._publish(offer)

    def offer(self, folder: Path, recorded: Callable[[Path], BoundProject | None], source: str) -> None:
        """The root discovery's binding of ``folder`` as ``source``, with what ``recorded`` reads of it, nothing
        written: made now while the session is unbound and no open of another folder holds it; kept, in place of
        an earlier offer, while one does, and made when its hold ends with nothing bound and no later answer
        superseded it; dropped once bound."""
        with self._lock:
            self._answer += 1
            self._refusal = ()
            answer = self._answer
        self._publish(_Offer(Path(os.path.realpath(folder)), recorded, source, answer))

    def withdraw(self) -> None:
        """The root discovery's answer that selects no project: it supersedes the offer waiting for an open's hold,
        which then never binds."""
        with self._lock:
            self._answer += 1
            self._refusal = ()
            self._offer = None

    def _publish(self, offer: _Offer) -> None:
        """Bind ``offer`` while it is the latest answer's and the session is unbound with no open of another folder
        holding it; keep it while one does. What ``recorded`` reads is read outside the lock, so the offer is
        checked again, under it, as it binds."""
        while True:
            if not self._current(offer):
                return
            project = offer.recorded(offer.root)
            refusals, hold = self._read(offer.root)
            with self._lock:
                if self._binding is not None or offer.answer != self._answer:
                    return
                if refusals:
                    # a root whose settings can't be applied doesn't bind (FR-040); its first call stays unbound,
                    # and ``env.doctor`` reports why
                    self._refusal = refusals
                    return
                if not self._held or offer.root in self._held:
                    if hold is not None:
                        hold()  # the snapshot of the binding that won, and of no read that lost the bind
                    self._binding = ProjectBinding(offer.root, offer.source, project)
                    self._refusal = ()
                    return
            # an open of another folder took the session meanwhile: wait for it

    def _current(self, offer: _Offer) -> bool:
        """Whether ``offer`` may bind now: the session is unbound, it is the latest answer's, and no open of another
        folder holds the session. While one does, it becomes the offer that waits for that hold."""
        with self._lock:
            if self._binding is not None or offer.answer != self._answer:
                return False
            if self._held and offer.root not in self._held:
                self._offer = offer
                return False
            return True

    @property
    def v8_layout(self) -> bool:
        """True: the server binds only a v8 project, at start, through the v8 ``project.open`` or the root
        discovery."""
        return True


class ClientState(Protocol):
    """What the calling client's host reports about the client (spec 014, FR-008, FR-029): read per call, so one
    client's state never reaches another client's call."""

    def read_only(self) -> bool:
        """Whether the calling client's host reports a read-only sandbox for it. Reported, never enforced."""
        ...


class NoClientState:
    """The client state of a run of one command: no host reports a sandbox, so it is never read-only."""

    def read_only(self) -> bool:
        return False


class QueuedBuilds(Protocol):
    """The runner of the versions Open queues for a build (design-v8.7 §5 Open step 5, Build). Each build it starts
    is keyed :func:`open_build_key`."""

    def dispatch(self, context: CallContext, root: Path, versions: Mapping[str, str]) -> Mapping[str, str]:
        """Start a build job of each of ``versions``, the name of each with the commit its tag names, of the project
        at ``root``, as calls from ``context``'s session, and give the id of the job that builds each version it
        started, or that already ran and that the call follows, by the version's name.
        It never raises: a build that can't start stays queued, and the next open queues it again."""
        ...


OPEN_BUILD_KEY_PREFIX = "open-attach:"
"""The idempotency key prefix of the builds Open starts on its own (:func:`open_build_key`). The edge's
``QueuedBuilds`` writes it and ``model.build`` reads it, to leave those builds out of supersession (bead
bhn-fv377), so both take it from here."""


def open_build_key(commit: str) -> str:
    """The idempotency key of the build Open starts of a version whose tag names ``commit``: a fixed length, so every
    valid version name fits the key's bound, and a tag moved to another commit starts a new build rather than replay
    the old commit's (PR #1381 delta review, P2). Before M4.3 the key was ``open-build:<version>``, and a build under
    it succeeded with no attach; a key of its own keeps an open from replaying such a job, so a version still queued
    is built and attached (design-v8.7 §5 Attach)."""
    return f"{OPEN_BUILD_KEY_PREFIX}{commit}"


class NoQueuedBuilds:
    """The runner of a run with no job thread: nothing is dispatched, and every queued version stays queued."""

    def dispatch(self, context: CallContext, root: Path, versions: Mapping[str, str]) -> Mapping[str, str]:
        return {}


class NoJobService:
    """The job port of a run with no job thread: every operation is refused before it runs."""

    def run[T](self, _operation: Callable[[JobService], T], /) -> T:
        raise JobServiceUnavailable("this run starts no job service")


@dataclass(frozen=True)
class JournalReadPort:
    """The job port of ``benchhand jobs timing``: no job service opens, so no start's maintenance runs (no prune, no
    judged row, no moved file). ``jobs.result`` reads ``lookup``, a read-only lookup of the project's journal
    (``benchhand_core.jobs.lookup``); every operation on a service is refused, as ``NoJobService`` refuses it."""

    lookup: KeptResults

    def run[T](self, _operation: Callable[[JobService], T], /) -> T:
        raise JobServiceUnavailable("this run only reads the job journal")
