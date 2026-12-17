# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The warm-up of the provider environments at the server's start, and a lease's wait for a build (spec 010, FR-036,
FR-037, FR-074, FR-075; research R12; critique C5; security review S1 and S6).

- One admission path. A provider's environment is one job: the resolution of its key, then the build of that key
  when its folder is missing. Both phases run on one of at most ``pool_size`` workers, so resolvers and builds share
  that bound. A job waits for a worker in the build queue, which holds at most ``queue_keys`` jobs across all
  providers. A provider has one job at a time, and every caller for that provider joins it. A job that resolves to
  a key another job builds hands its callers to that one.
- ``EnvironmentWarmer.environment`` is a lease's wait (FR-037). The lease takes its place in the provider's request
  queue, at most ``request_queue_length`` callers, before anything resolves. Past either bound it fails at once
  with ``provider-busy``, having resolved, built and downloaded nothing. The hook's deadline starts when the
  provider is started, after this returns, so the wait isn't charged to it. A caller that cancels leaves at once.
  A job whose last caller left is cancelled and joins no one. A queued job leaves the queue, a running one is
  stopped, and a new caller waits until it has ended, then gets a job of its own.
- ``EnvironmentWarmer.start`` takes a discovery and warms its runnable providers only, the authorized and selected
  ones (FR-074). It returns at once, so the server answers its client before the warm-up ends. Its thread feeds one
  job per provider into the build queue as space opens, and its end is signalled once every job has ended. A start
  while a warm-up runs starts nothing and says that it reused that one (``WarmStart``).
- ``EnvironmentWarmer.state`` reads a provider's ``EnvironmentState`` and starts nothing.
- ``close`` refuses every later caller, fails the queued jobs, cancels the running resolutions and builds, and
  waits a bounded time for the threads. A caller whose job ends after the close fails, even on a found folder. A
  build it stops removes its partial folder, and the next build of the key removes one that a killed server left.
"""

from __future__ import annotations

import logging
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal

from benchhand_core.config.provider_limits import ENTRIES
from benchhand_core.providers.diagnostics import (
    PROVIDER_BUSY,
    REQUEST_CANCELLED,
    ProviderFailure,
    host_failure,
    provider_failure,
)
from benchhand_core.providers.discovery import DiscoveredProvider, Discovery
from benchhand_core.providers.environments.builder import (
    BuildRequest,
    BuiltEnvironment,
    EnvironmentBuilder,
    EnvironmentBuildFailure,
    ResolvedBuild,
    WarmState,
)
from benchhand_core.providers.environments.key import EnvironmentKey, PinnedFileRef
from benchhand_core.providers.environments.runner import POLL_SECONDS
from benchhand_core.providers.environments.store import Availability, locate_environment

log = logging.getLogger("benchhand.providers")

# The registry's defaults; STUB(bhn-ut5o): the resolved values later. A caller passes the resolved ones.
POOL_SIZE = int(ENTRIES["providers.warm_pool_size"].default)
QUEUE_KEYS = int(ENTRIES["providers.build_queue_keys"].default)
REQUEST_QUEUE_LENGTH = int(ENTRIES["providers.request_queue_length"].default)
CLOSE_SECONDS = 30.0
"""How long ``close`` waits for the warm-up and the workers once it has cancelled their jobs."""
RESOLVING = "resolving"
"""The progress line of an environment while its key resolves."""

RequestOf = Callable[[DiscoveredProvider], BuildRequest | None]
"""What a runnable provider's environment is built from, or None for a provider whose kind builds none here."""


@dataclass(frozen=True)
class EnvironmentState:
    """One provider's environment for the doctor report (FR-036; spec 009 FR-024). ``warm_up`` is the warm-up state
    and ``progress`` the build tool's last output line while it runs, cut as a ``$/progress`` message (FR-073), or
    ``resolving`` while the key resolves. ``waiting`` counts the leases that wait on it. Apart from them,
    ``availability`` says whether a finished folder of the key is there now, and ``failure`` is the last job's
    failure, or None. Before its key is known an environment is ``unavailable``."""

    provider: str
    warm_up: WarmState
    availability: Availability | Literal["unavailable"]
    progress: str | None = None
    failure: ProviderFailure | None = None
    key: EnvironmentKey | None = None
    waiting: int = 0


@dataclass(frozen=True)
class WarmStart:
    """A warm-up start: whether it reused the warm-up that was running, and the event set when that one ends."""

    reused: bool
    ended: threading.Event


