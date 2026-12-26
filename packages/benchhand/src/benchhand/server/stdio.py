# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The bounded stdio transport (spec 014, research R2; FR-015, FR-016, FR-038, FR-057, FR-058).

benchhand owns the input side of stdio. ``bounded_stdio_server`` claims file descriptor 0 the way the SDK's
``stdio_server`` does, through the SDK's own claim (a private duplicate serves the wire, ``/dev/null`` sits on 0),
reads one line at a time up to ``server.max_request_bytes``, and hands the SDK each parsed ``SessionMessage``. It
owns the write side too, claimed the same way on descriptor 1: each message is one compact JSON line, written and
flushed one at a time, as the SDK's own writer does, so a request is known to be answered only once its response is
on the wire.

- **The argument slice.** For each ``tools/call`` the reader keeps the ``arguments`` member's bytes as sent, found
  by a structural scan of the line that tracks string, escape and nesting state. Nothing is re-serialised. When the
  line repeats ``params`` or ``arguments``, the slice is the last occurrence, the one a last-wins parse dispatches.
- **The envelope.** Before anything else, the line is checked as strict JSON, last-wins, with every ``arguments``
  value of every ``params`` object, the shadowed ones included, swapped for ``{}``: everything outside those values
  must be JSON, ``NaN`` and the infinities refused and no number converted, or the line gets ``-32700``, whatever a
  later duplicate holds. Only the argument values aren't judged here: their bytes go to the chain, which judges
  them (FR-057). A line whose nested scan doesn't end where the top-level scan does is refused, never rewritten.
- **The placeholder.** For every ``tools/call`` whose ``params.name`` is a string, the SDK gets that envelope with
  each shadowed ``params`` value also set to ``{}``, so ``params.arguments`` is ``{}``, whatever was sent, and its
  params check always passes and the chain judges the
  slice (011 FR-036). No argument value is parsed here. A missing member keeps FR-015's empty object as its slice.
- **Ownership.** The slice travels with its request as the SDK's ``request_context``, a ``KeptRequest``, and is
  freed when the request ends: answered (the response passes the write side), unanswered (the SDK's
  ``on_request_unanswered``), or with the connection; a client's cancel frees the bytes at once. A request whose ``id`` is still in flight is
  refused (FR-057).
- **Settling.** A ``KeptRequest`` settles once: when its response was written and flushed, when it ended
  unanswered, or with the connection. ``KeptRequest.on_settled`` runs its hooks then. ``serve`` uses one to count a
  call in flight until its answer is on the wire, and ``on_request`` one per request admitted, ``initialize`` and
  ``tools/list`` too, so a shutdown never exits ahead of a reply it waits for (FR-006; bead bhn-zajv8).
- **End of input.** A client may write its requests and close stdin at once, so end of input leaves requests read
  and not yet answered. The SDK cancels every running handler when its read stream ends, so the read stream stays
  open until each request read has settled, and the replies are on the wire before the server stops. The end is told
  to ``on_end_of_input`` once each ``tools/call`` read has reached its handler (or after ``DISPATCH_WAIT_S``), so a
  call read before the end is admitted, not refused as arriving during shutdown (bead bhn-zajv8). The wait for the
  replies has no bound of its own: the shutdown that ``on_end_of_input`` starts waits for them through its grace,
  as ``on_request`` counts them, and ends the process by its exit deadline.
- **Over the bound.** The reader holds at most the bound, keeps the first 64 KiB, discards to the end of the line
  unkept, writes one stderr line with no request content, and answers ``-32600`` with ``data.code``
  ``server.request_too_large`` only when that prefix shows a readable top-level ``id``, a whole string or number
  token, even when the separator after it falls past the prefix (FR-038, FR-058). End of
  input, during a discard or not, ends the read stream, which starts shutdown. The reader drops each raw line once
  it is decoded, before it sends anything or reads again.
- **Protocol errors.** A line whose envelope isn't JSON gets ``-32700``; then a ``tools/call`` whose ``name`` isn't
  a string gets ``-32602``; JSON that isn't a JSON-RPC message gets ``-32600`` (FR-057). The reader hands each such
  refusal to a writer of its own and reads on, never waiting for its write, so a stdout nobody reads can't keep it
  from reading end of input and starting shutdown.
- **The initialize reply.** The SDK answers ``initialize`` in its read loop, which takes no message from the reader
  until that reply is sent, so its reply goes to the same writer, handed off unwaited, never to the write side's
  queue behind a write that holds (bead bhn-7uz9n). It ends its request once that writer takes it to write.
