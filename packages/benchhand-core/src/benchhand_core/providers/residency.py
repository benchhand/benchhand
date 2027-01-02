# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Residency: leases, idle shutdown, the restart rule and the report of the providers a call used (FR-026 to FR-028,
FR-064, FR-066; research R7, R8).

A `ManagedProvider` holds one registered provider. A caller takes a `ProviderLease` for the work that needs the
provider, makes its calls through it and releases it. The provider process starts with the first lease.

- A provider that isn't resident is shut down, through `shutdown` and `exit` (`Connection.close`), once no lease is
  held and no request is in flight. The next lease starts it again (A-6). It is closed on a thread of its own, never
  on the reader's, because the handshake needs the reader.
- A resident provider stays up until `ManagedProvider.close()`, the host's end.
- A call reserves its request under the lease's lock, where `release()` marks the lease released: a release that
  races a call either sees the request and leaves the provider up for it, or comes first, and the call is refused
  with nothing sent. A call on a released lease is UNKNOWN.
- One process at a time: a process that is being stopped, after its work ended or after its crash, is reaped before
  the next lease starts a replacement. A lease waits meanwhile, and while another lease starts the process.
- `close()` cancels a start that is under way: `begin_close()` sends SIGKILL to its supervisor through the handle,
  from the moment the supervisor runs, which ends its handshake, and the start closes what it started; a handle
  already reaped sends nothing. A start that is still preparing, before its spawn, is cancelled through the
  `closing` event the starter watches, and spawns nothing. `close()` then reaps that supervisor, waits for the start and for every stop, and
  closes the host's deadline scheduler, which the provider's connections share. One deadline, set by the first
  close, bounds the whole close, the reap and the scheduler's close included. When it returns no provider process
  that it started is left, and no timer thread of its, unless a stop outlived the deadline. There is one close: a
  `close()` that a callback of the caller's runs starts it on a thread of its own, `provider-host-close`, and returns
  at once, since the callback may run on the thread the close would wait for. No close closes the scheduler while a
  start or a stop is under way: a callback's own calls still need its deadlines, so the last stop closes it.
- Restart rule: an exit of a resident provider's process that the host neither asked for nor caused is a crash
  (`Connection.ending`). The requests pending on a crashed process failed with `provider-exited` already; the next
  lease starts it again. The second crash marks it unavailable for the session: every call of a later lease is
  UNKNOWN with `provider.unavailable`, and starts nothing. The group kill the host starts itself, for a request
  that passed its deadline or was cancelled and didn't stop, or for a protocol violation, isn't a crash: the process
  is replaced at the next lease, and nothing is counted. A child that the provider started doesn't count: it is
  inside the provider's group, the group kill of a close or a timeout reaches it, and only the provider's own
  process ends the connection (FR-028).
- A start that fails (a spawn failure, a refused `initialize`) isn't a crash: the lease's calls are UNKNOWN with that
  failure, and the next lease tries again. Smallest fail-closed reading of FR-027, which counts crashes only.

