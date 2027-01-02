# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What ``benchhand mcp`` runs jobs with (spec 014, research R4; design-v8.7 §5 Build, Open step 5; M3.7, bead
bhn-ni4ib.8): the job port, the provider host of a project ``project.open`` bound after start, and the runner of
the versions an open queues.

- :class:`SessionJobs` is the edge's ``JobServicePort``: the job service of the session's bound project, opened on
  the first operation once a project is bound, whether at start or by a later ``project.open``, on the one
  :class:`~benchhand.server.job_thread.JobThread` that owns it and its journal connection. A session that binds
  nothing has no job service, and each operation raises ``JobServiceUnavailable``; so does an open that failed,
  which the next operation tries again.
- :class:`SessionHosts` makes the provider host of the bound project once, when the start made none because the
  session was unbound.
- :class:`ChainBuilds` is the ``QueuedBuilds`` runner: once ``project.open`` returned, so once the project lock is
  released, it calls ``model.build`` through the edge's chain for each queued version, under a key of the version,
  so the build is a call like any other, with its own audit entry and finaliser, and an open that finds the same
  version queued again replays the job that build started rather than starting another one while it is queued,
  running or succeeded. It gives the job of each version it started or followed, which ``project.open`` reports, so the
  agent sees the builds an open starts by itself (bead bhn-2folh).

:class:`ServerRuntime` holds the three and closes them when the server ends."""

from __future__ import annotations

import json
import logging
import threading
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from benchhand_core.middleware import (
    CallContext,
    JobServiceShuttingDown,
    JobServiceUnavailable,
    LimitsRefused,
    ProjectSession,
    RegisteredProvider,
)
from benchhand_core.providers import ProviderHost
from benchhand_core.tools.build_running import OPEN_KEY_PREFIX

from benchhand.server.job_thread import JobThread

if TYPE_CHECKING:
    from benchhand_core.jobs.service import JobService
    from benchhand_core.middleware import Chain

__all__ = ["BUILD_KEY_PREFIX", "BUILD_TOOL", "ChainBuilds", "ServerRuntime", "SessionHosts", "SessionJobs"]

log = logging.getLogger("benchhand.server")

CATCH_UP_S = (0.5, 1.0, 2.0, 4.0, 8.0)
"""The waits before each catch-up of a final row a busy journal deferred after a watcher's reap (bead bhn-0tql2):
after the last, the next call about any job writes it, as it did before the watcher."""

BUILD_TOOL = "model.build"
BUILD_KEY_PREFIX = OPEN_KEY_PREFIX
"""The idempotency key of the build Open starts of a version is this prefix and the commit the version's tag names:
a fixed length, so every valid version name fits the key's bound, and a tag moved to another commit starts a new
build rather than replay the old commit's (PR #1381 delta review, P2). Before M4.3 the key was
``open-build:<version>``, and a build under it succeeded with no attach; a key of its own keeps an open from
replaying such a job, so a version still queued is built and attached (design-v8.7 §5 Attach)."""
CLOSE_WAIT_S = 30.0


class SessionJobs:
    """The job service of the session's bound project, on its job thread, opened by ``open_service`` on the first
    operation that finds a project bound.

    Two locks: ``_state`` guards the thread and the closed flag, and is never held while anything waits, so
    ``stop_intake`` at the first end signal never waits for the service's open, which may wait on the project lock
    (research R11); ``_opening`` lets one operation open the service at a time, and ``close`` waits for it, so a
    service opened while shutdown began is still closed."""

    def __init__(self, session: ProjectSession, open_service: Callable[[Path], JobService]) -> None:
        self._session = session
        self._open_service = open_service
        self._state = threading.Lock()
        self._opening = threading.Lock()
        self._thread: JobThread | None = None
        self._closed = False

    def run[T](self, operation: Callable[[JobService], T], /) -> T:
        return self._job_thread().run(operation)

    def _job_thread(self) -> JobThread:
        binding = self._session.binding()
        if binding is None:
            raise JobServiceUnavailable("no project is bound, so no job service runs")
        found = self._started()
        if found is not None:
            return found
        with self._opening:
            found = self._started()
            if found is not None:
                return found
            root = binding.root
            started: list[JobThread] = []

            def reap_on_exit(job_id: str) -> None:
                if started:
                    started[0].post(_reaper(started[0], job_id))

            def opened() -> JobService:
                service = self._open_service(root)
                # each job ends on the job thread as its work does (bhn-0tql2)
                service.watch_exits(reap_on_exit)
                return service

            try:
                thread = JobThread.start(opened)
                started.append(thread)
            except Exception as failure:  # noqa: BLE001 - any failure to open leaves the run without jobs
                log.warning("the job service of the bound project didn't open: %s", type(failure).__name__)
                raise JobServiceUnavailable("the job service of the bound project didn't open") from None
            with self._state:
                self._thread = thread
                closed = self._closed
            if closed:
                # shutdown began during the open: the operation never runs, and close closes the service
                thread.stop_intake()
                raise JobServiceShuttingDown("the job service is shutting down")
            return thread

    def _started(self) -> JobThread | None:
        """The job thread, once one started; raises ``JobServiceShuttingDown`` once shutdown began."""
        with self._state:
            if self._closed:
                raise JobServiceShuttingDown("the job service is shutting down")
            return self._thread

    def stop_intake(self) -> None:
        """Close the job thread's queue at the first end signal, without waiting, the service's open included: an
        operation not yet started is refused as ``shutting-down``, and so is one that finds no thread or whose open
        ends after this (research R11). The service stays open until ``close``."""
        with self._state:
            self._closed = True
            thread = self._thread
        if thread is not None:
            thread.stop_intake()

    def close(self) -> None:
        """Close the job thread, once an open in progress ended, if one started, and wait for the service's close."""
        with self._state:
            self._closed = True
        with self._opening:
            with self._state:
                thread, self._thread = self._thread, None
        if thread is not None:
            thread.close().result(CLOSE_WAIT_S)


