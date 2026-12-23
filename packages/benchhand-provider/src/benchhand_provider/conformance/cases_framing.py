# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The framing cases: request ids and the frames a host may send, which a provider reads, refuses or dies on."""

from __future__ import annotations

import json
import time
from typing import Any

from .. import framing
from . import messages, watch
from .kit import PROPOSED_LIMIT, Case, Kit, registrar
from .session import CaseFailure, Session, expect_error

CASES: list[Case] = []
case = registrar(CASES)


@case(
    "request-ids",
    "a replayed or lower request id gets invalid-request with a null id, and runs nothing (section 8)",
)
def request_ids(kit: Kit) -> str:
    method = kit.declared_hooks()[0]
    with kit.ready() as (session, _):
        skipped = session.next_id()
        params = kit.hook_params(session, method)
        before = watch.snapshot(session.watch_roots)
        request_id = session.request(method, params)
        session.await_call(request_id, time.monotonic() + kit.timers.hook_seconds(method))
        replays = [
            (f"a replay of request {request_id}", messages.request(request_id, method, params)),
            (
                f"a request with the lower, unused id {skipped}",
                messages.request(skipped, method, kit.hook_params(session, method)),
            ),
        ]
        for what, message in replays:
            session.expect_null_id()
            session.send(message)
            expect_error(session.take_null_id_error(what), "invalid-request", what)
        session.sentinel()
        session.judge_call(request_id, before)
    return f"{method}: a replayed and a lower id refused"


def _deep(depth: int) -> list[Any]:
    """A value whose nesting depth is ``depth``."""
    value: list[Any] = []
    for _ in range(depth - 1):
        value = [value]
    return value


def _ping(request_id: Any, method: str = "x-conformance/frame", params: Any = None) -> dict[str, Any]:
    """A request for a method nobody serves, so its only right answer is ``method-not-found``."""
    return (
        messages.request(request_id, method)
        if params is None
        else messages.request(request_id, method, params)
    )


def _nested(depth: int) -> bytes:
    """A notification whose nesting depth is ``depth`` (the message object itself is 1)."""
    return framing.dumps(messages.notification("x-conformance/deep", _deep(depth - 1)))


def _null_id_frames() -> list[tuple[str, bytes, str]]:
    ping = framing.dumps(_ping(1))
    no_result = messages.notification("x-conformance/neither")
    del no_result["method"]
    return [
        ("a body that isn't JSON", ping[:-1], "parse-error"),
        (
            "a body with a byte order mark",
            b"\xef\xbb\xbf" + framing.dumps(messages.notification("x")),
            "parse-error",
        ),
        ("a batch", framing.dumps([_ping(1)]), "invalid-request"),
        ("a JSON value that isn't an object", framing.dumps("x-conformance"), "invalid-request"),
        ("an object with neither method nor result", framing.dumps(no_result), "invalid-request"),
        ("an id above 2^53-1", framing.dumps(_ping(2**53)), "invalid-request"),
        ("an id of 1.0", framing.dumps(_ping(1.0)), "invalid-request"),
    ]


def _accepted_frames(request_id: int) -> list[tuple[str, bytes]]:
    """Frames the provider must read like any other: each asks for an unknown method on ``request_id``."""
    body = framing.dumps(_ping(request_id))
    length = b"Content-Length: %d\r\n" % len(body)
    pad = b"X-Conformance-Pad: "
    full_line = pad + b"x" * (framing.MAX_HEADER_LINE - len(pad)) + b"\r\n"
    utf8 = json.dumps(_ping(request_id, "x-conformance/\u00fcn\u00efc\u00f8d\u00e9"), ensure_ascii=False)
    deep = framing.dumps(_ping(request_id, "x-conformance/deep", _deep(framing.MAX_DEPTH - 1)))
    return [
        ("an ignored header", b"Content-Type: application/json\r\n" + length + b"\r\n" + body),
        ("a 1024-byte header line", full_line + length + b"\r\n" + body),
        ("8 header lines", full_line * (framing.MAX_HEADER_LINES - 1) + length + b"\r\n" + body),
        ("a UTF-8 body", framing.encode_frame(utf8.encode("utf-8"))),
        ("nesting 64 deep", framing.encode_frame(deep)),
    ]


