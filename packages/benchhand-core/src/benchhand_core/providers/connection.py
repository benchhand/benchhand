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

import copy
import dataclasses
import functools
import logging
import math
import os
import select
import subprocess
import threading
import time
from collections import deque
from collections.abc import Callable
from concurrent.futures import Future, InvalidStateError
from concurrent.futures import TimeoutError as FutureTimeout
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any

from benchhand_contracts.models.jobs.job_schema import ProcessIdentity
from benchhand_contracts.provider_manifest import ProviderManifest
from benchhand_provider import contract, framing
from benchhand_provider.errors import ProtocolError

from benchhand_core.config.provider_limits import ENTRIES
from benchhand_core.providers import deadlines as timers
from benchhand_core.providers import negotiation, sinks, wire
from benchhand_core.providers.admission import Admission, busy_out_dir, out_dir_key
from benchhand_core.providers.deadlines import EXIT_SECONDS, Deadlines, Timer
from benchhand_core.providers.delivery import Delivery, callbacks_run, run_callback
from benchhand_core.providers.diagnostics import (
    HOOK_MISSING,
    INTERNAL_ERROR,
    PROVIDER_EXITED,
    PROVIDER_PROTOCOL_VIOLATION,
    PROVIDER_TIMEOUT,
    ProviderFailure,
    host_failure,
    provider_failure,
    qualified_hook,
)
from benchhand_core.providers.environments.freecad import FreeCADInterpreter
from benchhand_core.providers.process import ProviderProcess

log = logging.getLogger("benchhand.providers")

READER_JOIN_SECONDS = 2.0  # for the reader to see its pipe close
STDERR_SETTLE_SECONDS = 0.5  # for the stderr reader to deliver what the provider wrote before it ended
EXIT_OBSERVE_SECONDS = 1.0  # for a provider whose output ended inside a frame to be seen to end
SHUTDOWN_SECONDS = float(ENTRIES["providers.shutdown_timeout_s"].default)  # FR-022, the registry's entry
DROPPED_NAME_BYTES = 80  # the longest unknown method name kept, and logged
DROPPED_NAMES = 64  # how many unknown method names are kept
WRITABLE_POLL_SECONDS = 0.05  # how often a request whose first bytes don't fit the pipe checks it again
REQUEST_QUEUE_LENGTH = ENTRIES["providers.request_queue_length"].default  # FR-075, the registry's entry
LOG_LEVELS = {
    "debug": logging.DEBUG,
    "info": logging.INFO,
    "warning": logging.WARNING,
    "error": logging.ERROR,
}
# The levels of MCP logging, lowest first. The four of `$/log` are among them.
MCP_LEVELS = ("debug", "info", "notice", "warning", "error", "critical", "alert", "emergency")
HOST_VERSION = "0"  # STUB(bhn-mol-psm3.1): the host's version string, for `initialize`'s host.version
CRASHED = "crashed"  # `Connection.ending`: the provider's process ended on its own
ENDED_BY_HOST = "ended-by-host"  # `Connection.ending`: the host closed it or killed its group


@dataclass(frozen=True)
class HookRequest:
    """One call of a declared hook: its kind and id, and the params of its contract (FR-063: the host carries them
    as they are)."""

    kind: str
    hook_id: str
    params: dict[str, Any]


ProgressCallback = Callable[[dict[str, Any]], None]
McpLogSink = Callable[[str, str], None]


@dataclass(eq=False)
class _Waiter:
    """A hook request that is admitted or queued: where its answer goes and what it holds once it is sent."""

    request: HookRequest
    future: Future[Any]
    out_dir: str | None
    progress: ProgressCallback | None
    method: str = ""
    seconds: float = 0.0  # the deadline, from the call
    due: float = 0.0  # when it passes, on the clock of the deadlines
    timer: Timer | None = None  # the deadline's
    grace: Timer | None = None  # the cancel grace's, once a cancel went out
    cutoff: Timer | None = None  # with a reply headroom: when only the headroom is left
    stop: ProviderFailure | None = (
        None  # how the request ends when it is stopped: nothing is sent after it is set
    )
    pending: _Pending | None = None  # set once it is registered, as its first bytes go out
    on_result: Callable[[Any], Any] | None = None
    headroom: float | None = None  # the reply headroom: with it, the send budget goes in `input.budget_s`
    cap: float | None = None  # the most the send budget may be


@dataclass
class _Pending:
    method: str
    future: Future[Any]
    on_result: Callable[[Any], Any] | None = None
    hook: bool = False  # a hook request holds a slot and its outDir until it is answered
    out_dir: str | None = None
    progress: ProgressCallback | None = None
    fraction: float | None = None
    request_id: int | None = None  # set once it is registered, as its first bytes go out
    waiter: _Waiter | None = None  # the hook request that this entry sends
    deferred: list[Callable[[], None]] | None = None  # a sender's: where its failure goes, to run later


def message_kind(value: Any) -> str | None:
    """Which handler reads a message: `request`, `notification`, `response` or `error`; None for the rest."""
    if not isinstance(value, dict):
        return None
    if "method" in value:
        return "request" if "id" in value else "notification"
    if "result" in value:
        return "response"
    return "error" if "error" in value else None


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


def _wait_writable(stream: IO[bytes], seconds: float) -> None:
    poller = select.poll()
    poller.register(stream.fileno(), select.POLLOUT)
    poller.poll(seconds * 1000)


