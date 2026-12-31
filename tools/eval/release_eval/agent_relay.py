# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The harness's stdio relay between an agent host and ``benchhand mcp`` (spec 017 FR-021 to FR-023, FR-047),
written against spec 014's contract: newline-delimited JSON-RPC on stdio.

The host starts the relay as its only MCP server. The relay starts the candidate's server with the environment
the runner wrote, which holds no credential, and carries every line both ways unchanged.

It logs a ``relay_start`` entry before it starts the server, and a ``relay_end`` entry only once the server's
stderr reached its end and every entry read from it is logged; a relay stopped before that leaves O1 incomplete,
never clean. A SIGTERM from the host ends it the way the end of its input does, within the same bounds.

Each ``--request-field`` names an argument whose boolean value a ``call`` entry's ``request`` holds, true or false
(false when the call left it out or gave something else): the fields that tell the steps of a journey apart, such
as a flag. No other argument is logged, so no text the host chose reaches the log.

The relay logs the server's exit status in its ``relay_end`` entry, so a server that crashed after its last reply
fails the run even when the host ended clean.

For each ``tools/call`` it logs a ``call_start`` entry, so a call cut off before its reply still shows (O2). It
snapshots the project before the request and after its reply, and appends a ``call`` entry before it hands the
reply to the host, so a write the host makes on reading it falls outside the call. The entry holds the tool, its
envelope, the tree digests, each path the call changed, and the approval digest of each decision file it changed.
A change between two calls is then one no benchhand call made (FR-022). With ``--tree`` the relay names it: the
entry also holds what changed ``authored`` since the tree the harness kept last, and the relay keeps the tree after
the call there (``agent_log.authored_since``).

Server stderr goes to the run's raw folder up to the output bound. A traceback on it is logged as a ``crash``
entry, never as its text (O1); a line that is a JSON object with ``runtime`` and ``step`` is a provider host trace
line, logged as a ``trace`` entry (FR-023).

With ``--propagate-exit`` the relay's own exit status is 1 unless the server exited 0, so a scripted client's
close sees a server that crashed or was killed without a traceback; without it the status is always 0, as the agent
suite's runner expects.

Usage: ``python -m release_eval.agent_relay [--run <id>] --log <log> --project <dir> --raw <dir> --server-env <json>
[--request-field <name>]... [--tree <file>] [--propagate-exit] -- <server argv>``. With ``--run`` every entry it
writes holds the run's id."""

from __future__ import annotations

import argparse
import functools
import json
import signal
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Collection, Mapping
from pathlib import Path
from types import FrameType
from typing import IO, Any

from release_eval.agent_log import (
    DECISIONS_PREFIX,
    UNLISTED_TOOL,
    append,
    approval_digest,
    authored_since,
    keep_tree,
    project_digest,
)
from release_eval.agent_tasks import registered_tool_ids
from release_eval.oracles import TRACEBACK_MARK, changed_paths, tree_snapshot
from release_eval.runner import OUTPUT_BOUND_BYTES, REAP_SECONDS


@functools.cache
def _registry() -> frozenset[str]:
    return frozenset(registered_tool_ids())


def listed_tool(name: object) -> str:
    """A tools/call name as the log keeps it: the name when it is exactly a tool id of the published registry, else
    ``UNLISTED_TOOL`` (FR-047)."""
    return name if isinstance(name, str) and name in _registry() else UNLISTED_TOOL


def _message(line: bytes) -> dict[str, Any] | None:
    try:
        value = json.loads(line)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None
    return value if isinstance(value, dict) else None


def request_flags(request: Mapping[str, Any], fields: Collection[str]) -> dict[str, bool]:
    """For each of ``fields``, whether the tools/call's arguments hold it as boolean true; nothing else of them."""
    params = request.get("params")
    arguments = params.get("arguments") if isinstance(params, dict) else None
    held = arguments if isinstance(arguments, dict) else {}
    return {name: held.get(name) is True for name in sorted(fields)}