Each call returns a `LeasedCall`, a `PendingCall` whose `uses` holds the `ProviderUse` of the provider it used: its name
and version from the manifest that was registered, never from the `initialize` reply, its code digest when the
provider reported one, and `started`, true on the first call of the lease that started the process (FR-066). A call
that reached no running provider, because it failed to start or is unavailable, reports no use.
"""

from __future__ import annotations

import subprocess
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future
from contextlib import suppress
from dataclasses import dataclass, field
from types import TracebackType
from typing import Any, Protocol

from benchhand_contracts.models.common.runtime_schema import RuntimeReport
from benchhand_contracts.models.jobs.job_schema import ProcessIdentity
from benchhand_contracts.provider_manifest import ProviderManifest

from benchhand_core.providers.calls import HookOutcome, PendingCall, failed, missing_hook, send_hook
from benchhand_core.providers.connection import CRASHED, Connection, HookRequest, ProgressCallback, SlotWatch
from benchhand_core.providers.deadlines import DeadlinePolicy, Deadlines
from benchhand_core.providers.delivery import inside_callback
from benchhand_core.providers.diagnostics import (
    PROVIDER_EXITED,
    PROVIDER_SPAWN_FAILED,
    PROVIDER_UNAVAILABLE,
    ProviderFailure,
    host_failure,
    provider_failure,
)
from benchhand_core.providers.environments.key import LaunchedEnvironment
from benchhand_core.providers.hook_warm import HookReply
from benchhand_core.providers.process import Cancellation

CLOSE_JOIN_SECONDS = (
    30.0  # for a cancelled start and the shutdowns that run in the background when the host closes
)


class Starter(Protocol):
    """Starts the provider's process and negotiates, with the host's deadline scheduler: the ready connection, or
    the start failure as a value. It tells `on_spawn` how to kill the process's group as soon as the supervisor runs,
    before the provider has reported that it started and before the handshake (`start_provider` is one, with the
    manifest, the command and the project root bound)."""

    def __call__(
        self, *, deadlines: Deadlines, on_spawn: Callable[[Cancellation], None]
    ) -> Connection | ProviderFailure: ...


@dataclass(frozen=True)
class ProviderUse:
    """A provider that a call used (FR-066). `name` and `version` are the registered manifest's; `code_digest` is the
    provider's own report, or None; `runtime` is the runtime report the provider's process sent in `initialize`, or
    None (spec 015, FR-033); `started` is whether the provider process started for this call; `environment` is the
    environment the host built and launched that process in, or None when it built none, as for a `system`
    provider. `hook` holds the warm report of the request's result once the host read it (`HookReply`; ADR-0036):
    it takes no part in equality, so a use compares as the provider it names."""

    name: str
    version: str
    code_digest: str | None
    started: bool
    runtime: RuntimeReport | None = None
    environment: LaunchedEnvironment | None = None
    hook: HookReply = field(default_factory=HookReply, compare=False, repr=False)

    @property
    def environment_key(self) -> str | None:
        """The digest of the environment key of the environment the host launched that process in, or None when the
        host launched it in none it built (FR-030): the key of what ran the call, not of a preflight."""
        return None if self.environment is None else self.environment.key.digest


class LeasedCall(PendingCall):
    """A `PendingCall` that also says which providers it used."""

    def __init__(
        self,
        uses: tuple[ProviderUse, ...],
        *,
        future: Future[Any] | None = None,
        outcome: HookOutcome | None = None,
        canceller: Callable[[Future[Any]], bool] | None = None,
    ) -> None:
        super().__init__(future, outcome, canceller)
        self.uses = uses


@dataclass(eq=False)
class _Process:
    """One provider process, and what holds it up."""

    connection: Connection
    leases: int = 0
    in_flight: int = 0
    current: bool = True  # still the provider's process, not retired or closing


@dataclass(eq=False)
class ProviderLease:
    """One provider for one piece of work. `call` makes a request, `release` ends the lease; idempotent."""

    _owner: ManagedProvider | None
    _process: _Process | None
    _failure: ProviderFailure | None
    _started: bool = False
    _released: bool = False
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _ended: Callable[[], None] | None = None

    @property
    def identity(self) -> ProcessIdentity | None:
        """The process identity of the provider this lease holds, or None when it holds none."""
        return None if self._process is None else self._process.connection.identity

    @property
    def failure(self) -> ProviderFailure | None:
        """Why the lease holds no provider, or None when it does."""
        return self._failure

    @property
    def features(self) -> frozenset[str]:
        """The features the held provider negotiated (protocol section 3), the ones its requests go out under; none
        when the lease holds no provider or it hasn't negotiated."""
        if self._process is None:
            return frozenset()
        try:
            return self._process.connection.negotiated.features
        except RuntimeError:
            return frozenset()

    def call(  # noqa: PLR0913 - the request and its keyword-only options, each read by name
        self,
        method: str,
        params: dict[str, Any],
        *,
        progress: ProgressCallback | None = None,
        reply_headroom: float | None = None,
        budget_cap: float | None = None,
        watch: SlotWatch | None = None,
    ) -> LeasedCall:
        """Send the hook `method` (`<kind>/<id>`) with `params`. The call is complete already, UNKNOWN with its
        failure, when the lease was released or holds none, the hook isn't declared or the request is refused
        before it is sent; its `cancel()` also stops a request the provider has, and kills the group when it
        doesn't stop.

        `reply_headroom` is the dispatch seam (FR-019; `Connection.call`): as the request's first byte goes out, the
        host writes the seconds left on its deadline, which started at this call, so a slot wait has taken its
        share, less the headroom and at most `budget_cap`, into it as `input.budget_s`. A request with no more than
        the headroom left isn't sent: the call ends UNKNOWN with `provider-timeout` and its slot goes on. `watch`
        hears the request's wait for a slot (`Connection.call`)."""
        kind, _, hook_id = method.partition("/")
        request = HookRequest(kind, hook_id, params)
        with self._lock:
            refused = self._refusal(kind, hook_id)
            if refused is not None:
                return refused
            owner, process = self._owner, self._process
            assert owner is not None and process is not None
            started, self._started = self._started, False
            owner.request_begins(process)  # under the lease's lock: a release after this sees the request
        return self._send(
            owner,
            process,
            lambda connection, heard: send_hook(
                connection,
                request,
                progress,
                reply_headroom=reply_headroom,
                budget_cap=budget_cap,
                watch=watch,
                heard=heard,
            ),
            started=started,
        )

    def _refusal(self, kind: str, hook_id: str) -> LeasedCall | None:
        """The finished call of a request that isn't sent, or None when it may be. The caller holds the lock."""
        if self._released:
            return LeasedCall((), outcome=failed(_released_failure()))
        if self._process is None or self._owner is None:
            assert self._failure is not None
            return LeasedCall((), outcome=failed(self._failure))
        try:
            declared = (kind, hook_id) in self._process.connection.negotiated.hooks
        except RuntimeError:
            declared = False
        return None if declared else LeasedCall((), outcome=missing_hook(kind, hook_id))

    def held_uses(self) -> tuple[ProviderUse, ...]:
        """The use of the provider this lease holds, as a request sent on it would report it, for a caller whose
        request wasn't sent, as one the provider's features all filter out or a hook it doesn't declare: its
        ``started`` is whether its process started for this lease, unless a sent request reported that already
        (bead bhn-qbxte). A lease released, holding none, or holding one that never negotiated gives none."""
        with self._lock:
            if self._released or self._owner is None or self._process is None:
                return ()
            try:
                use = self._owner.use_of(self._process.connection, started=self._started)
            except RuntimeError:  # never negotiated: nothing ran
                return ()
            self._started = False
            return (use,)

    def cold_start(self) -> ProviderUse | None:
        """The use of the provider this lease holds when its process started for this lease and no sent request has
        reported that yet, or None: the cold-start evidence a caller records before it dispatches, so a call that
        raises later still counts it (bead bhn-78259). Unlike ``held_uses`` it leaves the start to the next request
        sent, whose use still says it started."""
        with self._lock:
            if not self._started or self._released or self._owner is None or self._process is None:
                return None
            try:
                return self._owner.use_of(self._process.connection, started=True)
            except RuntimeError:  # never negotiated: nothing ran
                return None

    @staticmethod
    def _send(
        owner: ManagedProvider,
        process: _Process,
        send: Callable[[Connection, Callable[[dict[str, Any]], None]], Future[HookOutcome]],
        *,
        started: bool,
    ) -> LeasedCall:
        """Send a request whose in-flight slot is reserved, with `send` on the process's connection, which hands
        the validated result to the use's `hook`; the slot is given back once the call is over."""
        connection = process.connection
        use = owner.use_of(connection, started=started)
        try:
            future = send(connection, use.hook.heard)
        except ProviderFailure as failure:
            owner.request_ends(process)
            return LeasedCall((use,), outcome=failed(failure))
        call = LeasedCall((use,), future=future, canceller=connection.cancel)
        call.add_done_callback(lambda: owner.request_ends(process))
        return call

    def on_release(self, ended: Callable[[], None]) -> None:
        """Call ``ended`` once, after the lease's release: the host ends the lease's admission there."""
        self._ended = ended

    def release(self) -> None:
        with self._lock:
            if self._released:
                return
            self._released = True
        try:
            if self._owner is not None and self._process is not None:
                self._owner.lease_ends(self._process)
        finally:
            if self._ended is not None:
                self._ended()

    def __enter__(self) -> ProviderLease:
        return self

    def __exit__(
        self, kind: type[BaseException] | None, error: BaseException | None, traceback: TracebackType | None
    ) -> None:
        self.release()


