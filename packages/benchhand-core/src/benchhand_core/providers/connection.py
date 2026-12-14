# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""One provider process from `initialize` to its end: framing, negotiation and request ids (FR-003, FR-005 to FR-010).

`Connection` reads the provider's standard output on a thread of its own, frame by frame, with the runtime's
`framing` and the limits of protocol section 1: 1 MiB before `initialize` completes, then the negotiated
`maxMessageBytes`. A framing error, an unparsable body, a message past the transport limits of section 1 (read
or not), a message that can't be attributed to a request and breaks the schema, and any byte outside a frame
are fatal: the host kills the provider's process group and fails every pending request with
`provider-protocol-violation` (FR-003). Every message's envelope is validated before it is routed or ignored. A
message of a known request that breaks the schema fails that request alone, with the schema path (FR-009). Two
messages are ignored once their envelope validates: a response to an id nobody waits for (FR-010), and a
notification of a method the schema doesn't name (protocol section 5).

The reader dispatches on the message kind through a table of handlers. It starts once `initialize` is written,
so nothing it answers can go out first (FR-005). `start()` runs the handshake and returns when `initialize` and `initialized` have completed; `call()` refuses before that, and refuses a hook the
provider didn't declare before anything is sent (FR-005, FR-008).

A hook request holds one of the provider's `maxInFlight` slots (at most 16) from the moment it is sent until its
answer. A request that finds none waits in a queue of `providers.request_queue_length`; one that would wait past
it fails at once with `provider-busy`, and a waiter whose caller cancels its future leaves the queue at once, with
nothing sent (FR-010, FR-075; `admission.py`). Ids are assigned under the write lock, when a request is encoded
and written, so they reach the wire in increasing order and a waiter that is cancelled or refused uses none. A
request's params are copied when it is called, so a caller that changes them later changes nothing that is sent.
`$/progress` goes to the callback of the request's caller, and `$/log` to the host log and,
when the client set a logging level, to the MCP sink (FR-011, FR-012). Every path of a request is absolute and each
live request has its own `outDir` (FR-013).

Each pending request's future has one owner, the path that takes it out of the table of pending requests: the
reader for its answer, the connection's end, or a write that failed. A future is completed only through a guarded
set, so a path that comes second never raises and the end always fails every request that is left.

`close()` follows protocol section 2: `shutdown` with a reply timer, `exit`, and a kill of the group when the
provider is still there 2 s later (FR-022). Close stops hook admission and hook transmission at once, and a second
`close()` waits for the first. `shutdown` is sent only when a `maxInFlight` slot is free; with every slot taken the
host goes straight to `exit` and the kill rule. The host writes `shutdown` and `exit` on threads of their own and
only waits for them, so a write that blocks on a provider that stopped reading never holds off the kill (FR-075).

Deferred: the byte caps of T013's sinks beyond what the schema already bounds (`$/log` text at 4000 characters,
`$/progress` messages at 500), and deadlines for a hook request (T011, bhn-mol-psm3.x).
"""

from __future__ import annotations

import copy
import dataclasses
import logging
import subprocess
import threading
from collections.abc import Callable
from concurrent.futures import Future, InvalidStateError
from concurrent.futures import TimeoutError as FutureTimeout
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any

from benchhand_contracts.provider_manifest import ProviderManifest
from benchhand_provider import contract, framing
from benchhand_provider.errors import ProtocolError

from benchhand_core.config.provider_limits import ENTRIES
from benchhand_core.providers import negotiation, wire
from benchhand_core.providers.admission import Admission, busy_out_dir, out_dir_key
from benchhand_core.providers.diagnostics import (
    PROVIDER_EXITED,
    PROVIDER_PROTOCOL_VIOLATION,
    PROVIDER_TIMEOUT,
    ProviderFailure,
    host_failure,
    provider_failure,
    qualified_hook,
)
from benchhand_core.providers.process import ProviderProcess

log = logging.getLogger("benchhand.providers")

INITIALIZE_SECONDS = (
    60.0  # STUB(bhn-mol-psm3.1): the `initialize` reply timer of protocol section 8, in Deadlines
)
READER_JOIN_SECONDS = 2.0  # for the reader to see its pipe close
STDERR_SETTLE_SECONDS = 0.5  # for the stderr reader to deliver what the provider wrote before it ended
SHUTDOWN_SECONDS = float(ENTRIES["providers.shutdown_timeout_s"].default)  # FR-022, the registry's entry
EXIT_SECONDS = (
    2.0  # protocol section 2: the wait after `exit` before the group is killed; no setting changes it
)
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


@dataclass
class _Pending:
    method: str
    future: Future[Any]
    on_result: Callable[[Any], Any] | None = None
    hook: bool = False  # a hook request holds a slot and its outDir until it is answered
    out_dir: str | None = None
    progress: ProgressCallback | None = None
    fraction: float | None = None


def message_kind(value: Any) -> str | None:
    """Which handler reads a message: `request`, `notification`, `response` or `error`; None for the rest."""
    if not isinstance(value, dict):
        return None
    if "method" in value:
        return "request" if "id" in value else "notification"
    if "result" in value:
        return "response"
    return "error" if "error" in value else None


def _write_all(stream: IO[bytes], data: bytes) -> None:
    view = memoryview(data)
    while view:
        written = stream.write(view)
        view = view[written:]


def _fail(future: Future[Any], failure: ProviderFailure) -> None:
    """Fail `future` unless it is complete already: a path that comes second gives way and doesn't raise."""
    with suppress(InvalidStateError):
        future.set_exception(failure)


