# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""One provider process from `initialize` to its end: framing, negotiation and request ids (FR-003, FR-005 to FR-010).

`Connection` reads the provider's standard output on a thread of its own, frame by frame, with the runtime's
`framing` and the limits of protocol section 1: 1 MiB before `initialize` completes, then the negotiated
`maxMessageBytes`. A framing error, an unparsable body, a message past the transport limits of section 1 (read
or not), a message that can't be attributed to a request and breaks the schema, and any byte outside a frame
are fatal: the host kills the provider's process group and fails every pending request with
`provider-protocol-violation` (FR-003). An output that ends inside a frame is one too; the host first waits a
moment for the process to end, and when it has, the kill only cleans up and the end is the provider's own, a
crash (FR-027). Every message's envelope is validated before it is routed or ignored. A
message of a known request that breaks the schema fails that request alone, with the schema path (FR-009). Two
messages are ignored once their envelope validates: a response to an id nobody waits for (FR-010), and a
notification of a method the schema doesn't name (protocol section 5).

The reader dispatches on the message kind through a table of handlers. It starts once `initialize` is written,
so nothing it answers can go out first (FR-005). `start()` runs the handshake and returns when `initialize` and `initialized` have completed; `call()` refuses before that, and refuses a hook the
provider didn't declare before anything is sent (FR-005, FR-008). The `initialize` timer bounds the whole handshake,
its writes included: when it runs out first the group is killed, which also ends a write that blocks on a provider
that stopped reading.

A hook request holds one of the provider's `maxInFlight` slots (at most 16) from the moment it is sent until its
answer. A request that finds none waits in a queue of `providers.request_queue_length`; one that would wait past
it fails at once with `provider-busy`, and a waiter whose caller cancels its future leaves the queue at once, with
nothing sent (FR-010, FR-075; `admission.py`). A freed slot goes to the next waiter, which joins the handoffs: one
sender thread at a time sends them in the order they queued, so the reader never blocks on a write. The sender
completes no future: before a handoff that failed is settled, its slot goes on and another thread takes over
the handoffs. A handoff whose deadline passes or whose caller cancels retires at once, without waiting for the
ones before it. Ids are assigned under the write lock, when a request is encoded
and written, so they reach the wire in increasing order and a waiter that is cancelled or refused uses none. A
request's params are copied when it is called, so a caller that changes them later changes nothing that is sent.
`$/progress` goes to the callback of the request's caller, on a delivery thread of its own with a bounded queue
(`delivery.py`), never on the reader's, so a slow callback can't hold off the replies behind it. `$/log` goes to
the host log and, when the client set a logging level, to the MCP sink (FR-011, FR-012). Every path of a request is absolute and each
live request has its own `outDir` (FR-013).

Each pending request's future has one owner, the path that takes it out of the table of pending requests: the
reader for its answer, the connection's end, or a write that failed. A future is completed only through a guarded
set, so a path that comes second never raises and the end always fails every request that is left.

A request is registered as the first bytes of its frame go out: that write doesn't block, and it runs under the
state lock that close takes to begin. So a hook request is on the wire before close begins, or it is refused with
nothing sent. The rest of the frame is written outside that lock and may block.

`close()` follows protocol section 2: `shutdown` with a reply timer, `exit`, and a kill of the group when the
provider is still there 2 s later (FR-022). Close stops hook admission and hook transmission at once, and a second
`close()` waits for the first. `shutdown` takes a `maxInFlight` slot: with every slot taken the host waits for one
within the shutdown timer, and goes straight to `exit` and the kill rule only when none frees. One thread of its
own writes `shutdown`, then `exit`, so `exit` never overtakes it; the closing thread only waits, so a write that
blocks on a provider that stopped reading never holds off the kill (FR-075). Close completes no future while it
holds its lock: a callback of one may call `close()` again.

