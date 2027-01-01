# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The warm-up of the provider environments at the server's start, and a lease's wait for a build (spec 010, FR-036,
FR-037, FR-074, FR-075; research R12; critique C5; security review S1 and S6).

- A provider's environment is one job: the resolution of its key, then its build when the folder is missing, on
  one of at most ``pool_size`` workers. Jobs wait for a worker in the build queue, at most ``queue_keys`` across all
  providers. Every caller for a provider joins its one job, and a job that resolves to a key another job builds
  hands its callers to that one.
- ``environment`` is a lease's wait (FR-037). The lease holds a slot in its provider's request queue, at most
  ``request_queue_length``, from before anything resolves until it returns. Past either bound it fails at once with
  ``provider-busy``. The hook's deadline starts after this returns, so the wait isn't charged to it.
- A cancel ends only its own lease's wait, and a lease cancelled before it enters queues nothing. Each admission and
  dequeue first frees the slots and holds of the cancelled leases, so none waits for its lease to wake. A queued job
  whose last caller leaves leaves the queue; a running job runs on to its end or its own bounds.
- ``start`` warms the runnable providers of a discovery, the authorized and selected ones (FR-074), and returns at
  once. Its thread feeds one job per provider into the build queue as space opens; its end is signalled once every
  job has ended. A start while a warm-up runs reuses that one, and says which providers it covers (``WarmStart``).
  A start that reuses a warm-up changes nothing of it: only the start that is accepted runs its ``accepted`` callback,
  under the lock, so what the caller binds to the warm-up (``ProviderHost`` keeps the lock bytes the call opened)
  is the accepted call's, from before the first provider is asked for to the warm-up's end. ``state`` starts nothing.
- Each job and each outcome carries the launch digest of each provider it is for (``providers/snapshot.py``):
  ``start`` computes it from each provider it is given, and ``state`` and ``environment`` are asked for one. A job or
  an outcome of one launch of a provider is never joined, reused or reported for another (bead bhn-krsec): after the
  host takes a change to a provider's lock, its earlier warm-up reads as no state of the new launch. A caller that
  names no launch, as a test does, reads and joins whatever the provider has.
- ``adopt_bounds`` takes new bounds at the next admission and dequeue: a smaller pool's extra workers end once they
  finish the job they hold.
- ``close`` refuses later callers, wakes every lease's wait with the closed failure, fails the queued jobs, cancels
  the running ones, and gives and logs the threads still running at its deadline. A job that ends after the close
  reads ``stopped``, even on a found folder, and so does a provider the warm-up hadn't asked for yet. A stopped build
  removes its partial folder.
"""

from __future__ import annotations

import logging
import threading
import time
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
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
from benchhand_core.providers.environments.store import Availability, RootRecord, locate_environment
from benchhand_core.providers.snapshot import launch_digest

log = logging.getLogger("benchhand.providers")

# The registry's defaults, for a warmer made with none; the provider host passes the limits resolved for its project.
POOL_SIZE = int(ENTRIES["providers.warm_pool_size"].default)
QUEUE_KEYS = int(ENTRIES["providers.build_queue_keys"].default)
REQUEST_QUEUE_LENGTH = int(ENTRIES["providers.request_queue_length"].default)
CLOSE_SECONDS = 30.0
"""How long ``close`` waits for the warm-up and the workers once it has cancelled their jobs."""
WAKE_SECONDS = 0.1
"""How often a lease's wait wakes to check its caller's cancel. A close and a job's end wake it at once."""
RESOLVING = "resolving"
"""The progress line of an environment while its key resolves."""

RequestOf = Callable[[DiscoveredProvider], BuildRequest | None]
"""What a runnable provider's environment is built from, or None for a provider whose kind builds none here. The
warm-up calls it holding the warmer's lock, so the close can't pass between its check and the call: it must be a
lookup that doesn't block and doesn't call back into the warmer."""

PrepareOf = Callable[[DiscoveredProvider, BuildRequest, threading.Event], BuildRequest]
"""The request the warm-up's job builds from, given the provider, the request ``RequestOf`` gave and the job's cancel:
the preparation a normal launch does, which may build wheels and so runs on the job's worker thread, under its
cancel and the builder's time limits, never under the warmer's lock."""