class ManagedProvider:
    """One registered provider in one session: its process, its leases, its crashes and its deadline scheduler.

    `deadlines` is the scheduler the provider's connections share, passed to the starter. Without one the host makes
    its own, from `policy`, and `close()` closes it once the connections are closed. `closing` is the event the
    starter watches while it prepares a start, such as a download of the environment's files: `begin_close()` sets
    it, so that preparation ends and the start spawns nothing."""

    def __init__(
        self,
        manifest: ProviderManifest,
        start: Starter,
        *,
        deadlines: Deadlines | None = None,
        closing: threading.Event | None = None,
        policy: DeadlinePolicy | None = None,
    ) -> None:
        self._manifest = manifest
        self._start = start
        self._closing = closing or threading.Event()
        self._owns_deadlines = deadlines is None
        self._deadlines = deadlines or Deadlines(policy)
        self._lock = threading.Lock()
        self._changed = threading.Condition(self._lock)  # a start or a stop ended
        self._process: _Process | None = None
        self._starting = False  # a lease is starting the process, outside the lock
        self._spawned: Cancellation | None = (
            None  # the way to kill the start under way, once its supervisor runs
        )
        self._stopping: set[_Process] = (
            set()
        )  # processes being closed in the background, until they are reaped
        self._crashes = 0
        self._unavailable = False
        self._closed = False
        self._scheduler_owed = (
            False  # a close that is over leaves the scheduler's close to the last start or stop
        )
        self._close_due = 0.0  # when the close's deadline falls, once one runs

    @property
    def name(self) -> str:
        return str(self._manifest.name)

    @property
    def closing(self) -> threading.Event:
        """The event `begin_close()` sets, which a starter watches while it prepares a start."""
        return self._closing

    @property
    def leases(self) -> int:
        """How many leases hold the provider's process now; 0 while none is up."""
        with self._lock:
            return 0 if self._process is None else self._process.leases

    @property
    def unavailable(self) -> bool:
        """Whether the provider crashed twice in the session, counting a crash of the held process at once."""
        with self._lock:
            self._count_ended()
            return self._unavailable

    # ---- leases

    def lease(self, start: Starter | None = None) -> ProviderLease:
        """A lease on the provider, starting its process when none is up. Never raises: a lease that can't have the
        provider, because it is unavailable, failed to start or the host is closed, gives UNKNOWN calls. Waits
        while another lease starts the process, and while the last one is being stopped. `start` is this lease's
        own starter, which runs when this lease wins the start, such as one over the bytes its call opened; without
        one the provider's starter runs."""
        with self._lock:
            ready = self._lease_or_turn()
        return ready if ready is not None else self._start_and_adopt(start or self._start)

    def _lease_or_turn(self) -> ProviderLease | None:
        """A lease on the process that is up, or a refusal; None when the caller is to start the process, which is
        then marked as starting. The caller holds the lock."""
        while True:
            refused = self._refusal()
            if refused is not None:
                return ProviderLease(None, None, refused)
            held = self._process
            if held is not None:
                held.leases += 1
                return ProviderLease(self, held, None)
            if not self._starting and not self._stopping:
                self._starting = True
                return None
            self._changed.wait()

    def _refusal(self) -> ProviderFailure | None:
        """Why no lease can have the provider, after the end of the process it held is counted. The caller holds
        the lock."""
        if self._closed:
            return closed_failure(self.name)
        self._count_ended()
        if self._unavailable:
            return provider_failure(
                PROVIDER_UNAVAILABLE,
                f"the provider {self.name} crashed twice in this session and is unavailable",
            )
        return None

    def _count_ended(self) -> None:
        """A held process that ended is dropped and reaped, and counted when it was a crash of a resident
        provider. The caller holds the lock."""
        held = self._process
        ending = held.connection.ending if held is not None else None
        if held is None or ending is None:
            return
        self._stop(held)
        if ending == CRASHED and self._manifest.resident:
            self._crashes += 1
            self._unavailable = self._crashes >= 2  # noqa: PLR2004 - FR-027: the second crash

    def _start_and_adopt(self, start: Starter) -> ProviderLease:
        """Start the process with `start`, as the one lease whose turn it is, and hold it. A start the host's close
        overtook is closed before the turn ends, so the close that waits for the turn finds nothing left running."""
        try:
            started = start(deadlines=self._deadlines, on_spawn=self._on_spawn)
        except (
            Exception
        ) as error:  # the start broke after its spawn, maybe: its group mustn't outlive the turn
            self._kill_spawned()
            started = host_failure(
                PROVIDER_SPAWN_FAILED, f"the provider {self.name} failed to start: {error}"
            )
        except BaseException:
            self._kill_spawned()
            self._turn_ends()
            raise
        if isinstance(started, ProviderFailure):
            self._turn_ends()
            return ProviderLease(None, None, started)
        with self._lock:
            if not self._closed:
                self._process = _Process(started, leases=1)
                self._starting, self._spawned = False, None
                self._changed.notify_all()
                return ProviderLease(self, self._process, None, _started=True)
        try:
            started.close()
        finally:
            self._turn_ends()
        return ProviderLease(None, None, closed_failure(self.name))

    def _kill_spawned(self) -> None:
        """Kill and reap the group of the process the failed start spawned, unless a close claimed that kill."""
        with self._lock:
            spawned, self._spawned = self._spawned, None
        if spawned is not None:
            _kill(spawned, CLOSE_JOIN_SECONDS)

    def _turn_ends(self) -> None:
        with self._lock:
            self._starting, self._spawned = False, None
            self._changed.notify_all()
        self._close_scheduler_when_idle()

    def _on_spawn(self, process: Cancellation) -> None:
        """The start under way spawned `process`, which may not have started yet. When the host closed meanwhile,
        its group is killed now."""
        with self._lock:
            cancelled = self._closed
            if not cancelled:
                self._spawned = process  # for the close to claim
        if cancelled:
            _kill(process, CLOSE_JOIN_SECONDS)

    # ---- what a lease and its calls tell back

    def use_of(self, connection: Connection, *, started: bool) -> ProviderUse:
        return ProviderUse(
            str(self._manifest.name),
            str(self._manifest.version),
            connection.negotiated.code_digest,
            started,
            connection.negotiated.runtime,
            connection.environment,
        )

    def request_begins(self, process: _Process) -> None:
        with self._lock:
            process.in_flight += 1

    def request_ends(self, process: _Process) -> None:
        with self._lock:
            process.in_flight -= 1
            self._shut_down_if_idle(process)

    def lease_ends(self, process: _Process) -> None:
        with self._lock:
            process.leases -= 1
            self._shut_down_if_idle(process)

    def _shut_down_if_idle(self, process: _Process) -> None:
        """A provider that isn't resident goes once no lease is held and no request is in flight (FR-026). A
        resident one stays up: a crash of it is counted at the next lease. The caller holds the lock."""
        if self._manifest.resident:
            return
        if process.current and process.leases == 0 and process.in_flight == 0:
            self._stop(process)

    # ---- stopping and closing

    def _stop(self, process: _Process) -> None:
        """Take `process` out of service and close it on a thread of its own. It counts as stopping, which holds
        off the next start and the host's close, until it is reaped. The caller holds the lock."""
        process.current = False
        if self._process is process:
            self._process = None
        self._stopping.add(process)
        threading.Thread(target=self._reap, args=(process,), name="provider-stop", daemon=True).start()

    def _reap(self, process: _Process) -> None:
        try:
            process.connection.close()
        finally:
            with self._lock:
                self._stopping.discard(process)
                self._changed.notify_all()
            self._close_scheduler_when_idle()

    def begin_close(self) -> bool:
        """Mark the provider closing, the first step of the close: later leases are refused, the supervisor of a
        start under way is sent SIGKILL through its handle, which does nothing once it is reaped, a start still preparing
        is cancelled through `closing`, and the process
        that is up is stopped on a thread of its own. Joins nothing. Idempotent: the first call sets the close's
        deadline, and says so."""
        with self._lock:
            if self._closed:
                return False
            self._closed = True
            self._closing.set()  # a start still preparing ends and spawns nothing
            self._close_due = time.monotonic() + CLOSE_JOIN_SECONDS
            if self._spawned is not None:
                self._spawned.signal_kill()
            if self._process is not None:
                self._stop(self._process)
            self._scheduler_owed = self._owns_deadlines
        return True

    def adopt_policy(self, policy: DeadlinePolicy) -> None:
        """Take ``policy`` as the deadline policy of the provider's scheduler: each call from now on reads its
        deadline from it, and a process started from now on its initialize and shutdown timers and queue length."""
        self._deadlines.policy = policy

    def close(self) -> None:
        """The host closes: the provider is shut down whether resident or not (`begin_close`). Then it reaps the
        supervisor of a start under way, waits for that start to end and for every process being stopped, within
        the deadline the first close set, and closes the deadline scheduler. Inside a callback of the caller's it
        does all that on a thread of its own and returns at once, once per provider: a later one there returns at
        once too, since the first close is under way. Idempotent."""
        first = self.begin_close()
        if inside_callback() and (not first or hand_off_close(self._finish_close)):
            return
        self._finish_close()

    def _finish_close(self) -> None:
        """What a close does after `begin_close`: reap, wait, and close the scheduler, within the close's deadline."""
        with self._lock:
            due, spawned = self._close_due, self._spawned
        if spawned is not None:
            _kill(spawned, max(0.0, due - time.monotonic()))  # reaps the supervisor begin_close signalled
        with self._lock:
            self._changed.wait_for(lambda: not self._starting, max(0.0, due - time.monotonic()))
            self._changed.wait_for(lambda: not self._stopping, max(0.0, due - time.monotonic()))
            idle = self._owns_deadlines and not self._starting and not self._stopping
        if idle:  # the last stop may be closing it on its own thread: this close waits for that too
            self._deadlines.close(max(0.0, due - time.monotonic()))

    def _close_scheduler_when_idle(self) -> None:
        """Close the scheduler a close left owing, once no start is under way and no process is being stopped: a
        stop that outlives the close, by a callback that waits on a call, still needs its deadlines. The close waits
        for the scheduler's thread only for what is left of the close's deadline."""
        with self._lock:
            idle = self._scheduler_owed and not self._starting and not self._stopping
            if idle:
                self._scheduler_owed = False
            due = self._close_due
        if idle:
            self._deadlines.close(max(0.0, due - time.monotonic()))


def hand_off_close(close: Callable[[], None]) -> bool:
    """Start `close` on a plain thread of its own, `provider-host-close`, and say whether it started: a close that
    a callback of the caller's runs would wait for the thread it runs on. The caller has recorded the close, so no
    second one is handed off."""
    try:
        threading.Thread(target=close, name="provider-host-close", daemon=True).start()
    except RuntimeError:
        return False  # no thread: the close runs here, bounded by its deadline
    return True


def _kill(process: Cancellation, seconds: float) -> None:
    """Kill the group of a process whose start is cancelled, within `seconds`; one that outlives its kill is the
    supervisor's."""
    with suppress(subprocess.TimeoutExpired, OSError):
        process.kill(seconds)


def closed_failure(name: str) -> ProviderFailure:
    return host_failure(PROVIDER_EXITED, f"the host closed the provider {name}")


def _released_failure() -> ProviderFailure:
    return host_failure(
        PROVIDER_EXITED, "the provider lease was released: take a new lease for the next call"
    )
