# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A synthetic provider for the host connection's tests: `python synthetic_provider.py '<json config>'`.

It speaks the protocol by hand over the runtime's framing, so a test can make it commit one fault at a time.
Every body it reads is appended to the file `log` of the config, one per line. The config's keys:

- `reply`: top-level keys that replace those of the default `initialize` reply;
- `reply_extra`: keys added to the reply, to its `provider` object and to its envelope;
- `error`: an error object that answers `initialize` instead of a result;
- `raw_reply`: a string sent as the body of the answer to `initialize`, as it is, so a test can send what the
  parser refuses (a duplicate key);
- `fault`: `stray` (one byte on standard output before any frame), `huge-header` (a header line of 2000 bytes),
  `big-frame` (a header that declares a body of 1 MiB + 1 in answer to `initialize`), `no-kind` (a message that is no request, notification or response), `batch` (a top-level array), `hang` (never answers
  `initialize`), `exit` (writes `boom` to standard error and exits on `initialize`), `stray-on-hook` (one byte before the answer
  to a hook request), `exit-on-hook` (writes `boom` to standard error and exits on a hook request),
  `result-wrong-type` and `result-extra` (a result whose `coverage.status` is an integer, or that carries
  properties the schema doesn't define), `hook-error` (answers a hook with `external-missing`), `ask` (sends a
  request of its own after `initialized`), `stray-response` (answers an id nobody asked about after `initialized`);
- `before_read`: messages written before the provider reads anything, then the file `ready` is created;
- `after_initialized`: messages written after `initialized`;
- `result`: top-level keys that replace those of each hook result; in a string, `@out` stands for the request's
  `outDir`. `result_without`: top-level keys taken out of each hook result. `setup`: operations run on files before
  the result is sent, each `{"op": "write", "path", "text"}`,
  `{"op": "symlink", "path", "target"}`, `{"op": "mkdir", "path"}`, `{"op": "fifo", "path"}` or
  `{"op": "chmod", "path", "mode"}`, with `@out` in the paths; they run before a `hook_error` is sent too. `after_reply`: `{"wait_for": file, "ops": [...], "done": file}`, run on a thread once the result is sent,
  the operations once the file `wait_for` exists, and `done` created after them;
- `hook_error`: an error object that answers each hook instead of a result, once the `setup` operations ran;
- `hook_output`: keys added to the `output` of each hook result;
- `child`: a file; a child that sleeps is started and its pid written there whole, before anything is read;
- `environ`: a file; the provider writes the names and values of its environment there as JSON when it starts.
- `release`: a folder; a hook request whose `input.hold` is a name is answered once the file of that name is in
  it, and until then other requests are read and answered;
  A held request's `input` may also say what `$/cancelRequest` does: `on_cancel` is `"cancelled"` (answers
  `request-cancelled` at once) or `"result"` (answers its result `cancel_delay` seconds later); with neither the
  cancel is ignored, as by a provider that can't stop. `ticks` makes it send `$/progress` every 0.1 s while held;
- `helper`: a file, and `slow_helper`: seconds. With both, a helper whose standard streams are /dev/null is started;
  it takes `slow_helper` seconds to clean up on TERM and then ends. Its pid is written to `helper` once its TERM
  handler is in place, and the provider reads nothing before that;
- `stderr_text`: written to standard error when a hook request arrives, before its `before_result`; with the fault
  `exit-on-hook` it replaces `boom`. A held request's `input` may carry `cancel_message`, the message of the
  `request-cancelled` error that `on_cancel: "cancelled"` answers with;
- `die`: a file; once it exists the provider writes `stderr_bytes` bytes (default 4) of `x` to standard error and
  exits with status 5;
- `fault` `deaf`: after `initialized` the provider never reads standard input again, so a large write to it
  blocks once the pipe is full;
- `fault` `fill-input`: once it has read `initialize` the provider fills its own standard input pipe (Linux: through
  `/proc/self/fd/0`), answers, creates the file `stuck` and never reads again, so the host's `initialized` blocks;
- `hold_shutdown`: a name; `shutdown` is answered only once the file of that name is in the `release` folder, and
  nothing else is read meanwhile, so the provider is still up while the host waits for the reply;
- `fault` `ignore-shutdown`: `shutdown` is never answered and `exit` is ignored. The `shutdown`, `exit` and
  stdin-close behaviour is otherwise the protocol's: `shutdown` answers `null`, `exit` exits with status 0.