FillOf = Callable[[DiscoveredProvider, BuildRequest], BuildRequest]
"""The request a preflight resolves, given the provider and the request ``RequestOf`` gave: the part of a launch's
preparation that builds, installs and downloads nothing, such as an installed release's placeholder pins given the
wheelhouse's wheels, so the key it resolves is the key of the environment the launch builds."""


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
    """A warm-up start: whether it reused the warm-up that was running, the event set when that one ends, and the
    providers that warm-up covers, which for a reused one may not be the ones this start asked for."""

    reused: bool
    ended: threading.Event
    providers: frozenset[str] = frozenset()


@dataclass(eq=False)
class _Job:
    """One provider's environment job, queued or running: the providers that want it and how many callers hold it.
    ``merged`` is the job it handed its holders to. Only the close sets ``cancel``."""

    request: BuildRequest
    prepare: Callable[[threading.Event], BuildRequest] | None = None
    providers: dict[str, str | None] = field(default_factory=dict)
    """The providers that want the job, each with the launch digest it wants it for, None for any."""
    holders: int = 0
    running: bool = False
    ended: bool = False
    resolved: ResolvedBuild | None = None
    merged: _Job | None = None
    progress: str | None = None
    cancel: threading.Event = field(default_factory=threading.Event)
    built: BuiltEnvironment | None = None
    failure: ProviderFailure | None = None


@dataclass(eq=False)
class _Lease:
    """One caller of ``environment``: its provider's request slot, its caller's cancel, and the job it holds."""

    provider: str
    cancel: threading.Event
    job: _Job | None = None


@dataclass(frozen=True)
class _Outcome:
    """How a provider's last job ended: its key, pinned files, and the folders and root records its build makes when
    known, and its failure."""

    warm_up: WarmState
    key: EnvironmentKey | None
    failure: ProviderFailure | None = None
    files: tuple[PinnedFileRef, ...] = ()
    layout: tuple[str, ...] = ()
    records: tuple[RootRecord, ...] = ()
    launch: str | None = None
    """The launch digest of the provider the job was for, None for a caller that named none."""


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


def _matches(held: str | None, wanted: str | None) -> bool:
    """Whether a job or outcome held for the launch ``held`` is one for a caller that wants ``wanted``: the same
    launch, or any for a caller that names none."""
    return wanted is None or held == wanted


def _final(job: _Job) -> _Job:
    while job.merged is not None:
        job = job.merged
    return job


