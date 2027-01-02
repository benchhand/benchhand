# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What the M1 acceptance tests share (design-v8.7 §14): an installed `benchhand mcp` started in a folder outside
this checkout, a scripted stdio MCP client over it, and the `mcp` view that the installed registry gives.

The client speaks JSON-RPC lines on the server's stdin and stdout, as an agent host does. `Served.close` ends the
input and checks that the server stopped with exit status 0 and wrote nothing but replies to stdout. Every read of
the server's stdout waits at most `REPLY_S`, so a server that never answers fails the test instead of holding its
worker; the wheel tier runs with no per-test timeout.
"""

from __future__ import annotations

import hashlib
import json
import os
import queue
import re
import subprocess
import threading
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import IO, Any

import pytest

WAIT_S = 60
REPLY_S = 600.0
"""The longest the client waits for the server's next stdout line, past the longest call a wheel test makes, which
may build a provider environment."""
INSTRUCTIONS = (
    "This project uses benchhand. Call `flow.guide` before starting and whenever unsure; follow its next action; "
    "ask the user at gates as instructed."
)
M1_TOOLS = {"project.open", "flow.guide", "record.read", "env.doctor"}
"""The read tools of design-v8.7 §14's M1.7 row, which the installed server must list."""

GATE_RECORD = "BENCHHAND_GATE_TEST"
PROJECT_FILE = "benchhand.toml"
SMOKE_PREFIX = "LMP-"
"""The part-number prefix of the committed lamp fixtures, M1.7's smoke test, which never earns the gate."""
NOT_RUN = (
    f"not run: {GATE_RECORD} names no gate-test record; set it to the folder of the owner's gate-test project to run "
    "the milestone gates"
)


def installed_contracts(venv: Path) -> Path:
    """The installed contracts package's `tools/` folder: the registry and the bundled schemas."""
    return next((venv / "lib").glob("python3*/site-packages/benchhand_contracts/tools"))


def v8_view(contracts: Path) -> list[str]:
    """The `mcp` view of `benchhand mcp`, generated from the installed registry: each tool that isn't admin, sets
    `v8_layout` and has no flag or one that the installed `flags.json` turns on. The server binds only a v8 project, so
    it lists nothing else (design-v8.7 §14, M1.7)."""
    registry = json.loads((contracts / "registry.json").read_text(encoding="utf-8"))
    shipped = json.loads((contracts.parents[1] / "benchhand" / "flags.json").read_text(encoding="utf-8"))
    on = {key for key, flag in shipped["flags"].items() if flag["variants"][flag["defaultVariant"]] is True}
    return sorted(
        descriptor["name"]
        for entry in registry["tools"]
        if (descriptor := entry["descriptor"])["access"] != "admin"
        and descriptor.get("v8_layout") is True
        and descriptor.get("flag") in (None, *on)
    )


INIT_UNCONFIRMED = "project.init_unconfirmed"
"""The refusal of a server's ``project.open`` with ``init`` in a folder that holds no project, until the call carries
the ``init_confirmation`` the refusal gives (bead bhn-4qttp)."""


def confirmed_action(refused: dict[str, Any], folder: Path) -> dict[str, Any]:
    """The arguments of the one next action of ``refused``, a ``project.open`` refusal of ``folder`` that asks the
    user to set it up as a project: its call, with ``init`` and the confirmation token, which needs the user."""
    [action] = refused["next_actions"]
    arguments = action["arguments"]
    assert (action["tool"], action["needs_user"]) == ("project.open", True), action
    assert (arguments["folder"], arguments["init"]) == (str(folder), True), action
    assert re.fullmatch(r"[0-9a-f]{32}", arguments["init_confirmation"]), action
    return arguments


def init_open(
    call: Callable[[str, dict[str, Any]], dict[str, Any]], arguments: dict[str, Any]
) -> dict[str, Any]:
    """``project.open`` with ``init`` on a folder that holds no project yet, as an agent whose user said yes makes
    it: the first call is refused with ``project.init_unconfirmed``, asserted here, and the call its next action
    names, with the same other arguments, is the one whose envelope comes back."""
    refused = call("project.open", arguments)
    assert (refused["status"], [f["code"] for f in refused["findings"]]) == ("refused", [INIT_UNCONFIRMED]), (
        refused
    )
    return call("project.open", {**arguments, **confirmed_action(refused, Path(arguments["folder"]))})


def open_or_init(served: Served, project: Path) -> dict[str, Any]:
    """``project.open`` on ``project``, with ``init`` only when the refusal is ``project.not_found`` and names that
    call, with its confirmation, as its next action."""
    opened = served.call("project.open", {"folder": str(project)})
    if opened["status"] == "refused" and [f["code"] for f in opened["findings"]] == ["project.not_found"]:
        opened = served.call("project.open", confirmed_action(opened, project))
    return opened


