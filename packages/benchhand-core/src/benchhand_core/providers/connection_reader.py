# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A provider connection's reader: the frames it reads and dispatches, the replies it settles and the end it records.

`Connection` binds each function here as its method of the same name (spec 010, FR-022, FR-063)."""

from __future__ import annotations

import functools
import threading
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from benchhand_provider import contract, framing
from benchhand_provider.errors import ProtocolError

from benchhand_core.providers import negotiation, sinks, wire
from benchhand_core.providers.admission import Admission
from benchhand_core.providers.connection_waiters import (
    DROPPED_NAME_BYTES,
    DROPPED_NAMES,
    EXIT_OBSERVE_SECONDS,
    LOG_LEVELS,
    MCP_LEVELS,
    STDERR_SETTLE_SECONDS,
    _fail,
    _fail_unsent,
    _in_turn,
    _log_ignored,
    _no_kind,
    _Pending,
    log,
    message_kind,
    provider_error_failure,
)
from benchhand_core.providers.delivery import callbacks_run
from benchhand_core.providers.diagnostics import (
    INTERNAL_ERROR,
    PROVIDER_EXITED,
    PROVIDER_PROTOCOL_VIOLATION,
    ProviderFailure,
    displaced,
    host_failure,
    provider_failure,
)

if TYPE_CHECKING:
    from benchhand_core.providers.connection import Connection


def _read_loop(self: Connection) -> None:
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
        self._stop(host_failure(PROVIDER_PROTOCOL_VIOLATION, f"framing error on standard output: {shown}"))
    except (OSError, ValueError):
        self._ended("the provider's output failed")  # closed under us, or the process ended
    except Exception:
        log.exception("the host failed to read a message of the provider")
        self._stop(provider_failure(INTERNAL_ERROR, "the host failed to read a message of the provider"))


def _kill_group(self: Connection) -> None:
    """Kill the provider's group. The supervisor tells whether the provider had ended before it acted on the
    kill: an exit it saw first is the provider's own, a crash, though this thread had not seen it yet."""
    try:
        self._process.kill()
        if self._process.ended_on_its_own():
            with self._lock:
                self._host_killed = False
    finally:
        self._kill_settled.set()


def _await_exit(self: Connection) -> None:
    """The provider's output ended inside a frame, which it does when it ends part way through one: wait a
    moment for the provider to end, so that its exit is seen before the kill that cleans up (FR-027). Only the
    provider's own exit is awaited, not the end of its group's cleanup, which a slow helper can hold up."""
    self._process.command_exited(EXIT_OBSERVE_SECONDS)


def _dispatch(self: Connection, value: Any, body: bytes) -> None:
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


def _on_request(self: Connection, value: Any, body: bytes) -> None:
    """A request from the provider: in protocol 1 only the host sends them, so a valid one gets
    `invalid-request`, whatever its method (protocol section 5)."""
    message = wire.accept_envelope(value, body, "Request", any_method=True)
    error = ProtocolError("invalid-request", "the host accepts no request from a provider").to_wire()
    self._answer({"jsonrpc": "2.0", "id": message["id"], "error": error}, "ErrorResponse")


def _on_notification(self: Connection, value: Any, body: bytes) -> None:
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


def _on_progress(self: Connection, params: dict[str, Any]) -> None:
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


def _on_log(self: Connection, params: dict[str, Any]) -> None:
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


def _drop_once(self: Connection, method: str) -> None:
    """Log a notification of an unknown method once per method. The names kept are cut at
    `DROPPED_NAME_BYTES` and at most `DROPPED_NAMES` of them are held: once the set is full, that is logged
    once and nothing more is remembered."""
    name = sinks.cap(method, DROPPED_NAME_BYTES)
    if name in self._dropped:
        return
    if len(self._dropped) >= DROPPED_NAMES:
        if not self._dropped_full:
            self._dropped_full = True
            log.warning("%d unknown notification methods are dropped: no more are remembered", DROPPED_NAMES)
        return
    self._dropped.add(name)
    log.warning("a notification of an unknown method from the provider is dropped: %r", name)


def _on_response(self: Connection, value: Any, body: bytes) -> None:
    self._settle(value, body, "SuccessResponse", self._result_of)