- **The bound.** At most ``PENDING_REFUSALS`` refusals wait to be written, and apart from them at most
  ``PENDING_HANDSHAKES`` initialize replies, so a backlog of refusals never takes the slot of the reply a client
  waits for to finish its handshake (PR #1254 review r1, P1). Past its bound a reply is dropped rather than waited for
  or held, and the first drop of the connection says so on stderr.
- **Stderr.** Each stderr line goes to a writer of its own, one daemon thread at a time that nothing waits for, so
  a stderr nobody reads can't keep the reader from end of input either (bead bhn-4yq0z). It holds at most
  ``PENDING_DIAGNOSTICS`` lines; past that bound a line is dropped and counted, and once the lines it holds are
  written, one more line says how many were dropped.

FR-016's re-serialised bytes apply only where a transport keeps none: none over stdio."""

from __future__ import annotations

import json
import re
import sys
import threading
from collections import deque
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass
from types import TracebackType
from typing import BinaryIO, Protocol, TextIO

import anyio
import anyio.to_thread
from mcp.server.stdio import _claim_fd, _open_stdin_diversion, _open_stdout_diversion, _UnownedTextWrapper
from mcp.shared._context_streams import create_context_streams
from mcp.shared._stream_protocols import ReadStream, WriteStream
from mcp.shared.dispatcher import coerce_request_id
from mcp.shared.jsonrpc_dispatcher import cancelled_request_id_from_params
from mcp.shared.message import ServerMessageMetadata, SessionMessage
from mcp_types import (
    INVALID_PARAMS,
    INVALID_REQUEST,
    PARSE_ERROR,
    ErrorData,
    JSONRPCError,
    JSONRPCNotification,
    JSONRPCRequest,
    JSONRPCResponse,
    RequestId,
    jsonrpc_message_adapter,
)
from pydantic import ValidationError

REQUEST_PREFIX_BYTES = 64 * 1024
"""How much of an over-bound line the reader keeps, to find its ``id`` (FR-038)."""
TOOLS_CALL = "tools/call"
INITIALIZE = "initialize"
"""The one request the SDK answers in its read loop (``inline_methods``)."""
CANCELLED = "notifications/cancelled"
REQUEST_TOO_LARGE = "server.request_too_large"
"""The ``data.code`` of the refusal of a request over the bound (FR-038)."""
DISPATCH_WAIT_S = 5.0
"""The longest the end of input waits for the ``tools/call`` requests read to reach their handlers, so a request the
SDK never dispatches can't keep the end from starting shutdown."""
PENDING_REFUSALS = 16
"""How many protocol-error refusals wait at most to be written, the reading going on meanwhile."""
PENDING_HANDSHAKES = 1
"""How many initialize replies wait at most to be written, in slots of their own that no refusal takes."""
PENDING_DIAGNOSTICS = 16
"""How many stderr lines a connection holds at most, the one being written among them."""
PLACEHOLDER = b"{}"
"""What the SDK sees as a ``tools/call``'s ``arguments``, and the slice of a call that sent none (FR-015)."""

_WHITESPACE = b" \t\r\n"
_STRING_STOP = re.compile(rb'["\\]')
_NESTING_STOP = re.compile(rb'["\[\]{}]')
_SCALAR = re.compile(rb"[^ \t\r\n,\]}]+")
_UNREADABLE = object()


class ArgumentsGone(Exception):
    """The request holds no arguments bytes: it isn't a ``tools/call``, it ended, or its bytes were taken."""


class Shutdown(Protocol):
    """What the transport tells the server's shutdown: ``benchhand.server.lifecycle.Lifecycle``."""

    def end_of_input(self) -> None:
        """The client's input ended, and each call read reached its handler."""

    def answering(self, method: str) -> Callable[[], None]:
        """A request of ``method`` was admitted; the hook given runs once it settles."""
        ...


class KeptRequest:
    """A request's server-owned context (FR-057): its id and, for a ``tools/call``, the ``arguments`` bytes as sent.
    It reaches the call handler as the SDK's ``request_context``. The bytes are handed over once, or freed when the
    request ends. Used on the event loop's thread only."""

    __slots__ = ("_arguments", "_hooks", "_noted", "_settled", "inline", "request_id")

    def __init__(self, request_id: RequestId, arguments: bytes | None, *, inline: bool = False) -> None:
        self.request_id = request_id
        self.inline = inline
        """Whether the SDK answers the request in its read loop: an ``initialize``."""
        self._arguments = arguments
        self._hooks: list[Callable[[], None]] = []
        self._noted: Callable[[bool], None] | None = None
        """Told of each change in what the request holds, and whether it settled; set by ``InFlightRequests``."""
        self._settled = False

    def on_settled(self, hook: Callable[[], None]) -> None:
        """Run ``hook`` once the request settles: its response written and flushed, or it ended unanswered or with
        the connection. At once when it settled already."""
        if self._settled:
            hook()
        else:
            self._hooks.append(hook)

    def settle(self) -> None:
        """The request is over: free its bytes and run its hooks, once."""
        self.free()
        hooks, self._hooks = self._hooks, []
        first = not self._settled
        self._settled = True
        for hook in hooks:
            hook()
        if first and self._noted is not None:
            self._noted(True)

    @property
    def holds_arguments(self) -> bool:
        """Whether the arguments bytes are still held: not taken and not freed."""
        return self._arguments is not None

    def take_arguments(self) -> bytes:
        """Hand over the arguments bytes, once. Raises ``ArgumentsGone`` when none are held, so a call whose bytes
        are gone is refused, never run on other bytes."""
        arguments, self._arguments = self._arguments, None
        if arguments is None:
            raise ArgumentsGone("the request holds no arguments bytes")
        if self._noted is not None:
            self._noted(False)
        return arguments

    def free(self) -> None:
        self._arguments = None
        if self._noted is not None:
            self._noted(False)


class InFlightRequests:
    """The requests of one connection, the stdio connection, that haven't ended, by id in the SDK's correlation
    domain (``"7"`` and ``7`` are one id). Used on the event loop's thread only."""

    def __init__(self, answering: Callable[[str], Callable[[], None]] | None = None) -> None:
        self._requests: dict[RequestId, KeptRequest] = {}
        self._answering = answering
        """Told the method of each request admitted; the hook it gives runs once that request settles."""
        self._unsettled = 0
        """How many admitted requests haven't settled: those in ``_requests``, and those answered whose response is
        still being written."""
        self._wake: anyio.Event | None = None

    def admit(self, request: KeptRequest, method: str) -> bool:
        """Track ``request``, of ``method``, or answer False when a request with its id is still in flight."""
        key = coerce_request_id(request.request_id)
        if key in self._requests:
            return False
        self._requests[key] = request
        self._unsettled += 1
        request._noted = self._noted  # noqa: SLF001 - the request and its registry are one unit
        if self._answering is not None:
            request.on_settled(self._answering(method))
        return True

    def _noted(self, settled: bool) -> None:
        if settled:
            self._unsettled -= 1
        if self._wake is not None:
            self._wake.set()

    def dispatched(self) -> bool:
        """Whether every request tracked has reached its handler, or ended: none still holds its arguments bytes."""
        return not any(request.holds_arguments for request in self._requests.values())

    def drained(self) -> bool:
        """Whether every request admitted has settled: its response is on the wire, or it ended unanswered."""
        return self._unsettled == 0

    async def until(self, done: Callable[[], bool]) -> None:
        """Wait until ``done`` holds, looking again at each change in the requests."""
        while not done():
            self._wake = anyio.Event()
            await self._wake.wait()

    def inline(self, request_id: RequestId) -> bool:
        """Whether ``request_id`` is in flight as a request the SDK answers in its read loop."""
        request = self._requests.get(coerce_request_id(request_id))
        return request is not None and request.inline

    def end(self, request: KeptRequest) -> None:
        """``request`` ended unanswered: settle it, and free its id unless a later request holds that id."""
        key = coerce_request_id(request.request_id)
        if self._requests.get(key) is request:
            del self._requests[key]
        request.settle()

    def cancelled(self, request_id: RequestId) -> None:
        """The client cancelled ``request_id``: its bytes are freed now, whether or not its call was dispatched,
        and its id stays in flight until the SDK settles the request."""
        request = self._requests.get(coerce_request_id(request_id))
        if request is not None:
            request.free()

    def answered(self, request_id: RequestId) -> KeptRequest | None:
        """A response to ``request_id`` is about to be written: that request ends, and its id is free. Gives the
        request, which the writer settles once the response is on the wire."""
        request = self._requests.pop(coerce_request_id(request_id), None)
        if request is not None:
            request.free()
        return request

    def end_all(self) -> None:
        """The connection ended: every request still tracked settles."""
        requests, self._requests = list(self._requests.values()), {}
        for request in requests:
            request.settle()


# -- the structural scan ------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Member:
    key: str
    start: int
    end: int


def _skip(data: bytes, at: int) -> int:
    while at < len(data) and data[at] in _WHITESPACE:
        at += 1
    return at


def _string_end(data: bytes, at: int) -> int | None:
    """The index after the string that opens at ``data[at]``, or None when the data ends first."""
    at += 1
    while (stop := _STRING_STOP.search(data, at)) is not None:
        if stop.group() == b'"':
            return stop.end()
        at = stop.end() + 1  # the escaped byte
    return None


def _nested_end(data: bytes, at: int) -> int | None:
    """The index after the object or array that opens at ``data[at]``, by nesting depth, or None when the data ends
    first. The content isn't judged: the chain's parser does that for an argument value."""
    depth = 0
    while (stop := _NESTING_STOP.search(data, at)) is not None:
        if stop.group() == b'"':
            end = _string_end(data, stop.start())
            if end is None:
                return None
            at = end
            continue
        depth += 1 if stop.group() in b"[{" else -1
        at = stop.end()
        if depth == 0:
            return at
    return None


def _value_end(data: bytes, at: int) -> int | None:
    if at >= len(data):
        return None
    if data[at] == ord('"'):
        return _string_end(data, at)
    if data[at] in b"[{":
        return _nested_end(data, at)
    scalar = _SCALAR.match(data, at)
    return None if scalar is None else scalar.end()


def _key(raw: bytes) -> str | None:
    try:
        key = json.loads(raw)
    except (ValueError, RecursionError):
        return None
    return key if isinstance(key, str) else None


def _member(data: bytes, at: int) -> _Member | None:
    if data[at : at + 1] != b'"':
        return None
    key_end = _string_end(data, at)
    key = None if key_end is None else _key(data[at:key_end])
    if key_end is None or key is None:
        return None
    colon = _skip(data, key_end)
    if data[colon : colon + 1] != b":":
        return None
    start = _skip(data, colon + 1)
    end = _value_end(data, start)
    return None if end is None else _Member(key, start, end)


def _complete(data: bytes, member: _Member) -> bool:
    """Whether the member's value is a whole token: a closed string, object or array, or a scalar that something
    follows, so no byte past the data could extend it."""
    return member.end < len(data) or data[member.start] in b'"[{'


def _members(data: bytes, at: int) -> tuple[list[_Member], int | None]:
    """The members of the object that opens at ``data[at]``, each one counted once its ``,`` or ``}`` follows, or,
    in data cut off after it, once its value is whole, and the index after the object, or None when the object is
    cut off or malformed before it closes."""
    members: list[_Member] = []
    at = _skip(data, at + 1)
    if data[at : at + 1] == b"}":
        return members, at + 1
    while (member := _member(data, at)) is not None:
        at = _skip(data, member.end)
        separator = data[at : at + 1]
        if not separator and _complete(data, member):
            members.append(member)  # its separator is past the data, as in an over-bound line's prefix
        if separator not in (b",", b"}"):
            break
        members.append(member)
        if separator == b"}":
            return members, at + 1
        at = _skip(data, at + 1)
    return members, None


def _last(members: list[_Member], key: str) -> _Member | None:
    return next((member for member in reversed(members) if member.key == key), None)


def _decoded(data: bytes, member: _Member | None) -> object:
    if member is None:
        return _UNREADABLE
    try:
        return json.loads(data[member.start : member.end])
    except (ValueError, RecursionError):
        return _UNREADABLE


def _readable_id(data: bytes, member: _Member | None) -> RequestId | None:
    """The value of an ``id`` member when it is a JSON-RPC id, an integer or a string, else None."""
    value = _decoded(data, member)
    if isinstance(value, str) or (isinstance(value, int) and not isinstance(value, bool)):
        return value
    return None


@dataclass(frozen=True)
class _Frame:
    """What the scan found in one line: its top-level members, the members of the last ``params`` when that is an
    object, the ``arguments`` members of every ``params`` object, shadowed or not, and the shadowed ``params``
    members."""

    line: bytes
    top: list[_Member]
    params: list[_Member]
    every_arguments: list[_Member]
    shadowed_params: list[_Member]

    @property
    def has_id(self) -> bool:
        return _last(self.top, "id") is not None

    @property
    def request_id(self) -> RequestId | None:
        return _readable_id(self.line, _last(self.top, "id"))

    @property
    def method(self) -> object:
        return _decoded(self.line, _last(self.top, "method"))

    @property
    def name(self) -> object:
        return _decoded(self.line, _last(self.params, "name"))

    def arguments(self) -> bytes:
        """The last ``arguments`` member's bytes as sent, or the empty object when there is none (FR-015)."""
        member = _last(self.params, "arguments")
        return PLACEHOLDER if member is None else self.line[member.start : member.end]

    def envelope(self) -> bytes:
        """The line with every ``arguments`` value of every ``params`` object set to ``{}``: the strict parse of it
        judges everything but the argument values, and never reads one."""
        return _placed(self.line, self.every_arguments)

    def dispatched(self) -> bytes:
        """The line the SDK parses for a ``tools/call``: the envelope with each shadowed ``params`` value, already
        judged, set to ``{}`` too, so a value the strict parse kept unconverted never reaches the SDK's parser."""
        last = [member for member in self.params if member.key == "arguments"]
        return _placed(self.line, sorted(self.shadowed_params + last, key=lambda member: member.start))


def _placed(line: bytes, members: list[_Member]) -> bytes:
    """``line`` with the value of each of ``members``, in order and disjoint, set to ``{}``."""
    pieces: list[bytes] = []
    at = 0
    for member in members:
        pieces += (line[at : member.start], PLACEHOLDER)
        at = member.end
    pieces.append(line[at:])
    return b"".join(pieces)


def _object_members(line: bytes, member: _Member) -> list[_Member] | None:
    """The members of ``member``'s value when it is an object, none when it isn't one, or None when it is an object
    that doesn't close exactly where the outer scan ended the member: the two scans disagree, so the line is
    refused unscanned, never rewritten."""
    if line[member.start : member.start + 1] != b"{":
        return []
    inner, closed = _members(line, member.start)
    return inner if closed == member.end else None


def _scan(line: bytes) -> _Frame | None:
    """The frame of a whole line, or None when the line isn't one delimitable JSON object."""
    start = _skip(line, 0)
    if line[start : start + 1] != b"{":
        return None
    top, end = _members(line, start)
    if end is None or _skip(line, end) != len(line):
        return None
    params = [member for member in top if member.key == "params"]
    inner: list[_Member] = []
    every_arguments: list[_Member] = []
    for member in params:
        found = _object_members(line, member)
        if found is None:
            return None
        inner = found
        every_arguments += [member for member in inner if member.key == "arguments"]
    return _Frame(line, top, inner, every_arguments, params[:-1])


def _no_constant(constant: str) -> object:
    raise ValueError(f"{constant} isn't JSON")


def _is_json(data: bytes) -> bool:
    """Whether ``data`` is strict JSON, duplicate keys last-wins: ``NaN`` and the infinities are refused, and no
    number is converted, so no digit limit applies."""
    try:
        json.loads(data, parse_constant=_no_constant, parse_int=str, parse_float=str, object_pairs_hook=dict)
    except (ValueError, RecursionError):
        return False
    return True


def prefix_id(prefix: bytes) -> RequestId | None:
    """The top-level ``id`` that the kept prefix of an over-bound line shows whole, or None (FR-038)."""
    start = _skip(prefix, 0)
    if prefix[start : start + 1] != b"{":
        return None
    top, _ = _members(prefix, start)
    return _readable_id(prefix, _last(top, "id"))


# -- the reader ---------------------------------------------------------------------------------------------------


def _error(
    request_id: RequestId | None, code: int, message: str, data: dict[str, str] | None = None
) -> JSONRPCError:
    error = (
        ErrorData(code=code, message=message)
        if data is None
        else ErrorData(code=code, message=message, data=data)
    )
    return JSONRPCError(jsonrpc="2.0", id=request_id, error=error)


def _not_a_message(error: ValidationError | None, request_id: RequestId | None) -> JSONRPCError:
    if error is not None and any(detail["type"] == "json_invalid" for detail in error.errors()):
        return _error(None, PARSE_ERROR, "Parse error")
    return _error(request_id, INVALID_REQUEST, "Invalid request")


def _unscanned(line: bytes) -> JSONRPCError:
    """The refusal of a line the scan couldn't delimit: ``-32700`` when it isn't JSON, else ``-32600``."""
    try:
        jsonrpc_message_adapter.validate_json(line, by_name=False)
    except ValidationError as error:
        return _not_a_message(error, None)
    return _not_a_message(None, None)  # the scan and the parser disagree: refused, never dispatched unsliced


@dataclass(frozen=True)
class _OverBound:
    prefix: bytes
    ended: bool
    """Whether input ended during the discard."""


class _Wire:
    """The write side: each message as one compact JSON line, written and flushed, one message at a time, as the
    SDK's ``stdio_server`` writes them."""

    def __init__(self, stdout: anyio.AsyncFile[str]) -> None:
        self._stdout = stdout
        self._one_at_a_time = anyio.Lock()

    async def send(self, item: SessionMessage) -> None:
        line = item.message.model_dump_json(by_alias=True, exclude_unset=True)
        async with self._one_at_a_time:
            await self._stdout.write(line + "\n")
            await self._stdout.flush()


class _Handoff:
    """The replies the read loops never wait for, protocol-error refusals and initialize replies: each waits here for
    a writer of its own, at most ``PENDING_REFUSALS`` refusals and ``PENDING_HANDSHAKES`` initialize replies, or is
    dropped, the first drop of the connection saying so on stderr."""

    def __init__(self, in_flight: InFlightRequests, stderr: _Stderr) -> None:
        self._send, self._receive = anyio.create_memory_object_stream[tuple[SessionMessage, bool]](
            PENDING_REFUSALS + PENDING_HANDSHAKES
        )
        self._waiting = {False: 0, True: 0}
        """How many replies wait, refusals under False and initialize replies under True."""
        self._in_flight = in_flight
        self._stderr = stderr
        self._dropped = False

    def hand(self, item: SessionMessage, *, answers: bool, what: str) -> None:
        """Hand ``item`` to the writer without waiting. When it ``answers`` an admitted request, an initialize, it
        waits in a slot of its own, and that request ends once the writer takes it, or now, unanswered, when it is
        dropped."""
        if self._waiting[answers] < (PENDING_HANDSHAKES if answers else PENDING_REFUSALS):
            try:
                self._send.send_nowait((item, answers))
            except (anyio.WouldBlock, anyio.ClosedResourceError, anyio.BrokenResourceError):
                pass
            else:
                self._waiting[answers] += 1
                return
        if answers:
            self._answered(item)
        if not self._dropped:
            self._dropped = True
            self._stderr.say(f"benchhand: dropped {what}: stdout isn't being read")

    def _answered(self, item: SessionMessage) -> None:
        request = self._in_flight.answered(_response_id(item))
        if request is not None:
            request.settle()

    def close(self) -> None:
        """No more replies: the writer writes those waiting, then ends."""
        self._send.close()

    async def write(self, wire: _Wire) -> None:
        """Write each reply handed over. A refusal answers no request the server admitted, so it ends none; an
        initialize reply ends its request before it is written and settles it once it is on the wire."""
        async with self._receive:
            async for item, answers in self._receive:
                self._waiting[answers] -= 1
                answered = self._in_flight.answered(_response_id(item)) if answers else None
                try:
                    await wire.send(item)
                finally:
                    if answered is not None:
                        answered.settle()


class _Stderr:
    """A connection's stderr lines, written in order to ``diagnostics`` by one daemon thread at a time that nothing
    waits for, so a full stderr holds only that thread. It holds at most ``PENDING_DIAGNOSTICS`` lines, the one being
    written among them; past that bound a line is dropped and counted, and once the lines it holds are written, one
    more says how many were dropped."""

    def __init__(self, diagnostics: TextIO) -> None:
        self._diagnostics = diagnostics
        self._lock = threading.Lock()
        self._held: deque[str] = deque()
        """The lines not yet written, the first being written; while any is held, a writer runs."""
        self._dropped = 0

    def say(self, line: str) -> None:
        """Hand ``line`` to the writer without waiting, or drop it when the writer holds its bound."""
        with self._lock:
            if len(self._held) >= PENDING_DIAGNOSTICS:
                self._dropped += 1
                return
            self._held.append(line)
            if len(self._held) > 1:
                return  # the writer that runs writes it
        threading.Thread(target=self._write, args=(line,), name="benchhand-diagnostic", daemon=True).start()

    def _write(self, line: str | None) -> None:
        while line is not None:
            with suppress(OSError, ValueError):  # a stderr closed or gone loses only the line
                print(line, file=self._diagnostics, flush=True)
            line = self._written()

    def _written(self) -> str | None:
        """Let go of the line just written: the next to write, the count of the drops once none is held, or None,
        the writer then ending."""
        with self._lock:
            self._held.popleft()
            if not self._held and self._dropped:
                self._held.append(f"benchhand: dropped {self._dropped} stderr lines: stderr isn't being read")
                self._dropped = 0
            return self._held[0] if self._held else None


def _response_id(item: SessionMessage) -> RequestId:
    message = item.message
    assert isinstance(message, JSONRPCResponse | JSONRPCError) and message.id is not None
    return message.id


class _Outgoing:
    """The write stream the SDK sends on: an initialize reply goes to the ``_Handoff``, unwaited, since the SDK's read
    loop waits for its send; every other message to the write side's queue."""

    def __init__(
        self, queue: WriteStream[SessionMessage], handoff: _Handoff, in_flight: InFlightRequests
    ) -> None:
        self._queue = queue
        self._handoff = handoff
        self._in_flight = in_flight

    async def send(self, item: SessionMessage, /) -> None:
        message = item.message
        if (
            isinstance(message, JSONRPCResponse | JSONRPCError)
            and message.id is not None
            and self._in_flight.inline(message.id)
        ):
            self._handoff.hand(item, answers=True, what="an initialize reply")
        else:
            await self._queue.send(item)

    async def aclose(self) -> None:
        await self._queue.aclose()

    async def __aenter__(self) -> _Outgoing:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        await self.aclose()


class _Reader:
    """Reads ``source`` one bounded line at a time and hands each message to ``incoming``, and each refusal of a line
    to ``handoff``, without waiting for its write."""

    def __init__(
        self,
        source: BinaryIO,
        max_request_bytes: int | Callable[[], int],
        handoff: _Handoff,
        in_flight: InFlightRequests,
        stderr: _Stderr,
    ) -> None:
        self._source = source
        self._bound_of = max_request_bytes if callable(max_request_bytes) else lambda: max_request_bytes
        """The bound in force, read as each line arrives: a server's follows the project it binds, never above the
        bound at start (FR-040)."""
        self._ceiling = self._bound_of()
        """The bound at start, which the reader holds at most of any line."""
        self._bound = self._ceiling
        self._handoff = handoff
        self._in_flight = in_flight
        self._stderr = stderr

    def _read_line(self) -> bytes | _OverBound | None:
        """The next line without its newline, holding at most the bound at start; ``_OverBound`` for one longer than
        the bound in force once it arrived, discarded to its newline; None at end of input. The bound in force is
        read after the line came, so a binding made while the reader waited for it applies to it."""
        line = self._bounded_line()
        if isinstance(line, bytes):
            self._bound = min(self._ceiling, max(1, self._bound_of()))
            if len(line) > self._bound:
                return _OverBound(line[:REQUEST_PREFIX_BYTES], ended=False)
        else:
            self._bound = self._ceiling
        return line

    def _bounded_line(self) -> bytes | _OverBound | None:
        """The next line without its newline, holding at most the bound at start; ``_OverBound`` for a longer one,
        discarded to its newline; None at end of input."""
        self._bound = self._ceiling
        line = self._source.readline(self._bound)
        if not line:
            return None
        if line.endswith(b"\n"):
            return line[:-1]
        if len(line) < self._bound:
            return line  # the last line, ended by end of input
        after = self._source.read(1)
        if after in (b"\n", b""):
            return line  # a line of exactly the bound
        prefix = line[:REQUEST_PREFIX_BYTES]
        del line
        return _OverBound(prefix, ended=self._discard())

    def _discard(self) -> bool:
        """Read to the end of the line, keeping nothing; True when input ends first."""
        while chunk := self._source.readline(REQUEST_PREFIX_BYTES):
            if chunk.endswith(b"\n"):
                return False
        return True

    async def run(self, incoming: WriteStream[SessionMessage | Exception]) -> None:
        """Read to the end of input and hand each message over. ``incoming`` stays open: the caller closes it."""
        while (read := await anyio.to_thread.run_sync(self._read_line, abandon_on_cancel=True)) is not None:
            ended = isinstance(read, _OverBound) and read.ended
            message = (
                self._over_bound(read.prefix) if isinstance(read, _OverBound) else self._message_of(read)
            )
            del read  # nothing of the raw line, arguments and all, is held past its decoding
            if isinstance(message, SessionMessage):
                await incoming.send(message)
            elif message is not None:
                self._handoff.hand(SessionMessage(message), answers=False, what="a protocol-error reply")
            del message
            if ended:
                return

    def _over_bound(self, prefix: bytes) -> JSONRPCError | None:
        """The refusal of an over-bound line, when its prefix shows its id."""
        self._stderr.say(f"benchhand: refused a request over server.max_request_bytes ({self._bound} bytes)")
        request_id = prefix_id(prefix)
        if request_id is None:
            return None
        return _error(request_id, INVALID_REQUEST, "Request too large", {"code": REQUEST_TOO_LARGE})

    def _message_of(self, line: bytes) -> SessionMessage | JSONRPCError | None:
        """The message for the SDK, or the reply that refuses the line, or None for a refused notification."""
        frame = _scan(line)
        if frame is None:
            return _unscanned(line)
        envelope = frame.envelope()
        if not _is_json(envelope):
            return _error(None, PARSE_ERROR, "Parse error")  # a later duplicate never repairs the envelope
        arguments: bytes | None = None
        if frame.method == TOOLS_CALL:
            if not isinstance(frame.name, str):
                refusal = _error(frame.request_id, INVALID_PARAMS, "Invalid params: name must be a string")
                return refusal if frame.has_id else None
            line, arguments = frame.dispatched(), frame.arguments()
        try:
            message = jsonrpc_message_adapter.validate_json(line, by_name=False)
        except ValidationError as error:
            return _not_a_message(error, frame.request_id)
        if isinstance(message, JSONRPCRequest):
            return self._request(message, arguments)
        if isinstance(message, JSONRPCNotification) and message.method == CANCELLED:
            cancelled = cancelled_request_id_from_params(message.params)
            if cancelled is not None:
                self._in_flight.cancelled(cancelled)
        return SessionMessage(message)

    def _request(self, message: JSONRPCRequest, arguments: bytes | None) -> SessionMessage | JSONRPCError:
        if (message.method == TOOLS_CALL) != (arguments is not None) or (
            arguments is not None and message.params is None
        ):
            return _error(message.id, INVALID_REQUEST, "Invalid request")  # the scan and the parser disagree
        if message.params is not None and arguments is not None:
            message.params["arguments"] = {}
        request = KeptRequest(message.id, arguments, inline=message.method == INITIALIZE)
        if not self._in_flight.admit(request, message.method):
            return _error(message.id, INVALID_REQUEST, "Invalid request: the id is already in flight")
        metadata = ServerMessageMetadata(
            request_context=request, on_request_unanswered=self._unanswered(request)
        )
        return SessionMessage(message, metadata)

    def _unanswered(self, request: KeptRequest) -> Callable[[], Awaitable[None]]:
        async def ended() -> None:
            self._in_flight.end(request)

        return ended


async def _relay(outgoing: ReadStream[SessionMessage], wire: _Wire, in_flight: InFlightRequests) -> None:
    """Write each outgoing message. A response ends its request before it is written, so its client may reuse the id
    once it reads the response, and settles it once it is on the wire, or once its write failed."""
    async with outgoing:
        async for item in outgoing:
            message = item.message
            answered = None
            if isinstance(message, JSONRPCResponse | JSONRPCError) and message.id is not None:
                answered = in_flight.answered(message.id)
            try:
                await wire.send(item)
            finally:
                if answered is not None:
                    answered.settle()


@asynccontextmanager
async def bounded_stdio_server(
    max_request_bytes: int | Callable[[], int],
    *,
    stdin: BinaryIO | None = None,
    stdout: anyio.AsyncFile[str] | None = None,
    diagnostics: TextIO | None = None,
    shutdown: Shutdown | None = None,
) -> AsyncIterator[tuple[ReadStream[SessionMessage | Exception], WriteStream[SessionMessage]]]:
    """Serve MCP over stdio, with requests read up to ``max_request_bytes`` each. Yields the read and write streams
    ``Server.run`` takes. With no ``stdin``, descriptor 0 is claimed as the SDK's transport claims it, and with no
    ``stdout`` descriptor 1. Diagnostics go to ``diagnostics``, stderr by default. ``shutdown`` is told the method
    of each request admitted, and the hook it gives runs once that request settles. The read stream ends at end of
    input, which ``shutdown`` is told of once the requests read have reached their handlers, and which ends the read
    stream only once each of them has settled. ``max_request_bytes`` may be read before each request instead, as a
    server whose bound project lowers the bound gives it (FR-040)."""
    if not callable(max_request_bytes) and max_request_bytes < 1:
        raise ValueError(f"max_request_bytes must be at least 1, not {max_request_bytes}")
    releases: list[Callable[[], None]] = []
    requests = InFlightRequests(None if shutdown is None else shutdown.answering)
    try:
        if stdin is None:
            stdin, release = _claim_fd(0, sys.stdin, "rb", _open_stdin_diversion)
            releases += [release] if release is not None else []
        if stdout is None:
            buffer, release = _claim_fd(1, sys.stdout, "wb", _open_stdout_diversion)
            releases += [release] if release is not None else []
            stdout = anyio.wrap_file(_UnownedTextWrapper(buffer, encoding="utf-8"))
        incoming_writer, incoming = create_context_streams[SessionMessage | Exception](0)
        queue, outgoing_reader = create_context_streams[SessionMessage](0)
        stderr = _Stderr(diagnostics or sys.stderr)
        handoff = _Handoff(requests, stderr)
        outgoing = _Outgoing(queue, handoff, requests)
        wire = _Wire(stdout)
        reader = _Reader(stdin, max_request_bytes, handoff, requests, stderr)
        async with anyio.create_task_group() as group:
            reading = anyio.CancelScope()

            async def read() -> None:
                with reading:
                    try:
                        await reader.run(incoming_writer)
                        with anyio.move_on_after(DISPATCH_WAIT_S):
                            await requests.until(requests.dispatched)
                        if shutdown is not None:
                            shutdown.end_of_input()
                        # The SDK cancels its handlers once the stream closes, so it closes after the last reply.
                        await requests.until(requests.drained)
                    finally:
                        incoming_writer.close()

            group.start_soon(read)
            group.start_soon(_relay, outgoing_reader, wire, requests)
            group.start_soon(handoff.write, wire)
            try:
                yield incoming, outgoing
            finally:
                reading.cancel()
                await outgoing.aclose()
                handoff.close()
    finally:
        requests.end_all()
        for release in reversed(releases):
            release()