class Served:
    """The installed `benchhand mcp` started in `cwd`, initialized, with its state under `home`, and with the
    variables of `extra` (none by default) beside the three it is given, such as the pause points of a kill test or
    the hold log of the hold-cost test. ``command`` is the program and arguments to start, by default the venv's
    ``benchhand mcp``; a registration of a host gives its own, started exactly as the host would."""

    def __init__(
        self,
        venv: Path,
        cwd: Path,
        home: Path,
        extra: Mapping[str, str] | None = None,
        *,
        command: Sequence[str] | None = None,
    ) -> None:
        environ = {
            "PATH": str(venv / "bin"),
            "HOME": str(home),
            "BENCHHAND_STATE_DIR": str(home / "state"),
            **(extra or {}),
        }
        self._process = subprocess.Popen(  # noqa: S603 - the installed console script, with fixed arguments
            list(command) if command is not None else [str(venv / "bin" / "benchhand"), "mcp"],
            cwd=cwd,
            env=environ,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        self._next = 0
        assert self._process.stdout is not None
        self._lines: queue.Queue[bytes] = queue.Queue()
        self._reader = threading.Thread(
            target=_read_lines, args=(self._process.stdout, self._lines), name="rc-mcp-stdout", daemon=True
        )
        self._reader.start()
        try:
            self.initialized = self.request(
                "initialize",
                {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "rc5", "version": "0"},
                },
            )
        except BaseException:
            self.kill()  # a server that didn't answer its initialize has no client left to stop it
            raise
        self.notify("notifications/initialized")

    def request(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        self.send(method, params)
        line = self.line()
        assert line, f"the server ended before it answered {method}"
        reply = json.loads(line)
        assert reply.get("id") == self._next, reply
        assert "error" not in reply, reply
        return reply["result"]

    def line(self) -> bytes:
        """The server's next stdout line, b"" once stdout ended; a `TimeoutError` when none comes within
        `REPLY_S`."""
        try:
            return self._lines.get(timeout=REPLY_S)
        except queue.Empty:
            raise TimeoutError(f"the server wrote no line to stdout in {REPLY_S} s") from None

    def send(self, method: str, params: dict[str, Any]) -> None:
        """Send the request `method` and read no reply: a kill test stops the server before it gives one."""
        assert self._process.stdin is not None
        self._next += 1
        message = {"jsonrpc": "2.0", "id": self._next, "method": method, "params": params}
        self._process.stdin.write(json.dumps(message).encode() + b"\n")
        self._process.stdin.flush()

    def notify(self, method: str) -> None:
        assert self._process.stdin is not None
        self._process.stdin.write(json.dumps({"jsonrpc": "2.0", "method": method}).encode() + b"\n")
        self._process.stdin.flush()

    def call(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """The envelope of `tool`: its text block is the structured content, and it is a tool error exactly when
        its status is `error`."""
        result = self.request("tools/call", {"name": tool, "arguments": arguments})
        envelope = result["structuredContent"]
        assert json.loads(result["content"][0]["text"]) == envelope
        assert result.get("isError", False) == (envelope["status"] == "error"), envelope
        return envelope

    def close(self) -> None:
        """End the input, and check the server stopped with exit status 0 and wrote only replies to stdout."""
        assert self._process.stdin is not None
        self._process.stdin.close()
        exit_status = self._process.wait(WAIT_S)
        # A process the server started may hold its stdout open: wait for it at most WAIT_S.
        self._reader.join(WAIT_S)
        assert not self._reader.is_alive(), f"the server's stdout stayed open {WAIT_S} s after it exited"
        rest = b"".join(iter(self._lines.get_nowait, b""))
        assert rest == b"", "the server wrote something other than replies to stdout"
        assert exit_status == 0

    def kill(self) -> None:
        """Stop a server that is still running, as a test's cleanup, or as the kill of a kill test."""
        if self._process.poll() is None:
            self._process.kill()
            self._process.wait(WAIT_S)

    @property
    def returncode(self) -> int | None:
        """The server's exit status once it stopped, negative for the signal that stopped it; None while it runs."""
        return self._process.poll()


def _read_lines(stream: IO[bytes], lines: queue.Queue[bytes]) -> None:
    """Put each line of ``stream`` on ``lines``, then b"" once it ends."""
    try:
        for line in iter(stream.readline, b""):
            lines.put(line)
    except (OSError, ValueError):
        pass
    finally:
        lines.put(b"")


def gate_record() -> Path:
    """The gate-test folder BENCHHAND_GATE_TEST names, for a milestone gate; the test fails as not run when it names
    none, or a folder that isn't the owner's gate-test."""
    given = os.environ.get(GATE_RECORD, "")
    if not given:
        pytest.fail(NOT_RUN, pytrace=False)
    folder = Path(given).expanduser().resolve()
    if not (folder / PROJECT_FILE).is_file():
        pytest.fail(f"not run: {GATE_RECORD} names {folder}, which holds no {PROJECT_FILE}", pytrace=False)
    parts = sorted(path.parent.name for path in folder.glob("parts/*/part.toml"))
    if not 3 <= len(parts) <= 5:
        pytest.fail(
            f"not run: gate-test holds 3 to 5 parts (design §14), {folder} holds {len(parts)}", pytrace=False
        )
    if any(part.startswith(SMOKE_PREFIX) for part in parts):
        pytest.fail(
            f"not run: {folder} holds the lamp smoke fixture's parts, not the owner's gate-test",
            pytrace=False,
        )
    return folder


def record_digests(record: Path) -> dict[str, str]:
    """The sha256 of every file of `record`, followed through any link, by its path: a gate checks the owner's record
    holds the same after the flow ran on its copy."""
    return {
        path.relative_to(record).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(record.rglob("*"))
        if path.is_file()
    }
