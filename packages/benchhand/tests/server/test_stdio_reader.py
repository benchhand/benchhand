# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The bounded stdio reader (spec 014, B2; research R2; FR-015, FR-016, FR-038, FR-057, FR-058; security review
S3, S4): the request bound, the argument slice and the placeholder.

Most tests run the SDK's low-level ``Server`` over ``bounded_stdio_server`` on two pipes, as a client sees it: the
test's tool handler records the name and arguments the SDK gave it and the bytes it took from its request. The
tests of the bytes the reader holds and of a cancel read the transport's streams directly."""

from __future__ import annotations

import io
import json
import math
import os
import queue
import subprocess
import sys
import textwrap
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any, BinaryIO

import anyio
import anyio.to_thread
import benchhand.server.stdio as stdio_module
import mcp_types as types
import pytest
from benchhand.server.stdio import ArgumentsGone, KeptRequest, bounded_stdio_server, prefix_id
from benchhand_contracts.models.config.benchhand_schema import ServerSettings
from mcp.server.lowlevel import Server
from mcp.shared.message import ServerMessageMetadata, SessionMessage
from wait_support import wait_until

BOUND = ServerSettings().max_request_bytes
"""``server.max_request_bytes``' default, 2 MiB."""
PREFIX = 64 * 1024
WAIT_S = 30.0
OK = {"content": [{"type": "text", "text": "ok"}], "isError": False}
TOO_LARGE_LINE = f"benchhand: refused a request over server.max_request_bytes ({BOUND} bytes)\n"
PENDING_STDERR = 16
"""How many stderr lines a connection holds at most, ``stdio.PENDING_DIAGNOSTICS``."""
INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 0,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "test", "version": "1"},
    },
}


@dataclass(frozen=True)
class Call:
    name: str
    sdk_arguments: dict[str, Any] | None
    kept: bytes


def call(request_id: int, name: str, arguments: bytes | None) -> bytes:
    """A ``tools/call`` line of ``name`` with ``arguments`` as sent, or with no ``arguments`` member for None."""
    member = b"" if arguments is None else b',"arguments":' + arguments
    return b'{"jsonrpc":"2.0","id":%d,"method":"tools/call","params":{"name":"%s"%s}}' % (
        request_id,
        name.encode(),
        member,
    )


def padded(request_id: int, size: int) -> bytes:
    """A ``tools/call`` line of exactly ``size`` bytes, its bulk in ``arguments``, its ``id`` first."""
    empty = call(request_id, "pad", b'{"pad":""}')
    return call(request_id, "pad", b'{"pad":"' + b"x" * (size - len(empty)) + b'"}')


def answered(request_id: int) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "result": OK}


def refused(
    request_id: int | str | None, code: int, message: str, data: dict[str, str] | None = None
) -> dict[str, Any]:
    error: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        error["data"] = data
    return {"jsonrpc": "2.0", "id": request_id, "error": error}


def said(diagnostics: io.StringIO) -> str:
    """The transport's stderr once its writer, a thread of its own, wrote a whole line."""
    wait_until(lambda: diagnostics.getvalue().endswith("\n"), WAIT_S, what="a whole stderr line")
    return diagnostics.getvalue()