A hook request's `input` may carry `before_result`, messages sent before its answer in which the string `"@id"` in
a `params.id` is replaced by the request's id, and `truncate`: the provider writes the header of its answer and part
of the body, and exits with status 6 inside the frame; `invalid_then_exit`: the provider writes one complete frame
whose body is not JSON, from a helper that writes it once the provider has exited with status 6.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

from benchhand_provider import framing

CONFIG = json.loads(sys.argv[1])
FAULT = CONFIG.get("fault")
OUT = sys.stdout.buffer
LOG = Path(CONFIG["log"])
SEND_LOCK = threading.Lock()
HELD: dict[int, dict[str, Any]] = {}  # the held requests that are unanswered, by id


def send(message: dict[str, Any] | list[Any]) -> None:
    with SEND_LOCK:
        OUT.write(framing.encode_frame(framing.dumps(message)))
        OUT.flush()


def reply_result() -> dict[str, Any]:
    result: dict[str, Any] = {
        "protocolVersion": 1,
        "provider": {"name": "synthetic", "version": "1.0.0"},
        "hooks": [{"kind": "kernel", "id": "build"}],
        "features": {"required": [], "optional": []},
        "limits": {"maxMessageBytes": 1048576, "maxInFlight": 4},
        "needs": {"freecad": False, "chromium": False, "network": False},
    }
    result.update(CONFIG.get("reply", {}))
    if "reply_extra" in CONFIG:
        result.update(CONFIG["reply_extra"])
        result["provider"] = {**result["provider"], **CONFIG["reply_extra"]}
    return result


def at_out(value: Any, out: str) -> Any:
    """`value` with `@out` in each string replaced by the request's `outDir`."""
    if isinstance(value, str):
        return value.replace("@out", out)
    if isinstance(value, list):
        return [at_out(item, out) for item in value]
    if isinstance(value, dict):
        return {key: at_out(item, out) for key, item in value.items()}
    return value


def run_ops(ops: list[dict[str, Any]], out: str) -> None:
    for op in at_out(ops, out):
        path = Path(op["path"])
        path.parent.mkdir(parents=True, exist_ok=True)
        if op["op"] == "write":
            path.write_bytes(op["text"].encode())
        elif op["op"] == "symlink":
            path.symlink_to(op["target"])
        elif op["op"] == "mkdir":
            path.mkdir(exist_ok=True)
        elif op["op"] == "fifo":
            os.mkfifo(path)
        elif op["op"] == "chmod":
            path.chmod(op["mode"])


def rewrite_after_reply(spec: dict[str, Any], out: str) -> None:
    while not Path(spec["wait_for"]).exists():
        time.sleep(0.01)
    run_ops(spec["ops"], out)
    Path(spec["done"]).touch()


def hook_result(params: dict[str, Any]) -> dict[str, Any]:
    coverage: dict[str, Any] = {"status": "pass"}
    output = {"received": params, **CONFIG.get("hook_output", {})}
    result: dict[str, Any] = {"coverage": coverage, "artifacts": [], "output": output}
    if FAULT == "result-wrong-type":
        coverage["status"] = 7
    if FAULT == "result-extra":
        coverage["note"] = "dropped"
        result["unknown"] = 1
    out = params["outDir"]
    run_ops(CONFIG.get("setup", []), out)
    result.update(at_out(CONFIG.get("result", {}), out))
    for key in CONFIG.get("result_without", []):
        result.pop(key, None)
    return result


def hang() -> None:
    while True:
        time.sleep(60)


def fill_own_input() -> None:
    """Fill the pipe on standard input to the last byte, through a write end of its own, so that every write of
    the host's to it blocks."""
    end = os.open("/proc/self/fd/0", os.O_WRONLY | os.O_NONBLOCK)
    for size in (4096, 1):
        try:
            while True:
                os.write(end, b"x" * size)
        except BlockingIOError:
            pass