@dataclass(eq=False)
class _Job:
    """One provider's environment job, queued or running: the providers that want it and how many callers hold it.
    ``cancelled`` says its last holder left, so it joins no one; ``merged`` is the job it handed its holders to."""

    request: BuildRequest
    providers: set[str] = field(default_factory=set)
    holders: int = 0
    running: bool = False
    cancelled: bool = False
    resolved: ResolvedBuild | None = None
    merged: _Job | None = None
    progress: str | None = None
    cancel: threading.Event = field(default_factory=threading.Event)
    done: threading.Event = field(default_factory=threading.Event)
    built: BuiltEnvironment | None = None
    failure: ProviderFailure | None = None


@dataclass(frozen=True)
class _Outcome:
    """How a provider's last job ended: its key and pinned files when known, and its failure."""

    warm_up: WarmState
    key: EnvironmentKey | None
    failure: ProviderFailure | None = None
    files: tuple[PinnedFileRef, ...] = ()


def _closed_failure() -> EnvironmentBuildFailure:
    return EnvironmentBuildFailure(
        "the server is closing: the environment build was stopped", state="stopped"
    )


def _cancelled_failure() -> ProviderFailure:
    return provider_failure(REQUEST_CANCELLED, "the caller cancelled its wait for the environment build")


def _state_of(failure: ProviderFailure | None) -> WarmState:
    if failure is None:
        return "finished"
    return failure.state if isinstance(failure, EnvironmentBuildFailure) else "stopped"


def _final(job: _Job) -> _Job:
    while job.merged is not None:
        job = job.merged
    return job


def _wait_ended(job: _Job) -> None:
    """Wait until ``job``, or the job it handed its holders to, has ended."""
    while not job.done.wait(POLL_SECONDS) or job.merged is not None:
        job = _final(job)