class Wire:
    """The SDK's low-level server over ``bounded_stdio_server`` on two pipes, on a thread of its own, and the
    client's end of both pipes. A call of the tool ``hold`` waits for ``release`` before it takes its bytes."""

    def __init__(self) -> None:
        self.calls: list[Call] = []
        self.release = threading.Event()
        self.diagnostics = io.StringIO()
        self.failure: BaseException | None = None
        self._replies: queue.Queue[bytes] = queue.Queue()
        in_read, in_write = os.pipe()
        out_read, out_write = os.pipe()
        self._to_server = os.fdopen(in_write, "wb")
        self._from_server = os.fdopen(out_read, "rb")
        self._server = threading.Thread(
            target=self._serve, args=(os.fdopen(in_read, "rb"), os.fdopen(out_write, "wb")), daemon=True
        )
        self._server.start()
        threading.Thread(target=self._read_replies, daemon=True).start()
        self.send(json.dumps(INITIALIZE).encode())
        assert self.reply()["id"] == 0
        self.send(b'{"jsonrpc":"2.0","method":"notifications/initialized"}')

    async def _call_tool(self, ctx: Any, params: types.CallToolRequestParams) -> types.CallToolResult:
        if params.name == "hold":
            await anyio.to_thread.run_sync(self.release.wait, WAIT_S)
        kept: KeptRequest = ctx.request
        self.calls.append(Call(params.name, params.arguments, kept.take_arguments()))
        return types.CallToolResult(content=[types.TextContent(type="text", text="ok")])

    def _serve(self, stdin: BinaryIO, stdout: BinaryIO) -> None:
        server = Server("test", on_call_tool=self._call_tool)
        sink = io.TextIOWrapper(stdout, encoding="utf-8")

        async def run() -> None:
            async with bounded_stdio_server(
                BOUND, stdin=stdin, stdout=anyio.wrap_file(sink), diagnostics=self.diagnostics
            ) as (read, write):
                await server.run(read, write, server.create_initialization_options())

        try:
            anyio.run(run)
        except BaseException as error:  # noqa: BLE001 - reported by close()
            self.failure = error
        finally:
            sink.close()

    def _read_replies(self) -> None:
        while line := self._from_server.readline():
            self._replies.put(line)

    def send(self, line: bytes) -> None:
        self._to_server.write(line + b"\n")
        self._to_server.flush()

    def send_unterminated(self, data: bytes) -> None:
        self._to_server.write(data)
        self._to_server.flush()

    def reply(self) -> dict[str, Any]:
        return json.loads(self._replies.get(timeout=WAIT_S))

    def replies(self, count: int) -> dict[int | str | None, dict[str, Any]]:
        """The next ``count`` replies by id. A protocol-error refusal has a writer of its own, so it can land after
        the answer to a request sent after it; a client matches replies by id, not by order."""
        replies = [self.reply() for _ in range(count)]
        by_id = {reply["id"]: reply for reply in replies}
        assert len(by_id) == count, replies
        return by_id

    def end_input(self) -> bool:
        """Close the server's input and answer whether the server stopped serving within the wait."""
        self._to_server.close()
        self._server.join(WAIT_S)
        return not self._server.is_alive()

    def close(self) -> None:
        self.release.set()
        if not self._to_server.closed:
            self._to_server.close()
        self._server.join(WAIT_S)
        if self.failure is not None:
            raise self.failure


@pytest.fixture
def wire() -> Iterator[Wire]:
    served = Wire()
    try:
        yield served
    finally:
        served.close()


# -- the request bound --------------------------------------------------------------------------------------------


def test_request_bound_accepts_its_limit_and_refuses_one_byte_more(wire: Wire) -> None:
    """FR-038, ported from reference/skills/cad-model/tests/test_output_budget.py:167 (the budget accepts its limit
    and rejects one byte more): a line of exactly ``server.max_request_bytes`` is read, one byte more is refused at
    the edge, and the next request is served."""
    at_bound = padded(1, BOUND)
    assert len(at_bound) == BOUND
    wire.send(at_bound)
    assert wire.reply() == answered(1)

    wire.send(padded(2, BOUND + 1))
    assert wire.reply() == refused(2, -32600, "Request too large", {"code": "server.request_too_large"})

    wire.send(call(3, "next", b"{}"))
    assert wire.reply() == answered(3)
    assert [(c.name, len(c.kept)) for c in wire.calls] == [
        ("pad", BOUND - len(call(1, "pad", b""))),
        ("next", 2),
    ]
    assert said(wire.diagnostics) == TOO_LARGE_LINE


def test_an_over_bound_request_whose_id_is_in_its_first_64_kib_gets_request_too_large(wire: Wire) -> None:
    """FR-038: the refusal is JSON-RPC ``-32600`` with ``data.code`` ``server.request_too_large``, and one stderr
    line that holds nothing of the request."""
    line = (
        b'{"jsonrpc":"2.0","method":"tools/call",'
        + b'"x":"'
        + b"s" * (PREFIX - 100)
        + b'","id":"late-but-in"'
    )
    line += b',"params":{"name":"secret-name","arguments":{"pad":"' + b"y" * BOUND + b'"}}}'
    assert line.index(b'"id"') < PREFIX
    wire.send(line)

    assert wire.reply() == refused(
        "late-but-in", -32600, "Request too large", {"code": "server.request_too_large"}
    )
    assert said(wire.diagnostics) == TOO_LARGE_LINE
    assert wire.calls == []


