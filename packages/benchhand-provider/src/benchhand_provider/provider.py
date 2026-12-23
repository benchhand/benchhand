# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The provider runtime: lifecycle, dispatch, cancellation and hook registration (protocol sections 2-9).

Three kinds of thread share the work:

- the main thread reads and dispatches the host's messages and never writes, so a cancel, ``exit`` or end
  of input is never stuck behind a slow hook or a host that stopped reading;
- each hook request runs on a thread of its own;
- one writer thread owns standard output. Every frame goes through its queue, so queue order is wire order.

A hook request is ``running`` until its reply is queued (``replying``) and ``answered`` once the writer has
written that frame. Whether a reply or a notification may still be sent is decided under one lock, in the
same step that queues it, so no ``$/progress`` follows its request's reply. ``shutdown`` is answered only
after the reply of every hook it cancelled, and ``request-cancelled`` only when the hook has stopped: a hook
that ignores a cancel leaves its request, and ``shutdown``, pending, and the host's kill rule applies
(protocol sections 2 and 8). The runtime's only timer bounds the provider's own at-exit functions
(``AT_EXIT_SECONDS``).

The only entry point is :meth:`Provider.run`, which serves the process's own standard streams: the runtime
offers no way to load a provider into another program's process (FR-041).
"""

from __future__ import annotations

import logging
import os
import queue
import sys
import threading
import time
import traceback
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Any, NoReturn

from benchhand_contracts.models.common.runtime_schema import RuntimeReport
from benchhand_contracts.models.provider.protocol_schema import (
    ErrorResponse,
    HookDecl,
    HookParamsBase,
    HookResultBase,
    InitializeParams,
    InitializeResult,
    Limits,
    Needs,
    Notification,
    SuccessResponse,
)

from . import contract, framing
from .cli import CliCommands, CliHandler
from .context import Context, Request
from .digest import ENV_KEY_VARIABLE, CodeDigestError, code_digest, default_code_roots
from .errors import WINDOWS_REFUSAL, ProtocolError, RuleViolation

log = logging.getLogger("benchhand_provider")

Hook = Callable[[HookParamsBase, Context], HookResultBase]
_Handler = Callable[[Any, Context], HookResultBase]

PROTOCOL_MIN = 1
PROTOCOL_MAX = contract.protocol_version()
DEFAULT_MIN_PROTOCOL_VERSION = 1
CLI_RUN = "cli/run"

EXIT_AFTER_SHUTDOWN = 0
EXIT_OTHERWISE = 1
AT_EXIT_SECONDS = 1.0
"""How long the functions registered with :meth:`Provider.at_exit` have, together, before the provider exits
without the rest: half the host's exit timer, after which it kills the process group (FR-022). Fixed, not a
setting."""
_AT_EXIT_NOTE_SECONDS = 0.1
"""The last part of ``AT_EXIT_SECONDS``, kept for the one line that says the at-exit functions ran out of time."""

RUNNING, REPLYING, ANSWERED = "running", "replying", "answered"


def _no_needs() -> Needs:
    return Needs(freecad=False, chromium=False, network=False)


@dataclass(frozen=True)
class ProviderOptions:
    """What a provider declares in its ``initialize`` reply besides its name, version and hooks.

    It must agree with the provider's ``benchhand-provider.toml`` (protocol section 3, manifest agreement).
    """

    needs: Needs = field(default_factory=_no_needs)
    required_features: tuple[str, ...] = ()
    optional_features: tuple[str, ...] = ("progress", "artifacts", "cancel", "project-root")
    max_in_flight: int = 1
    """The provider's ``maxInFlight``; the host keeps at most that many requests pending (section 8)."""
    max_message_bytes: int = framing.DEFAULT_MAX_MESSAGE_BYTES
    """The provider's ``maxMessageBytes``: it may lower the host's proposal, never raise it (section 1)."""


