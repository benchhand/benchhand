# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A provider written straight on stdio and the standard library, without the runtime package or any other
benchhand code: ``python raw_provider.py [mode]``. It proves the kit judges the protocol and not the runtime
(SC-011): a provider in any language that follows the contract passes the same cases.

With no mode it is conformant. It serves ``initialize``, ``shutdown``, ``exit``, ``$/cancelRequest`` and
``cli/run`` for the command ``probe``, and its ``args`` pick what a call does:

- ``--slow`` waits for a cancel, then answers ``request-cancelled``;
- ``--barrier`` answers only once ``MAX_IN_FLIGHT`` calls with it are in flight together;
- ``--outside`` answers coverage ``unknown`` with a reason;
- no flag answers ``pass`` with no artifacts.

A mode (``argv[1]``) adds one protocol violation. Each is a defect the runtime itself prevents, so only a
hand-written provider can make it, and the kit must fail it. Three modes stay conformant, in ways the
runtime doesn't take: ``relative-schema-path`` names schema paths as ``#/...`` fragments, ``one-in-flight``
declares ``maxInFlight`` 1 and queues each request until the one before it is answered, and
``finishes-soon`` answers a ``--slow`` call with a result after 0.75 s unless it is cancelled first.

The message literals, error codes and schema paths below are written by hand, on purpose. This is the
provider a third party writes from the protocol document alone, so it must not take its shapes from the
contract's generated models or examples the way the kit and the runtime do (ADR-0017 covers benchhand's own
code, not this stand-in for someone else's).
"""

from __future__ import annotations

import json
import os
import queue
import re
import sys
import threading
import time
from pathlib import Path
from typing import Any

MODE = sys.argv[1] if len(sys.argv) > 1 else "ok"
OUT = os.fdopen(os.dup(1), "wb", buffering=0)
WRITE = threading.Lock()
STATE_LOCK = threading.Condition()

MAX_SAFE = 2**53 - 1
MAX_DEPTH = 64
MAX_LINE = 1024
MAX_LINES = 8
PRE_INIT_LIMIT = 1024 * 1024
DEFAULT_LIMIT = 16 * 1024 * 1024
MAX_IN_FLIGHT = {"rejects-fifth": 16, "one-in-flight": 1}.get(MODE, 4)
VERSIONS = (1, 2) if MODE == "picks-highest" else (1, 1)
"""The protocol range this provider speaks; ``picks-highest`` claims a version 2 and always chooses it."""
SCHEMA = "https://benchhand.github.io/benchhand/contracts/provider/protocol.schema.json#/$defs/"
OVERLAP_ACCEPTED = 4
"""In ``rejects-fifth`` the provider declares 16 in flight but takes only this many."""
BARRIER_SIZE = MAX_IN_FLIGHT
CODES = {
    "parse-error": -32700,
    "invalid-request": -32600,
    "method-not-found": -32601,
    "invalid-params": -32602,
    "internal-error": -32603,
    "protocol-version-unsupported": -32001,
    "not-initialized": -32003,
    "request-cancelled": -32005,
    "input-unsupported": -32006,
}
SOON = 0.75
"""How long a ``--slow`` call takes in ``finishes-soon``: past the kit's 0.5 s probe deadline, within its
cancel grace."""
NOT_REQUESTS = {"initialized", "exit", "$/cancelRequest", "$/progress", "$/log"}
CANCELLED: dict[int, threading.Event] = {}
WORKERS: list[threading.Thread] = []
LEFTOVERS: list[Path] = []
SERIAL: queue.Queue[dict[str, Any]] = queue.Queue()
"""In ``one-in-flight``, the requests waiting for the one before them to be answered."""
SESSION: dict[str, Any] = {"state": "new", "highest": 0, "limit": PRE_INIT_LIMIT, "arrived": 0}


class Fatal(Exception):
    """A framing error: the stream can't be trusted any more."""


class Unparsable(Exception):
    """The body isn't JSON; the stream stays usable."""


# Sending ------------------------------------------------------------------------------------------


def send(message: Any) -> None:
    body = json.dumps(message, separators=(",", ":"), allow_nan=False).encode("ascii")
    with WRITE:
        OUT.write(b"Content-Length: %d\r\n\r\n" % len(body) + body)


def notify(method: str, params: dict[str, Any]) -> None:
    send({"jsonrpc": "2.0", "method": method, "params": params})