def test_an_over_bound_line_with_its_id_past_the_first_64_kib_gets_no_reply_and_the_next_request_is_answered(
    wire: Wire,
) -> None:
    """Research R2, the 64 KiB tradeoff: the id isn't readable in the kept prefix, so the line gets no reply."""
    line = b'{"jsonrpc":"2.0","method":"tools/call","params":{"name":"a","arguments":{"pad":"'
    line += b"x" * BOUND + b'"}},"id":41}'
    assert line.index(b'"id"') > PREFIX
    wire.send(line)
    wire.send(call(42, "after", b'{"n":1}'))

    assert wire.reply() == answered(42)  # the first reply is the next request's
    assert wire.calls == [Call("after", {}, b'{"n":1}')]
    assert said(wire.diagnostics) == TOO_LARGE_LINE


def test_an_over_bound_request_whose_id_token_is_whole_in_the_prefix_but_its_separator_isnt_is_refused(
    wire: Wire,
) -> None:
    """FR-038: the id is readable when its token is whole in the first 64 KiB, though its comma falls past them."""
    line = b'{"id":"req"' + b" " * (70 * 1024)
    line += b',"jsonrpc":"2.0","method":"tools/call","params":{"name":"a","arguments":{"pad":"'
    line += b"y" * BOUND + b'"}}}'
    wire.send(line)
    wire.send(call(43, "after", b"{}"))

    assert wire.replies(2) == {
        "req": refused("req", -32600, "Request too large", {"code": "server.request_too_large"}),
        43: answered(43),
    }
    assert wire.calls == [Call("after", {}, b"{}")]


@pytest.mark.parametrize(
    ("prefix", "request_id"),
    [
        (b'{"id":"req"' + b" " * 8, "req"),
        (b'{"id":"req"', "req"),
        (b'{"id":12 ', 12),
        (b'{"id":12', None),
        (b'{"id":"re', None),
        (b'{"id":"req" x', None),
    ],
    ids=["string-then-space", "string-at-the-end", "number-then-space", "number-cut", "string-cut", "junk"],
)
def test_the_prefix_shows_an_id_only_when_its_token_is_whole(
    prefix: bytes, request_id: int | str | None
) -> None:
    """FR-038: a number the prefix ends inside could go on past it, so it isn't read."""
    assert prefix_id(prefix) == request_id


def test_end_of_input_while_an_over_bound_line_is_discarded_ends_serving(wire: Wire) -> None:
    """FR-058: end of input during the discard starts shutdown as usual: the server stops serving."""
    wire.send_unterminated(
        b'{"jsonrpc":"2.0","id":9,"method":"tools/call","params":{"name":"a","arguments":"'
    )
    wire.send_unterminated(b"x" * (BOUND + PREFIX))

    assert wire.end_input()
    assert said(wire.diagnostics) == TOO_LARGE_LINE
    assert wire.calls == []


class Recording(io.BytesIO):
    """Input that records how much each read asked for and returned."""

    def __init__(self, data: bytes) -> None:
        super().__init__(data)
        self.asked: list[int | None] = []
        self.largest = 0

    def readline(self, size: int | None = -1, /) -> bytes:
        chunk = super().readline(size)
        self.asked.append(size)
        self.largest = max(self.largest, len(chunk))
        return chunk

    def read(self, size: int | None = -1, /) -> bytes:
        chunk = super().read(size)
        self.asked.append(size)
        self.largest = max(self.largest, len(chunk))
        return chunk


async def transport(source: BinaryIO) -> tuple[list[bytes], list[dict[str, Any]], io.StringIO]:
    """The bytes taken from each request the transport hands the SDK until the end of ``source``, while the
    connection lasts, then its replies and its stderr, which its writer may still write to."""
    out = io.BytesIO()
    diagnostics = io.StringIO()
    sink = anyio.wrap_file(io.TextIOWrapper(out, encoding="utf-8", write_through=True))
    async with bounded_stdio_server(BOUND, stdin=source, stdout=sink, diagnostics=diagnostics) as (read, _):
        slices = [taken(message) async for message in read]
    return slices, [json.loads(line) for line in out.getvalue().splitlines()], diagnostics


