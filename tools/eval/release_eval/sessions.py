# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The stdio MCP session under the runner's bounds (spec 017 research R2, R15), written against spec 014's
contract: ``benchhand mcp --project <folder>`` serves newline-delimited JSON-RPC on stdio. Each request is one
line and each reply one line, so a call runs through ``ContainedChild.request`` with its deadline, memory cap and
output bound. A breach reaps the server, and the caller starts a fresh one on the same lane.

The worker that hosts spec 014's in-process debug entry is left to the F1 target (``bhn-ma9cz``) or to spec 014's
landing, which publishes that entry (lead ruling on bhn-mv7d7)."""

from __future__ import annotations

import itertools
import json
from dataclasses import dataclass
from pathlib import Path
from types import TracebackType
from typing import Any

from release_eval.runner import Census, ChildLimits, ContainedChild, ContainedRun, Lane, Placement

PROTOCOL_VERSION = "2025-06-18"
INITIALIZE_SECONDS = 60.0
CLIENT_INFO = {"name": "benchhand-release-eval", "version": "0"}


def stdio_server_argv(benchhand: Path, project: Path) -> list[str]:
    """The candidate's server over stdio on ``project``, started from its environment (FR-002)."""
    return [str(benchhand), "mcp", "--project", str(project)]


def _is_reply_to(line: bytes, request_id: int) -> bool:
    """Whether ``line`` answers ``request_id``. A notification, a server request or a reply to another id is
    skipped; a line that isn't a JSON object is taken, and O3 judges it."""
    try:
        message = json.loads(line)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return True
    if not isinstance(message, dict):
        return True
    return "method" not in message and message.get("id") == request_id


@dataclass(frozen=True)
class McpReply:
    """One JSON-RPC reply and the contained run that carried it. ``message`` is None when no whole reply came."""

    run: ContainedRun
    message: dict[str, Any] | None

    @property
    def envelope(self) -> dict[str, Any] | None:
        """The tool result's ``structuredContent``: the benchhand envelope."""
        result = (self.message or {}).get("result")
        content = result.get("structuredContent") if isinstance(result, dict) else None
        return content if isinstance(content, dict) else None

    @property
    def succeeded(self) -> bool:
        """A reply that carries a result: a JSON-RPC error, or no whole reply, doesn't."""
        return self.message is not None and "result" in self.message


class McpStdioSession:
    """One stdio server on one project copy, started on ``lane``. ``with`` reaps it."""

    def __init__(self, lane: Lane, argv: list[str], placement: Placement, limits: ChildLimits) -> None:
        self._child: ContainedChild = lane.start(argv, placement, limits, session=True)
        self._ids = itertools.count(1)

    def __enter__(self) -> McpStdioSession:
        return self

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, traceback: TracebackType | None
    ) -> None:
        self._child.reap()

    def census(self) -> Census:
        """What the server's group holds now: the server and whatever it launched and left running."""
        return self._child.census()

    def _send(
        self, method: str, params: dict[str, Any], deadline_seconds: float, until: float | None = None
    ) -> McpReply:
        request_id = next(self._ids)
        request = {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}
        run = self._child.request(
            json.dumps(request).encode(),
            deadline_seconds,
            accept=lambda line: _is_reply_to(line, request_id),
            until=until,
        )
        try:
            message = json.loads(run.stdout) if run.stdout else None
        except (json.JSONDecodeError, UnicodeDecodeError):
            message = None
        return McpReply(run, message if isinstance(message, dict) else None)

    def initialize(
        self, deadline_seconds: float = INITIALIZE_SECONDS, until: float | None = None
    ) -> McpReply:
        """Start the session. A reply with a result is followed by ``notifications/initialized``; an error is not,
        and the caller judges it by ``succeeded``. ``until`` is the monotonic time of an enclosing deadline."""
        params = {"protocolVersion": PROTOCOL_VERSION, "capabilities": {}, "clientInfo": CLIENT_INFO}
        reply = self._send("initialize", params, deadline_seconds, until)
        if reply.succeeded:
            note = {"jsonrpc": "2.0", "method": "notifications/initialized"}
            stdin = self._child.process.stdin
            if stdin is not None:
                stdin.write(json.dumps(note).encode() + b"\n")
                stdin.flush()
        return reply

    def call_tool(
        self, name: str, arguments: Any, deadline_seconds: float, until: float | None = None
    ) -> McpReply:
        return self._send("tools/call", {"name": name, "arguments": arguments}, deadline_seconds, until)