def error(request_id: Any, code: str, text: str | None = None) -> dict[str, Any]:
    number = CODES[code] - (1 if MODE == "wrong-error-code" else 0)
    return {
        "jsonrpc": "2.0",
        "id": request_id,
        "error": {"code": number, "message": text or code, "data": {"code": code}},
    }


def refusal(request_id: Any, code: str, text: str, path: str) -> dict[str, Any]:
    """An error for a violation of the schema, naming the schema path under ``$defs`` it breaks."""
    bad = error(request_id, code, text)
    if MODE == "relative-schema-path":
        bad["error"]["data"]["detail"] = {"schemaPath": "#/$defs/" + path}
    elif MODE != "no-schema-path":
        bad["error"]["data"]["detail"] = {"schemaPath": SCHEMA + path}
    return bad


def result(request_id: int, value: Any) -> dict[str, Any]:
    wire_id: Any = float(request_id) if MODE == "float-id" else request_id
    return {"jsonrpc": "2.0", "id": wire_id, "result": value}


# Reading ------------------------------------------------------------------------------------------


def read_line(stream: Any) -> bytes | None:
    line = stream.readline(MAX_LINE + 3)
    if not line:
        return None
    if not line.endswith(b"\r\n") or b"\r" in line[:-2] or b"\n" in line[:-2] or len(line) - 2 > MAX_LINE:
        raise Fatal("a header line must end in CRLF and have at most 1024 bytes")
    return line[:-2]


def content_length(value: bytes) -> int:
    digits = value.strip()
    if not digits.isdigit() or not digits.isascii() or (len(digits) > 1 and digits[0:1] == b"0"):
        raise Fatal("Content-Length isn't a plain decimal number")
    return int(digits)


def read_headers(stream: Any) -> int | None:
    """The Content-Length of the next frame, or None at a clean end of the stream."""
    length: int | None = None
    lines = 0
    while True:
        line = read_line(stream)
        if line is None:
            if lines == 0:
                return None
            raise Fatal("the stream ended inside a header block")
        if not line:
            break
        lines += 1
        name, colon, value = line.partition(b":")
        if lines > MAX_LINES or not colon:
            raise Fatal("too many header lines, or a line without a colon")
        if name.strip().lower() == b"content-length":
            if length is not None:
                raise Fatal("Content-Length twice")
            length = content_length(value)
    if length is None:
        raise Fatal("no Content-Length")
    return length


def read_frame(stream: Any) -> bytes | None:
    length = read_headers(stream)
    if length is None:
        return None
    if length > SESSION["limit"]:
        raise Fatal("a body over the limit")
    body = b""
    while len(body) < length:
        chunk = stream.read(length - len(body))
        if not chunk:
            raise Fatal("the stream ended inside a body")
        body += chunk
    return body


def pairs(items: list[tuple[str, Any]]) -> dict[str, Any]:
    found: dict[str, Any] = {}
    for key, value in items:
        if key in found:
            raise Fatal("a duplicate key")
        found[key] = value
    return found


def depth(value: Any) -> int:
    deepest, stack = 0, [(value, 0)]
    while stack:
        item, level = stack.pop()
        if isinstance(item, dict | list):
            deepest = max(deepest, level + 1)
            stack.extend((child, level + 1) for child in (item.values() if isinstance(item, dict) else item))
    return deepest


def parse(body: bytes) -> Any:
    try:
        text = body.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise Unparsable from exc
    if text.startswith("\ufeff"):
        raise Unparsable
    try:
        value = json.loads(text, object_pairs_hook=pairs, parse_constant=lambda name: 1 / 0)
    except RecursionError as exc:
        raise Fatal("nesting too deep") from exc
    except (ValueError, ZeroDivisionError) as exc:
        raise Unparsable from exc
    if depth(value) > MAX_DEPTH:
        raise Fatal("nesting too deep")
    return value


def unsafe(value: Any) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return abs(value) > MAX_SAFE
    children = value.values() if isinstance(value, dict) else value if isinstance(value, list) else []
    return any(unsafe(child) for child in children)


def is_int(value: Any) -> bool:
    return type(value) is int


# Checking params ----------------------------------------------------------------------------------
# Each check returns the schema path, under ``$defs``, of the first violation it finds, or None.


def text(value: Any) -> bool:
    return isinstance(value, str)


def first(*problems: str | None) -> str | None:
    return next((problem for problem in problems if problem), None)