def taken(message: SessionMessage | Exception) -> bytes:
    """The request's arguments bytes. This consumer answers nothing, so it ends the request itself, as the end of
    input waits for each request read to settle."""
    request = kept(message)
    arguments = request.take_arguments()
    request.settle()
    return arguments


def kept(message: SessionMessage | Exception) -> KeptRequest:
    assert isinstance(message, SessionMessage)
    assert isinstance(message.metadata, ServerMessageMetadata)
    request = message.metadata.request_context
    assert isinstance(request, KeptRequest)
    return request


def test_an_over_bound_line_is_discarded_without_being_kept_and_reading_resumes_at_its_newline() -> None:
    """FR-058: no read holds more than the bound, the discard keeps nothing, and the next line is read whole."""
    source = Recording(
        b'{"jsonrpc":"2.0","method":"x","params":"' + b"x" * (3 * BOUND) + b'"}\n' + call(5, "a", b"[2]")
    )

    slices, replies, diagnostics = anyio.run(transport, source)

    assert source.largest <= BOUND
    assert all(size is not None and 0 < size <= BOUND for size in source.asked)
    assert slices == [b"[2]"]
    assert replies == []
    assert said(diagnostics) == TOO_LARGE_LINE


class ToldShutdown:
    """The transport's ``shutdown``: records, when it is told of the end of input, whether the request it watches
    still held its arguments then, that is, hadn't reached a handler; and each request settled."""

    def __init__(self) -> None:
        self.watched: KeptRequest | None = None
        self.told: list[bool | None] = []
        self.told_event = anyio.Event()
        self.settled: list[str] = []

    def end_of_input(self) -> None:
        self.told.append(None if self.watched is None else self.watched.holds_arguments)
        self.told_event.set()

    def answering(self, method: str) -> Callable[[], None]:
        return lambda: self.settled.append(method)