def call_entry(
    request: Mapping[str, Any], reply: Mapping[str, Any] | None, fields: Collection[str] = ()
) -> dict[str, Any]:
    """The ``call`` fields of one tools/call and its reply: the tool, the status, the benchhand envelope and the
    ``request`` flags of ``fields``. A JSON-RPC error, an MCP error result without an envelope, or no reply at all
    is an ``error`` with no envelope."""
    params = request.get("params")
    tool = params.get("name") if isinstance(params, dict) else None
    result = (reply or {}).get("result")
    content = result.get("structuredContent") if isinstance(result, dict) else None
    envelope = content if isinstance(content, dict) else None
    status = envelope.get("status") if envelope is not None else None
    if not isinstance(status, str):
        status = (
            "error"
            if reply is None or "error" in reply or (isinstance(result, dict) and result.get("isError"))
            else None
        )
    return {
        "tool": listed_tool(tool),
        "status": status,
        "envelope": envelope,
        "request": request_flags(request, fields),
    }


def trace_line(line: bytes) -> tuple[str, str] | None:
    """A provider host trace line's runtime and step, or None for any other stderr line."""
    message = _message(line)
    if message is None:
        return None
    runtime, step = message.get("runtime"), message.get("step")
    return (runtime, step) if isinstance(runtime, str) and isinstance(step, str) else None


class Relay:
    def __init__(
        self, log: Path, project: Path, server: subprocess.Popen[bytes], host_out: IO[bytes]
    ) -> None:
        self._log = log
        self._run: str | None = None
        """The id each entry holds; set by ``main`` from ``--run``."""
        self._request_fields: tuple[str, ...] = ()
        """The request fields a call entry holds; set by ``main`` from ``--request-field``."""
        self._tree: Path | None = None
        """The file of the last tree the harness kept; set by ``main`` from ``--tree``."""
        self._project = project
        self._server = server
        self._host_out = host_out
        self._pending: dict[str, threading.Event] = {}
        self._replies: dict[str, tuple[dict[str, Any], bytes]] = {}
        self._lock = threading.Lock()
        self._host_lock = threading.Lock()
        self._closed = threading.Event()
        self.drained = False
        """Whether server stderr reached its end and every entry read from it is logged."""

    def label(self, run: str | None, request_fields: Collection[str], tree: Path | None = None) -> None:
        """Give each entry the run's id, and each call entry the flags of ``request_fields`` and, with ``tree``,
        what was authored since the tree kept there."""
        self._run = run
        self._request_fields = tuple(request_fields)
        self._tree = tree

    def _to_host(self, line: bytes) -> None:
        with self._host_lock:
            self._host_out.write(line)
            self._host_out.flush()

    def _server_lines(self) -> None:
        """Carry each server line to the host, except a reply to a held call, which ``_call`` carries once the
        call's entry is logged."""
        stdout = self._server.stdout
        if stdout is None:
            return
        for line in stdout:
            message = _message(line)
            key = (
                json.dumps(message["id"])
                if message is not None and "method" not in message and "id" in message
                else None
            )
            with self._lock:
                held = key is not None and key in self._pending
                if held and key is not None:
                    self._replies[key] = (message or {}, line)
                    self._pending.pop(key).set()
            if not held:
                self._to_host(line)
        self._closed.set()
        with self._lock:
            for event in self._pending.values():
                event.set()

    def server_stderr(self, raw_file: Path) -> None:
        """Keep server stderr in the raw folder up to the bound, and log each trace line."""
        stderr = self._server.stderr
        if stderr is None:
            return
        kept, crashed = 0, False
        with raw_file.open("ab") as raw:
            for line in stderr:
                if kept < OUTPUT_BOUND_BYTES:
                    raw.write(line[: OUTPUT_BOUND_BYTES - kept])
                    kept += len(line)
                if not crashed and TRACEBACK_MARK.encode() in line:
                    crashed = True
                    append(self._log, "crash", source="server", run=self._run)
                trace = trace_line(line)
                if trace is not None:
                    append(self._log, "trace", runtime=trace[0], step=trace[1], run=self._run)
        self.drained = True

    def _forward(self, line: bytes) -> None:
        stdin = self._server.stdin
        if stdin is not None:
            stdin.write(line if line.endswith(b"\n") else line + b"\n")
            stdin.flush()

    def _call(self, line: bytes, request: dict[str, Any]) -> None:
        key = json.dumps(request["id"])
        event = threading.Event()
        with self._lock:
            self._pending[key] = event
        before = tree_snapshot(self._project)
        authored = None if self._tree is None else authored_since(self._tree, before)
        params = request.get("params")
        append(
            self._log,
            "call_start",
            tool=listed_tool(params.get("name") if isinstance(params, dict) else None),
            at=time.time(),
            run=self._run,
        )
        started = time.monotonic()
        if self._closed.is_set():
            event.set()
        else:
            self._forward(line)
        event.wait()
        seconds = time.monotonic() - started
        after = tree_snapshot(self._project)
        if self._tree is not None:
            keep_tree(self._tree, after)
        changed = {path: [before.get(path), after.get(path)] for path in sorted(changed_paths(before, after))}
        approvals = {
            path: approval_digest(self._project, path)
            for path in changed
            if path.startswith(DECISIONS_PREFIX)
        }
        reply = self._replies.pop(key, None)
        fields = call_entry(request, None if reply is None else reply[0], self._request_fields)
        append(
            self._log,
            "call",
            **fields,
            seconds=seconds,
            before=project_digest(before),
            after=project_digest(after),
            changed=changed,
            approvals=approvals,
            authored=authored,
            run=self._run,
        )
        if reply is not None:
            self._to_host(reply[1])

    def run(self, host_in: IO[bytes]) -> None:
        reader = threading.Thread(target=self._server_lines, daemon=True)
        reader.start()
        try:
            for line in host_in:
                request = _message(line)
                if request is not None and request.get("method") == "tools/call" and "id" in request:
                    self._call(line, request)
                elif not self._closed.is_set():
                    self._forward(line)
        except BrokenPipeError:
            pass
        finally:
            if self._server.stdin is not None:
                self._server.stdin.close()
            try:
                self._server.wait(REAP_SECONDS)
            except subprocess.TimeoutExpired:
                self._server.kill()
                self._server.wait(REAP_SECONDS)
            reader.join(REAP_SECONDS)