def missing(value: dict[str, Any], keys: tuple[str, ...], where: str) -> str | None:
    return f"{where}/required" if any(key not in value for key in keys) else None


def version_problem(value: Any) -> str | None:
    if not is_int(value):
        return "ProtocolVersion/type"
    return "ProtocolVersion/minimum" if value < 1 else None


def path_problem(value: Any) -> str | None:
    if not text(value):
        return "AbsPath/type"
    if len(value) < 2:
        return "AbsPath/minLength"
    return None if value.startswith("/") else "AbsPath/pattern"


def strings_problem(value: Any, where: str) -> str | None:
    if not isinstance(value, list):
        return f"{where}/type"
    return None if all(text(item) for item in value) else f"{where}/items/type"


def object_problem(value: Any, keys: tuple[str, ...], where: str) -> str | None:
    if not isinstance(value, dict):
        return f"{where}/type"
    return missing(value, keys, where) or next(
        (f"{where}/properties/{k}/type" for k in keys if not text(value[k])), None
    )


def limits_problem(limits: Any) -> str | None:
    if not isinstance(limits, dict):
        return "Limits/type"
    for key in ("maxMessageBytes", "maxInFlight"):
        if key in limits and not is_int(limits[key]):
            return f"Limits/properties/{key}/type"
    return None


def initialize_problem(params: Any) -> str | None:
    if not isinstance(params, dict):
        return "InitializeParams/type"
    caps = "InitializeParams/properties/capabilities"
    return missing(
        params, ("protocolVersion", "host", "capabilities", "limits"), "InitializeParams"
    ) or first(
        version_problem(params["protocolVersion"]),
        version_problem(params["minProtocolVersion"]) if "minProtocolVersion" in params else None,
        object_problem(params["host"], ("name", "version"), "InitializeParams/properties/host"),
        caps + "/type" if not isinstance(params["capabilities"], dict) else None,
        missing(params["capabilities"], ("hooks", "features"), caps)
        if isinstance(params["capabilities"], dict)
        else None,
        limits_problem(params["limits"]),
        path_problem(params["projectRoot"]) if "projectRoot" in params else None,
    )


def input_problem(given: Any) -> str | None:
    if MODE == "lax-input":
        return None
    if not isinstance(given, dict):
        return "CliRunInput/type"
    if missing(given, ("command", "args"), "CliRunInput"):
        return "CliRunInput/required"
    if not text(given["command"]):
        return "CliCommandName/type"
    if re.fullmatch(r"[a-z][a-z0-9-]*", given["command"]) is None:
        return "CliCommandName/pattern"
    return strings_problem(given["args"], "CliRunInput/properties/args")


def call_problem(params: Any) -> str | None:
    if not isinstance(params, dict):
        return "CliRunParams/type"
    return missing(params, ("projectRoot", "outDir", "input"), "CliRunParams") or first(
        path_problem(params["projectRoot"]), path_problem(params["outDir"]), input_problem(params["input"])
    )


def envelope_problem(message: dict[str, Any]) -> str | None:
    if "jsonrpc" not in message:
        return "Request/required"
    if message["jsonrpc"] != "2.0":
        return "Request/properties/jsonrpc/const"
    return None if isinstance(message["method"], str) else "Method/enum"


# Serving ------------------------------------------------------------------------------------------


def initialize_reply(request_id: int, params: dict[str, Any]) -> dict[str, Any] | None:
    high, low = params["protocolVersion"], params.get("minProtocolVersion", 1)
    lowest, highest = VERSIONS
    if low > highest or high < lowest or low > high:
        bad = error(request_id, "protocol-version-unsupported", f"this provider speaks {lowest}..{highest}")
        bad["error"]["data"]["supported"] = {"min": lowest, "max": highest}
        send(bad)
        return None
    chosen = highest if MODE == "picks-highest" else min(high, highest)
    proposed = params.get("limits", {}).get("maxMessageBytes", DEFAULT_LIMIT)
    limit = min(proposed, DEFAULT_LIMIT)
    limits: dict[str, Any] = {"maxMessageBytes": limit}
    if MODE != "no-max-in-flight":
        limits["maxInFlight"] = MAX_IN_FLIGHT
    send(
        result(
            request_id,
            {
                "protocolVersion": chosen,
                "provider": {"name": "raw", "version": "0.0.0"},
                "hooks": [{"kind": "cli", "id": "run"}],
                "features": {"required": [], "optional": ["progress", "artifacts", "cancel", "project-root"]},
                "limits": limits,
                "needs": {"freecad": False, "chromium": False, "network": False},
            },
        )
    )
    return {"limit": limit}