A hook request has a deadline (`deadlines.py`; FR-019). It starts when `call()` is made, which is once the
provider's environment is ready, and before the request waits for a slot, so the wait counts against it. When it
passes before the request is sent, the request fails with `provider-timeout` and nothing is sent. Every wait before
the first byte, for a slot, for the write lock or for room in the pipe, ends with the deadline, and the first byte
goes out only while the deadline, read off the clock, is still ahead. A caller's `reply_headroom` is the dispatch
seam (FR-019): the host, under the write lock just before the first byte, reads the seconds left on the deadline and
writes them, less the headroom and at most `budget_cap`, into the request as `input.budget_s` (spec 016). Once less
than the headroom is left, the request fails with `provider-timeout` and nothing is sent, as at its deadline; no
caller code runs on the way. After it was sent, the host
sends `$/cancelRequest` and waits the cancel grace of 5 s; a reply that comes meanwhile, a result or an error, ends the
request. Without one, the host kills the provider's group and fails the request with its own outcome:
`provider-timeout`, or `request-cancelled` for `cancel()`. Every other request in flight on the provider fails
with `provider-exited` (FR-020, FR-021, FR-023; critique C2). Each of those outcomes is published after the kill, on
a thread of its own, so a callback of one future that waits for another can't hold that one back. A request whose
write was still under way when the kill broke the pipe ends with its own outcome too, not with the broken pipe.
The timer thread only fires; the cancel's write and the kill each run on a thread of their own, and the kill needs
neither the write lock nor the reader, so a blocked write or a slow progress callback can't hold it off (security
review S6).