class SessionHosts:
    """The provider host of the bound project, made once by ``make`` when the start had none for it. It is the
    provenance step's port to those hosts too (``provider_use``): a call that ran on a host made here, such as an
    ``analysis.topopt`` or ``model.build`` job after the ``project.open`` that bound the session, is stamped with the
    providers it used on that host.

    ``warm``, set by the edge once it exists, starts the warm-up of a host the moment it is made, on a thread of
    its own, as the server's start does for the start host: the host's builds then have the warm inputs their
    preflight keys from (bead bhn-qmn20). The warm-up is never waited for here: a build that asks before it has
    bound its inputs gets no key and reports ``kernel.reuse_unkeyed``, as before.

    ``bound`` gives the root of the session's published binding: a host is made only for it, so a call that asks for
    the host of another folder, such as one an inspection resolved through a link switched since the bind, is
    refused and starts no warm-up. Once ``close`` began, no host is made, so none starts a warm-up its close never
    sees."""

    def __init__(self, make: Callable[[Path], ProviderHost | None], bound: Callable[[], Path | None]) -> None:
        self._make = make
        self._bound = bound
        self._lock = threading.Lock()
        self._hosts: dict[Path, ProviderHost | None] = {}
        self._closed = False
        self.warm: Callable[[ProviderHost, Path], None] | None = None
        """What starts the warm-up of a host made for the project at the path, run on its own thread."""

    def __call__(self, root: Path) -> ProviderHost | None:
        """The host of ``root``, made once, and its warm-up started when it is; None, and none kept, while its
        project's settings can't be known: the chain refuses its calls, and the host is made from the fixed file on
        the next ask. None, and nothing made, for a root other than the session's published binding, and once the
        close began."""
        with self._lock:
            if self._closed:
                return None
            if root in self._hosts:
                return self._hosts[root]
            if root != self._bound():
                return None
            try:
                host = self._make(root)
            except LimitsRefused:
                return None
            self._hosts[root] = host
        if host is not None and self.warm is not None:
            threading.Thread(
                target=self.warm, args=(host, root), name="benchhand-warm-up", daemon=True
            ).start()
        return host

    def made(self, root: Path) -> ProviderHost | None:
        """The host made for ``root``, or None when none was: nothing is made here, so a write to a project whose host
        doesn't exist yet leaves the host its next ask makes to read the file as it is then."""
        with self._lock:
            return self._hosts.get(root)

    def make_at_bind(self, root: Path) -> None:
        """Make the host of ``root``, a project that just bound, so its warm-up starts at the bind. A host that
        can't be made is logged and left to the next call that asks for it, which raises what it raises."""
        try:
            self(root)
        except Exception as failure:  # noqa: BLE001 - the bind that asked has succeeded, and stays so
            log.warning("the provider host of the bound project wasn't made: %s", type(failure).__name__)

    def provider_use(self, call_id: str, name: str) -> RegisteredProvider | None:
        """The provider ``name`` as the call ``call_id`` used it, on the host made here that recorded the call's use
        of it, or None when none did. A host keeps each use under its call's id, so another host's call is never
        taken for this one's."""
        with self._lock:
            hosts = [host for host in self._hosts.values() if host is not None]
        for host in hosts:
            found = host.provider_use(call_id, name)
            if found is not None:
                return found
        return None

    def close(self) -> None:
        """Close every host made, and make none after: a call or a bind that asks later gets None."""
        with self._lock:
            self._closed = True
            hosts, self._hosts = list(self._hosts.values()), {}
        for host in hosts:
            if host is not None:
                host.close()