def _fail(future: Future[Any], failure: ProviderFailure) -> None:
    """Fail `future` unless it is complete already: a path that comes second gives way and doesn't raise. Its done
    callbacks, the caller's, run here, marked as such."""
    with suppress(InvalidStateError), callbacks_run():
        future.set_exception(failure)


def snapshot_params(params: dict[str, Any]) -> dict[str, Any]:
    """A copy of a request's params, so that a change the caller makes after `call()` changes nothing that is
    sent or checked. A value that can't be copied isn't JSON either: the original is kept, and the schema check
    refuses it."""
    try:
        return copy.deepcopy(params)
    except Exception:
        return params


def _closed_failure() -> ProviderFailure:
    return host_failure(PROVIDER_EXITED, "the connection was closed")


def _handshake_timeout() -> ProviderFailure:
    return host_failure(PROVIDER_TIMEOUT, "the provider didn't complete initialize in time")


class Connection:
    """A provider process that has been told nothing yet. `start()` negotiates; `call()` sends hook requests."""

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
    ) -> None:
        self._process = process
        self._manifest = manifest
        self._selection = selection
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
        self._queue_length = REQUEST_QUEUE_LENGTH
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

    def _handshake(self, seconds: float) -> negotiation.Negotiated:
        """`initialize`, its reply within `seconds`, then `initialized`; ready unless the timer ran out first."""
        future = self._send(
            "initialize",
            negotiation.initialize_params(
                self._manifest, self._project_root, HOST_VERSION, framing.DEFAULT_MAX_MESSAGE_BYTES
            ),
            on_result=self._accept_initialize,
        )
        self._reader.start()
        negotiated = future.result(timeout=seconds)
        self._notify("initialized")
        with self._lock:
            self._ready = not self._overdue
        if not self._ready:
            raise _handshake_timeout()
        return negotiated

    def _handshake_overdue(self) -> None:
        """The `initialize` timer ran out. A handshake that hasn't completed is stopped: the group is killed."""
        with self._lock:
            if self._ready:
                return
            self._overdue = True
        self._stop(_handshake_timeout())

    def call(
        self,
        request: HookRequest,
        *,
        progress: ProgressCallback | None = None,
        on_result: Callable[[Any], Any] | None = None,
        reply_headroom: float | None = None,
        budget_cap: float | None = None,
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
        for room in the pipe. No caller code runs as the request is sent."""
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
        )
        waiter.due = self._deadlines.now() + seconds  # before the wait for a slot, which counts against it
        admitted = self._admit(waiter)
        self._arm(waiter)
        if admitted:
            self._send_admitted(waiter)
        else:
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
        deadline = time.monotonic() + SHUTDOWN_SECONDS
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
            self._slot_freed.wait_for(lambda: admission.free or self._terminal is not None, SHUTDOWN_SECONDS)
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

    def _admit(self, waiter: _Waiter) -> bool:
        """Take a slot for `waiter`, or queue it. Raises when the connection ended, the `outDir` is taken or the
        queue is full. Whether it holds a slot."""
        with self._lock:
            if self._terminal is not None:
                raise self._terminal
            if self._closing:
                raise _closed_failure()
            if waiter.out_dir is not None and waiter.out_dir in self._out_dirs:
                raise busy_out_dir(waiter.out_dir)
            admission = self._admission
            assert admission is not None  # set by initialize, which a ready connection has completed
            admitted = admission.arrive(waiter)
            self._out_dirs.add(waiter.out_dir)
            return admitted

    def _check_queued(self, waiter: _Waiter) -> None:
        """A request that waits is judged now, so that its failure is its caller's at once and not a surprise
        when a slot frees. The id is a stand-in: the real one is assigned when it is sent. A request with a reply
        headroom is checked against its schema only: its send budget isn't known until it is sent, so its size
        is checked on the frame made at its write (`_fresh_frame`)."""
        try:
            self._encode(self._request_message(1, waiter, waiter.seconds), sized=waiter.headroom is None)
        except ProviderFailure:
            self._withdraw(waiter, None)
            self._disarm(waiter)
            raise

    def _arm(self, waiter: _Waiter) -> None:
        """Start the deadline of a request that was admitted or queued, due when it was called for. It is over
        with the request."""
        with self._lock:
            self._live[waiter.future] = waiter
        remaining = waiter.due - self._deadlines.now()
        waiter.timer = self._deadlines.schedule(remaining, lambda: self._deadline_passed(waiter))
        if waiter.headroom is not None:
            waiter.cutoff = self._deadlines.schedule(
                remaining - waiter.headroom, lambda: self._cutoff_passed(waiter)
            )
        waiter.future.add_done_callback(lambda _: self._disarm(waiter))

    def _disarm(self, waiter: _Waiter) -> None:
        """The request is over: its timers have nothing left to do."""
        for timer in (waiter.timer, waiter.grace, waiter.cutoff):
            if timer is not None:
                timer.cancel()
        with self._lock:
            self._live.pop(waiter.future, None)

    def _deadline_passed(self, waiter: _Waiter) -> None:
        """The deadline of a request passed. It fails unsent when it hasn't been sent, and is cancelled when it has."""
        self._stop_request(waiter, _timeout_of(waiter))

    def _cutoff_passed(self, waiter: _Waiter) -> None:
        """No more than the reply headroom is left on a request's deadline. It fails unsent when it hasn't been
        sent; one on the wire runs on to its deadline."""
        self._stop_request(waiter, _headroom_timeout(waiter, waiter.headroom or 0.0), unsent_only=True)

    def _stopped(self, waiter: _Waiter) -> ProviderFailure | None:
        """How a request that mustn't be sent ends, or None while it may be: it was stopped, or its deadline is
        behind on the clock though its timer's action hasn't run yet, which stops it now, or no more than its reply
        headroom is left, which leaves no send budget. It is asked only before the first byte. The caller holds the
        lock."""
        if waiter.stop is None:
            left = waiter.due - self._deadlines.now()
            if left <= 0:
                waiter.stop = _timeout_of(waiter)
            elif waiter.headroom is not None and left <= waiter.headroom:
                waiter.stop = _headroom_timeout(waiter, left)
        return waiter.stop

    def _stop_request(self, waiter: _Waiter, outcome: ProviderFailure, *, unsent_only: bool = False) -> None:
        """End a request with `outcome`: at once and unsent while it waits for a slot or hasn't gone out, else,
        unless `unsent_only`, after `$/cancelRequest` and the cancel grace, unless the provider answers first
        (FR-020)."""
        with self._lock:
            if waiter.future.done() or waiter.stop is not None:
                return
            if unsent_only and waiter.pending is not None:
                return  # its first bytes went out
            waiter.stop = outcome
            unsent, launch = self._unqueue(waiter)
            entry = waiter.pending
            sent = entry is not None and self._pending.get(entry.request_id or 0) is entry
        if launch:
            self._launch_sender()
        if unsent:
            _fail_unsent([waiter], outcome)
        elif sent:
            assert entry is not None and entry.request_id is not None
            self._cancel_in_flight(waiter, entry.request_id)

    def _cancel_in_flight(self, waiter: _Waiter, request_id: int) -> None:
        """`$/cancelRequest` for a request on the wire, with the grace timer started first: the kill doesn't wait
        for the write, which may block on a provider that stopped reading."""
        waiter.grace = self._deadlines.schedule(
            timers.CANCEL_GRACE_SECONDS, lambda: self._grace_over(waiter, request_id)
        )
        message = {"jsonrpc": "2.0", "method": "$/cancelRequest", "params": {"id": request_id}}
        with suppress(ProviderFailure):  # the connection ended, which fails the request
            self._write("Notification", message, wire.params_payload("$/cancelRequest"))

    def _grace_over(self, waiter: _Waiter, request_id: int) -> None:
        """The cancel grace of a request ran out. When the request is still pending, the provider didn't stop: its
        group is killed, every other request fails with `provider-exited`, and this one ends with its own
        outcome, once the group is gone (FR-020, FR-023)."""
        with self._lock:
            entry = self._pending.get(request_id)
            if entry is None or entry is not waiter.pending:
                return  # answered during the grace, or the connection ended
            del self._pending[request_id]
        outcome = waiter.stop
        assert outcome is not None
        log.warning(
            "the provider didn't stop request %d within %s s of its cancel: its group is killed",
            request_id,
            timers.CANCEL_GRACE_SECONDS,
        )
        displaced = host_failure(
            PROVIDER_EXITED,
            f"the provider was killed: request {request_id} didn't stop within {timers.CANCEL_GRACE_SECONDS:g} s "
            "of its cancel",
        )
        _, settles = self._end_owing(displaced, kill=True, settle=True)
        outcome.stderr_tail = self._stderr_tail()
        _each_on_its_own_thread([lambda: _fail(waiter.future, outcome), *settles])

    def _stderr_tail(self) -> bytes:
        """The ring's tail as displayed: valid UTF-8 within the configured `providers.stderr_tail_bytes`."""
        ring = self._process.stderr
        return sinks.stderr_tail(ring.tail(), ring.tail_bytes)

    def _log_stderr_tail(self, tail: bytes) -> None:
        """The stderr tail of a failure in the host log, as a record of the text and its byte count (FR-073)."""
        if tail:
            text = tail.decode("utf-8", "replace")
            log.warning(
                "provider %s: the end of its standard error (%d bytes): %s",
                self._manifest.name,
                len(tail),
                text,
                extra={"provider_stderr_bytes": len(tail)},
            )

    def _withdraw(self, waiter: _Waiter, done: Future[Any] | None) -> None:
        """A waiter leaves the queue, or the handoffs with its slot given on: its caller cancelled it (`done` is
        its cancelled future), or it was judged unfit. Nothing was sent for it."""
        if done is not None and not done.cancelled():
            return
        with self._lock:
            _, launch = self._unqueue(waiter)
        if launch:
            self._launch_sender()

    def _unqueue(self, waiter: _Waiter) -> tuple[bool, bool]:
        """Take `waiter` out of the queue, or out of the handoffs with its slot given on, so that it retires at
        once without waiting for the requests before it. Whether it was there, and whether a sender must start for
        the waiter that took its slot. The caller holds the lock."""
        if self._admission is not None and self._admission.withdraw(waiter):
            self._out_dirs.discard(waiter.out_dir)
            return True, False
        if waiter in self._handoffs:
            self._handoffs.remove(waiter)
            return True, self._free_slot(waiter.out_dir)
        return False, False

    def _release(self, out_dir: str | None) -> None:
        """A request that held a slot is over: give its `outDir` back and hand the slot to the next waiter, or
        tell a close that waits for one."""
        with self._lock:
            launch = self._free_slot(out_dir)
        if launch:
            self._launch_sender()

    def _free_slot(self, out_dir: str | None) -> bool:
        """Give `out_dir` and its slot back. The next waiter takes the slot and joins the handoffs, which one
        sender thread sends in the order they queued: the reader, which frees most slots, mustn't block on a write
        while the provider blocks on writing to it. Whether a sender must start, which the caller does once it
        holds no lock. The caller holds the lock."""
        self._out_dirs.discard(out_dir)
        if self._admission is None or self._terminal is not None:
            return False
        successor = self._admission.leave()
        self._slot_freed.notify_all()
        if successor is None:
            return False
        self._handoffs.append(successor)
        if self._sending:
            return False
        self._sending = True
        return True

    def _launch_sender(self) -> None:
        """Start a sender for the handoffs; the caller has set `_sending`. When no thread can start, each handoff
        gives its slot on and fails with `internal-error`, and a sender starts for the waiters that took the
        slots, until one starts or none is left. The failures come last, once the queue has moved on."""
        stranded: list[_Waiter] = []
        while not _started(self._run_sender):
            with self._lock:
                self._sending = False
                batch = list(self._handoffs)
                self._handoffs.clear()
                launch = [self._free_slot(waiter.out_dir) for waiter in batch]
            stranded += batch
            if not any(launch):
                break
        _fail_unsent(
            stranded, provider_failure(INTERNAL_ERROR, "the host couldn't start a thread to send the request")
        )

    def _run_sender(self) -> None:
        """The sender: the handoffs, one at a time in the order they queued, each written whole before the next
        takes the write lock. It completes no future while it is the sender: a handoff that fails is settled only
        once its slot went on and another thread took over the handoffs, so a callback that waits for a later
        request can't hold that request back."""
        while (waiter := self._next_handoff()) is not None:
            owed: list[Callable[[], None]] = []
            with suppress(ProviderFailure):
                self._send_request(waiter, owed)
            if owed:
                self._pass_sending_on()
                _in_turn(owed)()
                return

    def _next_handoff(self) -> _Waiter | None:
        """The next handoff to send, its future set running; None, with the sender done, when none is left or the
        connection ended. A handoff cancelled in the instant before gives its slot on."""
        with self._lock:
            self._in_hand = None
            while self._handoffs and self._terminal is None:
                waiter = self._handoffs.popleft()
                if waiter.future.set_running_or_notify_cancel():
                    self._in_hand = waiter
                    return waiter
                self._free_slot(waiter.out_dir)  # this thread is the sender, so none starts
            self._sending = False
            return None

    def _pass_sending_on(self) -> None:
        """This thread stops being the sender, before it completes a future: a new one takes the handoffs."""
        with self._lock:
            self._in_hand = None
            self._sending = bool(self._handoffs) and self._terminal is None
            launch = self._sending
        if launch:
            self._launch_sender()

    def _send_admitted(self, waiter: _Waiter) -> None:
        """Send a request that holds a slot. A waiter cancelled in the instant before gives its slot on; a
        failure to send gives the slot and the `outDir` back and is raised."""
        if not waiter.future.set_running_or_notify_cancel():
            self._release(waiter.out_dir)
            return
        self._send_request(waiter)

    def _drain_waiters(self) -> list[_Waiter]:
        """Every waiter out of the queue, with its `outDir` given back. The caller holds the lock."""
        waiting = self._admission.drain() if self._admission is not None else []
        for waiter in waiting:
            self._out_dirs.discard(waiter.out_dir)
        return waiting

    def _take_handoffs(self, failure: ProviderFailure) -> tuple[list[_Waiter], _Waiter | None]:
        """For a connection that ends: every handoff that wasn't sent, out of the handoffs with its slot and
        `outDir` given back, and the one the sender holds unsent, stopped with `failure`. That one gives its slot
        back as the sender gives it up. The caller holds the lock and drained the queue first, so the slots stay
        free, for `shutdown`."""
        handed = list(self._handoffs)
        self._handoffs.clear()
        for waiter in handed:
            self._out_dirs.discard(waiter.out_dir)
            if self._admission is not None:
                self._admission.leave()
        self._slot_freed.notify_all()
        held = self._in_hand
        if held is None or held.pending is not None:
            return handed, None  # none, or registered: it is on the wire, and pending
        held.stop = held.stop or failure
        return handed, held

    # ---- sending

    def _request_message(self, request_id: int, waiter: _Waiter, left: float) -> dict[str, Any]:
        """The request's message, with the send budget of `left` seconds when it has a reply headroom."""
        method = contract.hook_method(waiter.request.kind, waiter.request.hook_id)
        return {"jsonrpc": "2.0", "id": request_id, "method": method, "params": _budgeted(waiter, left)}

    def _seconds_left(self, waiter: _Waiter) -> float:
        """The seconds left on a request's deadline, read off the clock now, under the write lock. Raises how the
        request ends unsent when it was stopped or has no more than its reply headroom left."""
        with self._lock:
            left = waiter.due - self._deadlines.now()  # read first: the check after it sees no more time left
            stop = self._stopped(waiter)
            if stop is not None:
                raise stop
            return left

    def _send_request(self, waiter: _Waiter, deferred: list[Callable[[], None]] | None = None) -> None:
        """Send a hook request that holds a slot. With `deferred`, a failure that this send owns goes there, for
        the caller to run, and isn't completed here."""
        method = contract.hook_method(waiter.request.kind, waiter.request.hook_id)
        entry = _Pending(
            method,
            waiter.future,
            waiter.on_result,
            hook=True,
            out_dir=waiter.out_dir,
            progress=waiter.progress,
            waiter=waiter,
            deferred=deferred,
        )
        self._transmit(
            lambda request_id: self._request_message(request_id, waiter, self._seconds_left(waiter)), entry
        )

    def _send(self, method: str, params: Any, on_result: Callable[[Any], Any] | None = None) -> Future[Any]:
        entry = _Pending(method, Future(), on_result)
        self._transmit(_message_maker(method, params), entry)
        return entry.future

    def _transmit(self, make: Callable[[int], dict[str, Any]], entry: _Pending) -> None:
        """Give `entry` the next id and write its request, all under the write lock, so ids reach the wire in
        increasing order. The entry is registered, and its id taken, as the first bytes of its frame go out, so a
        refused request leaves no gap. Raises the failure that stops it, with `entry` forgotten and its future
        failed by its owner once the write lock is free."""
        try:
            self._take_write_lock(entry.waiter)
            try:
                self._write_request(entry, make)
            finally:
                self._write_lock.release()
        except ProviderFailure as failure:
            # A request that was stopped ends with its own outcome, though the kill that stopped it broke the pipe.
            own = entry.waiter.stop if entry.waiter is not None else None
            self._give_up(entry, own or failure)
            raise (own or failure) from None
        except Exception as exc:
            raise self._give_up_unexpected(entry) from exc

    def _write_request(self, entry: _Pending, make: Callable[[int], dict[str, Any]]) -> None:
        """Write the request `make` makes, for the next id; the caller holds the write lock. A frame a request
        with a reply headroom carries is made again at its write (`_fresh_frame`), so the size limit binds that
        one, not the frame made here. A failure the host didn't expect, once the first bytes are out, marks the
        stream cut short before the write lock is free: no other frame's bytes may follow them."""
        self._refuse_after_cut()
        request_id = self._next_id
        body = self._encode(make(request_id), sized=not _remade(entry))
        try:
            self._write_locked(body, lambda view: self._start_frame(view, request_id, entry, make))
        except ProviderFailure:
            raise
        except Exception:
            if entry.request_id is not None:
                self._cut_short = True
            raise

    def _refuse_after_cut(self) -> None:
        """Raise, with nothing written, once a frame was cut short; the caller holds the write lock."""
        if self._cut_short:
            raise self._terminal or provider_failure(
                INTERNAL_ERROR, "the connection is ending: the host cut a frame short"
            )

    def _give_up_unexpected(self, entry: _Pending) -> ProviderFailure:
        """A request that failed in a way the host didn't expect gives its slot and `outDir` back like any other
        that didn't go out whole. When its first bytes were out, the frame is cut short, so the connection ends
        too, as a cancel grace that runs out ends it: each request it fails completes on a thread of its own, so
        a callback that waits for another of them can't hold that one back. The failure to raise."""
        log.exception("the host failed to send a request")
        failure = provider_failure(INTERNAL_ERROR, "the host failed to send a request")
        if entry.request_id is None:
            self._give_up(entry, failure)
            return failure
        failure, settles = self._end_owing(failure, kill=True, settle=True)
        self._give_up(entry, failure)  # the end took the request out of the table and fails it
        _each_on_its_own_thread(settles)
        return failure

    def _take_write_lock(self, waiter: _Waiter | None) -> None:
        """The write lock, for a hook request only until it is stopped or its deadline passes: a write that
        blocks under the lock, on a provider that stopped reading, mustn't hold the request past its deadline.
        Raises how the request ends then, with nothing sent."""
        if waiter is None:
            self._write_lock.acquire()
            return
        while not self._write_lock.acquire(timeout=WRITABLE_POLL_SECONDS):
            with self._lock:
                stop = self._stopped(waiter)
            if stop is not None:
                raise stop

    def _fresh_frame(
        self, view: memoryview, request_id: int, entry: _Pending, make: Callable[[int], dict[str, Any]]
    ) -> memoryview:
        """The frame to write now. A request with a reply headroom carries a send budget, read off the clock as
        it is made, so it is made again here, at each try for its first byte: a frame that waited for the write
        or for room in the pipe would carry a budget that is out of date. The caller holds no lock."""
        if not _remade(entry):
            return view
        return memoryview(framing.encode_frame(self._encode(make(request_id))))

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
                written = _write_nonblocking(stream, view)
                if written:
                    entry.request_id = request_id
                    self._pending[request_id] = entry
                    if entry.waiter is not None:
                        entry.waiter.pending = entry
                    self._next_id = request_id + 1
                    return view[written:]
            _wait_writable(stream, WRITABLE_POLL_SECONDS)

    def _give_up(self, entry: _Pending, failure: ProviderFailure) -> None:
        """A request that didn't go out whole. A hook gives its slot and `outDir` back first, so a close that
        waits for a slot gets it, then the future fails, unless the connection's end took the request out of
        the table first and owns it. A sender's failure is deferred to it, through `entry.deferred`."""
        owned = True
        if entry.request_id is not None:
            with self._lock:
                owned = self._pending.pop(entry.request_id, None) is not None
        if entry.hook:
            self._release(entry.out_dir)
        if owned and entry.deferred is not None:
            entry.deferred.append(functools.partial(_fail, entry.future, failure))
        elif owned:
            _fail(entry.future, failure)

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

    def _read_loop(self) -> None:
        try:
            while True:
                body = framing.read_frame(self._process.stdout, lambda: self._limit)
                if body is None:
                    self._ended("the provider closed its output")
                    return
                self._dispatch(framing.loads_strict(body), body)
        except (framing.FramingError, framing.ParseError) as exc:
            if isinstance(exc, framing.StreamEnded):
                self._await_exit()
            shown = sinks.cap(str(exc), sinks.EXCERPT_BYTES)
            self._stop(
                host_failure(PROVIDER_PROTOCOL_VIOLATION, f"framing error on standard output: {shown}")
            )
        except (OSError, ValueError):
            self._ended("the provider's output failed")  # closed under us, or the process ended
        except Exception:
            log.exception("the host failed to read a message of the provider")
            self._stop(provider_failure(INTERNAL_ERROR, "the host failed to read a message of the provider"))

    def _kill_group(self) -> None:
        """Kill the provider's group. The supervisor tells whether the provider had ended before it acted on the
        kill: an exit it saw first is the provider's own, a crash, though this thread had not seen it yet."""
        try:
            self._process.kill()
            if self._process.ended_on_its_own():
                with self._lock:
                    self._host_killed = False
        finally:
            self._kill_settled.set()

    def _await_exit(self) -> None:
        """The provider's output ended inside a frame, which it does when it ends part way through one: wait a
        moment for the provider to end, so that its exit is seen before the kill that cleans up (FR-027). Only the
        provider's own exit is awaited, not the end of its group's cleanup, which a slow helper can hold up."""
        self._process.command_exited(EXIT_OBSERVE_SECONDS)

    def _dispatch(self, value: Any, body: bytes) -> None:
        """Route one message, after the transport limits that bind every message, read or not (FR-003). A
        failure a handler raises ends the connection."""
        try:
            problem = wire.transport_problem(value, body)
            if problem is not None:
                raise problem
            handler = self._handlers.get(message_kind(value) or "")
            if handler is None:
                raise _no_kind(value)
            handler(value, body)
        except ProviderFailure as failure:
            self._stop(failure)

    def _on_request(self, value: Any, body: bytes) -> None:
        """A request from the provider: in protocol 1 only the host sends them, so a valid one gets
        `invalid-request`, whatever its method (protocol section 5)."""
        message = wire.accept_envelope(value, body, "Request", any_method=True)
        error = ProtocolError("invalid-request", "the host accepts no request from a provider").to_wire()
        self._answer({"jsonrpc": "2.0", "id": message["id"], "error": error}, "ErrorResponse")

    def _on_notification(self, value: Any, body: bytes) -> None:
        message = wire.accept_envelope(value, body, "Notification", any_method=True)
        method = message["method"]
        if method not in contract.METHODS:
            self._drop_once(method)
            return
        accepted = wire.accept_payload(message, body, "Notification", wire.params_payload(method))
        if method == "$/progress":
            self._on_progress(accepted["params"])
        elif method == "$/log":
            self._on_log(accepted["params"])
        else:
            self._drop_once(method)

    def _on_progress(self, params: dict[str, Any]) -> None:
        """`$/progress` about a request in flight goes to its caller. One for an id that isn't in flight, or
        whose fraction decreases, is dropped and logged, and the request goes on (FR-011). It extends no
        deadline."""
        with self._lock:
            pending = self._pending.get(params["id"])
            if pending is None or not pending.hook:
                log.warning("progress for request %s, which isn't in flight, is dropped", params["id"])
                return
            fraction = params.get("fraction")
            if fraction is not None and pending.fraction is not None and fraction < pending.fraction:
                log.warning(
                    "progress of request %s fell from %s to %s: dropped",
                    params["id"],
                    pending.fraction,
                    fraction,
                )
                return
            if fraction is not None:
                pending.fraction = fraction
            callback = pending.progress
        if "message" in params:  # the sink's byte limit, before the caller sees it (FR-073)
            params = {**params, "message": sinks.cap(params["message"], sinks.PROGRESS_MESSAGE_BYTES)}
        if callback is not None and not self._progress.put(callback, params):
            log.warning("progress of request %s is dropped: its callback is behind", params["id"])

    def _on_log(self, params: dict[str, Any]) -> None:
        """`$/log` goes to the host log as a structured record of the text and its byte count, and to the MCP
        sink only when the client set a logging level the message reaches (FR-012). The text is cut at
        `sinks.LOG_BYTES` for both (FR-073); the host neither scans nor changes it otherwise."""
        level, text = params["level"], sinks.cap(params["message"], sinks.LOG_BYTES)
        size = sinks.byte_count(text)
        log.log(
            LOG_LEVELS[level],
            "provider %s: %s",
            self._manifest.name,
            text,
            extra={"provider_log_level": level, "provider_log_bytes": size},
        )
        client = self._client_log_level
        if (
            self._mcp_log is not None
            and client is not None
            and MCP_LEVELS.index(level) >= MCP_LEVELS.index(client)
        ):
            self._call_out("MCP log sink", self._mcp_log, level, text)

    @staticmethod
    def _call_out(what: str, callback: Callable[..., None], *args: Any) -> None:
        """Run a callback of the caller's on the reader's thread; what it raises is logged and goes no further."""
        try:
            run_callback(callback, *args)
        except Exception:
            log.exception("the %s raised", what)

    def _drop_once(self, method: str) -> None:
        """Log a notification of an unknown method once per method. The names kept are cut at
        `DROPPED_NAME_BYTES` and at most `DROPPED_NAMES` of them are held: once the set is full, that is logged
        once and nothing more is remembered."""
        name = sinks.cap(method, DROPPED_NAME_BYTES)
        if name in self._dropped:
            return
        if len(self._dropped) >= DROPPED_NAMES:
            if not self._dropped_full:
                self._dropped_full = True
                log.warning(
                    "%d unknown notification methods are dropped: no more are remembered", DROPPED_NAMES
                )
            return
        self._dropped.add(name)
        log.warning("a notification of an unknown method from the provider is dropped: %r", name)

    def _on_response(self, value: Any, body: bytes) -> None:
        self._settle(value, body, "SuccessResponse", self._result_of)

    def _on_error(self, value: Any, body: bytes) -> None:
        self._settle(value, body, "ErrorResponse", self._error_of)

    def _settle(
        self,
        value: dict[str, Any],
        body: bytes,
        envelope: str,
        outcome: Callable[[_Pending, Any, bytes], None],
    ) -> None:
        """A response: its envelope validated first, then the pending request it answers settled by `outcome`.
        An envelope that breaks the schema fails the request it names, or ends the connection when it names
        none. A valid response to an id nobody waits for, the null id of protocol section 8 among them, is
        logged and ignored (FR-010)."""
        message, found = wire.receive_envelope(value, body, envelope)
        request_id = value.get("id")
        pending = self._take(request_id) if type(request_id) is int else None
        if found:
            failure = wire.violation_failure(found, f"the {wire.LABELS[envelope]}")
            if pending is None:
                raise failure
            self._refuse(pending, failure)
        elif pending is None:
            _log_ignored(request_id)
        else:
            try:
                outcome(pending, message, body)
            except ProviderFailure as failure:
                self._refuse(pending, failure)

    def _refuse(self, pending: _Pending, failure: ProviderFailure) -> None:
        """Fail `pending` with `failure`. A refused `initialize` ends the connection first, here on the reader
        thread: the start that waits on it is on another thread, and the provider's exit, which this thread reads
        next, must not become the first reason the connection ended (FR-005, FR-023)."""
        if pending.method == "initialize":
            failure = self._stop(failure)
        _fail(pending.future, failure)

    def _result_of(self, pending: _Pending, message: dict[str, Any], body: bytes) -> None:
        accepted = wire.accept_payload(message, body, "SuccessResponse", wire.result_payload(pending.method))
        result = accepted["result"]
        with callbacks_run():  # `on_result` and the future's done callbacks are the caller's
            pending.future.set_result(pending.on_result(result) if pending.on_result else result)

    def _error_of(self, pending: _Pending, message: dict[str, Any], body: bytes) -> None:
        error = message["error"]
        with callbacks_run():
            pending.future.set_exception(
                negotiation.refusal_of_error(self._manifest, error)
                if pending.method == "initialize"
                else provider_error_failure(error)
            )

    def _take(self, request_id: int) -> _Pending | None:
        """The pending request `request_id` names, taken out of the table; None when nobody waits for it."""
        with self._lock:
            pending = self._pending.pop(request_id, None)
        if pending is not None and pending.hook:
            self._release(pending.out_dir)
        return pending

    def _accept_initialize(self, reply: dict[str, Any]) -> negotiation.Negotiated:
        """Runs on the reader thread, so the limit the reply fixes applies to the next frame it reads."""
        negotiated = negotiation.accept_reply(self._manifest, reply, framing.DEFAULT_MAX_MESSAGE_BYTES)
        self._negotiated = negotiated
        self._admission = Admission(negotiated.max_in_flight, self._queue_length)
        self._limit = negotiated.max_message_bytes
        return negotiated

    # ---- ending

    def _ended(self, reason: str) -> ProviderFailure:
        """The provider's output or input ended. When the host didn't ask for it, the pending requests fail with
        `provider-exited` and the stderr tail (FR-023)."""
        return self._end(
            host_failure(PROVIDER_EXITED, f"the provider exited: {reason}"), kill=False, settle=True
        )

    def _stop(self, failure: ProviderFailure) -> ProviderFailure:
        """Kill the provider's process group and fail every pending request with `failure` (FR-003). Returns the
        failure the connection ended with."""
        return self._end(failure, kill=True, settle=True)

    def _end(self, failure: ProviderFailure, *, kill: bool, settle: bool) -> ProviderFailure:
        """End the connection with `failure`, unless it ended before for another reason: the first reason stays,
        and is returned. The pending requests fail on this thread, or on a thread of their own while a close
        runs: a callback of theirs that calls `close()` waits for that close, which may be joining this thread."""
        first, settles = self._end_owing(failure, kill=kill, settle=settle)
        settle_owed = _in_turn(settles)
        if self._closing:
            threading.Thread(target=settle_owed, name="provider-end", daemon=True).start()
        else:
            settle_owed()
        return first

    def _end_owing(
        self, failure: ProviderFailure, *, kill: bool, settle: bool
    ) -> tuple[ProviderFailure, list[Callable[[], None]]]:
        """End the connection with `failure` unless it ended before. The one that ends it kills the group when
        asked, adds the stderr tail (after the provider's end, `settle` waits a moment for the reader to deliver
        what it wrote last) and takes the pending requests and the waiters. A kill of a process that had ended
        already only cleans up: the end stays the provider's own, a crash. The first reason, and what fails each
        of them, for the caller to run once it holds no lock."""
        exited = kill and self._exited()
        with self._lock:
            existing = self._terminal
            if existing is None:
                self._terminal = failure
                self._host_killed = kill and not self._closing and not exited
                if self._host_killed:
                    self._kill_settled.clear()
                self._slot_freed.notify_all()
        if existing is not None:
            return existing, []
        if kill and not self._closing:
            self._kill_group()
        if settle:
            self._process.stderr.wait_closed(STDERR_SETTLE_SECONDS)
        failure.stderr_tail = self._stderr_tail()
        self._log_stderr_tail(failure.stderr_tail)
        with self._lock:
            pending, self._pending = self._pending, {}
            waiting = self._drain_waiters()
            handed, held = self._take_handoffs(failure)

        settles = [functools.partial(_fail, held.future, failure)] if held is not None else []
        settles += [functools.partial(_fail_unsent, [waiter], failure) for waiter in handed + waiting]
        settles += [functools.partial(_fail, item.future, failure) for item in pending.values()]
        return failure, settles


def _remade(entry: _Pending) -> bool:
    """Whether the frame of `entry` is made again at its write: a hook request with a reply headroom, whose send
    budget is read off the clock then."""
    return entry.waiter is not None and entry.waiter.headroom is not None


def _message_maker(method: str, params: Any) -> Callable[[int], dict[str, Any]]:
    """The request of the host's own `method`, for the id it is given."""

    def message(request_id: int) -> dict[str, Any]:
        body = {"jsonrpc": "2.0", "id": request_id, "method": method}
        return {**body, "params": params} if params is not None else body

    return message


def _in_turn(settles: list[Callable[[], None]]) -> Callable[[], None]:
    """One step that runs `settles` in turn."""

    def run() -> None:
        for settle in settles:
            settle()

    return run


def _started(target: Callable[[], None]) -> bool:
    """Whether a sender thread running `target` started."""
    try:
        threading.Thread(target=target, name="provider-send", daemon=True).start()
    except RuntimeError:
        log.exception("the host couldn't start a thread to send the queued requests")
        return False
    return True


def _each_on_its_own_thread(settles: list[Callable[[], None]]) -> None:
    """Run each of `settles` on a thread of its own, so a callback that one of them runs, and that waits for
    another future, can't hold that future back."""
    for settle in settles:
        threading.Thread(target=settle, name="provider-outcome", daemon=True).start()


def _timeout_of(waiter: _Waiter) -> ProviderFailure:
    return host_failure(
        PROVIDER_TIMEOUT, f"the hook {waiter.method} passed its deadline of {waiter.seconds:g} s"
    )


def _headroom_timeout(waiter: _Waiter, left: float) -> ProviderFailure:
    return host_failure(
        PROVIDER_TIMEOUT,
        f"the hook {waiter.method} had {max(left, 0.0):.3g} s left of its deadline of {waiter.seconds:g} s, no more "
        f"than its reply headroom of {waiter.headroom:g} s: nothing was sent",
    )


BUDGET_FIELD = (
    "budget_s"  # where a request with a reply headroom carries its send budget, in `input` (spec 016)
)


def _seconds_above_zero(name: str, value: float | None) -> float | None:
    """`value` as a built-in float, so that the arithmetic on it later can't fail after admission, or None when
    it is None. Refuses, with nothing sent, one that isn't a number of seconds above 0."""
    if value is None:
        return None
    if isinstance(value, int | float) and not isinstance(value, bool):
        with suppress(OverflowError):
            seconds = float(value)
            if math.isfinite(seconds) and seconds > 0:
                return seconds
    raise provider_failure(INTERNAL_ERROR, f"{name} must be a finite number of seconds above 0")


def _checked_budget_ask(
    params: dict[str, Any], headroom: float | None, cap: float | None
) -> tuple[float | None, float | None]:
    """The reply headroom and the budget cap as built-in floats. Refuses, with nothing sent, one that isn't a
    number above 0, a cap without a headroom, or a headroom for params whose `input` isn't an object that can
    carry the budget."""
    headroom = _seconds_above_zero("reply_headroom", headroom)
    cap = _seconds_above_zero("budget_cap", cap)
    if cap is not None and headroom is None:
        raise provider_failure(
            INTERNAL_ERROR, "a budget_cap caps the send budget, which only a reply_headroom asks for"
        )
    if headroom is not None and not isinstance(params.get("input"), dict):
        raise provider_failure("invalid-params", "a request with a reply headroom needs an input object")
    return headroom, cap


def _budgeted(waiter: _Waiter, left: float) -> dict[str, Any]:
    """The params to send: the request's, and, when it has a reply headroom, the send budget in `input`."""
    params = waiter.request.params
    if waiter.headroom is None:
        return params
    budget = left - waiter.headroom
    if waiter.cap is not None:
        budget = min(budget, waiter.cap)
    return {**params, "input": {**params["input"], BUDGET_FIELD: budget}}


def _fail_unsent(waiting: list[_Waiter], failure: ProviderFailure) -> None:
    """Fail the waiters taken out of the queue; a cancelled one stays cancelled."""
    for waiter in waiting:
        if waiter.future.set_running_or_notify_cancel():
            _fail(waiter.future, failure)


def _log_ignored(request_id: Any) -> None:
    if request_id is None:
        log.warning("the provider sent an error with no id: ignored")
    else:
        log.warning("the provider answered request %d, which isn't pending: ignored", request_id)


def _no_kind(value: Any) -> ProviderFailure:
    """The violation of a message that is no request, notification or response, with the schema path."""
    _, found = contract.receive("", value)
    if found:
        return wire.violation_failure(found, "the message")
    return host_failure(PROVIDER_PROTOCOL_VIOLATION, "the message is no request, notification or response")


def provider_error_failure(error: dict[str, Any]) -> ProviderFailure:
    """A provider's own error as a failure with the code `provider.<name>` (FR-065)."""
    data = error["data"]
    return provider_failure(
        data["code"],
        sinks.cap(error["message"], sinks.ERROR_MESSAGE_BYTES),
        detail=sinks.error_extras(data),
    )