def test_end_of_input_waits_for_each_request_read_to_reach_its_handler_and_settle(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Bead bhn-zajv8: the SDK cancels its handlers when the read stream ends, so the stream stays open past end of
    input until the requests read are answered, and the end is told only once a call has reached its handler, so
    shutdown never starts ahead of the call it would refuse. Each step waits on an event, never on time: the
    dispatch wait has no bound here. The end of input is the reader's return from its read loop, seen on the event
    loop, not the source's read of its end, which signals before the reader has the end: the state is read once the
    reader has returned and every task is blocked, so a drain without its dispatch wait tells shutdown by then."""
    monkeypatch.setattr(stdio_module, "DISPATCH_WAIT_S", math.inf)
    shutdown = ToldShutdown()
    source = io.BytesIO(call(5, "a", b"[2]"))
    reader_run = stdio_module._Reader.run  # noqa: SLF001 - the reader's return is the end of input's event

    async def run() -> tuple[list[bool | None], list[str]]:
        read_to_end = anyio.Event()

        async def run_then_signal(reader: Any, incoming: Any) -> None:
            await reader_run(reader, incoming)
            read_to_end.set()

        monkeypatch.setattr(stdio_module._Reader, "run", run_then_signal)  # noqa: SLF001
        received: list[str] = []
        untold: list[bool | None] = []
        open_while_unanswered: list[str] = []

        async def receive_once(read: Any) -> None:
            with pytest.raises(anyio.EndOfStream):
                await read.receive()
            received.append("end of stream")

        sink = anyio.wrap_file(io.StringIO())
        async with (
            bounded_stdio_server(
                BOUND, stdin=source, stdout=sink, diagnostics=io.StringIO(), shutdown=shutdown
            ) as (
                read,
                _,
            ),
            anyio.create_task_group() as group,
        ):
            shutdown.watched = request = kept(await read.receive())
            await read_to_end.wait()
            await anyio.wait_all_tasks_blocked()
            untold += shutdown.told  # read to its end, but the call hasn't reached a handler
            request.take_arguments()
            await shutdown.told_event.wait()
            group.start_soon(receive_once, read)
            await anyio.wait_all_tasks_blocked()
            open_while_unanswered += received  # told, the request not answered: the stream is still open
            request.settle()
        assert received == ["end of stream"]
        return untold, open_while_unanswered

    untold, open_while_unanswered = anyio.run(run)

    assert untold == []  # read to its end, nothing told before the handler took the call
    assert shutdown.told == [False]  # told once, the call taken
    assert open_while_unanswered == []  # the stream stayed open until the call settled
    assert shutdown.settled == ["tools/call"]  # and the shutdown saw it settle


class HeldStderr:
    """A stderr nobody reads: each write waits for ``release``, at most ``WAIT_S``; ``passed`` is set once a write
    is through. What was written is in ``text``."""

    def __init__(self) -> None:
        self.release, self.passed = threading.Event(), threading.Event()
        self.text = io.StringIO()

    def write(self, text: str) -> int:
        self.release.wait(WAIT_S)
        self.passed.set()
        return self.text.write(text)

    def flush(self) -> None:
        pass


def test_stderr_lines_past_their_bound_are_dropped_and_counted_and_the_input_reads_to_its_end() -> None:
    """Bead bhn-4yq0z: the stderr line of each of ``PENDING_STDERR`` plus two over-bound lines waits for a stderr
    nobody reads; the reader reads to the end of input with no write through. Once released, stderr gets the first
    ``PENDING_STDERR`` lines, the one that held among them, then one line counting the two dropped."""
    stderr = HeldStderr()
    source = io.BytesIO(b'{"jsonrpc":"2.0","method":"x"}\n' * (PENDING_STDERR + 2))

    async def read_all() -> list[SessionMessage | Exception]:
        sink = anyio.wrap_file(io.StringIO())
        async with bounded_stdio_server(8, stdin=source, stdout=sink, diagnostics=stderr) as (read, _):  # type: ignore[arg-type]
            return [message async for message in read]

    messages = anyio.run(read_all)
    ended_with_no_write_through = not stderr.passed.is_set()
    stderr.release.set()
    wait_until(lambda: "dropped" in stderr.text.getvalue(), WAIT_S, what="the count of the drops")

    assert (messages, ended_with_no_write_through) == ([], True)
    assert stderr.text.getvalue().splitlines() == [
        "benchhand: refused a request over server.max_request_bytes (8 bytes)"
    ] * PENDING_STDERR + ["benchhand: dropped 2 stderr lines: stderr isn't being read"]


class Held:
    """Input of one request line, then a read that waits for ``release``. ``freed`` is set once nothing holds the
    line's bytes any more; ``waiting`` once the second read has begun."""

    def __init__(self) -> None:
        self.freed = threading.Event()
        self.waiting = threading.Event()
        self.release = threading.Event()
        self._sent = False

    def readline(self, size: int | None = -1, /) -> bytes:
        if self._sent:
            self.waiting.set()
            self.release.wait(WAIT_S)
            return b""
        self._sent = True
        freed = self.freed

        class Line(bytes):
            def __del__(self) -> None:
                freed.set()

        return Line(call(1, "a", b'{"secret":1}'))  # ended by the read that follows, as a last line is

    def read(self, size: int | None = -1, /) -> bytes:
        raise AssertionError("the line is under the bound")


def test_the_reader_holds_no_raw_line_while_it_waits_for_the_next_one() -> None:
    """FR-057: once a line is decoded and handed on, its bytes, arguments and all, aren't kept while the client is
    idle; only the request's own slice is."""
    source = Held()

    async def run() -> None:
        sink = anyio.wrap_file(io.TextIOWrapper(io.BytesIO(), encoding="utf-8"))
        with anyio.fail_after(WAIT_S):
            async with bounded_stdio_server(BOUND, stdin=source, stdout=sink) as (read, _):  # type: ignore[arg-type]
                request = kept(await read.receive())
                await anyio.to_thread.run_sync(source.waiting.wait, WAIT_S)
                freed = source.freed.is_set()
                source.release.set()
                assert freed
                assert request.take_arguments() == b'{"secret":1}'

    anyio.run(run)


# -- the slice and the placeholder --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "arguments",
    [
        b'{ "part" :\t[ 1 ,  2 ]\r }',
        b'{"s":"a\\"b\\\\c\\u00e9\\n}{][","t":"\\/"}',
        b'{"a":1,"a":2}',
        b'{"v":NaN,"w":-Infinity,"x":Infinity}',
    ],
    ids=["whitespace", "escapes", "duplicate-keys", "nan"],
)
def test_the_kept_slice_equals_the_sent_bytes(wire: Wire, arguments: bytes) -> None:
    """FR-015: the chain gets the ``arguments`` member's bytes as the client sent them, never re-serialised."""
    wire.send(call(1, "a", arguments))

    assert wire.reply() == answered(1)
    assert wire.calls == [Call("a", {}, arguments)]