def on_initialize(request_id: int, params: Any) -> None:
    if SESSION["state"] != "new":
        send(error(request_id, "invalid-request", "initialize was already answered"))
    elif (problem := initialize_problem(params)) is not None:
        send(refusal(request_id, "invalid-params", "initialize params", problem))
    else:
        settled = initialize_reply(request_id, params)
        if settled is not None:
            SESSION.update(state="ready", limit=settled["limit"])
            if MODE == "early-notify":
                notify("$/log", {"level": "info", "message": "too early"})
            if MODE == "close-stdout":
                OUT.close()
                os.close(1)
                time.sleep(3600)  # still running, reading nothing


def on_shutdown(request_id: int) -> None:
    SESSION["state"] = "shutdown"
    if MODE == "reply-after-shutdown":
        send(result(request_id, None))
        for event in CANCELLED.values():
            event.set()
        for worker in list(WORKERS):
            worker.join(5)  # the late replies are written before ``exit`` is read, so none is lost to it
        return
    if MODE == "progress-after-shutdown":  # abandons its calls, then still reports on them
        send(result(request_id, None))
        for pending in list(CANCELLED):
            notify("$/progress", {"id": pending, "message": "still"})
        return
    for event in CANCELLED.values():
        event.set()

    def finish() -> None:
        for worker in list(WORKERS):
            worker.join(5)
        send(result(request_id, None))

    threading.Thread(target=finish, daemon=True).start()


def cancelled_reply(request_id: int, out_dir: Path) -> None:
    if MODE == "late-cancel":
        time.sleep(6)  # past the host's cancel grace
    if MODE == "delete-after-cancel":
        partial = out_dir / "partial.txt"
        partial.write_text("partial output", encoding="utf-8")
        LEFTOVERS.append(partial)  # removed once the next request arrives, after the reply was read
    send(error(request_id, "request-cancelled", "stopped"))
    if MODE == "duplicate-reply":
        send(result(request_id, {"coverage": {"status": "pass"}, "artifacts": []}))
    if MODE == "work-after-cancel":
        time.sleep(0.2)  # kept working after answering, then wrote its output
        (out_dir / "late.txt").write_text("written after the reply", encoding="utf-8")


def barrier(request_id: int, out_dir: Path) -> bool:
    """Wait until ``BARRIER_SIZE`` calls are in flight together; False when cancelled or refused first."""
    event = CANCELLED[request_id]
    with STATE_LOCK:
        SESSION["arrived"] += 1
        if MODE == "rejects-fifth" and SESSION["arrived"] > OVERLAP_ACCEPTED:
            send(error(request_id, "internal-error", "too many"))
            return False
        STATE_LOCK.notify_all()
        deadline = time.monotonic() + 60
        while SESSION["arrived"] < BARRIER_SIZE and not event.is_set() and time.monotonic() < deadline:
            STATE_LOCK.wait(0.05)
        reached = SESSION["arrived"] >= BARRIER_SIZE
    if not reached:
        event.wait(60)
        cancelled_reply(request_id, out_dir)
    return reached


def finish_call(request_id: int, args: list[str]) -> None:
    """Answer a call that waits for nothing."""
    if MODE == "unknown-notification":  # a protocol method, but not one a provider may send (section 5)
        notify("$/cancelRequest", {"id": request_id})
    if MODE == "sends-request":
        send({"jsonrpc": "2.0", "id": 1, "method": "$/log", "params": {}})
    body: dict[str, Any] = {"coverage": {"status": "pass"}, "artifacts": []}
    if "--outside" in args:
        body["coverage"] = {"status": "unknown", "reason": "the input is outside what this provider covers"}
    if MODE == "unsafe-int-output":
        body["output"] = {"n": 2**53}
    send(result(request_id, body))
    if MODE == "progress-after-reply":
        notify("$/progress", {"id": request_id, "fraction": 1.0})
    if MODE == "unsolicited-null-error":
        send(error(None, "internal-error"))