@dataclass
class _Call:
    """A hook request the host is waiting on."""

    request_id: int
    method: str
    cancelled: threading.Event = field(default_factory=threading.Event)
    state: str = RUNNING
    settled: threading.Event = field(default_factory=threading.Event)
    """Set once the reply is written."""


@dataclass(frozen=True)
class _Frame:
    body: bytes
    call: _Call | None = None
    """The hook request this frame answers; it counts as answered once the frame is written."""


class _Writer:
    """The only writer of standard output."""

    def __init__(self, stdout: IO[bytes], settle: Callable[[_Call], None]) -> None:
        self._out = stdout
        self._settle = settle
        self._queue: queue.SimpleQueue[_Frame | None] = queue.SimpleQueue()
        self._broken = False
        self._thread = threading.Thread(target=self._run, name="writer", daemon=True)
        self._thread.start()

    def put(self, frame: _Frame) -> None:
        """Queue a frame. Callers that decide whether a frame may go hold the runtime's lock."""
        self._queue.put(frame)

    def stop(self, timeout: float) -> bool:
        """Write the frames queued so far, then end the thread; whether it ended within ``timeout``. A process
        exits without this (:meth:`Provider.run`); a host that serves in-process, as the tests do, calls it."""
        self._queue.put(None)
        self._thread.join(timeout)
        return not self._thread.is_alive()

    def _run(self) -> None:
        while (frame := self._queue.get()) is not None:
            if not self._broken:
                self._write(framing.encode_frame(frame.body))
            if frame.call is not None:
                self._settle(frame.call)

    def _write(self, data: bytes) -> None:
        view = memoryview(data)
        try:
            while view:
                written = self._out.write(view)
                view = view[written if written is not None else len(view) :]
            self._out.flush()
        except (OSError, ValueError):
            log.error("the host closed standard output")
            self._broken = True