def on_initialize(message: dict[str, Any]) -> None:
    if FAULT == "hang":
        hang()
    if FAULT == "fill-input":
        fill_own_input()
        send({"jsonrpc": "2.0", "id": message["id"], "result": reply_result()})
        Path(CONFIG["stuck"]).touch()
        hang()
    if FAULT == "exit":
        sys.stderr.write("boom\n")
        sys.stderr.flush()
        sys.exit(3)
    if FAULT == "big-frame":
        OUT.write(b"Content-Length: %d\r\n\r\n" % (framing.PRE_INITIALIZE_LIMIT + 1))
        OUT.flush()
        hang()
    if FAULT == "no-kind":
        send({"jsonrpc": "2.0"})
        return
    if FAULT == "batch":
        send([{"jsonrpc": "2.0", "id": message["id"], "result": reply_result()}])
        return
    if "error" in CONFIG:
        send({"jsonrpc": "2.0", "id": message["id"], "error": CONFIG["error"]})
        return
    if "raw_reply" in CONFIG:
        OUT.write(framing.encode_frame(CONFIG["raw_reply"].encode("utf-8")))
        OUT.flush()
        return
    envelope = {"jsonrpc": "2.0", "id": message["id"], "result": reply_result()}
    envelope.update(CONFIG.get("envelope_extra", {}))
    send(envelope)


def write_before_answer(message: dict[str, Any], given: dict[str, Any]) -> None:
    """The standard error text and the notifications that come before a hook request's answer."""
    if "stderr_text" in CONFIG:
        sys.stderr.write(CONFIG["stderr_text"])
        sys.stderr.flush()
    for before in given.get("before_result", []):
        params = before.get("params", {})
        if params.get("id") == "@id":
            before = {**before, "params": {**params, "id": message["id"]}}
        send(before)


def exit_then_write_invalid_frame() -> None:
    """Exit with status 6, and only then have a frame whose body is not JSON written: a forked helper waits until its
    parent is gone (its parent changes as the provider becomes a zombie), so the host, which kills on reading the
    frame, always kills a provider that has exited."""
    me = os.getpid()
    signal.signal(
        signal.SIGTERM, signal.SIG_IGN
    )  # before the fork: the host's wind-down TERM must not kill the helper
    if os.fork() == 0:
        while os.getppid() == me:
            time.sleep(0.001)
        OUT.write(b"Content-Length: 3\r\n\r\n{x}")
        OUT.flush()
        os._exit(0)
    os._exit(6)


def on_hook(message: dict[str, Any]) -> None:
    given = message["params"].get("input", {})
    if given.get("invalid_then_exit"):
        exit_then_write_invalid_frame()
    if given.get("truncate"):
        OUT.write(b'Content-Length: 100\r\n\r\n{"jsonrpc": ')
        OUT.flush()
        os._exit(6)
    write_before_answer(message, given)
    if FAULT == "stray-on-hook":
        OUT.write(b"x")
        OUT.flush()
    if FAULT == "exit-on-hook":
        if "stderr_text" not in CONFIG:
            sys.stderr.write("boom\n")
            sys.stderr.flush()
        sys.exit(4)
    if FAULT == "hook-error":
        error = {
            "code": -32007,
            "message": "FreeCAD is missing",
            "data": {"code": "external-missing", "fix": "install it"},
        }
        send({"jsonrpc": "2.0", "id": message["id"], "error": error})
        return
    if "hook_error" in CONFIG:
        run_ops(CONFIG.get("setup", []), message["params"]["outDir"])
        send({"jsonrpc": "2.0", "id": message["id"], "error": CONFIG["hook_error"]})
        return
    if "hold" in given:
        HELD[message["id"]] = message
        threading.Thread(target=answer_when_released, args=(message,), daemon=True).start()
        return
    send({"jsonrpc": "2.0", "id": message["id"], "result": hook_result(message["params"])})
    if "after_reply" in CONFIG:
        out = message["params"]["outDir"]
        threading.Thread(target=rewrite_after_reply, args=(CONFIG["after_reply"], out), daemon=True).start()


def answer_when_released(message: dict[str, Any]) -> None:
    name = Path(CONFIG["release"]) / message["params"]["input"]["hold"]
    next_tick = 0.0
    ticks = 0
    while not name.exists() and message["id"] in HELD:
        time.sleep(0.01)
        if message["params"]["input"].get("ticks") and time.monotonic() > next_tick:
            ticks += 1
            next_tick = time.monotonic() + 0.1
            send(
                {
                    "jsonrpc": "2.0",
                    "method": "$/progress",
                    "params": {"id": message["id"], "fraction": min(ticks / 1000, 1)},
                }
            )
    if HELD.pop(message["id"], None) is not None:
        send({"jsonrpc": "2.0", "id": message["id"], "result": hook_result(message["params"])})