def _on_error(self: Connection, value: Any, body: bytes) -> None:
    self._settle(value, body, "ErrorResponse", self._error_of)


def _settle(
    self: Connection,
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


def _refuse(self: Connection, pending: _Pending, failure: ProviderFailure) -> None:
    """Fail `pending` with `failure`. A refused `initialize` ends the connection first, here on the reader
    thread: the start that waits on it is on another thread, and the provider's exit, which this thread reads
    next, must not become the first reason the connection ended (FR-005, FR-023)."""
    if pending.method == "initialize":
        failure = self._stop(failure)
    _fail(pending.future, failure)


def _result_of(self: Connection, pending: _Pending, message: dict[str, Any], body: bytes) -> None:
    accepted = wire.accept_payload(message, body, "SuccessResponse", wire.result_payload(pending.method))
    result = accepted["result"]
    with callbacks_run():  # `on_result` and the future's done callbacks are the caller's
        pending.future.set_result(pending.on_result(result) if pending.on_result else result)


def _error_of(self: Connection, pending: _Pending, message: dict[str, Any], body: bytes) -> None:
    error = message["error"]
    with callbacks_run():
        pending.future.set_exception(
            negotiation.refusal_of_error(self._manifest, error)
            if pending.method == "initialize"
            else provider_error_failure(error)
        )


def _take(self: Connection, request_id: int) -> _Pending | None:
    """The pending request `request_id` names, taken out of the table; None when nobody waits for it."""
    with self._lock:
        pending = self._pending.pop(request_id, None)
    if pending is not None and pending.hook:
        self._release(pending.out_dir)
    return pending


def _accept_initialize(self: Connection, reply: dict[str, Any]) -> negotiation.Negotiated:
    """Runs on the reader thread, so the limit the reply fixes applies to the next frame it reads."""
    negotiated = negotiation.accept_reply(self._manifest, reply, framing.DEFAULT_MAX_MESSAGE_BYTES)
    self._negotiated = negotiated
    self._admission = Admission(negotiated.max_in_flight, self._queue_length)
    self._limit = negotiated.max_message_bytes
    return negotiated


def _ended(self: Connection, reason: str) -> ProviderFailure:
    """The provider's output or input ended. When the host didn't ask for it, the pending requests fail with
    `provider-exited` and the stderr tail (FR-023)."""
    return self._end(host_failure(PROVIDER_EXITED, f"the provider exited: {reason}"), kill=False, settle=True)


def _stop(self: Connection, failure: ProviderFailure) -> ProviderFailure:
    """Kill the provider's process group and fail every pending request with `failure` (FR-003). Returns the
    failure the connection ended with."""
    return self._end(failure, kill=True, settle=True)


def _end(self: Connection, failure: ProviderFailure, *, kill: bool, settle: bool) -> ProviderFailure:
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
    self: Connection, failure: ProviderFailure, *, kill: bool, settle: bool
) -> tuple[ProviderFailure, list[Callable[[], None]]]:
    """End the connection with `failure` unless it ended before. The one that ends it kills the group when
    asked, adds the stderr tail (after the provider's end, `settle` waits a moment for the reader to deliver
    what it wrote last) and takes the pending requests and the waiters. A kill of a process that had ended
    already only cleans up: the end stays the provider's own, a crash. The first reason, and what fails each
    of them, for the caller to run once it holds no lock. A kill marked as displacing the other requests
    (``displaced``) of a process the supervisor saw exit by itself first is no displacement: they fail as on a crash,
    unmarked, so their callers don't send them again (bead bhn-y8hlu)."""
    exited = kill and self._exited()
    if exited and displaced(failure):
        failure = host_failure(
            PROVIDER_EXITED, "the provider exited by itself while the host was stopping one of its requests"
        )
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


def _stderr_tail(self: Connection) -> bytes:
    """The ring's tail as displayed: valid UTF-8 within the configured `providers.stderr_tail_bytes`."""
    ring = self._process.stderr
    return sinks.stderr_tail(ring.tail(), ring.tail_bytes)


def _log_stderr_tail(self: Connection, tail: bytes) -> None:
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