class Provider:
    """Register hooks with :meth:`hook` and ``cli`` entries with :meth:`cli`, then call :meth:`run`."""

    def __init__(
        self,
        name: str,
        version: str,
        options: ProviderOptions | None = None,
        *,
        code_roots: Sequence[Path | str] | None = None,
        runtime: RuntimeReport | None = None,
    ) -> None:
        self.name, self.version = name, version
        self.runtime = runtime
        """The runtime report ``initialize`` sends once per process, such as FreeCAD's version and its addons'
        commits; ``None`` sends none. A provider whose runtime is known only after it starts sets it before
        :meth:`run` (spec 010, FR-029; spec 015, FR-033)."""
        self.code_roots = tuple(Path(r) for r in code_roots) if code_roots is not None else None
        """The folders the code digest covers; ``None`` is the package of the entry module (FR-029)."""
        self._code_digest: str | None = None
        self.options = options or ProviderOptions()
        self._limits(self.options.max_message_bytes)  # fails now on limits initialize can't declare
        self._hooks: dict[str, tuple[HookDecl, _Handler]] = {}
        self._cli = CliCommands()
        self._limit = framing.PRE_INITIALIZE_LIMIT
        self._state = "new"  # new -> ready -> shutdown
        self._initialized = False
        self._granted: frozenset[str] = frozenset()
        self._calls: dict[int, _Call] = {}
        self._highest_id = 0
        """The highest request id received: ids count up and are never reused on a connection (section 8)."""
        self._lock = threading.Lock()
        self._exiting = False
        """Set once the provider begins to exit, at ``exit``, end of input or a framing error. No frame is queued
        from then on: a hook that answers while the at-exit functions run sends nothing, and the host fails its
        request with ``provider-exited`` (spec 010 FR-023). Frames queued before then remain eligible to be written; the
        exit doesn't wait to drain them."""
        self._writer: _Writer | None = None
        self._dropped_methods: set[str] = set()
        self._at_exit: list[Callable[[], None]] = []
        self._routes: dict[str, Callable[[int, Any], None]] = {
            "initialize": self._initialize,
            "shutdown": self._shutdown,
        }

    # Registration -------------------------------------------------------------

    def hook(self, kind: str, hook_id: str) -> Callable[[Hook], Hook]:
        """Register ``fn(params, ctx) -> HookResultBase`` as the hook ``<kind>/<hook_id>``.

        ``cli/run`` has typed params of its own: register its entries with :meth:`cli`."""
        decl, method = self._declare(kind, hook_id)
        if method == CLI_RUN:
            raise ValueError("register cli/run commands with Provider.cli")

        def register(fn: Hook) -> Hook:
            self._register(method, decl, fn)
            return fn

        return register

    def cli(self, command: str) -> Callable[[CliHandler], CliHandler]:
        """Register ``fn(params, ctx) -> HookResultBase`` for the ``cli`` entry ``command``.

        ``params`` is the contract's ``CliRunParams``: ``params.input.command`` and ``params.input.args``."""
        decl, method = self._declare("cli", "run")

        def register(fn: CliHandler) -> CliHandler:
            first = not self._cli
            self._cli.add(command, fn)
            if first:
                self._register(method, decl, self._cli.run)
            return fn

        return register

    def at_exit(self, fn: Callable[[], None]) -> Callable[[], None]:
        """Register ``fn()`` to run just before the process exits, however the exit comes:
        ``exit``, end of input or a framing error. Hooks may still run then.

        ``fn`` ends what the provider's own hooks started, such as child processes and their scratch files.
        Functions run in the order registered, on a thread of their own, and together have ``AT_EXIT_SECONDS``:
        the provider then exits without waiting for the rest, as the host kills its process group 2 s after
        ``exit`` (FR-022). One that raises anything, ``SystemExit`` included, is logged to standard error and the
        next runs; the exit status stays the protocol's. A hook that answers once the exit has begun sends no reply,
        and the host fails its request with ``provider-exited`` (FR-023)."""
        self._at_exit.append(fn)
        return fn

    def _run_at_exit(self) -> None:
        """Run the at-exit functions until they are done or ``AT_EXIT_SECONDS`` pass. Nothing here waits past
        that: a function, or a line to a standard error nobody reads, blocked for good only keeps its own
        thread."""
        if not self._at_exit:
            return
        deadline = time.monotonic() + AT_EXIT_SECONDS
        cutoff = deadline - _AT_EXIT_NOTE_SECONDS
        if not _bounded(lambda: self._call_at_exit(cutoff), cutoff):
            _bounded(_note_at_exit_overdue, deadline)

    def _call_at_exit(self, cutoff: float) -> None:
        """Call the at-exit functions in order; none starts at or past ``cutoff`` (``time.monotonic``), when the
        provider no longer waits for them."""
        for fn in self._at_exit:
            if time.monotonic() >= cutoff:
                return
            try:
                fn()
            except BaseException:  # SystemExit and KeyboardInterrupt too: the rest still run
                log.error("an at-exit function failed:\n%s", traceback.format_exc())

    @staticmethod
    def _declare(kind: str, hook_id: str) -> tuple[HookDecl, str]:
        decl = HookDecl.model_validate({"kind": kind, "id": hook_id})
        method = contract.hook_method(kind, hook_id)
        if method not in contract.HOOK_METHODS:
            raise ValueError(f"{method} is not a hook method of the provider protocol")
        return decl, method

    def _register(self, method: str, decl: HookDecl, fn: _Handler) -> None:
        if method in self._hooks:
            raise ValueError(f"hook registered twice: {method}")
        self._hooks[method] = (decl, fn)

    # Entry point --------------------------------------------------------------

    def run(self) -> NoReturn:
        """Serve on the process's standard streams and exit with the protocol's exit status.

        Refuses to start on native Windows (FR-069). The process exits as soon as standard input closes
        (protocol section 2, FR-022), once the functions registered with :meth:`at_exit` have run or run out of
        time."""
        refuse_windows()
        frames = claim_stdout()
        logging.basicConfig(stream=sys.stderr, level=logging.INFO)
        # Exit at once: hook threads may still run, and the writer may be blocked on a host that stopped
        # reading; neither may hold up the exit. Only the provider's own at-exit functions run first.
        status = self._serve(sys.stdin.buffer, frames)
        try:
            self._run_at_exit()
        finally:
            os._exit(status)

    def _serve(self, stdin: IO[bytes], stdout: IO[bytes]) -> int:
        """Run the lifecycle on the given streams and return the exit status. Frames may still be queued
        for ``stdout`` when it returns."""
        if not self._hooks:
            raise ValueError("register at least one hook before serving")
        self._code_digest = self._digest_code()  # once per process, before any ``initialize`` reply
        self._writer = _Writer(stdout, self._settle)
        while True:
            status = self._step(stdin)
            if status is not None:
                with self._lock:
                    self._exiting = True
                return status

    def _digest_code(self) -> str | None:
        """The code digest; ``None`` when the code can't be covered, and ``initialize`` then omits it."""
        roots = self.code_roots if self.code_roots is not None else default_code_roots()
        try:
            return code_digest(roots, os.environ.get(ENV_KEY_VARIABLE, ""))
        except CodeDigestError as error:
            log.warning("no code digest: %s", error)
            return None

    def _step(self, stdin: IO[bytes]) -> int | None:
        """Read and dispatch one message; the exit status once the provider is done.

        At end of input it returns at once, pending hooks or not (FR-022). That needs the main thread to
        run: a native hook that holds the GIL keeps it from running, and the host's kill of the process
        group covers that case (FR-024, bead bhn-oqqf)."""
        try:
            body = framing.read_frame(stdin, lambda: self._limit)
            if body is None:
                return self._exit_status()
            message = framing.loads_strict(body)
        except framing.ParseError as exc:
            self._send_error(None, ProtocolError("parse-error", str(exc)))
            return None
        except framing.FramingError as exc:
            log.error("framing error from the host: %s", exc)
            return EXIT_OTHERWISE
        except (OSError, ValueError):
            return self._exit_status()
        return self._dispatch(message)

    # Dispatch -------------------------------------------------------------------

    def _exit_status(self) -> int:
        return EXIT_AFTER_SHUTDOWN if self._state == "shutdown" else EXIT_OTHERWISE

    def _dispatch(self, message: Any) -> int | None:
        if not isinstance(message, dict):
            what = "a batch is not a valid message" if isinstance(message, list) else "a message is an object"
            self._send_error(None, ProtocolError("invalid-request", what))
            return None
        if "method" in message:
            if "id" in message:
                self._dispatch_request(message)
                return None
            return self._notification(message)
        if "id" in message and ("result" in message or "error" in message) and _is_response(message):
            log.info("dropped a response: v1 providers send no requests")
        else:
            # It claims no request (no method and id pair), so its refusal names none: an id it carries may
            # be a settled request's, or a pending shutdown's, and neither may get a second answer (FR-056).
            self._send_error(None, ProtocolError("invalid-request", "no method"))
        return None

    def _dispatch_request(self, message: dict[str, Any]) -> None:
        request_id = _request_id(message)
        if request_id is not None and not self._claim_id(request_id):
            # The id null: the id is not above the highest one this connection has seen, so it may name a
            # request that had an answer of its own, or a skipped lower id that never had a request. Either
            # way it is refused (section 8, FR-056).
            what = f"request id {request_id} was already used on this connection"
            self._send_error(None, ProtocolError("invalid-request", what))
            return
        try:
            self._request(message)
        except ProtocolError as exc:
            self._send_error(request_id, exc)

    def _claim_id(self, request_id: int) -> bool:
        """Whether ``request_id`` is above every id received so far, recording it when it is. Ids count up
        from 1 and are never reused on a connection (protocol section 8), so an id at or below the highest
        is refused without dispatch: a replayed request never runs its hook twice."""
        if request_id <= self._highest_id:
            return False
        self._highest_id = request_id
        return True

    def _request(self, message: dict[str, Any]) -> None:
        method = message.get("method")
        message, found = contract.receive("Request", message)
        # An unknown method string is method-not-found below, not an invalid envelope.
        problems = [v for v in found if not (v.pointer == "/method" and isinstance(method, str))]
        transport = framing.transport_problem(message)
        if problems or transport is not None or not framing.is_integer(message.get("id")):
            reason = problems[0].message if problems else transport or "the id must be an integer"
            where = _where(problems[0]) if problems else None
            raise ProtocolError("invalid-request", f"not a valid request: {reason}", detail=where)
        assert isinstance(method, str)
        self._gate(method)
        route = self._routes.get(method)
        if route is not None:
            route(message["id"], message.get("params"))
        elif method in self._hooks:
            self._start_call(message["id"], method, message.get("params"))
        elif method in contract.METHODS and method not in contract.HOOK_METHODS:
            raise ProtocolError("invalid-request", f"{method} is not a request")
        else:
            raise ProtocolError("method-not-found", f"no hook {method}")  # unknown, or a hook not registered

    def _gate(self, method: str) -> None:
        """Only ``initialize`` before ``initialize``, and nothing after ``shutdown`` (protocol section 2)."""
        if method == "initialize":
            return
        if self._state == "new":
            raise ProtocolError("not-initialized", "send initialize first")
        if self._state == "shutdown":
            raise ProtocolError("invalid-request", "the provider is shut down")

    def _notification(self, message: dict[str, Any]) -> int | None:
        method = str(message.get("method"))
        message, found = contract.receive("Notification", message)
        if found or framing.transport_problem(message) is not None:
            if method not in self._dropped_methods:
                self._dropped_methods.add(method)
                log.info("dropped the notification %s", method)
            return None
        if method == "exit":
            return self._exit_status()
        if method == "initialized" and self._state == "ready":
            with self._lock:
                self._initialized = True
        elif method == "$/cancelRequest":
            self._cancel(message.get("params"))
        return None

    # Lifecycle ------------------------------------------------------------------

    def _initialize(self, request_id: int, params: Any) -> None:
        if self._state != "new":
            raise ProtocolError("invalid-request", "initialize was already answered")
        params, found = contract.receive("InitializeParams", params)
        if found:
            raise ProtocolError("invalid-params", f"initialize params: {found[0]}", detail=_where(found[0]))
        init = InitializeParams.model_validate(params)
        version = _common_version(init)
        offered = set(init.capabilities.features)
        missing = [f for f in self.options.required_features if f not in offered]
        if missing:
            raise ProtocolError(
                "required-feature-missing",
                f"the host lacks the required feature {missing[0]}",
                detail={"features": missing},
            )
        proposed = init.limits.max_message_bytes or framing.DEFAULT_MAX_MESSAGE_BYTES
        limit = min(proposed, self.options.max_message_bytes)
        features = (*self.options.required_features, *self.options.optional_features)
        granted = frozenset(f for f in features if f in offered)
        identity = {"name": self.name, "version": self.version}
        if self._code_digest is not None:
            identity["codeDigest"] = self._code_digest
        reported = {} if self.runtime is None else {"runtime": contract.to_wire(self.runtime)}
        result = InitializeResult.model_validate(
            {
                "protocolVersion": version,
                "provider": identity,
                "hooks": [contract.to_wire(decl) for decl, _ in self._hooks.values()],
                "features": {
                    "required": list(self.options.required_features),
                    "optional": list(self.options.optional_features),
                },
                "limits": contract.to_wire(self._limits(limit)),
                "needs": contract.to_wire(self.options.needs),
                **reported,
            }
        )
        reply = self._checked_result(request_id, "InitializeResult", contract.to_wire(result))
        body, as_given = self._encode_reply(reply)
        with self._lock:
            self._put(_Frame(body))
        if as_given and "result" in reply:
            # Only a successful reply commits the negotiation: after a failed one, hooks stay refused as
            # before initialize, and the lower limit binds both directions only once initialize completes.
            self._granted = granted
            self._limit = limit
            self._state = "ready"

    def _limits(self, limit: int) -> Limits:
        return Limits.model_validate({"maxMessageBytes": limit, "maxInFlight": self.options.max_in_flight})

    def _shutdown(self, request_id: int, _params: Any) -> None:
        """Cancel every hook in flight, and answer ``null`` once each has been answered."""
        self._state = "shutdown"
        with self._lock:
            pending = list(self._calls.values())
        for call in pending:
            call.cancelled.set()
        threading.Thread(
            target=self._finish_shutdown, args=(request_id, pending), name="shutdown", daemon=True
        ).start()

    def _finish_shutdown(self, request_id: int, pending: list[_Call]) -> None:
        for call in pending:
            call.settled.wait()
        body = self._encode(_success(request_id, None))
        with self._lock:
            self._put(_Frame(body))

    # Hook calls -------------------------------------------------------------------

    def _start_call(self, request_id: int, method: str, params: Any) -> None:
        params, found = contract.receive(contract.params_definition(method), params)
        if found:
            raise ProtocolError("invalid-params", f"{method} params: {found[0]}", detail=_where(found[0]))
        value = contract.params_value(method, params)
        call = _Call(request_id, method)
        with self._lock:
            self._calls[request_id] = call
        threading.Thread(
            target=self._run_call, args=(call, value), name=f"hook-{request_id}", daemon=True
        ).start()

    def _run_call(self, call: _Call, params: Any) -> None:
        _, fn = self._hooks[call.method]
        out_dir = Path(params.out_dir)
        request = Request(call.request_id, out_dir, self._granted, call.cancelled, self._limit)
        ctx = Context(request, lambda method, notification: self._notify_about(call, method, notification))
        try:
            result = contract.to_wire(fn(params, ctx))
            self._check_artifacts(result, out_dir)
            self._answer(call, result=result)
        except ProtocolError as exc:
            self._answer(call, error=exc)
        except Exception as exc:  # a hook bug, or a refused rule, must not kill the provider
            log.error("%s failed:\n%s", call.method, "".join(traceback.format_exception(exc)))
            self._answer(
                call, error=ProtocolError("internal-error", f"{call.method} failed: {type(exc).__name__}")
            )

    def _check_artifacts(self, result: Any, out_dir: Path) -> None:
        """Artifacts need the ``artifacts`` feature (section 3), and writes stay in ``outDir`` (section 4)."""
        artifacts = result.get("artifacts", []) if isinstance(result, dict) else []
        if artifacts and "artifacts" not in self._granted:
            raise RuleViolation(
                "the result carries artifacts, but the host didn't offer the artifacts feature"
            )
        for artifact in artifacts:
            path = Path(str(artifact.get("path", "")))
            if not path.resolve().is_relative_to(out_dir.resolve()):
                raise RuleViolation("an artifact path in the result is not under outDir")

    def _cancel(self, params: Any) -> None:
        params, found = contract.receive("CancelParams", params)
        if found or not framing.is_integer(params.get("id")):
            log.info("dropped an invalid $/cancelRequest")
            return
        with self._lock:
            call = self._calls.get(params["id"])
        if call is not None:
            call.cancelled.set()

    def _answer(self, call: _Call, *, result: Any = None, error: ProtocolError | None = None) -> None:
        """Queue the one reply to a hook request. A reply that can't be built or serialised, such as an error
        whose ``detail`` isn't JSON, is answered with a plain ``internal-error`` for the same id: the request
        must not stay pending."""
        try:
            body = self._encode(self._reply(call, result, error))
        except Exception:
            log.error("%s: its reply can't be serialised:\n%s", call.method, traceback.format_exc())
            failed = ProtocolError("internal-error", f"{call.method} failed: its reply can't be serialised")
            body = self._encode(_failure(call.request_id, failed))
        with self._lock:
            call.state = REPLYING
            self._put(_Frame(body, call))

    def _reply(self, call: _Call, result: Any, error: ProtocolError | None) -> dict[str, Any]:
        if error is None:
            return self._checked_result(call.request_id, contract.result_definition(call.method), result)
        return _failure(call.request_id, error)

    def _settle(self, call: _Call) -> None:
        """Called by the writer once a reply frame is written."""
        with self._lock:
            call.state = ANSWERED
            self._calls.pop(call.request_id, None)
        call.settled.set()

    # Writing --------------------------------------------------------------------------

    def _notify_about(self, call: _Call, method: str, params: dict[str, Any]) -> None:
        """Send a notification about a hook in flight, or raise :class:`RuleViolation` (FR-056): only after
        ``initialized``, and only while the request is in flight."""
        found = contract.check("ProgressParams" if method == "$/progress" else "LogParams", params)
        message = contract.envelope(Notification, {"jsonrpc": "2.0", "method": method, "params": params})
        whole = contract.check("", message)
        problem = str(found[0]) if found else str(whole[0]) if whole else framing.transport_problem(message)
        body = framing.dumps(message)
        if problem is None and len(body) > self._limit:
            problem = f"it exceeds {self._limit} bytes"
        if problem is not None:
            raise RuleViolation(f"an invalid {method}: {problem}")
        with self._lock:
            if not self._initialized:
                raise RuleViolation(f"no {method} before the host sends initialized")
            if call.state != RUNNING:
                raise RuleViolation(f"{method} about request {call.request_id}, which isn't in flight")
            if method == "$/progress" and "progress" not in self._granted:
                return
            self._put(_Frame(body))

    def _checked_result(self, request_id: int, definition: str, result: Any) -> dict[str, Any]:
        found = contract.check(definition, result)
        problem = str(found[0]) if found else framing.transport_problem(result)
        if problem is not None:
            log.error("refusing to send an invalid %s: %s", definition, problem)
            error = ProtocolError("internal-error", f"the provider produced an invalid {definition}")
            return _failure(request_id, error)
        return _success(request_id, result)

    def _send_error(self, request_id: int | None, error: ProtocolError) -> None:
        """An error that answers no hook. Its id is null when that id is in flight: the hook's reply is the
        request's one answer (FR-056)."""
        with self._lock:
            if request_id in self._calls:
                request_id = None
            body = self._encode(_failure(request_id, error))
            self._put(_Frame(body))

    def _encode(self, message: dict[str, Any]) -> bytes:
        """The body of a reply, checked whole: the envelope against the contract, its depth and integers
        (protocol section 1), and its size. A reply that fails becomes an ``internal-error``, or
        ``message-too-large``, for the same id, so nothing invalid reaches standard output."""
        return self._encode_reply(message)[0]

    def _encode_reply(self, message: dict[str, Any]) -> tuple[bytes, bool]:
        """:meth:`_encode`, and whether the body is ``message`` itself rather than an error in its place."""
        found = contract.check("", message)
        problem = str(found[0]) if found else framing.transport_problem(message)
        if problem is not None:
            log.error("refusing to send an invalid reply: %s", problem)
            unsendable = ProtocolError(
                "internal-error", "the provider produced a reply that can't go on the wire"
            )
            message = _failure(_request_id(message), unsendable)
        body = framing.dumps(message)
        if len(body) > self._limit:
            too_large = ProtocolError("message-too-large", f"the reply exceeds {self._limit} bytes")
            return framing.dumps(_failure(message.get("id"), too_large)), False
        return body, problem is None

    def _put(self, frame: _Frame) -> None:
        """Queue ``frame``, unless the exit has begun; the caller holds the runtime's lock. A reply dropped then
        leaves its request unanswered, and settled, so a pending ``shutdown`` doesn't wait for it."""
        assert self._writer is not None
        if not self._exiting:
            self._writer.put(frame)
        elif frame.call is not None:
            log.info("the provider is exiting: request %s gets no reply", frame.call.request_id)
            self._calls.pop(frame.call.request_id, None)
            frame.call.settled.set()