@dataclass
class ChainBuilds:
    """``QueuedBuilds`` over the edge's chain, which the edge sets once the chain is built and lists
    ``model.build``; with none, nothing is dispatched. ``roots_of`` gives the ``provider`` root's folders of a call
    on a project, the edge's ``provider_roots_of``: each queued build gets those of the project it builds, so the
    first build after a ``project.open`` that bound the session finds a provider installed outside the
    user-config and package roots (PR #1158 delta review, P2)."""

    chain: Chain | None = None
    roots_of: Callable[[Path], tuple[Path, ...]] | None = None

    def dispatch(self, context: CallContext, root: Path, versions: Mapping[str, str]) -> dict[str, str]:
        chain, roots_of = self.chain, self.roots_of
        if chain is None or roots_of is None:
            return {}
        provider_roots = roots_of(root)
        started: dict[str, str] = {}
        for version, commit in versions.items():
            arguments: dict[str, Any] = {
                "version": version,
                "idempotency_key": f"{BUILD_KEY_PREFIX}{commit}",
            }
            call = replace(
                context, call_id=uuid.uuid4().hex, project_root=root, provider_roots=provider_roots
            )
            try:
                envelope = chain.call(BUILD_TOOL, json.dumps(arguments).encode(), call)
            except Exception as failure:  # noqa: BLE001 - a build that can't start stays queued for the next open
                log.warning("the queued build of %s didn't start: %s", version, type(failure).__name__)
                continue
            if envelope.job is not None:  # the job that builds it, started here or followed (bead bhn-2folh)
                started[version] = envelope.job.job_id
        return started


@dataclass
class ServerRuntime:
    """The job port, the provider hosts and the build runner of one server, closed together when it ends."""

    jobs: SessionJobs
    hosts: SessionHosts
    builds: ChainBuilds

    def close(self) -> None:
        try:
            self.jobs.close()
        finally:
            self.hosts.close()


def _reaper(thread: JobThread, job_id: str) -> Callable[[JobService], None]:
    """The operation that reaps the job ``job_id`` once its watcher saw its work exit, on ``thread``. A journal too
    busy to take the final row defers it (``JobService.catch_up``); the operation then posts catch-ups after each
    wait of ``CATCH_UP_S`` until it is written. The row's ``finishedAt`` is the reap's time, within one watcher wait
    of the work's exit, or the catch-up's once the row was deferred, never the work's own exit time."""

    def caught_up(attempt: int) -> Callable[[JobService], None]:
        def run(service: JobService) -> None:
            if not service.catch_up() and attempt < len(CATCH_UP_S):
                thread.post_after(CATCH_UP_S[attempt], caught_up(attempt + 1))

        return run

    def reap(service: JobService) -> None:
        service.reap_job(job_id)
        caught_up(0)(service)

    return reap