@pytest.mark.parametrize(
    ("arguments", "slice_"),
    [
        (b"[1]", b"[1]"),
        (b'"x"', b'"x"'),
        (b"3", b"3"),
        (b"null", b"null"),
        (b'{"a":{"b":[1,{"c":2}]}}', b'{"a":{"b":[1,{"c":2}]}}'),
        (b'{"a" 1}', b'{"a" 1}'),
        (None, b"{}"),
    ],
    ids=["array", "string", "number", "null", "object", "malformed-object", "missing"],
)
def test_the_sdk_always_sees_arguments_as_the_empty_object(
    wire: Wire, arguments: bytes | None, slice_: bytes
) -> None:
    """Research R2, the arguments placeholder: the SDK's params check never answers ``INVALID_PARAMS`` for the
    arguments, and the chain gets the slice; a missing member is the empty object (FR-015)."""
    wire.send(call(1, "a", arguments))

    assert wire.reply() == answered(1)
    assert [made.sdk_arguments for made in wire.calls] == [{}]
    assert wire.calls == [Call("a", {}, slice_)]


def test_repeated_params_and_arguments_members_yield_the_last_occurrences_name_and_slice(wire: Wire) -> None:
    """Research R2: the name and the bytes belong to one call, the one a last-wins parse dispatches."""
    wire.send(
        b'{"jsonrpc":"2.0","id":7,"method":"tools/call",'
        b'"params":{"name":"first","arguments":{"n":1}},'
        b'"params":{"name":"second","arguments":{"n":2},"arguments":{"n" : 3}}}'
    )

    assert wire.reply() == answered(7)
    assert wire.calls == [Call("second", {}, b'{"n" : 3}')]


def test_a_shadowed_params_object_with_malformed_arguments_still_dispatches_the_last_ones_slice(
    wire: Wire,
) -> None:
    """FR-057: malformed bytes inside an ``arguments`` value, in a shadowed ``params`` too, aren't judged here."""
    wire.send(
        b'{"jsonrpc":"2.0","id":8,"method":"tools/call",'
        b'"params":{"name":"first","arguments":{"a" 1}},'
        b'"params":{"name":"second","arguments":{"b" : True}}}'
    )

    assert wire.reply() == answered(8)
    assert wire.calls == [Call("second", {}, b'{"b" : True}')]


def test_a_shadowed_params_object_with_an_integer_past_the_digit_limit_still_dispatches_the_last_ones_slice(
    wire: Wire,
) -> None:
    """FR-057: the envelope check converts no number, and a shadowed ``params`` value never reaches the SDK's
    parser, so a 4,301-digit integer there is valid JSON that a later ``params`` shadows."""
    wire.send(
        b'{"jsonrpc":"2.0","id":9,"method":"tools/call",'
        b'"params":{"name":"first","big":' + b"9" * 4301 + b',"arguments":{"n":1}},'
        b'"params":{"name":"a","arguments":{"n" : 2}}}'
    )

    assert wire.reply() == answered(9)
    assert wire.calls == [Call("a", {}, b'{"n" : 2}')]


def test_nan_inside_an_arguments_value_is_left_to_the_chain(wire: Wire) -> None:
    """FR-057: the envelope check refuses ``NaN`` only outside the argument values, a shadowed one's included."""
    wire.send(
        b'{"jsonrpc":"2.0","id":10,"method":"tools/call",'
        b'"params":{"name":"first","arguments":{"v":-Infinity}},'
        b'"params":{"name":"a","arguments":{"v":[NaN, Infinity]}}}'
    )

    assert wire.reply() == answered(10)
    assert wire.calls == [Call("a", {}, b'{"v":[NaN, Infinity]}')]