def _common_version(init: InitializeParams) -> int:
    """The highest protocol version in both ranges (protocol section 3)."""
    highest = init.protocol_version
    lowest = init.min_protocol_version or DEFAULT_MIN_PROTOCOL_VERSION
    if highest < PROTOCOL_MIN or lowest > PROTOCOL_MAX or lowest > highest:
        error = ProtocolError(
            "protocol-version-unsupported", f"no common protocol version with {lowest}..{highest}"
        )
        error.supported = (PROTOCOL_MIN, PROTOCOL_MAX)
        raise error
    return min(highest, PROTOCOL_MAX)


def _bounded(fn: Callable[[], None], deadline: float) -> bool:
    """Run ``fn`` on a daemon thread and wait for it until ``deadline`` (``time.monotonic``) at most; whether it
    ended."""
    thread = threading.Thread(target=fn, name="at-exit", daemon=True)
    thread.start()
    thread.join(max(0.0, deadline - time.monotonic()))
    return not thread.is_alive()


def _note_at_exit_overdue() -> None:
    log.error(
        "the at-exit functions ran out of time after %s s; the provider exits without the rest",
        AT_EXIT_SECONDS,
    )


def refuse_windows() -> None:
    """Exit non-zero with :data:`WINDOWS_REFUSAL` on native Windows (FR-069, research R18)."""
    if sys.platform == "win32":
        print(WINDOWS_REFUSAL, file=sys.stderr)
        raise SystemExit(EXIT_OTHERWISE)