class _Terminated(Exception):
    """The host sent SIGTERM: the relay shuts down as at the end of its input."""


def _terminate(_signum: int, _frame: FrameType | None) -> None:
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    raise _Terminated


def _serve(relay: Relay, host_in: IO[bytes]) -> Any:
    """Run ``relay`` until its input ends or the host sends SIGTERM. SIGTERM is then ignored while the relay
    finishes its bounded shutdown; gives the handler to restore."""
    previous = signal.signal(signal.SIGTERM, _terminate)
    try:
        relay.run(host_in)
    except _Terminated:
        pass
    finally:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
    return previous


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="release_eval.agent_relay", description=__doc__)
    parser.add_argument("--run", help="the id each entry holds")
    parser.add_argument(
        "--request-field",
        action="append",
        default=[],
        help="an argument whose boolean value a call entry holds",
    )
    parser.add_argument("--log", type=Path, required=True)
    parser.add_argument("--project", type=Path, required=True)
    parser.add_argument("--raw", type=Path, required=True)
    parser.add_argument("--server-env", type=Path, required=True)
    parser.add_argument("--tree", type=Path, help="the file of the last tree the harness kept")
    parser.add_argument(
        "--propagate-exit",
        action="store_true",
        help="exit 1 unless the server exited 0, as a scripted client that must see a server's crash needs",
    )
    parser.add_argument("server", nargs=argparse.REMAINDER)
    arguments = parser.parse_args(argv)
    server_argv = arguments.server[1:] if arguments.server[:1] == ["--"] else arguments.server
    if not server_argv:
        parser.error("no server argv after --")
    env = json.loads(arguments.server_env.read_text(encoding="utf-8"))
    relay_id = uuid.uuid4().hex
    append(arguments.log, "relay_start", relay=relay_id, run=arguments.run)
    server = subprocess.Popen(
        server_argv,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
        cwd=arguments.raw,
    )
    relay = Relay(arguments.log, arguments.project, server, sys.stdout.buffer)
    relay.label(arguments.run, arguments.request_field, arguments.tree)
    raw_file = arguments.raw / f"server-{server.pid}.stderr"
    stderr_reader = threading.Thread(target=relay.server_stderr, args=(raw_file,), daemon=True)
    stderr_reader.start()
    previous = _serve(relay, sys.stdin.buffer)
    try:
        stderr_reader.join(REAP_SECONDS)  # bounded: a reader still short of the end logs no relay_end
        if relay.drained:
            append(arguments.log, "relay_end", relay=relay_id, exit=server.returncode, run=arguments.run)
    finally:
        signal.signal(signal.SIGTERM, previous)
    return 1 if arguments.propagate_exit and server.returncode != 0 else 0


if __name__ == "__main__":
    sys.exit(main())
