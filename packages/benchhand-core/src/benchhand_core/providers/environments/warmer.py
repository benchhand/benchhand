# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The warm-up of the provider environments at the server's start, and a lease's wait for a build (spec 010, FR-036,
FR-037, FR-074, FR-075; research R12; critique C5; security review S1 and S6).

- ``EnvironmentWarmer.start`` takes a discovery and warms its runnable providers only, the authorized and selected
  ones (FR-074): an unauthorized or unselected provider is never resolved, built or downloaded. A thread of its own
  resolves each provider's key, at most ``pool_size`` at a time, and queues a build for each key whose folder is
  missing. ``start`` returns at once, so the server answers its client before the warm-up ends. A start while a
  warm-up runs starts nothing and says that it reused that one (``WarmStart``).
- Builds run on at most ``pool_size`` worker threads, one build per key. The keys that wait for a worker are the
  build queue: one entry per key, which a second caller for the key joins, and at most ``queue_keys`` entries across
  all providers. A key past that bound fails at once with ``provider-busy`` and builds nothing.
- ``EnvironmentWarmer.environment`` is a lease's wait (FR-037). It joins the provider's build when one is queued or
  running, else resolves the key and queues a build when the folder is missing. The hook's deadline starts when the
  provider is started, after this returns, so the wait isn't charged to it; the build's own bounds bound it. At most
  ``request_queue_length`` callers wait on one provider's build, and one more fails at once with ``provider-busy``.
  A caller that cancels leaves at once. Its build goes on while another caller or the warm-up still waits on it,
  and is cancelled otherwise: a queued one leaves the queue, a running one is stopped.
- ``EnvironmentWarmer.state`` reads a provider's ``EnvironmentState`` and starts nothing.
- ``close`` cancels the warm-up and every build, and waits a bounded time for the threads. A build it stops removes
  its partial folder, and the next build of the key removes one that a killed server left.
"""

from __future__ import annotations

import logging
import threading
import time
from collections import deque
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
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
"""How long ``close`` waits for the warm-up and the workers once it has cancelled their builds."""

RequestOf = Callable[[DiscoveredProvider], BuildRequest | None]
"""What a runnable provider's environment is built from, or None for a provider whose kind builds none here."""


@dataclass(frozen=True)
class EnvironmentState:
    """One provider's environment for the doctor report (FR-036; spec 009 FR-024). ``warm_up`` is the warm-up state
    and ``progress`` the build tool's last output line while it runs, cut as a ``$/progress`` message (FR-073).
    Apart from them, ``availability`` says whether a finished folder of the key is there now, and ``failure`` is the
    last build's failure, or None. Before its key is known an environment is ``unavailable``."""

    provider: str
    warm_up: WarmState
    availability: Availability | Literal["unavailable"]
    progress: str | None = None
    failure: ProviderFailure | None = None
    key: EnvironmentKey | None = None


@dataclass(frozen=True)
class WarmStart:
    """A warm-up start: whether it reused the warm-up that was running, and the event set when that one ends."""

    reused: bool
    ended: threading.Event


@dataclass(eq=False)
class _Build:
    """One key's build, queued or running: the providers that want it and how many callers wait on it."""

    resolved: ResolvedBuild
    providers: set[str] = field(default_factory=set)
    holders: int = 0
    running: bool = False
    progress: str | None = None
    cancel: threading.Event = field(default_factory=threading.Event)
    done: threading.Event = field(default_factory=threading.Event)
    built: BuiltEnvironment | None = None
    failure: ProviderFailure | None = None


@dataclass(frozen=True)
class _Outcome:
    """How a provider's last build or check ended: its key and pinned files when known, and its failure."""

    warm_up: WarmState
    key: EnvironmentKey | None
    failure: ProviderFailure | None = None
    files: tuple[PinnedFileRef, ...] = ()


def _closed_failure() -> EnvironmentBuildFailure:
    return EnvironmentBuildFailure(
        "the server is closing: the environment build was stopped", state="stopped"
    )