_CLAIMED: list[IO[bytes]] = []
_CLAIM_LOCK = threading.Lock()


def claim_stdout() -> IO[bytes]:
    """Keep standard output for frames and point everything else that writes there at standard error (FR-055).

    Descriptor 1 is duplicated for frames first, then made a copy of descriptor 2, and only then is Python's
    ``sys.stdout`` buffer flushed, so output buffered during imports or registration lands on standard
    error. Output already flushed to descriptor 1 (``print(..., flush=True)``, ``python -u``, a C library)
    can't be recalled: a provider whose imports may write there calls this first, before them. Later calls,
    including the one in :meth:`Provider.run`, return the same stream."""
    with _CLAIM_LOCK:
        if not _CLAIMED:
            frames = os.dup(1)
            os.dup2(2, 1)
            sys.stdout.flush()
            sys.stdout = sys.stderr
            _CLAIMED.append(os.fdopen(frames, "wb", buffering=0))
        return _CLAIMED[0]


def _success(request_id: int, result: Any) -> dict[str, Any]:
    """A success response through the generated model; a ``None`` result stays an explicit ``null``."""
    return contract.envelope(SuccessResponse, {"jsonrpc": "2.0", "id": request_id, "result": result})


def _failure(request_id: int | None, error: ProtocolError) -> dict[str, Any]:
    """An error response through the generated model; an id of ``None`` stays an explicit ``null``."""
    return contract.envelope(ErrorResponse, {"jsonrpc": "2.0", "id": request_id, "error": error.to_wire()})


def _is_response(message: dict[str, Any]) -> bool:
    """Whether ``message`` is a well-formed response, unknown fields aside (protocol section 9)."""
    definition = "SuccessResponse" if "result" in message else "ErrorResponse"
    return not contract.receive(definition, message)[1]


def _request_id(message: dict[str, Any]) -> int | None:
    value = message.get("id")
    if isinstance(value, int) and framing.is_integer(value) and 1 <= value <= framing.MAX_SAFE_INT:
        return value
    return None


def _where(violation: Any) -> dict[str, str]:
    return {"pointer": violation.pointer, "schemaPath": violation.schema_path}