def hook(request_id: int, params: dict[str, Any]) -> None:
    out_dir, args = Path(params["outDir"]), params["input"].get("args", [])
    if "--barrier" in args and not barrier(request_id, out_dir):
        return
    if "--slow" not in args:
        finish_call(request_id, args)
        return
    if MODE == "log-flood":
        while True:  # ignores the deadline and the cancel, but never stops talking
            notify("$/log", {"level": "info", "message": "working"})
            time.sleep(0.02)
    if MODE == "finishes-soon" and not CANCELLED[request_id].wait(SOON):
        finish_call(request_id, args)
        return
    CANCELLED[request_id].wait(60)
    cancelled_reply(request_id, out_dir)


def on_call(request_id: int, params: Any) -> None:
    problem = call_problem(params)
    if problem is not None:
        send(refusal(request_id, "invalid-params", "cli/run params", problem))
        return
    if MODE == "rejects-extra-input" and set(params["input"]) - {"command", "args"}:
        send(error(request_id, "input-unsupported", "an input field this provider doesn't know"))
        return
    CANCELLED.setdefault(request_id, threading.Event())
    if MODE == "one-in-flight":
        hook(request_id, params)  # on the serial thread: the next request waits for this answer
        return
    worker = threading.Thread(target=hook, args=(request_id, params), daemon=True)
    WORKERS.append(worker)
    worker.start()


def on_request(message: dict[str, Any]) -> None:
    request_id = message["id"]
    problem = envelope_problem(message)
    if problem is not None:
        send(refusal(request_id, "invalid-request", "not a valid request", problem))
        return
    if unsafe(message.get("params")):
        send(error(request_id, "invalid-request", "an integer outside the safe range"))
        return
    method, params = message["method"], message.get("params")
    state = SESSION["state"]
    if method != "initialize" and state == "new":
        send(error(request_id, "not-initialized", "send initialize first"))
    elif state == "shutdown":
        send(error(request_id, "invalid-request", "the provider is shut down"))
    elif method == "initialize":
        on_initialize(request_id, params)
    elif method == "shutdown":
        on_shutdown(request_id)
    elif method == "cli/run":
        on_call(request_id, params)
    elif method in NOT_REQUESTS:
        send(error(request_id, "invalid-request", f"{method} is not a request"))
    else:
        for leftover in LEFTOVERS:
            leftover.unlink()
        LEFTOVERS.clear()
        send(error(request_id, "method-not-found", f"no hook {method}"))


def dispatch_request(message: dict[str, Any]) -> None:
    request_id = message["id"]
    if (
        not is_int(request_id)
        or not 1 <= request_id <= MAX_SAFE
        or (request_id <= SESSION["highest"] and MODE != "replays-ids")
    ):
        send(error(None, "invalid-request", "an id that isn't above the last one"))
        return
    SESSION["highest"] = max(SESSION["highest"], request_id)
    if MODE == "one-in-flight":
        CANCELLED.setdefault(request_id, threading.Event())  # a cancel read while it is queued still counts
        SERIAL.put(message)
        return
    on_request(message)


def serve_serially() -> None:
    while True:
        on_request(SERIAL.get())


def on_notification(message: dict[str, Any]) -> int | None:
    method, params = message["method"], message.get("params")
    if message.get("jsonrpc") != "2.0" and MODE != "lax-notifications":
        return None  # not a valid notification: ignored, and never answered
    if method == "exit":
        return 0 if SESSION["state"] == "shutdown" else 1
    if method == "$/cancelRequest" and isinstance(params, dict) and is_int(params.get("id")):
        event = CANCELLED.get(params["id"])
        if event is not None:
            event.set()
    return None


def dispatch(message: Any) -> int | None:
    if not isinstance(message, dict):
        send(error(None, "invalid-request", "a message is an object"))
    elif "method" in message and "id" in message:
        dispatch_request(message)
    elif "method" in message:
        return on_notification(message)
    elif "id" in message and ("result" in message or "error" in message) and message.get("jsonrpc") == "2.0":
        pass  # v1 providers send no requests, so a response answers nothing: dropped
    else:
        send(error(None, "invalid-request", "no method"))
    return None


def main() -> int:
    stdin = sys.stdin.buffer
    if MODE == "one-in-flight":
        threading.Thread(target=serve_serially, daemon=True).start()
    while True:
        try:
            body = read_frame(stdin)
            if body is None:
                return 0 if SESSION["state"] == "shutdown" else 1
            message = parse(body)
        except Unparsable:
            send(error(None, "parse-error", "not JSON"))
            continue
        except Fatal:
            return 1
        status = dispatch(message)
        if status is not None:
            return status


if __name__ == "__main__":
    os._exit(main())