class EnvironmentWarmer:
    """The background warm-up and the bounded job pool of one server. ``request_of`` gives a runnable provider's
    build request. One lock and its condition guard every field."""

    def __init__(  # noqa: PLR0913 - the builder, the request source and the three bounds, each named
        self,
        builder: EnvironmentBuilder,
        request_of: RequestOf,
        prepare: PrepareOf | None = None,
        *,
        pool_size: int = POOL_SIZE,
        queue_keys: int = QUEUE_KEYS,
        request_queue_length: int = REQUEST_QUEUE_LENGTH,
    ) -> None:
        self._builder = builder
        self._request_of = request_of
        self._prepare = prepare
        self._pool_size = max(1, pool_size)
        self._queue_keys = queue_keys
        self._request_queue_length = request_queue_length
        self._lock = threading.Lock()
        self._changed = threading.Condition(self._lock)
        self._queue: deque[_Job] = deque()
        self._builds: dict[EnvironmentKey, _Job] = {}
        self._by_provider: dict[str, _Job] = {}
        self._outcomes: dict[str, _Outcome] = {}
        self._waiting: dict[str, int] = {}
        self._leases: set[_Lease] = set()
        self._warming: dict[str, str] = {}
        self._warm_launches: dict[str, str] = {}
        self._warm_up: threading.Event | None = None
        self._threads: list[threading.Thread] = []
        self._workers = 0
        self._running = 0
        self._closed = False

    def adopt_bounds(self, *, pool_size: int, queue_keys: int, request_queue_length: int) -> None:
        """Take new bounds, as a host's reload of changed limits gives them (bead bhn-krsec): each admission and
        each worker spawn from now on reads them. A pool made smaller lets its extra workers finish the jobs they
        hold; none is stopped."""
        with self._lock:
            self._pool_size = max(1, pool_size)
            self._queue_keys = queue_keys
            self._request_queue_length = request_queue_length
            self._changed.notify_all()

    # ---- the warm-up

    def start(
        self,
        discovery: Discovery,
        accepted: Callable[[], None] | None = None,
        *,
        ended: Callable[[], None] | None = None,
    ) -> WarmStart:
        """Start warming the missing environments of the runnable providers, and return at once. A warm-up that
        runs is reused, and nothing more starts, ``accepted`` not called: it covers each provider it warms under the
        launch digest ``discovery`` gives it too, and no other. ``accepted`` is called once, under the
        lock and before the warm-up's thread starts, when this start begins a warm-up: it must not block or call
        back into the warmer. The providers the start covers are read under the lock, before the warm-up's thread
        can end and clear them. ``ended`` is called once for a start that reuses none: when the warm-up it began
        ends, after its event is set, or at once when the warmer is closed."""
        wanted = {each.name: launch_digest(each, discovery.settings) for each in discovery.providers}
        with self._lock:
            if self._warm_up is not None:
                running = self._warm_launches
                covered = frozenset(name for name, launch in wanted.items() if running.get(name) == launch)
                return WarmStart(True, self._warm_up, covered)
            event = threading.Event()
            closed = self._closed
            if not closed:
                self._warm_up = event
                self._warm_launches = dict(wanted)
                self._warming = dict(wanted)
                if accepted is not None:
                    accepted()
                self._spawn(
                    self._warm, (discovery.providers, dict(wanted), (event, ended)), "environment-warm-up"
                )
                return WarmStart(False, event, frozenset(wanted))
        event.set()  # closed: nothing starts, and ``ended`` is called outside the lock
        if ended is not None:
            ended()
        return WarmStart(False, event)

    def _warm(
        self,
        providers: tuple[DiscoveredProvider, ...],
        launches: Mapping[str, str],
        ends: tuple[threading.Event, Callable[[], None] | None],
    ) -> None:
        ended, then = ends
        held: list[_Job] = []
        try:
            for index, provider in enumerate(providers):
                with self._lock:
                    if self._closed:
                        self._stop_unasked(providers[index:], launches)
                        break
                    if (job := self._warm_one(provider, launches[provider.name])) is not None:
                        held.append(job)
            with self._lock:
                for job in held:
                    while not _final(job).ended and not self._closed:
                        self._changed.wait()
        finally:
            with self._lock:
                for job in held:
                    self._let_go(job)
                self._warming.clear()
                self._warm_launches = {}
                self._warm_up = None
            ended.set()
            if then is not None:
                then()

    def _stop_unasked(self, providers: tuple[DiscoveredProvider, ...], launches: Mapping[str, str]) -> None:
        """The close came before the warm-up asked for these providers: each reads ``stopped``, as the ones it had
        asked for do, and keeps the key an earlier outcome of its launch knew. The caller holds the lock."""
        for provider in providers:
            launch = launches[provider.name]
            known = self._outcomes.get(provider.name)
            stopped = _Outcome("stopped", None, _closed_failure(), launch=launch)
            self._outcomes[provider.name] = (
                replace(known, warm_up="stopped", failure=stopped.failure)
                if known is not None and known.launch == launch
                else stopped
            )

    def _warm_one(self, provider: DiscoveredProvider, launch: str) -> _Job | None:
        """The job the warm-up holds for one provider's launch, admitted once the build queue has space, or None.
        The caller holds the lock."""
        name = provider.name
        try:
            request = self._request_of(provider)
            if request is None:
                return None
            prepare = self._prepare
            return self._admit(
                request,
                cancel=None,
                prepare=None if prepare is None else lambda cancel: prepare(provider, request, cancel),
                launch=launch,
            )
        except Exception as error:  # one provider's bad request must not end the warm-up of the others
            if not isinstance(error, ProviderFailure):
                log.exception("the environment request of %s failed", name)
                error = EnvironmentBuildFailure(f"the environment request failed: {error}", state="finished")
            self._outcomes[name] = _Outcome(_state_of(error), None, error, launch=launch)
            return None
        finally:
            self._warming.pop(name, None)

    def wait(self, timeout: float) -> bool:
        """True once no warm-up runs, waiting at most ``timeout`` seconds for the one that does. Starts nothing."""
        with self._lock:
            running = self._warm_up
        return True if running is None else running.wait(max(0.0, timeout))

    # ---- the preflight

    def resolve(
        self,
        provider: DiscoveredProvider,
        *,
        cancel: threading.Event | None = None,
        fill: FillOf | None = None,
    ) -> ResolvedBuild | None:
        """The resolved build of ``provider``'s environment, or None for a provider whose kind builds none here.
        It resolves a locked request on the caller's thread, under the builder's time limit, and builds, installs,
        downloads and compiles nothing, so the key is known before the environment exists. ``fill`` gives the
        locked request the lock a launch builds from, when that takes no build. A request with no lock
        is refused: only the pool, under its bound, runs the resolution that would give its key. Raises
        ``ProviderFailure``: the job's ``provider-environment-failed``, which a close also gives."""
        with self._lock:
            if self._closed:
                raise _closed_failure()
        request = self._request_of(provider)
        if request is None:
            return None
        if request.lock is None:
            raise EnvironmentBuildFailure(
                f"{provider.name} has no lock, so its environment key is known only once its build resolves it",
                state="finished",
            )
        if fill is not None:
            request = fill(provider, request)
        return self._builder.resolve(request, cancel=cancel)

    # ---- a lease's wait

    def environment(
        self, request: BuildRequest, *, cancel: threading.Event | None = None, launch: str | None = None
    ) -> BuiltEnvironment:
        """The finished environment of ``request``, waiting for its provider's job of the launch ``launch``, or of
        any launch when it names none. Raises ``ProviderFailure``:
        ``provider-busy`` past a bound, ``request-cancelled`` when ``cancel`` is set, and the job's
        ``provider-environment-failed``, which a close also gives."""
        lease = _Lease(request.provider, cancel or threading.Event())
        with self._lock:
            self._reserve(lease)
        try:
            with self._lock:
                lease.job = self._admit(request, cancel=lease.cancel, launch=launch)
            return self._await(lease.job, lease.cancel)
        finally:
            with self._lock:
                self._retire(lease)

    def _reserve(self, lease: _Lease) -> None:
        """Take a slot in the provider's request queue, or fail at once past its bound. The caller holds the lock."""
        self._sweep()
        name = lease.provider
        waiting = self._waiting.get(name, 0)
        if waiting >= self._request_queue_length:
            raise host_failure(
                PROVIDER_BUSY,
                f"{waiting} requests already wait for the environment build of {name}, its queue is full",
            )
        self._waiting[name] = waiting + 1
        self._leases.add(lease)

    def _sweep(self) -> None:
        """Retire every lease whose caller has cancelled, so its slot and hold are free before an admission or a
        dequeue uses them, though its own wait hasn't woken yet (FR-075). The caller holds the lock."""
        for lease in [lease for lease in self._leases if lease.cancel.is_set()]:
            self._retire(lease)

    def _retire(self, lease: _Lease) -> None:
        """Give back the lease's slot and let go of its job, once. The caller holds the lock."""
        if lease not in self._leases:
            return
        self._leases.discard(lease)
        self._waiting[lease.provider] -= 1
        if lease.job is not None:
            self._let_go(lease.job)

    def _await(self, job: _Job, cancel: threading.Event) -> BuiltEnvironment:
        with self._lock:
            while True:
                if cancel.is_set():
                    raise _cancelled_failure()
                if self._closed:
                    raise _closed_failure()
                job = _final(job)
                if job.ended:
                    break
                self._changed.wait(WAKE_SECONDS)
        if job.failure is not None:
            raise job.failure
        if job.built is None:
            raise EnvironmentBuildFailure("the build ended without an environment", state="finished")
        return job.built

    def _admit(
        self,
        request: BuildRequest,
        *,
        cancel: threading.Event | None,
        prepare: Callable[[threading.Event], BuildRequest] | None = None,
        launch: str | None = None,
    ) -> _Job:
        """Join the provider's job of the launch ``launch`` (any, for None), or queue a new one. A lease, which has
        a ``cancel``, is refused at once past the build queue's bound; the warm-up waits for space. The caller holds
        the lock."""
        name = request.provider
        while True:
            self._sweep()
            if self._closed:
                raise _closed_failure()
            if cancel is not None and cancel.is_set():
                raise _cancelled_failure()
            joined = self._by_provider.get(name)
            if joined is not None and not _matches(joined.providers.get(name), launch):
                joined = None  # a job of another launch of the provider: this caller's is its own
            job = joined or self._queued(request, refuse=cancel is not None, prepare=prepare)
            if job is not None:
                job.providers.setdefault(name, launch)
                job.holders += 1
                self._by_provider[name] = job
                return job
            self._changed.wait()

    def _queued(
        self,
        request: BuildRequest,
        *,
        refuse: bool,
        prepare: Callable[[threading.Event], BuildRequest] | None = None,
    ) -> _Job | None:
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
        job = _Job(request, prepare)
        self._queue.append(job)
        if self._workers < self._pool_size:
            self._workers += 1
            self._spawn(self._work_loop, (), "environment-build")
        self._changed.notify_all()
        return job

    def _let_go(self, job: _Job) -> None:
        """A caller no longer holds ``job``. The last one takes a job that hasn't started out of the queue; a running
        job runs on. The caller holds the lock."""
        job = _final(job)
        job.holders -= 1
        if job.holders > 0 or job.running or job.ended:
            return
        self._queue.remove(job)
        self._settle(
            job, None, EnvironmentBuildFailure("the build was cancelled before it started", state="stopped")
        )

    # ---- the pool

    def _work_loop(self) -> None:
        while True:
            with self._lock:
                self._sweep()
                while not self._queue and not self._closed and not self._surplus():
                    self._changed.wait()
                    self._sweep()
                if self._closed:
                    return
                if self._surplus():  # the pool was made smaller: this worker ends, holding no job
                    self._workers -= 1
                    self._changed.notify_all()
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

    def _surplus(self) -> bool:
        """Whether more workers are up than the pool holds now, as after ``adopt_bounds`` made it smaller. The
        caller holds the lock."""
        return self._workers > self._pool_size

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
            if self._closed:  # the close wins over any outcome; the known key stays, so availability reads on
                built, failure = None, _closed_failure()
            if job.merged is None:
                self._settle(job, built, failure)

    def _resolve_and_build(self, job: _Job) -> BuiltEnvironment | None:
        """Resolve the job's key, then give the folder found or build it. None when another job builds the key."""
        request = job.request
        if job.prepare is not None:
            self._builder.require_supported_python(request, cancel=job.cancel)  # before any lock is prepared
            request = job.prepare(job.cancel)
        resolved = self._builder.resolve(request, cancel=job.cancel, install_python=True)
        with self._lock:
            job.resolved = resolved
        if (found := self._builder.found(resolved)) is not None:
            return found
        with self._lock:
            if job.cancel.is_set():
                raise EnvironmentBuildFailure("the build was cancelled", state="stopped")
            if (owner := self._builds.get(resolved.key)) is not None:
                self._merge(job, owner)
                return None
            self._builds[resolved.key] = job
        return self._builder.build_resolved(
            resolved, progress=lambda line: self._progress(job, line), cancel=job.cancel
        )

    def _merge(self, job: _Job, owner: _Job) -> None:
        """Hand the job's holders and providers to the job that builds its key. The caller holds the lock."""
        owner.holders += job.holders
        for name, launch in job.providers.items():
            owner.providers.setdefault(name, launch)
        for name in job.providers:
            if self._by_provider.get(name) is job:
                self._by_provider[name] = owner
        job.holders = 0
        job.merged = owner
        self._changed.notify_all()

    def _progress(self, job: _Job, line: str) -> None:
        with self._lock:
            job.progress = line

    def _settle(self, job: _Job, built: BuiltEnvironment | None, failure: ProviderFailure | None) -> None:
        """The job ended: its waiters are woken and each provider's outcome kept. The caller holds the lock."""
        job.built, job.failure, job.ended = built, failure, True
        resolved = job.resolved
        if resolved is not None and self._builds.get(resolved.key) is job:
            del self._builds[resolved.key]
        key = None if resolved is None else resolved.key
        files = () if resolved is None else resolved.file_refs()
        layout = () if resolved is None else resolved.layout
        records = () if resolved is None else resolved.records
        for name, launch in job.providers.items():
            if self._by_provider.get(name) is job:
                del self._by_provider[name]
            self._outcomes[name] = _Outcome(_state_of(failure), key, failure, files, layout, records, launch)
        self._changed.notify_all()

    def _spawn(self, target: Callable[..., None], args: tuple[object, ...], name: str) -> None:
        """Start a thread the close waits for, and forget the ended ones. The caller holds the lock."""
        thread = threading.Thread(target=target, args=args, name=name, daemon=True)
        thread.start()
        self._threads = [*(kept for kept in self._threads if kept.is_alive()), thread]

    # ---- what the doctor reads

    def state(self, provider: str, launch: str | None = None) -> EnvironmentState:
        """The environment state of the provider's launch ``launch`` now, or of whatever it has for None: a job or
        an outcome of another launch of it is none of its. Starts nothing; reads only the marker of a known key."""
        with self._lock:
            job = self._by_provider.get(provider)
            if job is not None and _matches(job.providers.get(provider), launch):
                return self._running_state(provider, job)
            if provider in self._warming and _matches(self._warming[provider], launch):
                return EnvironmentState(provider, "running", "unavailable")
            outcome = self._outcomes.get(provider)
        if outcome is None or not _matches(outcome.launch, launch):
            return EnvironmentState(provider, "missing", "unavailable")
        return EnvironmentState(
            provider, outcome.warm_up, self._availability(outcome), None, outcome.failure, outcome.key
        )

    def _running_state(self, provider: str, job: _Job) -> EnvironmentState:
        resolved, waiting = job.resolved, self._waiting.get(provider, 0)
        progress = job.progress if resolved else RESOLVING if job.running else None
        key = None if resolved is None else resolved.key
        return EnvironmentState(provider, "running", "unavailable", progress, key=key, waiting=waiting)

    def _availability(self, outcome: _Outcome) -> Availability | Literal["unavailable"]:
        if outcome.key is None:
            return "unavailable"
        ready = locate_environment(
            outcome.key,
            outcome.files,
            cache=self._builder.cache,
            layout=outcome.layout,
            records=outcome.records,
        ).found
        return "unavailable" if ready is None else ready.availability

    def queued(self) -> tuple[str, ...]:
        """The providers whose jobs are in the build queue, in their order."""
        with self._lock:
            return tuple(job.request.provider for job in self._queue)

    # ---- the server's end

    def close(self, timeout: float = CLOSE_SECONDS) -> tuple[threading.Thread, ...]:
        """Refuse later callers and wake every lease's wait, cancel every job, fail the queued ones, and wait up to
        ``timeout`` for the threads. Gives, and logs, the threads still running at the deadline."""
        with self._lock:
            self._closed = True
            self._changed.notify_all()
            for job in set(self._by_provider.values()):
                job.cancel.set()
            while self._queue:
                self._settle(self._queue.popleft(), None, _closed_failure())
            threads = list(self._threads)
        due = time.monotonic() + timeout
        for thread in threads:
            thread.join(max(0.0, due - time.monotonic()))
        running = tuple(thread for thread in threads if thread.is_alive())
        if running:
            names = ", ".join(thread.name for thread in running)
            log.warning(
                "%d environment threads still run %.1f s after the close: %s", len(running), timeout, names
            )
        return running