@case(
    "framing-recoverable",
    "bad JSON, batches, bad ids and objects get errors; headers, UTF-8 and depth 64 are read",
)
def framing_recoverable(kit: Kit) -> str:
    with kit.ready() as (session, _):
        for what, body, code in _null_id_frames():
            session.expect_null_id()
            session.send_bytes(framing.encode_frame(body))
            expect_error(session.take_null_id_error(what), code, what)
        id_errors = _id_errors(session)
        for what, message in id_errors:
            session.send(message, check=False)
            if "method" in message and "id" in message:  # the id is usable: the error carries it
                reply = session.require(message["id"], kit.timers.cancel_grace, what)
            else:  # not a request or a response: it claims no id, and the error carries none
                reply = session.take_null_id_error(what)
            expect_error(reply, "invalid-request", what)
        session.send(messages.success(session.next_id()), check=False)  # dropped
        accepted = _accepted_frames(0)
        for what, _ in accepted:
            request_id = session.next_id()
            raw = dict(_accepted_frames(request_id))[what]
            session.expect(request_id, "x-conformance/frame")
            session.send_bytes(raw)
            expect_error(session.require(request_id, kit.timers.cancel_grace, what), "method-not-found", what)
        session.sentinel()
    return f"{len(_null_id_frames()) + len(id_errors)} refused, {len(accepted)} read, a response dropped"


def _id_errors(session: Session) -> list[tuple[str, dict[str, Any]]]:
    no_method, nested, no_jsonrpc = session.next_id(), session.next_id(), session.next_id()
    session.expect(nested, "x-conformance/unsafe")
    session.expect_null_id()  # an object with an id and no method is neither a request nor a response
    session.expect_null_id()  # a response without jsonrpc is not a valid response
    without_method = _ping(no_method)
    del without_method["method"]
    without_jsonrpc = messages.success(no_jsonrpc)
    del without_jsonrpc["jsonrpc"]
    return [
        ("an object with an id and no method", without_method),
        (
            "an integer above 2^53-1 in params",
            _ping(nested, "x-conformance/unsafe", messages.cancel_params(framing.MAX_SAFE_INT + 1)),
        ),
        ("a response without jsonrpc", without_jsonrpc),
    ]


def _with_first_key_twice(body: bytes) -> bytes:
    first = body[1 : body.index(b",") + 1]
    return b"{" + first + body[1:]


def _fatal_frames(limit: int) -> dict[str, bytes]:
    pad = b"X-Conformance-Pad: x\r\n"
    return {
        "a missing Content-Length": b"Content-Type: application/json\r\n\r\n{}",
        "a duplicate Content-Length": b"Content-Length: 2\r\nContent-Length: 2\r\n\r\n{}",
        "a body over maxMessageBytes": b"Content-Length: %d\r\n\r\n" % (limit + 1),
        "a header line over 1024 bytes": b"X-Conformance-Pad: " + b"x" * framing.MAX_HEADER_LINE + b"\r\n",
        "9 header lines": pad * framing.MAX_HEADER_LINES + b"Content-Length: 2\r\n\r\n{}",
        "a header line ending in a bare LF": b"Content-Length: 2\n\r\n{}",
        "a duplicate key": framing.encode_frame(
            _with_first_key_twice(framing.dumps(messages.notification("exit")))
        ),
        "nesting 65 deep": framing.encode_frame(_nested(framing.MAX_DEPTH + 1)),
    }


@case("framing-fatal", "a framing error from the host ends the provider with status 1 and no more output")
def framing_fatal(kit: Kit) -> str:
    frames = _fatal_frames(PROPOSED_LIMIT)
    for what in frames:
        with kit.ready() as (session, result):
            limit = result["limits"].get("maxMessageBytes", PROPOSED_LIMIT)
            session.send_bytes(_fatal_frames(limit)[what])
            status = session.drain_to_eof(kit.timers.exit, what, silent=True)
            if status != 1:
                raise CaseFailure(f"{what} must end the provider with status 1, not {status}")
    return f"{len(frames)} fatal frames"