Provider-supplied text is cut at the byte limit of its sink before it gets there and is otherwise shown as
written (`sinks.py`; FR-073): `$/log` text, `$/progress` messages and a provider's error message here, and the
stderr tail of a failure, which the host log holds as a record with its byte count.
"""

from __future__ import annotations

import dataclasses
import os
import subprocess
import threading
import time
from collections import deque
from collections.abc import Callable
from concurrent.futures import Future
from concurrent.futures import TimeoutError as FutureTimeout
from contextlib import suppress
from pathlib import Path
from typing import IO, Any

from benchhand_contracts.models.jobs.job_schema import ProcessIdentity
from benchhand_contracts.provider_manifest import ProviderManifest
from benchhand_provider import contract, framing

from benchhand_core.providers import connection_reader, connection_requests, negotiation, wire
from benchhand_core.providers.admission import Admission, out_dir_key
from benchhand_core.providers.connection_waiters import (  # noqa: F401 - re-exported after the split
    BUDGET_FIELD,
    CRASHED,
    DROPPED_NAME_BYTES,
    DROPPED_NAMES,
    ENDED_BY_HOST,
    EXIT_OBSERVE_SECONDS,
    HOST_VERSION,
    LOG_LEVELS,
    MCP_LEVELS,
    READER_JOIN_SECONDS,
    STDERR_SETTLE_SECONDS,
    WRITABLE_POLL_SECONDS,
    HookRequest,
    McpLogSink,
    ProgressCallback,
    SlotWatch,
    _budgeted,
    _checked_budget_ask,
    _closed_failure,
    _each_on_its_own_thread,
    _fail,
    _fail_unsent,
    _handshake_timeout,
    _headroom_timeout,
    _in_turn,
    _log_ignored,
    _message_maker,
    _no_kind,
    _Pending,
    _remade,
    _started,
    _timeout_of,
    _wait_writable,
    _Waiter,
    log,
    message_kind,
    provider_error_failure,
    snapshot_params,
    watch_event,
)
from benchhand_core.providers.deadlines import EXIT_SECONDS, Deadlines, Timer
from benchhand_core.providers.delivery import Delivery, run_callback
from benchhand_core.providers.diagnostics import (
    HOOK_MISSING,
    ProviderFailure,
    provider_failure,
    qualified_hook,
)
from benchhand_core.providers.environments.freecad import FreeCADInterpreter
from benchhand_core.providers.environments.key import LaunchedEnvironment
from benchhand_core.providers.process import ProviderProcess


def _write_all(
    stream: IO[bytes], data: bytes, start: Callable[[memoryview], memoryview] | None = None
) -> None:
    """Write `data` whole. `start`, when given, writes its first bytes, of a frame it may make again, and gives
    what is left to write."""
    view = memoryview(data)
    if start is not None:
        view = start(view)
    while view:
        written = stream.write(view)
        view = view[written:]


def _write_nonblocking(stream: IO[bytes], view: memoryview) -> int:
    """Write what the pipe takes now, without waiting: how many bytes, 0 when it is full."""
    descriptor = stream.fileno()
    os.set_blocking(descriptor, False)
    try:
        return stream.write(view) or 0
    finally:
        os.set_blocking(descriptor, True)


class Connection:
    """A provider process that has been told nothing yet. `start()` negotiates; `call()` sends hook requests."""

    # A method bound as `name = module.name` is defined in connection_requests or connection_reader with `self`
    # typed Connection: the class keeps every method under its name, so callers and patches see one class.

    def __init__(  # noqa: PLR0913 - the host's own inputs to one connection, each keyword-only
        self,
        process: ProviderProcess,
        manifest: ProviderManifest,
        *,
        project_root: Path,
        initialize_seconds: float | None = None,
        mcp_log: McpLogSink | None = None,
        deadlines: Deadlines | None = None,
        selection: FreeCADInterpreter | None = None,
        environment: LaunchedEnvironment | None = None,
        shutdown_seconds: float | None = None,
        queue_length: int | None = None,
    ) -> None:
        self._process = process
        self._manifest = manifest
        self._selection = selection
        self._environment = environment
        self._project_root = project_root
        self._initialize_seconds = initialize_seconds
        self._owns_deadlines = deadlines is None  # one of its own, closed at the end of close()
        self._deadlines = deadlines or Deadlines()
        self._live: dict[Future[Any], _Waiter] = {}  # the hook requests that have a deadline running
        self._lock = threading.Lock()
        self._slot_freed = threading.Condition(self._lock)  # a slot freed, or the connection ended
        self._write_lock = threading.Lock()  # held from a request's id to the end of its write
        # A frame's first bytes went out and the rest never will. Read and set under the write lock.
        self._cut_short = False
        self._close_lock = threading.Lock()  # one close at a time: a second waits for the first
        self._handoffs: deque[_Waiter] = deque()  # given a slot and not yet sent, in the order they queued
        self._sending = False  # a sender thread drains the handoffs
        self._in_hand: _Waiter | None = None  # the handoff the sender is sending, until it is registered
        self._next_id = 1
        self._closed = False
        self._admission: Admission[_Waiter] | None = None
        policy = self._deadlines.policy
        # FR-022, FR-075: the deadline policy's timer and queue length, unless the caller gives its own
        self._shutdown_seconds = float(policy.shutdown_s) if shutdown_seconds is None else shutdown_seconds
        self._queue_length = policy.request_queue_length if queue_length is None else queue_length
        self._out_dirs: set[str | None] = (
            set()
        )  # the outDirs of the live requests; None is the one the schema refuses
        self._mcp_log = mcp_log
        self._progress = Delivery("progress callback")
        self._client_log_level: str | None = None
        self._pending: dict[int, _Pending] = {}
        self._terminal: ProviderFailure | None = None
        self._host_killed = False  # the host killed the group: a deadline, a cancel or a protocol violation
        self._kill_settled = threading.Event()  # no host kill is under way: one that is may find it too late
        self._kill_settled.set()
        self._closing = False
        self._ready = False
        self._overdue = False  # the `initialize` timer ran out before the handshake completed
        self._limit = framing.PRE_INITIALIZE_LIMIT
        self._negotiated: negotiation.Negotiated | None = None
        self._dropped: set[str] = set()
        self._dropped_full = False
        self._handlers: dict[str, Callable[[Any, bytes], None]] = {
            "request": self._on_request,
            "notification": self._on_notification,
            "response": self._on_response,
            "error": self._on_error,
        }
        self._reader = threading.Thread(target=self._read_loop, name="provider-reader", daemon=True)

    @property
    def identity(self) -> ProcessIdentity:
        """The provider supervisor's process identity."""
        return self._process.identity

    @property
    def selection(self) -> FreeCADInterpreter | None:
        """The FreeCAD selection this process was started under, or None. Whether the process is a FreeCAD one is
        `environment_kind`'s to say: a `freecad` process without a selection is unlisted (FR-077)."""
        return self._selection

    @property
    def environment(self) -> LaunchedEnvironment | None:
        """The environment the host built and launched this process in, or None when it built none, as for a
        `system` provider."""
        return self._environment

    @property
    def environment_kind(self) -> str:
        """The `environment.kind` of the provider's manifest: `uv`, `freecad` or `system`."""
        return self._manifest.environment.kind

    @property
    def negotiated(self) -> negotiation.Negotiated:
        """What `start()` negotiated. Raises RuntimeError before it."""
        if self._negotiated is None:
            raise RuntimeError("the connection has not completed initialize")
        return self._negotiated

    @property
    def ending(self) -> str | None:
        """How the provider's process ended: None while it is up, `ENDED_BY_HOST` when the host ended it and
        `CRASHED` when it ended on its own (FR-027, FR-028). The host ends it with `close()`, and with a group kill
        it starts itself: for a request that passed its deadline or was cancelled and didn't stop, or for a
        protocol violation. Only an exit the host neither asked for nor caused is a crash. A child of the provider
        that ends doesn't count."""
        with self._lock:
            known = self._known_ending()
        # accepted gap (P3): a helper slow enough to outlast this wait loses the crash count of an exit that was its own
        if known == ENDED_BY_HOST and self._kill_settled.wait(EXIT_OBSERVE_SECONDS):
            with self._lock:  # the supervisor may have found that the provider had ended before the kill
                known = self._known_ending()
        if known is not None:
            return known
        if not self._exited():
            return None
        with self._lock:  # a kill the host started sets its flag before the signal, so it is seen here
            return self._known_ending() or CRASHED

    def _exited(self) -> bool:
        """Whether the provider itself has ended, without waiting. Its helpers may still be ending: the group's
        cleanup is not the provider's exit."""
        return self._process.command_exited(0)

    def _known_ending(self) -> str | None:
        """The ending the connection's state tells already, without asking the process. The caller holds the
        lock."""
        if self._closing or self._host_killed:
            return ENDED_BY_HOST
        return CRASHED if self._terminal is not None else None

    # ---- the handshake and the calls

    def start(self) -> negotiation.Negotiated:
        """`initialize`, its reply checked against the host's offer and the manifest, then `initialized`. Raises the
        `ProviderFailure` that stops the load; the provider is stopped then (FR-005 to FR-007). The reader starts
        only once `initialize` is written, so no answer of the host's to a provider that writes first can precede
        it. The `initialize` timer bounds the whole handshake, the writes too: a provider that stops reading
        mid-handshake blocks a write, and when the timer runs out its group is killed, which ends the write."""
        overdue: Timer | None = None
        try:
            seconds = self._initialize_seconds
            if seconds is None:
                seconds = self._deadlines.policy.initialize_seconds()
            overdue = self._deadlines.schedule(seconds, self._handshake_overdue)
            negotiated = self._handshake(seconds)
        except FutureTimeout:
            raise self._stop(_handshake_timeout()) from None
        except ProviderFailure as failure:
            raise self._stop(failure) from None
        finally:
            if overdue is not None:
                overdue.cancel()
        return negotiated

    _handshake = connection_requests._handshake
    _handshake_overdue = connection_requests._handshake_overdue

    def call(  # noqa: PLR0913 - the request and its keyword-only options, each read by name
        self,
        request: HookRequest,
        *,
        progress: ProgressCallback | None = None,
        on_result: Callable[[Any], Any] | None = None,
        reply_headroom: float | None = None,
        budget_cap: float | None = None,
        watch: SlotWatch | None = None,
        stopped: Callable[[], bool] | None = None,
    ) -> Future[Any]:
        """Send a hook request and return its future: the validated result, or a `ProviderFailure`. Raises one,
        before anything is sent, when the connection isn't ready or has ended, the provider didn't declare the
        hook, a path isn't absolute or another live request has the `outDir` (FR-005, FR-008, FR-013), the params
        break the schema (FR-009), or the provider's queue is full (`provider-busy`, FR-075).

        With every slot taken the request waits, and the future is its handle: cancelling it while it waits takes
        it out of the queue with nothing sent. `progress` gets each `$/progress` of the request, in order, on the
        connection's delivery thread, never the reader's; one may come after the future completes (FR-011).
        `on_result` turns the validated result into what the future holds, on the reader's thread as the reply
        arrives, so it sees the provider's files as they were when it answered (FR-015); a `ProviderFailure` it
        raises fails the request. A reply accepted during the cancel grace goes through it too.

        `reply_headroom` is the dispatch seam (FR-019), in seconds, above 0, with the params' `input` an object.
        Once the request holds the write lock, just before its first byte, the host reads the seconds left on the
        deadline, which started at this call, and sends the send budget, those seconds less the headroom and at
        most `budget_cap`, as `input.budget_s`. A request with no more than the headroom left is sent at no point:
        it fails with `provider-timeout` and gives its slot on, whether it waits for a slot, for the write lock or
        for room in the pipe. No caller code runs as the request is sent, apart from its `watch`'s `sent()`.

        `watch`, when given, hears `queued()` when the request finds no free slot and waits for one, `admitted()`
        once a request that waited took a slot, and `sent()` as the first bytes of any request go out, under the
        lock that registers it, so before its reply can be read. A request that never gets a slot, as one stopped or
        displaced in the queue, hears no `admitted()`, and one that ends unsent, as one whose deadline passed
        between its slot and its first byte, hears no `sent()`. The caller tells the wait from the run by them (bead
        bhn-1zdp5); the wait still counts against the deadline (FR-019).

        `stopped`, when given, is the caller's stop flag, read under the state lock each time the request could go
        out, up to its first byte: once it reads true the request is sent at no point and ends with
        `request-cancelled`, so a request that waited for a slot behind one its caller stopped isn't sent as that slot
        frees. It must return at once and raise nothing."""
        if not self._ready:
            raise RuntimeError("no hook request before initialize and initialized have completed")
        if (request.kind, request.hook_id) not in self.negotiated.hooks:
            name = qualified_hook(self._manifest.name, request.kind, request.hook_id)
            raise provider_failure(HOOK_MISSING, f"the provider didn't declare the hook {name}")
        name = qualified_hook(self._manifest.name, request.kind, request.hook_id)
        seconds = self._deadlines.policy.hook_seconds(
            self._manifest.name, request.kind, request.hook_id, self._manifest.timeouts
        )
        params = snapshot_params(request.params)
        reply_headroom, budget_cap = _checked_budget_ask(params, reply_headroom, budget_cap)
        waiter = _Waiter(
            dataclasses.replace(request, params=params),
            Future(),
            out_dir_key(params),
            progress,
            name,
            seconds,
            on_result=on_result,
            headroom=reply_headroom,
            cap=budget_cap,
            watch=watch,
            stopped=stopped,
        )
        waiter.due = self._deadlines.now() + seconds  # before the wait for a slot, which counts against it
        waiter.queued_at = time.monotonic()
        waiter.future.add_done_callback(
            lambda _done: connection_requests.measured(self._manifest.name, waiter)
        )
        admitted = self._admit(waiter)
        self._arm(waiter)
        if admitted:
            self._send_admitted(waiter)
        else:
            watch_event(watch, "queued")
            self._check_queued(waiter)
            waiter.future.add_done_callback(lambda done: self._withdraw(waiter, done))
        return waiter.future

    def cancel(self, future: Future[Any]) -> bool:
        """Cancel the request `call()` returned `future` for. One that waits for a slot leaves the queue with
        nothing sent, and its future is cancelled. One that was sent gets `$/cancelRequest`, and the host waits
        the cancel grace for the provider to stop: a provider that answers `request-cancelled` ends the request
        so, and a reply that comes meanwhile ends it with that reply. Without an answer the group is killed
        and the request ends with `request-cancelled` too, and every other request in flight fails with
        `provider-exited` (FR-020, FR-021, FR-023, FR-049). Returns at once, and False when the request is over."""
        if future.cancel():
            return True
        with self._lock:
            waiter = self._live.get(future)
        if waiter is None:
            return False
        outcome = provider_failure("request-cancelled", "the request was cancelled by its caller")
        self._in_background(lambda: self._stop_request(waiter, outcome))
        return True

    def set_client_log_level(self, level: str | None) -> None:
        """The level the MCP client asked logging at, or None for none. `$/log` goes to the MCP sink only with a
        level, and only from that level up (FR-012). Raises ValueError for a level MCP doesn't know."""
        if level is not None and level not in MCP_LEVELS:
            raise ValueError(f"unknown logging level {level!r}")
        self._client_log_level = level

    def close(self) -> None:
        """Stop the provider and fail what is pending with `provider-exited`. Idempotent, and a second call waits
        for the first. A provider that is up gets protocol section 2: `shutdown` with a reply timer once a
        `maxInFlight` slot is free, then `exit`, and its group is killed when it is still there 2 s later
        (FR-022). From the first call on no hook request is admitted or sent, and the requests that wait for a
        slot, or hold one and weren't sent, fail at once, with nothing sent. The timers run whether or not a write
        to the provider blocks.

        No future is completed under the close lock, so a callback of one may call `close()` again: from the
        waiters that fail at once it runs the handshake itself, and later it returns at once."""
        closed = _closed_failure()
        unsent, held = self._begin_close(closed)
        if held is not None:
            _fail(held.future, closed)
        _fail_unsent(unsent, closed)
        owed: list[Callable[[], None]] = []
        try:
            with self._close_lock:
                if self._closed:
                    return
                try:
                    self._close_now(closed, owed)
                finally:
                    self._closed = True
                    if self._owns_deadlines:
                        self._deadlines.close()
        finally:
            for settle in owed:
                settle()

    def _close_now(self, closed: ProviderFailure, owed: list[Callable[[], None]]) -> None:
        """The handshake and the end. The failures of the requests that are left go to `owed`, for the caller
        to settle once it holds no lock."""
        with self._lock:
            graceful = self._ready and self._terminal is None
        if graceful:
            self._shutdown()
        _, settles = self._end_owing(closed, kill=False, settle=False)
        owed.extend(settles)
        self._process.close()
        if self._reader.is_alive() and threading.current_thread() is not self._reader:
            self._reader.join(READER_JOIN_SECONDS)

    def _begin_close(self, closed: ProviderFailure) -> tuple[list[_Waiter], _Waiter | None]:
        """The close transition, in one step under the lock that also gates the first bytes of every request: no
        hook is admitted or sent from here. The waiters that leave the queue and the handoffs that weren't sent,
        then the one the sender holds unsent, for the caller to fail."""
        with self._lock:
            self._closing = True
            waiting = self._drain_waiters()
            handed, held = self._take_handoffs(closed)
            return handed + waiting, held

    def _shutdown(self) -> None:
        """`shutdown` once a slot is free, its reply awaited for what is left of the timer, then `exit`, then the
        process awaited for 2 s before the group is killed. With no slot free for the whole timer, `shutdown`
        would be one request too many: the host goes straight to `exit`. One thread writes both messages in turn,
        so `exit` can't overtake `shutdown`; this thread only waits, so a write that blocks can't hold off the
        kill."""
        deadline = time.monotonic() + self._shutdown_seconds
        reply: Future[Any] | None = Future() if self._wait_for_slot() else None
        exit_due = threading.Event()
        self._in_background(lambda: self._send_closing(reply, exit_due))
        try:
            if reply is None:
                log.info(
                    "no maxInFlight slot of the provider freed within the shutdown timer: exit without shutdown"
                )
            else:
                with suppress(ProviderFailure, FutureTimeout):
                    reply.result(timeout=max(0.0, deadline - time.monotonic()))
        finally:
            exit_due.set()
        try:
            self._process.wait(EXIT_SECONDS)
        except subprocess.TimeoutExpired:
            log.warning("the provider is still up %s s after exit: its group is killed", EXIT_SECONDS)
            self._process.kill()

    def _wait_for_slot(self) -> bool:
        """Wait up to the shutdown timer for a free slot: no hook takes one once close has begun, so it stays
        free. Whether there is one on a connection that hasn't ended."""
        with self._slot_freed:
            admission = self._admission
            assert admission is not None  # set by initialize, which a graceful close follows
            self._slot_freed.wait_for(
                lambda: admission.free or self._terminal is not None, self._shutdown_seconds
            )
            return admission.free and self._terminal is None

    def _send_closing(self, reply: Future[Any] | None, exit_due: threading.Event) -> None:
        """The writer of close: `shutdown` when it has a slot, then `exit` once its reply came or the timer ran
        out. A failure to send either is the connection's end, which reports it."""
        if reply is not None:
            with suppress(ProviderFailure):
                self._transmit(_message_maker("shutdown", None), _Pending("shutdown", reply))
        exit_due.wait()
        self._notify("exit")

    @staticmethod
    def _in_background(work: Callable[[], None]) -> None:
        def run() -> None:
            with suppress(ProviderFailure):  # the connection's end reports it
                work()

        threading.Thread(target=run, name="provider-close", daemon=True).start()

    # ---- admission

    _admit = connection_requests._admit
    _check_queued = connection_requests._check_queued
    _arm = connection_requests._arm
    _disarm = connection_requests._disarm
    _deadline_passed = connection_requests._deadline_passed
    _cutoff_passed = connection_requests._cutoff_passed
    _stopped = connection_requests._stopped
    _stop_request = connection_requests._stop_request
    _cancel_in_flight = connection_requests._cancel_in_flight
    _grace_over = connection_requests._grace_over
    _stderr_tail = connection_reader._stderr_tail
    _log_stderr_tail = connection_reader._log_stderr_tail

    def _withdraw(self, waiter: _Waiter, done: Future[Any] | None) -> None:
        """A waiter leaves the queue, or the handoffs with its slot given on: its caller cancelled it (`done` is
        its cancelled future), or it was judged unfit. Nothing was sent for it."""
        if done is not None and not done.cancelled():
            return
        with self._lock:
            _, launch = self._unqueue(waiter)
        if launch:
            self._launch_sender()

    _unqueue = connection_requests._unqueue
    _release = connection_requests._release
    _free_slot = connection_requests._free_slot
    _launch_sender = connection_requests._launch_sender
    _run_sender = connection_requests._run_sender
    _next_handoff = connection_requests._next_handoff
    _pass_sending_on = connection_requests._pass_sending_on
    _send_admitted = connection_requests._send_admitted
    _drain_waiters = connection_requests._drain_waiters
    _take_handoffs = connection_requests._take_handoffs

    # ---- sending

    def _request_message(self, request_id: int, waiter: _Waiter, left: float) -> dict[str, Any]:
        """The request's message, with the send budget of `left` seconds when it has a reply headroom."""
        method = contract.hook_method(waiter.request.kind, waiter.request.hook_id)
        return {"jsonrpc": "2.0", "id": request_id, "method": method, "params": _budgeted(waiter, left)}

    _seconds_left = connection_requests._seconds_left
    _send_request = connection_requests._send_request

    def _send(self, method: str, params: Any, on_result: Callable[[Any], Any] | None = None) -> Future[Any]:
        entry = _Pending(method, Future(), on_result)
        self._transmit(_message_maker(method, params), entry)
        return entry.future

    _transmit = connection_requests._transmit
    _write_request = connection_requests._write_request
    _refuse_after_cut = connection_requests._refuse_after_cut
    _give_up_unexpected = connection_requests._give_up_unexpected
    _take_write_lock = connection_requests._take_write_lock
    _fresh_frame = connection_requests._fresh_frame

    def _start_frame(
        self, view: memoryview, request_id: int, entry: _Pending, make: Callable[[int], dict[str, Any]]
    ) -> memoryview:
        """The first bytes of a request's frame, written without blocking under the state lock, and the request
        registered in the same step. Close begins under that lock too, so a hook is on the wire before close
        begins or refused with nothing sent. While the pipe is full it waits, without the lock, and checks again,
        with a send budget made again (see `_fresh_frame`). What is left of the frame to write. Raises when the
        connection ended, or for a hook once close began."""
        stream = self._process.stdin
        while True:
            view = self._fresh_frame(view, request_id, entry, make)
            with self._lock:
                if self._terminal is not None:
                    raise self._terminal
                if entry.hook and self._closing:
                    raise _closed_failure()
                stop = self._stopped(entry.waiter) if entry.waiter is not None else None
                if stop is not None:
                    raise stop  # its deadline passed or its caller cancelled: nothing is sent
                tried_at = time.monotonic()
                written = _write_nonblocking(stream, view)
                if written:
                    entry.request_id = request_id
                    self._pending[request_id] = entry
                    if entry.waiter is not None:
                        entry.waiter.pending = entry
                        # on the wire, and told before its reply can be read: it is registered under this lock
                        entry.waiter.went_out(tried_at)
                    self._next_id = request_id + 1
                    return view[written:]
            _wait_writable(stream, WRITABLE_POLL_SECONDS)

    _give_up = connection_requests._give_up

    def _notify(self, method: str) -> None:
        self._write("Notification", {"jsonrpc": "2.0", "method": method}, None)

    def _answer(self, message: dict[str, Any], envelope: str) -> None:
        """Answer the provider. Once a frame was cut short the connection is already ending for that, so the
        answer is skipped, under the write lock, and no second end is begun."""
        body = self._body(envelope, message, None)
        with self._write_lock:
            if self._cut_short:
                return
            self._write_locked(body)

    def _encode(self, message: dict[str, Any], *, sized: bool = True) -> bytes:
        """The checked body of a request, within the negotiated limit unless not `sized`."""
        return self._body("Request", message, wire.params_payload(message["method"]), sized=sized)

    def _body(
        self, envelope: str, message: dict[str, Any], payload: wire.Payload | None, *, sized: bool = True
    ) -> bytes:
        body = wire.encode(message, envelope, payload)
        if sized and len(body) > self._limit:
            raise provider_failure(
                "message-too-large", f"the message is {len(body)} bytes, over the limit of {self._limit}"
            )
        return body

    def _write(self, envelope: str, message: dict[str, Any], payload: wire.Payload | None) -> None:
        self._write_body(self._body(envelope, message, payload))

    def _write_body(self, body: bytes) -> None:
        with self._write_lock:
            self._refuse_after_cut()
            self._write_locked(body)

    def _write_locked(self, body: bytes, start: Callable[[memoryview], memoryview] | None = None) -> None:
        """Write one frame, its first bytes through `start` when given; the caller holds the write lock."""
        frame = framing.encode_frame(body)
        try:
            _write_all(self._process.stdin, frame, start)
        except (BrokenPipeError, ValueError, OSError):
            raise self._ended("the provider closed its input") from None

    # ---- reading

    _read_loop = connection_reader._read_loop
    _kill_group = connection_reader._kill_group
    _await_exit = connection_reader._await_exit
    _dispatch = connection_reader._dispatch
    _on_request = connection_reader._on_request
    _on_notification = connection_reader._on_notification
    _on_progress = connection_reader._on_progress
    _on_log = connection_reader._on_log

    @staticmethod
    def _call_out(what: str, callback: Callable[..., None], *args: Any) -> None:
        """Run a callback of the caller's on the reader's thread; what it raises is logged and goes no further."""
        try:
            run_callback(callback, *args)
        except Exception:
            log.exception("the %s raised", what)

    _drop_once = connection_reader._drop_once
    _on_response = connection_reader._on_response
    _on_error = connection_reader._on_error
    _settle = connection_reader._settle
    _refuse = connection_reader._refuse
    _result_of = connection_reader._result_of
    _error_of = connection_reader._error_of
    _take = connection_reader._take
    _accept_initialize = connection_reader._accept_initialize

    # ---- ending

    _ended = connection_reader._ended
    _stop = connection_reader._stop
    _end = connection_reader._end
    _end_owing = connection_reader._end_owing