class EnvironmentWarmer:
    """The background warm-up and the bounded job pool of one server. ``request_of`` gives a runnable provider's
    build request. One lock and its condition guard every field."""

    def __init__(  # noqa: PLR0913 - the builder, the request source and the three bounds, each named
        self,
        builder: EnvironmentBuilder,
        request_of: RequestOf,
        *,
        pool_size: int = POOL_SIZE,
        queue_keys: int = QUEUE_KEYS,
        request_queue_length: int = REQUEST_QUEUE_LENGTH,
    ) -> None:
        self._builder = builder
        self._request_of = request_of
        self._pool_size = max(1, pool_size)
        self._queue_keys = queue_keys
        self._request_queue_length = request_queue_length
        self._lock = threading.Lock()
        self._changed = threading.Condition(self._lock)
        self._queue: deque[_Job] = deque()
        self._jobs: set[_Job] = set()
        self._builds: dict[EnvironmentKey, _Job] = {}
        self._by_provider: dict[str, _Job] = {}
        self._outcomes: dict[str, _Outcome] = {}
        self._waiting: dict[str, int] = {}
        self._warming: set[str] = set()
        self._warm_up: threading.Event | None = None
        self._threads: list[threading.Thread] = []
        self._workers = 0
        self._running = 0
        self._closed = False

    # ---- the warm-up

    def start(self, discovery: Discovery) -> WarmStart:
        """Start warming the missing environments of the runnable providers, and return at once. A warm-up that
        runs is reused, and nothing more starts."""
        with self._lock:
            if self._warm_up is not None:
                return WarmStart(True, self._warm_up)
            ended = threading.Event()
            if self._closed:
                ended.set()
                return WarmStart(False, ended)
            self._warm_up = ended
            self._warming = {provider.name for provider in discovery.providers}
            self._spawn(self._warm, (discovery.providers, ended), "environment-warm-up")
        return WarmStart(False, ended)

    def _warm(self, providers: tuple[DiscoveredProvider, ...], ended: threading.Event) -> None:
        held: list[_Job] = []
        try:
            for provider in providers:
                if (job := self._warm_one(provider)) is not None:
                    held.append(job)
            for job in held:
                _wait_ended(job)
        finally:
            with self._lock:
                for job in held:
                    self._let_go(job)
                self._warming.clear()
                self._warm_up = None
            ended.set()

    def _warm_one(self, provider: DiscoveredProvider) -> _Job | None:
        """The job the warm-up holds for one provider, admitted once the build queue has space, or None."""
        name = provider.name
        try:
            request = self._request_of(provider)
            if request is None:
                return None
            with self._lock:
                return self._admit(request, waiter=False, cancel=None)
        except ProviderFailure as failure:
            self._record(name, _Outcome(_state_of(failure), None, failure))
        except Exception as error:  # one provider's bad request must not end the warm-up of the others
            log.exception("the environment request of %s failed", name)
            failure = EnvironmentBuildFailure(f"the environment request failed: {error}", state="finished")
            self._record(name, _Outcome("finished", None, failure))
        finally:
            with self._lock:
                self._warming.discard(name)
        return None

    # ---- a lease's wait

    def environment(
        self, request: BuildRequest, *, cancel: threading.Event | None = None
    ) -> BuiltEnvironment:
        """The finished environment of ``request``, waiting for its provider's job. Raises ``ProviderFailure``:
        ``provider-busy`` past a bound, ``request-cancelled`` when ``cancel`` is set while it waits, and the job's
        ``provider-environment-failed``, which a close also gives."""
        cancel = cancel or threading.Event()
        name = request.provider
        with self._lock:
            job = self._admit(request, waiter=True, cancel=cancel)
        try:
            return self._await(job, cancel)
        finally:
            with self._lock:
                self._waiting[name] -= 1
                self._let_go(job)

    def _await(self, job: _Job, cancel: threading.Event) -> BuiltEnvironment:
        while True:
            if cancel.is_set():
                raise _cancelled_failure()
            if not job.done.wait(POLL_SECONDS):
                continue
            with self._lock:
                if job.merged is None:
                    if cancel.is_set():
                        raise _cancelled_failure()
                    if self._closed:
                        raise _closed_failure()
                    break
                job = _final(job)
        if job.failure is not None:
            raise job.failure
        if job.built is None:
            raise EnvironmentBuildFailure("the build ended without an environment", state="finished")
        return job.built

    def _admit(self, request: BuildRequest, *, waiter: bool, cancel: threading.Event | None) -> _Job:
        """Join the provider's job, or queue a new one. A waiter counts against the provider's bound and is refused
        at once past a bound; the warm-up waits for space. Both wait for a cancelled job to end. The caller holds
        the lock."""
        name = request.provider
        while True:
            if self._closed:
                raise _closed_failure()
            job = self._by_provider.get(name)
            if job is None or not job.cancelled:
                if waiter:
                    self._check_waiting(name)
                job = job or self._queued(request, refuse=waiter)
                if job is not None:
                    self._hold(job, name, waiter=waiter)
                    return job
            if cancel is not None and cancel.is_set():
                raise _cancelled_failure()
            self._changed.wait(POLL_SECONDS)

    def _check_waiting(self, name: str) -> None:
        waiting = self._waiting.get(name, 0)
        if waiting >= self._request_queue_length:
            raise host_failure(
                PROVIDER_BUSY,
                f"{waiting} requests already wait for the environment build of {name}, its queue is full",
            )

    def _hold(self, job: _Job, name: str, *, waiter: bool) -> None:
        job.providers.add(name)
        job.holders += 1
        self._by_provider[name] = job
        if waiter:
            self._waiting[name] = self._waiting.get(name, 0) + 1

    def _queued(self, request: BuildRequest, *, refuse: bool) -> _Job | None:
        """A new job in the build queue, with a worker for it, or None when the queue is full and ``refuse`` is
        false. The jobs past the idle workers wait; at most ``queue_keys`` do. The caller holds the lock."""
        waiting = len(self._queue) - (self._pool_size - self._running)
        if waiting >= self._queue_keys:
            if not refuse:
                return None
            raise host_failure(
                PROVIDER_BUSY,
                f"{waiting} environment builds already wait for the build pool, its queue is full",
            )
        job = _Job(request)
        self._jobs.add(job)
        self._queue.append(job)
        if self._workers < self._pool_size:
            self._workers += 1
            self._spawn(self._work_loop, (), "environment-build")
        self._changed.notify_all()
        return job

    def _let_go(self, job: _Job) -> None:
        """A caller no longer holds ``job``. The last one cancels a job that hasn't ended: a queued one leaves the
        queue at once, a running one is stopped. The caller holds the lock."""
        job = _final(job)
        job.holders -= 1
        if job.holders > 0 or job.done.is_set():
            return
        job.cancelled = True
        job.cancel.set()
        if job.running:
            return
        self._queue.remove(job)
        self._settle(
            job, None, EnvironmentBuildFailure("the build was cancelled before it started", state="stopped")
        )

    # ---- the pool

    def _work_loop(self) -> None:
        while True:
            with self._lock:
                while not self._queue and not self._closed:
                    self._changed.wait()
                if self._closed:
                    return
                job = self._queue.popleft()
                job.running = True
                self._running += 1
            try:
                self._run(job)
            finally:
                with self._lock:
                    self._running -= 1
                    self._changed.notify_all()

    def _run(self, job: _Job) -> None:
        built: BuiltEnvironment | None = None
        failure: ProviderFailure | None = None
        try:
            built = self._resolve_and_build(job)
        except ProviderFailure as raised:
            failure = raised
        except Exception as error:  # a bug in a job must not leave its waiters waiting
            log.exception("the environment job of %s failed", job.request.provider)
            failure = EnvironmentBuildFailure(f"the build failed: {error}", state="finished")
        with self._lock:
            if job.merged is None:
                self._settle(job, built, failure)

    def _resolve_and_build(self, job: _Job) -> BuiltEnvironment | None:
        """Resolve the job's key, then give the folder found or build it. None when another job builds the key."""
        resolved = self._builder.resolve(job.request, cancel=job.cancel)
        with self._lock:
            job.resolved = resolved
        if (found := self._builder.found(resolved)) is not None:
            return found
        with self._lock:
            if not self._claim(job, resolved.key):
                return None
        return self._builder.build_resolved(
            resolved, progress=lambda line: self._progress(job, line), cancel=job.cancel
        )

    def _claim(self, job: _Job, key: EnvironmentKey) -> bool:
        """Make ``job`` the key's build, or hand its holders to the job that builds the key and say False. A
        cancelled build of the key is waited for first. The caller holds the lock."""
        while True:
            if job.cancel.is_set():
                raise EnvironmentBuildFailure("the build was cancelled", state="stopped")
            owner = self._builds.get(key)
            if owner is None:
                self._builds[key] = job
                return True
            if not owner.cancelled:
                self._merge(job, owner)
                return False
            self._changed.wait(POLL_SECONDS)

    def _merge(self, job: _Job, owner: _Job) -> None:
        owner.holders += job.holders
        owner.providers |= job.providers
        for name in job.providers:
            if self._by_provider.get(name) is job:
                self._by_provider[name] = owner
        job.holders = 0
        job.merged = owner
        self._jobs.discard(job)
        job.done.set()
        self._changed.notify_all()

    def _progress(self, job: _Job, line: str) -> None:
        with self._lock:
            job.progress = line

    def _settle(self, job: _Job, built: BuiltEnvironment | None, failure: ProviderFailure | None) -> None:
        """The job ended: its waiters are woken and each provider's outcome kept. The caller holds the lock."""
        job.built, job.failure = built, failure
        resolved = job.resolved
        if resolved is not None and self._builds.get(resolved.key) is job:
            del self._builds[resolved.key]
        key = None if resolved is None else resolved.key
        files = () if resolved is None else resolved.file_refs()
        for name in job.providers:
            if self._by_provider.get(name) is job:
                del self._by_provider[name]
            self._outcomes[name] = _Outcome(_state_of(failure), key, failure, files)
        self._jobs.discard(job)
        job.done.set()
        self._changed.notify_all()

    def _record(self, name: str, outcome: _Outcome) -> None:
        with self._lock:
            self._outcomes[name] = outcome

    def _spawn(self, target: Callable[..., None], args: tuple[object, ...], name: str) -> None:
        """Start a thread the close waits for, and forget the ended ones. The caller holds the lock."""
        thread = threading.Thread(target=target, args=args, name=name, daemon=True)
        thread.start()
        self._threads = [*(kept for kept in self._threads if kept.is_alive()), thread]

    # ---- what the doctor reads

    def state(self, provider: str) -> EnvironmentState:
        """The provider's environment state now. Starts nothing; reads only the marker of a known key."""
        with self._lock:
            job = self._by_provider.get(provider)
            if job is not None:
                return self._running_state(provider, job)
            if provider in self._warming:
                return EnvironmentState(provider, "running", "unavailable")
            outcome = self._outcomes.get(provider)
        if outcome is None:
            return EnvironmentState(provider, "missing", "unavailable")
        return EnvironmentState(
            provider, outcome.warm_up, self._availability(outcome), None, outcome.failure, outcome.key
        )

    def _running_state(self, provider: str, job: _Job) -> EnvironmentState:
        waiting = self._waiting.get(provider, 0)
        if job.resolved is None:
            progress = RESOLVING if job.running else None
            return EnvironmentState(provider, "running", "unavailable", progress, waiting=waiting)
        return EnvironmentState(
            provider, "running", "unavailable", job.progress, key=job.resolved.key, waiting=waiting
        )

    def _availability(self, outcome: _Outcome) -> Availability | Literal["unavailable"]:
        if outcome.key is None:
            return "unavailable"
        ready = locate_environment(outcome.key, outcome.files, cache=self._builder.cache).found
        return "unavailable" if ready is None else ready.availability

    def queued(self) -> tuple[str, ...]:
        """The providers whose jobs are in the build queue, in their order."""
        with self._lock:
            return tuple(job.request.provider for job in self._queue)

    # ---- the server's end

    def close(self, timeout: float = CLOSE_SECONDS) -> None:
        """Refuse later callers, fail the queued jobs, cancel the running ones, and wait up to ``timeout`` for the
        threads."""
        with self._lock:
            self._closed = True
            while self._queue:
                self._settle(self._queue.popleft(), None, _closed_failure())
            for job in self._jobs:
                job.cancel.set()
            self._changed.notify_all()
            threads = list(self._threads)
        due = time.monotonic() + timeout
        for thread in threads:
            thread.join(max(0.0, due - time.monotonic()))