def on_cancel(message: dict[str, Any]) -> None:
    held = HELD.get(message["params"]["id"])
    if held is None:
        return
    given = held["params"]["input"]
    if given.get("on_cancel") == "cancelled" and HELD.pop(held["id"], None) is not None:
        text = given.get("cancel_message", "stopped")
        error = {"code": -32005, "message": text, "data": {"code": "request-cancelled"}}
        send({"jsonrpc": "2.0", "id": held["id"], "error": error})
    elif given.get("on_cancel") == "result":
        threading.Timer(given.get("cancel_delay", 0), answer_now, args=(held,)).start()


def answer_now(held: dict[str, Any]) -> None:
    if HELD.pop(held["id"], None) is not None:
        send({"jsonrpc": "2.0", "id": held["id"], "result": hook_result(held["params"])})


def die_when_told() -> None:
    while not Path(CONFIG["die"]).exists():
        time.sleep(0.01)
    sys.stderr.write("x" * CONFIG.get("stderr_bytes", 4))
    sys.stderr.flush()
    os._exit(5)


def on_initialized() -> None:
    for message in CONFIG.get("after_initialized", []):
        send(message)
    if FAULT == "ask":
        send({"jsonrpc": "2.0", "id": 7, "method": "kernel/build", "params": {}})
    if FAULT == "stray-response":
        send({"jsonrpc": "2.0", "id": 99, "result": {}})
    if FAULT == "deaf":
        hang()


SLOW_HELPER = """
import os, signal, sys, time
def term(*_):
    time.sleep(float(sys.argv[2]))
    os._exit(0)
signal.signal(signal.SIGTERM, term)
open(sys.argv[1] + ".tmp", "w").write(str(os.getpid()))
os.replace(sys.argv[1] + ".tmp", sys.argv[1])
time.sleep(600)
"""


def start_slow_helper(marker: Path, cleanup_seconds: float) -> None:
    """A helper with no end of the provider's pipes, which takes `cleanup_seconds` to clean up on TERM."""
    null = subprocess.DEVNULL
    command = [sys.executable, "-c", SLOW_HELPER, str(marker), str(cleanup_seconds)]
    subprocess.Popen(command, stdin=null, stdout=null, stderr=null)
    deadline = time.monotonic() + 10
    while not marker.exists() and time.monotonic() < deadline:
        time.sleep(0.01)


def write_whole(path: Path, text: str) -> None:
    """Write `text` to `path` so that a reader that sees the file sees all of it."""
    staged = path.with_name(path.name + ".tmp")
    staged.write_text(text)
    os.replace(staged, path)


def before_reading() -> None:
    if "die" in CONFIG:
        threading.Thread(target=die_when_told, daemon=True).start()
    if "child" in CONFIG:
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"])
        write_whole(Path(CONFIG["child"]), str(child.pid))
    if "slow_helper" in CONFIG:
        start_slow_helper(Path(CONFIG["helper"]), float(CONFIG["slow_helper"]))
    if FAULT == "stray":
        OUT.write(b"x")
        OUT.flush()
    if FAULT == "huge-header":
        OUT.write(b"X-Pad: " + b"a" * 2000 + b"\r\n\r\n")
        OUT.flush()
    for message in CONFIG.get("before_read", []):
        send(message)
    if "ready" in CONFIG:
        Path(CONFIG["ready"]).touch()


def on_other(message: dict[str, Any]) -> None:
    """A cancel, or a hook request."""
    if message.get("method") == "$/cancelRequest":
        on_cancel(message)
    elif message.get("method") is not None and "id" in message:
        on_hook(message)


def on_shutdown(message: dict[str, Any]) -> None:
    if "hold_shutdown" in CONFIG:
        while not (Path(CONFIG["release"]) / CONFIG["hold_shutdown"]).exists():
            time.sleep(0.01)
    if FAULT != "ignore-shutdown":
        send({"jsonrpc": "2.0", "id": message["id"], "result": None})


def main() -> None:
    if "environ" in CONFIG:
        write_whole(Path(CONFIG["environ"]), json.dumps(dict(os.environ)))
    before_reading()
    stdin = sys.stdin.buffer
    while True:
        body = framing.read_frame(stdin, lambda: 1 << 25)
        if body is None:
            return
        with LOG.open("ab") as log:
            log.write(body + b"\n")
        message = json.loads(body)
        method = message.get("method")
        if method == "initialize":
            on_initialize(message)
        elif method == "initialized":
            on_initialized()
        elif method == "shutdown":
            on_shutdown(message)
        elif method == "exit":
            if FAULT != "ignore-shutdown":
                return
        else:
            on_other(message)


main()