def test_a_member_whose_nested_scan_ends_short_of_the_top_level_one_is_refused_unrewritten(
    wire: Wire,
) -> None:
    """The top-level scan reads one ``params`` here and its nested scan closes it early: the scans disagree, so the
    line is refused unscanned (it isn't JSON, so ``-32700``) and never rewritten to expose the second object."""
    wire.send(
        b'{"jsonrpc":"2.0","id":11,"method":"tools/call",'
        b'"params":{"name":"first","arguments":x"},'
        b'"params":{"name":"s\\"t","name":"second","arguments":{"n":2}}}'
    )
    wire.send(call(12, "after", b"{}"))

    assert wire.replies(2) == {None: refused(None, -32700, "Parse error"), 12: answered(12)}
    assert wire.calls == [Call("after", {}, b"{}")]


# -- protocol errors ----------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "line",
    [b"not json", b'{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"a"', b""],
    ids=["text", "cut-off", "empty"],
)
def test_a_line_that_isnt_json_gets_parse_error(wire: Wire, line: bytes) -> None:
    """FR-057: ``-32700``, with a null id."""
    wire.send(line)

    assert wire.reply() == refused(None, -32700, "Parse error")
    assert wire.calls == []


@pytest.mark.parametrize(
    "params",
    [
        b'True,"params":{"name":"a","arguments":{}}',
        b'{"name":True,"arguments":{}}',
        b'{"name":NaN,"arguments":{}}',
        b'{"name":"a","x":-Infinity,"arguments":{}},"params":{"name":"a","arguments":{}}',
    ],
    ids=["repaired-by-a-later-params", "name-not-json", "name-nan", "shadowed-infinity"],
)
def test_an_envelope_that_isnt_json_gets_parse_error_before_any_other_check(
    wire: Wire, params: bytes
) -> None:
    """FR-057: only the ``arguments`` values go unjudged; a later duplicate never repairs the rest of the line, and
    the name check comes after the JSON check."""
    wire.send(b'{"jsonrpc":"2.0","id":3,"method":"tools/call","params":' + params + b"}")

    assert wire.reply() == refused(None, -32700, "Parse error")
    assert wire.calls == []


@pytest.mark.parametrize(
    "params",
    [b'{"name":3,"arguments":{}}', b'{"name":null}', b'{"arguments":{}}', b"[1]"],
    ids=["number", "null", "missing", "params-not-an-object"],
)
def test_a_tools_call_whose_name_isnt_a_string_gets_invalid_params(wire: Wire, params: bytes) -> None:
    """FR-057: no tool name exists to audit, so it stays a protocol error, ``-32602``."""
    wire.send(b'{"jsonrpc":"2.0","id":2,"method":"tools/call","params":' + params + b"}")

    assert wire.reply() == refused(2, -32602, "Invalid params: name must be a string")
    assert wire.calls == []


# -- ownership of the slice ---------------------------------------------------------------------------------------


def test_a_second_request_with_an_id_still_in_flight_is_refused_and_the_first_keeps_its_own_slice(
    wire: Wire,
) -> None:
    """FR-057; security review S4: the later frame can't make the earlier call run on its arguments."""
    wire.send(call(5, "hold", b'{"mine":"first"}'))
    wire.send(call(5, "a", b'{"mine":"second"}'))

    assert wire.reply() == refused(5, -32600, "Invalid request: the id is already in flight")
    wire.release.set()
    assert wire.reply() == answered(5)
    assert wire.calls == [Call("hold", {}, b'{"mine":"first"}')]

    wire.send(call(5, "a", b'{"mine":"third"}'))  # answered, so its id is free again
    assert wire.reply() == answered(5)
    assert wire.calls[1:] == [Call("a", {}, b'{"mine":"third"}')]


