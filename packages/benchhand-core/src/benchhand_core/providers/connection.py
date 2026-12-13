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

Deferred to the next block (bhn-mol-psm3.1): the `maxInFlight` queue, `$/progress` and `$/log` forwarding, the
`outDir` rule, the `shutdown` and `exit` exchange with its timers, and deadlines for a hook request.
`close()` here stops the provider by the supervisor's rules, and a bound runs only on `initialize`.
"""

from __future__ import annotations

import itertools
import logging
import threading
from collections.abc import Callable
from concurrent.futures import Future
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any

from benchhand_contracts.provider_manifest import ProviderManifest
from benchhand_provider import contract, framing

from benchhand_core.providers import negotiation, wire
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
HOST_VERSION = "0"  # STUB(bhn-mol-psm3.1): the host's version string, for `initialize`'s host.version


@dataclass(frozen=True)
class HookRequest:
    """One call of a declared hook: its kind and id, and the params of its contract (FR-063: the host carries them
    as they are)."""

    kind: str
    hook_id: str
    params: dict[str, Any]


@dataclass
class _Pending:
    method: str
    future: Future[Any]
    on_result: Callable[[Any], Any] | None = None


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


class Connection:
    """A provider process that has been told nothing yet. `start()` negotiates; `call()` sends hook requests."""

    def __init__(
        self,
        process: ProviderProcess,
        manifest: ProviderManifest,
        *,
        project_root: Path,
        initialize_seconds: float = INITIALIZE_SECONDS,
    ) -> None:
        self._process = process
        self._manifest = manifest
        self._project_root = project_root
        self._initialize_seconds = initialize_seconds
        self._lock = threading.Lock()
        self._write_lock = threading.Lock()
        self._ids = itertools.count(1)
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

    def call(self, request: HookRequest) -> Future[Any]:
        """Send a hook request and return its future: the validated result, or a `ProviderFailure`. Raises one,
        before anything is sent, when the connection isn't ready or the provider didn't declare the hook (FR-005,
        FR-008), or when the params break the schema (FR-009)."""
        if not self._ready:
            raise RuntimeError("no hook request before initialize and initialized have completed")
        if (request.kind, request.hook_id) not in self.negotiated.hooks:
            name = qualified_hook(self._manifest.name, request.kind, request.hook_id)
            raise provider_failure("hook-missing", f"the provider didn't declare the hook {name}")
        return self._send(contract.hook_method(request.kind, request.hook_id), request.params)

    def close(self) -> None:
        """Stop the provider and fail what is pending with `provider-exited`. Idempotent."""
        self._closing = True
        self._end(host_failure(PROVIDER_EXITED, "the connection was closed"), kill=False, settle=False)
        self._process.close()
        if self._reader.is_alive():
            self._reader.join(READER_JOIN_SECONDS)

    # ---- sending

    def _send(self, method: str, params: Any, on_result: Callable[[Any], Any] | None = None) -> Future[Any]:
        with self._lock:
            if self._terminal is not None:
                raise self._terminal
            request_id = next(self._ids)
            future: Future[Any] = Future()
            self._pending[request_id] = _Pending(method, future, on_result)
        message = {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}
        try:
            self._write("Request", message, wire.params_payload(method))
        except ProviderFailure:
            with self._lock:
                self._pending.pop(request_id, None)
            raise
        return future

    def _notify(self, method: str) -> None:
        self._write("Notification", {"jsonrpc": "2.0", "method": method}, None)

    def _answer(self, message: dict[str, Any], envelope: str) -> None:
        self._write(envelope, message, None)

    def _write(self, envelope: str, message: dict[str, Any], payload: wire.Payload | None) -> None:
        body = wire.encode(message, envelope, payload)
        if len(body) > self._limit:
            raise provider_failure(
                "message-too-large", f"the message is {len(body)} bytes, over the limit of {self._limit}"
            )
        try:
            with self._write_lock:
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
        error = provider_error("invalid-request", "the host accepts no request from a provider")
        self._answer({"jsonrpc": "2.0", "id": message["id"], "error": error}, "ErrorResponse")

    def _on_notification(self, value: Any, body: bytes) -> None:
        message = wire.accept_envelope(value, body, "Notification", any_method=True)
        method = message["method"]
        if method not in contract.METHODS:
            self._drop_once(method)
            return
        wire.accept_payload(message, body, "Notification", wire.params_payload(method))
        log.debug("a %s notification of the provider is dropped: nothing consumes it yet", method)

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
            pending.future.set_exception(failure)
        elif pending is None:
            _log_ignored(request_id)
        else:
            try:
                outcome(pending, message, body)
            except ProviderFailure as failure:
                pending.future.set_exception(failure)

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
            return self._pending.pop(request_id, None)

    def _accept_initialize(self, reply: dict[str, Any]) -> negotiation.Negotiated:
        """Runs on the reader thread, so the limit the reply fixes applies to the next frame it reads."""
        negotiated = negotiation.accept_reply(self._manifest, reply, framing.DEFAULT_MAX_MESSAGE_BYTES)
        self._negotiated = negotiated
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
        for item in pending.values():
            if not item.future.done():
                item.future.set_exception(first)
        return first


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


def provider_error(code: str, message: str) -> dict[str, Any]:
    """An error object for a reply of the host, from the contract's numeric codes."""
    return {"code": contract.error_codes()[code], "message": message, "data": {"code": code}}


def provider_error_failure(error: dict[str, Any]) -> ProviderFailure:
    """A provider's own error as a failure with the code `provider.<name>` (FR-065)."""
    data = error["data"]
    return provider_failure(
        data["code"],
        error["message"],
        detail={key: data[key] for key in ("supported", "fix", "detail") if key in data} or None,
    )