def _snapshot(params: dict[str, Any]) -> dict[str, Any]:
    """A copy of a request's params, so that a change the caller makes after `call()` changes nothing that is
    sent. A value that can't be copied isn't JSON either: the original is kept, and the schema check refuses it."""
    try:
        return copy.deepcopy(params)
    except Exception:
        return params


def _closed_failure() -> ProviderFailure:
    return host_failure(PROVIDER_EXITED, "the connection was closed")


class Connection:
    """A provider process that has been told nothing yet. `start()` negotiates; `call()` sends hook requests."""

    def __init__(
        self,
        process: ProviderProcess,
        manifest: ProviderManifest,
        *,
        project_root: Path,
        initialize_seconds: float = INITIALIZE_SECONDS,
        mcp_log: McpLogSink | None = None,
    ) -> None:
        self._process = process
        self._manifest = manifest
        self._project_root = project_root
        self._initialize_seconds = initialize_seconds
        self._lock = threading.Lock()
        self._write_lock = threading.Lock()  # held from a request's id to the end of its write
        self._close_lock = threading.Lock()  # one close at a time: a second waits for the first
        self._next_id = 1
        self._closed = False
        self._admission: Admission[_Waiter] | None = None
        self._queue_length = REQUEST_QUEUE_LENGTH
        self._out_dirs: set[str | None] = (
            set()
        )  # the outDirs of the live requests; None is the one the schema refuses
        self._mcp_log = mcp_log
        self._client_log_level: str | None = None
        self._pending: dict[int, _Pending] = {}
        self._terminal: ProviderFailure | None = None
        self._closing = False
        self._ready = False
        self._limit = framing.PRE_INITIALIZE_LIMIT
        self._negotiated: negotiation.Negotiated | None = None
        self._dropped: set[str] = set()
        self._handlers: dict[str, Callable[[Any, bytes], None]] = {
            "request": self._on_request,
            "notification": self._on_notification,
            "response": self._on_response,
            "error": self._on_error,
        }
        self._reader = threading.Thread(target=self._read_loop, name="provider-reader", daemon=True)

    @property
    def negotiated(self) -> negotiation.Negotiated:
        """What `start()` negotiated. Raises RuntimeError before it."""
        if self._negotiated is None:
            raise RuntimeError("the connection has not completed initialize")
        return self._negotiated

    # ---- the handshake and the calls

    def start(self) -> negotiation.Negotiated:
        """`initialize`, its reply checked against the host's offer and the manifest, then `initialized`. Raises the
        `ProviderFailure` that stops the load; the provider is stopped then (FR-005 to FR-007). The reader starts
        only once `initialize` is written, so no answer of the host's to a provider that writes first can precede
        it."""
        try:
            future = self._send(
                "initialize",
                negotiation.initialize_params(
                    self._manifest, self._project_root, HOST_VERSION, framing.DEFAULT_MAX_MESSAGE_BYTES
                ),
                on_result=self._accept_initialize,
            )
            self._reader.start()
            negotiated = future.result(timeout=self._initialize_seconds)
            self._notify("initialized")
        except FutureTimeout:
            raise self._stop(
                host_failure(PROVIDER_TIMEOUT, "the provider didn't answer initialize in time")
            ) from None
        except ProviderFailure as failure:
            raise self._stop(failure) from None
        self._ready = True
        return negotiated

    def call(self, request: HookRequest, *, progress: ProgressCallback | None = None) -> Future[Any]:
        """Send a hook request and return its future: the validated result, or a `ProviderFailure`. Raises one,
        before anything is sent, when the connection isn't ready or has ended, the provider didn't declare the
        hook, a path isn't absolute or another live request has the `outDir` (FR-005, FR-008, FR-013), the params
        break the schema (FR-009), or the provider's queue is full (`provider-busy`, FR-075).

        With every slot taken the request waits, and the future is its handle: cancelling it while it waits takes
        it out of the queue with nothing sent. `progress` gets each `$/progress` of the request, in order, on the
        reader's thread (FR-011)."""
        if not self._ready:
            raise RuntimeError("no hook request before initialize and initialized have completed")
        if (request.kind, request.hook_id) not in self.negotiated.hooks:
            name = qualified_hook(self._manifest.name, request.kind, request.hook_id)
            raise provider_failure("hook-missing", f"the provider didn't declare the hook {name}")
        params = _snapshot(request.params)
        waiter = _Waiter(dataclasses.replace(request, params=params), Future(), out_dir_key(params), progress)
        if self._admit(waiter):
            self._send_admitted(waiter)
        else:
            self._check_queued(waiter)
            waiter.future.add_done_callback(lambda done: self._withdraw(waiter, done))
        return waiter.future

    def set_client_log_level(self, level: str | None) -> None:
        """The level the MCP client asked logging at, or None for none. `$/log` goes to the MCP sink only with a
        level, and only from that level up (FR-012). Raises ValueError for a level MCP doesn't know."""
        if level is not None and level not in MCP_LEVELS:
            raise ValueError(f"unknown logging level {level!r}")
        self._client_log_level = level

    def close(self) -> None:
        """Stop the provider and fail what is pending with `provider-exited`. Idempotent, and a second call waits
        for the first. A provider that is up gets protocol section 2: `shutdown` with a reply timer when a
        `maxInFlight` slot is free, then `exit`, and its group is killed when it is still there 2 s later (FR-022).
        From the first call on no hook request is admitted or sent, and the requests that wait for a slot fail at
        once, with nothing sent. The timers run whether or not a write to the provider blocks."""
        with self._close_lock:
            if self._closed:
                return
            try:
                self._close_now()
            finally:
                self._closed = True

    def _close_now(self) -> None:
        closed = _closed_failure()
        graceful, slot_free = self._begin_close(closed)
        if graceful:
            self._shutdown(send_shutdown=slot_free)
        self._end(closed, kill=False, settle=False)
        self._process.close()
        if self._reader.is_alive():
            self._reader.join(READER_JOIN_SECONDS)

    def _begin_close(self, closed: ProviderFailure) -> tuple[bool, bool]:
        """The close transition, in one step under the lock: no hook is admitted or sent from here, and the
        waiters leave the queue and fail. Whether the handshake is due, and whether `shutdown` has a slot: no hook
        can take one after this, so the answer holds."""
        with self._lock:
            graceful = self._ready and self._terminal is None
            self._closing = True
            waiting = self._drain_waiters()
            slot_free = self._admission is not None and self._admission.free
        _fail_unsent(waiting, closed)
        return graceful, slot_free

    def _shutdown(self, *, send_shutdown: bool) -> None:
        """`shutdown`, its reply awaited for the timer, then `exit`, then the process awaited for 2 s before the
        group is killed. Both messages are written on threads of their own: this thread only waits, so a write
        that blocks can't hold off the kill. With every slot taken, `shutdown` would be one request too many: the
        host goes straight to `exit`."""
        if send_shutdown:
            reply = self._send_in_background("shutdown")
            with suppress(ProviderFailure, FutureTimeout):
                reply.result(timeout=SHUTDOWN_SECONDS)
        else:
            log.info("every maxInFlight slot of the provider is taken: exit without shutdown")
        self._in_background(lambda: self._notify("exit"))
        try:
            self._process.wait(EXIT_SECONDS)
        except subprocess.TimeoutExpired:
            log.warning("the provider is still up %s s after exit: its group is killed", EXIT_SECONDS)
            self._process.kill()

    def _send_in_background(self, method: str) -> Future[Any]:
        """Send a request of the host's own on a thread of its own, and return its future at once. A failure to
        send fails the future."""
        entry = _Pending(method, Future())
        self._in_background(lambda: self._transmit(_message_maker(method, None), entry))
        return entry.future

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
        when a slot frees. The id is a stand-in: the real one is assigned when it is sent."""
        try:
            self._encode(self._request_message(1, waiter))
        except ProviderFailure:
            self._withdraw(waiter, None)
            raise

    def _withdraw(self, waiter: _Waiter, done: Future[Any] | None) -> None:
        """A waiter leaves the queue: its caller cancelled it (`done` is its cancelled future), or it was judged
        unfit. Nothing was sent for it."""
        if done is not None and not done.cancelled():
            return
        with self._lock:
            assert self._admission is not None
            if self._admission.withdraw(waiter):
                self._out_dirs.discard(waiter.out_dir)

    def _release(self, out_dir: str | None) -> None:
        """A request that held a slot is over: give its `outDir` back and hand the slot to the next waiter."""
        with self._lock:
            self._out_dirs.discard(out_dir)
            successor = None
            if self._admission is not None and self._terminal is None:
                successor = self._admission.leave()
        if successor is not None:
            threading.Thread(
                target=self._send_queued, args=(successor,), name="provider-send", daemon=True
            ).start()

    def _send_queued(self, waiter: _Waiter) -> None:
        """Send a waiter that was given a slot, on a thread of its own: the reader mustn't block on a write while
        the provider blocks on writing to it. A failure has completed the future already, through the path that
        owns it."""
        with suppress(ProviderFailure):
            self._send_admitted(waiter)

    def _send_admitted(self, waiter: _Waiter) -> None:
        """Send a request that holds a slot. A waiter cancelled in the instant before gives its slot on; a
        failure to send gives the slot and the `outDir` back and is raised."""
        if not waiter.future.set_running_or_notify_cancel():
            self._release(waiter.out_dir)
            return
        try:
            self._send_request(waiter)
        except ProviderFailure:
            self._release(waiter.out_dir)
            raise

    def _fail_waiters(self, failure: ProviderFailure) -> None:
        """Fail every request that waits for a slot with `failure`; nothing was sent for them."""
        with self._lock:
            waiting = self._drain_waiters()
        _fail_unsent(waiting, failure)

    def _drain_waiters(self) -> list[_Waiter]:
        """Every waiter out of the queue, with its `outDir` given back. The caller holds the lock."""
        waiting = self._admission.drain() if self._admission is not None else []
        for waiter in waiting:
            self._out_dirs.discard(waiter.out_dir)
        return waiting

    # ---- sending

    def _request_message(self, request_id: int, waiter: _Waiter) -> dict[str, Any]:
        method = contract.hook_method(waiter.request.kind, waiter.request.hook_id)
        return {"jsonrpc": "2.0", "id": request_id, "method": method, "params": waiter.request.params}

    def _send_request(self, waiter: _Waiter) -> None:
        method = contract.hook_method(waiter.request.kind, waiter.request.hook_id)
        entry = _Pending(method, waiter.future, hook=True, out_dir=waiter.out_dir, progress=waiter.progress)
        self._transmit(lambda request_id: self._request_message(request_id, waiter), entry)

    def _send(self, method: str, params: Any, on_result: Callable[[Any], Any] | None = None) -> Future[Any]:
        entry = _Pending(method, Future(), on_result)
        self._transmit(_message_maker(method, params), entry)
        return entry.future

    def _transmit(self, make: Callable[[int], dict[str, Any]], entry: _Pending) -> None:
        """Give `entry` the next id, register it and write its request, all under the write lock, so ids reach
        the wire in increasing order. An id is taken only once the request is encoded, so a refused one leaves no
        gap. Raises the failure that stops it, with `entry` forgotten and its future failed by its owner."""
        with self._write_lock:
            try:
                request_id = self._next_id
                body = self._encode(make(request_id))
                self._register(request_id, entry)
            except ProviderFailure as failure:
                _fail(entry.future, failure)  # nothing else knows of it yet
                raise
            try:
                self._write_locked(body)
            except ProviderFailure as failure:
                self._disown(request_id, failure)
                raise

    def _register(self, request_id: int, entry: _Pending) -> None:
        """Take `request_id` for `entry`. Raises when the connection ended, or for a hook once close began."""
        with self._lock:
            if self._terminal is not None:
                raise self._terminal
            if entry.hook and self._closing:
                raise _closed_failure()
            self._pending[request_id] = entry
            self._next_id = request_id + 1

    def _disown(self, request_id: int, failure: ProviderFailure) -> None:
        """A write failed: fail its request, unless the connection's end took it out of the table first and owns
        it."""
        with self._lock:
            entry = self._pending.pop(request_id, None)
        if entry is not None:
            _fail(entry.future, failure)

    def _notify(self, method: str) -> None:
        self._write("Notification", {"jsonrpc": "2.0", "method": method}, None)

    def _answer(self, message: dict[str, Any], envelope: str) -> None:
        self._write(envelope, message, None)

    def _encode(self, message: dict[str, Any]) -> bytes:
        """The checked body of a request, within the negotiated limit."""
        return self._body("Request", message, wire.params_payload(message["method"]))

    def _body(self, envelope: str, message: dict[str, Any], payload: wire.Payload | None) -> bytes:
        body = wire.encode(message, envelope, payload)
        if len(body) > self._limit:
            raise provider_failure(
                "message-too-large", f"the message is {len(body)} bytes, over the limit of {self._limit}"
            )
        return body

    def _write(self, envelope: str, message: dict[str, Any], payload: wire.Payload | None) -> None:
        self._write_body(self._body(envelope, message, payload))

    def _write_body(self, body: bytes) -> None:
        with self._write_lock:
            self._write_locked(body)

    def _write_locked(self, body: bytes) -> None:
        """Write one frame; the caller holds the write lock."""
        try:
            _write_all(self._process.stdin, framing.encode_frame(body))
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
            self._stop(host_failure(PROVIDER_PROTOCOL_VIOLATION, f"framing error on standard output: {exc}"))
        except (OSError, ValueError):
            self._ended("the provider's output failed")  # closed under us, or the process ended
        except Exception:
            log.exception("the host failed to read a message of the provider")
            self._stop(
                provider_failure("internal-error", "the host failed to read a message of the provider")
            )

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
        if callback is not None:
            self._call_out("progress callback", callback, params)

    def _on_log(self, params: dict[str, Any]) -> None:
        """`$/log` goes to the host log as a structured record of the text and its byte count, and to the MCP
        sink only when the client set a logging level the message reaches (FR-012). The schema bounds the text
        (FR-073); the host neither scans nor changes it."""
        level, text = params["level"], params["message"]
        size = len(text.encode("utf-8", "surrogatepass"))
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
            callback(*args)
        except Exception:
            log.exception("the %s raised", what)

    def _drop_once(self, method: str) -> None:
        if method not in self._dropped:
            self._dropped.add(method)
            log.warning("a notification of an unknown method from the provider is dropped: %r", method[:80])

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
            _fail(pending.future, failure)
        elif pending is None:
            _log_ignored(request_id)
        else:
            try:
                outcome(pending, message, body)
            except ProviderFailure as failure:
                _fail(pending.future, failure)

    def _result_of(self, pending: _Pending, message: dict[str, Any], body: bytes) -> None:
        accepted = wire.accept_payload(message, body, "SuccessResponse", wire.result_payload(pending.method))
        result = accepted["result"]
        pending.future.set_result(pending.on_result(result) if pending.on_result else result)

    def _error_of(self, pending: _Pending, message: dict[str, Any], body: bytes) -> None:
        error = message["error"]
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
        and is returned. The one that ends it kills the group when asked, adds the stderr tail (after the
        provider's end, `settle` waits a moment for the reader to deliver what it wrote last) and fails the
        pending requests."""
        with self._lock:
            existing = self._terminal
            if existing is None:
                self._terminal = failure
        if existing is not None:
            return existing
        first = failure
        if kill and not self._closing:
            self._process.kill()
        if settle:
            self._process.stderr.wait_closed(STDERR_SETTLE_SECONDS)
        first.stderr_tail = self._process.stderr.tail()
        with self._lock:
            pending, self._pending = self._pending, {}
        self._fail_waiters(first)
        for item in pending.values():
            _fail(item.future, first)
        return first


def _message_maker(method: str, params: Any) -> Callable[[int], dict[str, Any]]:
    """The request of the host's own `method`, for the id it is given."""

    def message(request_id: int) -> dict[str, Any]:
        body = {"jsonrpc": "2.0", "id": request_id, "method": method}
        return {**body, "params": params} if params is not None else body

    return message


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
        error["message"],
        detail={key: data[key] for key in ("supported", "fix", "detail") if key in data} or None,
    )