def test_a_call_cancelled_before_dispatch_frees_its_slice() -> None:
    """FR-057; security review S4: the client's cancel frees the bytes before any handler takes them. When the SDK
    settles the request unanswered, its id is free, and a new request with it gets its own slice."""

    async def run() -> None:
        read_end, write_end = os.pipe()
        client = os.fdopen(write_end, "wb")

        def send(line: bytes) -> None:
            client.write(line + b"\n")
            client.flush()

        sink = anyio.wrap_file(io.TextIOWrapper(io.BytesIO(), encoding="utf-8"))
        with anyio.fail_after(WAIT_S), os.fdopen(read_end, "rb") as source:
            async with bounded_stdio_server(BOUND, stdin=source, stdout=sink) as (read, _):
                await anyio.to_thread.run_sync(send, call(9, "a", b'{"n":1}'))
                first = await read.receive()
                await anyio.to_thread.run_sync(
                    send, b'{"jsonrpc":"2.0","method":"notifications/cancelled","params":{"requestId":9}}'
                )
                await read.receive()

                request = kept(first)
                assert not request.holds_arguments
                with pytest.raises(ArgumentsGone):
                    request.take_arguments()
                assert isinstance(first, SessionMessage)
                assert isinstance(first.metadata, ServerMessageMetadata)
                assert first.metadata.on_request_unanswered is not None
                await first.metadata.on_request_unanswered()  # what the SDK runs once it settles the request

                await anyio.to_thread.run_sync(send, call(9, "a", b'{"n":2}'))
                assert kept(await read.receive()).take_arguments() == b'{"n":2}'
                client.close()

    anyio.run(run)


@pytest.mark.parametrize(
    "refused_frame",
    [
        b'{"jsonrpc":"2.0","id":6,"method":"tools/call","params":{"name":"a","arguments":{"k":"theirs"}',
        b'{"jsonrpc":"2.0","id":6,"method":"tools/call","params":{"name":6,"arguments":{"k":"theirs"}}}',
        padded(6, BOUND + 1),
    ],
    ids=["not-json", "name-not-a-string", "over-bound"],
)
def test_a_refused_frame_followed_by_a_valid_one_gives_the_valid_one_its_own_slice(
    wire: Wire, refused_frame: bytes
) -> None:
    """FR-057; security review S4: nothing of a refused frame is kept for the next request with its id."""
    wire.send(refused_frame)
    assert "error" in wire.reply()

    wire.send(call(6, "a", b'{"k":"mine"}'))
    assert wire.reply() == answered(6)
    assert wire.calls == [Call("a", {}, b'{"k":"mine"}')]


# -- the claim of descriptor 0 ------------------------------------------------------------------------------------

CHILD = textwrap.dedent("""
    import json, os, stat, sys
    import anyio
    import mcp_types as types
    from mcp.server.lowlevel import Server
    from benchhand.server.stdio import bounded_stdio_server

    async def call_tool(ctx, params):
        zero, null = os.fstat(0), os.stat(os.devnull)
        on_null = stat.S_ISCHR(zero.st_mode) and zero.st_rdev == null.st_rdev
        text = json.dumps({"fd0_is_null": on_null, "kept": ctx.request.take_arguments().decode()})
        return types.CallToolResult(content=[types.TextContent(type="text", text=text)])

    async def main():
        server = Server("child", on_call_tool=call_tool)
        async with bounded_stdio_server(int(sys.argv[1])) as (read, write):
            await server.run(read, write, server.create_initialization_options())

    anyio.run(main)
""")


def test_the_server_reads_its_own_stdin_while_descriptor_0_points_at_the_null_device() -> None:
    """Research R2: the reader claims descriptor 0 as the SDK does, so a body or a child reads end of input."""
    child = subprocess.Popen(
        [sys.executable, "-c", CHILD, str(BOUND)], stdin=subprocess.PIPE, stdout=subprocess.PIPE
    )
    assert child.stdin is not None and child.stdout is not None
    try:
        for line in (
            json.dumps(INITIALIZE).encode(),
            b'{"jsonrpc":"2.0","method":"notifications/initialized"}',
        ):
            child.stdin.write(line + b"\n")
        child.stdin.flush()
        assert json.loads(child.stdout.readline())["id"] == 0
        child.stdin.write(call(1, "a", b'{ "x" : 1 }') + b"\n")
        child.stdin.flush()
        reply = json.loads(child.stdout.readline())
        child.stdin.close()
        assert child.wait(WAIT_S) == 0
    finally:
        child.kill()
        child.wait()

    assert reply["id"] == 1
    assert json.loads(reply["result"]["content"][0]["text"]) == {"fd0_is_null": True, "kept": '{ "x" : 1 }'}