class EnvironmentWarmer:
    """The background warm-up and the bounded build pool of one server. ``request_of`` gives a runnable provider's
    build request."""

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
        self._work = threading.Condition(self._lock)
        self._queue: deque[_Build] = deque()
        self._builds: dict[EnvironmentKey, _Build] = {}
        self._by_provider: dict[str, _Build] = {}
        self._outcomes: dict[str, _Outcome] = {}
        self._waiting: dict[str, int] = {}
        self._warming: set[str] = set()
        self._warm_up: threading.Event | None = None
        self._threads: list[threading.Thread] = []
        self._workers = 0
        self._cancel = threading.Event()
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
        held: list[_Build] = []
        try:
            with ThreadPoolExecutor(self._pool_size, thread_name_prefix="environment-resolve") as resolving:
                held = [entry for entry in resolving.map(self._warm_one, providers) if entry is not None]
            for entry in held:
                entry.done.wait()
        finally:
            with self._lock:
                for entry in held:
                    self._let_go(entry)
                self._warming.clear()
                self._warm_up = None
            ended.set()

    def _warm_one(self, provider: DiscoveredProvider) -> _Build | None:
        """Resolve one provider's key and queue its build when the folder is missing: the build the warm-up holds."""
        name = provider.name
        try:
            request = self._request_of(provider)
            if request is None:
                return None
            resolved = self._builder.resolve(request, cancel=self._cancel)
            if self._builder.found(resolved) is not None:
                self._record(name, _Outcome("finished", resolved.key, files=resolved.file_refs()))
                return None
            with self._lock:
                return self._take_or_queue(name, resolved, waiter=False)
        except ProviderFailure as failure:
            state: WarmState = failure.state if isinstance(failure, EnvironmentBuildFailure) else "stopped"
            self._record(name, _Outcome(state, None, failure))
            return None
        finally:
            with self._lock:
                self._warming.discard(name)

    # ---- a lease's wait

    def environment(
        self, request: BuildRequest, *, cancel: threading.Event | None = None
    ) -> BuiltEnvironment:
        """The finished environment of ``request``, waiting for its build, which is queued when the folder is
        missing. Raises ``ProviderFailure``: ``provider-busy`` past a bound, ``request-cancelled`` when ``cancel``
        is set while it waits, and the build's ``provider-environment-failed``."""
        cancel = cancel or threading.Event()
        name = request.provider
        with self._lock:
            entry = self._join(name)
        if entry is None:
            resolved = self._builder.resolve(request, cancel=cancel)
            if (found := self._builder.found(resolved)) is not None:
                self._record(name, _Outcome("finished", resolved.key, files=resolved.file_refs()))
                return found
            with self._lock:
                entry = self._take_or_queue(name, resolved)
        try:
            return self._await(entry, cancel)
        finally:
            with self._lock:
                self._waiting[name] -= 1
                self._let_go(entry)

    @staticmethod
    def _await(entry: _Build, cancel: threading.Event) -> BuiltEnvironment:
        while not entry.done.wait(POLL_SECONDS):
            if cancel.is_set():
                raise provider_failure(
                    REQUEST_CANCELLED, "the caller cancelled its wait for the environment build"
                )
        if entry.failure is not None:
            raise entry.failure
        if entry.built is None:
            raise EnvironmentBuildFailure("the build ended without an environment", state="finished")
        return entry.built

    def _join(self, name: str) -> _Build | None:
        """Join the provider's build as a waiter, or None when none is queued or running. The caller holds the
        lock."""
        if self._closed:
            raise _closed_failure()
        entry = self._by_provider.get(name)
        if entry is not None:
            self._check_waiting(name)
            self._hold(entry, name, waiter=True)
        return entry

    def _take_or_queue(self, name: str, resolved: ResolvedBuild, *, waiter: bool = True) -> _Build:
        """Join the provider's build, or the key's, or queue one for ``resolved``. A waiter counts against the
        provider's bound. Raises ``provider-busy`` past a bound. The caller holds the lock."""
        if self._closed:
            raise _closed_failure()
        entry = self._by_provider.get(name) or self._builds.get(resolved.key)
        if waiter:
            self._check_waiting(name)
        if entry is None:
            entry = self._queued(resolved)
        self._hold(entry, name, waiter=waiter)
        return entry

    def _check_waiting(self, name: str) -> None:
        waiting = self._waiting.get(name, 0)
        if waiting >= self._request_queue_length:
            raise host_failure(
                PROVIDER_BUSY,
                f"{waiting} requests already wait for the environment build of {name}, its queue is full",
            )

    def _hold(self, entry: _Build, name: str, *, waiter: bool) -> None:
        entry.providers.add(name)
        entry.holders += 1
        self._by_provider[name] = entry
        if waiter:
            self._waiting[name] = self._waiting.get(name, 0) + 1

    def _queued(self, resolved: ResolvedBuild) -> _Build:
        """A new entry for the key in the build queue, with a worker for it. The caller holds the lock."""
        if len(self._queue) >= self._queue_keys:
            raise host_failure(
                PROVIDER_BUSY,
                f"{len(self._queue)} environment builds already wait for the build pool, its queue is full",
            )
        entry = _Build(resolved)
        self._builds[resolved.key] = entry
        self._queue.append(entry)
        if self._workers < self._pool_size:
            self._workers += 1
            self._spawn(self._work_loop, (), "environment-build")
        self._work.notify()
        return entry

    def _let_go(self, entry: _Build) -> None:
        """A caller no longer waits on ``entry``. The last one cancels a build that hasn't ended: a queued one
        leaves the queue at once, a running one is stopped. The caller holds the lock."""
        entry.holders -= 1
        if entry.holders > 0 or entry.done.is_set():
            return
        if entry.running:
            entry.cancel.set()
            return
        self._queue.remove(entry)
        cancelled = EnvironmentBuildFailure("the build was cancelled before it started", state="stopped")
        self._settle(entry, None, cancelled)

    # ---- the pool

    def _work_loop(self) -> None:
        while True:
            with self._lock:
                while not self._queue and not self._closed:
                    self._work.wait()
                if self._closed:
                    return
                entry = self._queue.popleft()
                entry.running = True
            self._run(entry)

    def _run(self, entry: _Build) -> None:
        built: BuiltEnvironment | None = None
        failure: ProviderFailure | None = None
        try:
            built = self._builder.build_resolved(
                entry.resolved, progress=lambda line: self._progress(entry, line), cancel=entry.cancel
            )
        except ProviderFailure as raised:
            failure = raised
        except Exception as error:  # a bug in a build must not leave its waiters waiting
            log.exception("the environment build of %s failed", entry.resolved.key)
            failure = EnvironmentBuildFailure(f"the build failed: {error}", state="finished")
        with self._lock:
            self._settle(entry, built, failure)

    def _progress(self, entry: _Build, line: str) -> None:
        with self._lock:
            entry.progress = line

    def _settle(self, entry: _Build, built: BuiltEnvironment | None, failure: ProviderFailure | None) -> None:
        """The build ended: its waiters are woken and each provider's outcome kept. The caller holds the lock."""
        entry.built, entry.failure = built, failure
        key = entry.resolved.key
        if self._builds.get(key) is entry:
            del self._builds[key]
        state: WarmState = "finished"
        if isinstance(failure, EnvironmentBuildFailure):
            state = failure.state
        for name in entry.providers:
            if self._by_provider.get(name) is entry:
                del self._by_provider[name]
            self._outcomes[name] = _Outcome(state, key, failure, entry.resolved.file_refs())
        entry.done.set()

    def _record(self, name: str, outcome: _Outcome) -> None:
        with self._lock:
            self._outcomes[name] = outcome

    def _spawn(self, target: Callable[..., None], args: tuple[object, ...], name: str) -> None:
        """Start a thread the close waits for. The caller holds the lock."""
        thread = threading.Thread(target=target, args=args, name=name, daemon=True)
        thread.start()
        self._threads.append(thread)

    # ---- what the doctor reads

    def state(self, provider: str) -> EnvironmentState:
        """The provider's environment state now. Starts nothing; reads only the marker of a known key."""
        with self._lock:
            entry = self._by_provider.get(provider)
            if entry is not None:
                return EnvironmentState(
                    provider, "running", "unavailable", entry.progress, key=entry.resolved.key
                )
            if provider in self._warming:
                return EnvironmentState(provider, "running", "unavailable")
            outcome = self._outcomes.get(provider)
        if outcome is None:
            return EnvironmentState(provider, "missing", "unavailable")
        return EnvironmentState(
            provider, outcome.warm_up, self._availability(outcome), None, outcome.failure, outcome.key
        )

    def _availability(self, outcome: _Outcome) -> Availability | Literal["unavailable"]:
        if outcome.key is None:
            return "unavailable"
        ready = locate_environment(outcome.key, outcome.files, cache=self._builder.cache).found
        return "unavailable" if ready is None else ready.availability

    def queued(self) -> tuple[EnvironmentKey, ...]:
        """The keys in the build queue, which wait for a worker, in their order."""
        with self._lock:
            return tuple(entry.resolved.key for entry in self._queue)

    # ---- the server's end

    def close(self, timeout: float = CLOSE_SECONDS) -> None:
        """Cancel the warm-up and every build, and wait up to ``timeout`` for their threads."""
        with self._lock:
            self._closed = True
            self._cancel.set()
            while self._queue:
                self._settle(self._queue.popleft(), None, _closed_failure())
            for entry in self._builds.values():
                entry.cancel.set()
            self._work.notify_all()
            threads = list(self._threads)
        due = time.monotonic() + timeout
        for thread in threads:
            thread.join(max(0.0, due - time.monotonic()))
