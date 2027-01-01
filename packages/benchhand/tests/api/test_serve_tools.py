# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``serve.start``, ``serve.status``, ``serve.stop`` and ``benchhand mcp --serve`` (design-v8.8-m6 §M6.1, serve from
MCP; bead bhn-bn3w.9.4).

Each test runs ``benchhand mcp`` as a process through its production entry, ``benchhand.cli.main``, in its own
session, on a copy of lamp-fdm an open recorded, and talks to it as an MCP client does over stdio; the serve it
starts is read over HTTP on loopback. The default run blocks sockets, so the module opts in.

Over 1 s: each test starts a server process."""

from __future__ import annotations

import contextlib
import http.client
import json
import os
import re
import signal
import subprocess
import sys
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import IO, Any

import pytest
from test_cli_serve import _environ, _lamp

pytestmark = pytest.mark.enable_socket

ENTRY = "import sys; from benchhand.cli import main; main(['mcp', *sys.argv[1:]])"
WAIT_S = 60.0
URL = re.compile(r"^http://127\.0\.0\.1:([0-9]+)/$")
LOGGED = re.compile(r"benchhand serve: (http://127\.0\.0\.1:[0-9]+/)")


class Server:
    """``benchhand mcp`` as a process, with its client's end of stdin and stdout, and its stderr's lines."""

    def __init__(self, arguments: list[str], environ: dict[str, str]) -> None:
        self.process = subprocess.Popen(  # noqa: S603
            [sys.executable, "-c", ENTRY, *arguments],
            env=environ,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        )
        self.lines: list[str] = []
        self._next = 0
        self._replies: dict[int, dict[str, Any]] = {}
        self._arrived = threading.Condition()
        assert self.process.stdout is not None and self.process.stderr is not None
        threading.Thread(target=self._read, args=(self.process.stdout,), daemon=True).start()
        threading.Thread(target=self._log, args=(self.process.stderr,), daemon=True).start()
        self.request(
            "initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t"}}
        )
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def _read(self, stdout: IO[bytes]) -> None:
        for line in stdout:
            message = json.loads(line)
            with self._arrived:
                if isinstance(message.get("id"), int):
                    self._replies[message["id"]] = message
                self._arrived.notify_all()

    def _log(self, stderr: IO[bytes]) -> None:
        for line in stderr:
            with self._arrived:
                self.lines.append(line.decode(errors="replace"))
                self._arrived.notify_all()

    def _send(self, message: dict[str, Any]) -> None:
        assert self.process.stdin is not None
        self.process.stdin.write(json.dumps(message).encode() + b"\n")
        self.process.stdin.flush()

    def request(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        self._next += 1
        number = self._next
        self._send({"jsonrpc": "2.0", "id": number, "method": method, "params": params})
        with self._arrived:
            assert self._arrived.wait_for(lambda: number in self._replies, WAIT_S), method
            return self._replies.pop(number)

    def call(self, tool: str) -> dict[str, Any]:
        envelope = self.request("tools/call", {"name": tool, "arguments": {}})["result"]["structuredContent"]
        assert envelope["status"] == "ok", envelope
        return envelope["payload"]

    def logged_url(self) -> str:
        """The URL ``--serve`` logged on stderr."""
        with self._arrived:
            found: list[str] = []

            def logged() -> bool:
                found[:] = [match.group(1) for line in self.lines if (match := LOGGED.search(line))]
                return bool(found)

            assert self._arrived.wait_for(logged, WAIT_S), self.lines
            return found[0]

    def serving_children(self) -> list[str]:
        """The command line of each process the server started that runs ``serve``: its provider processes run no
        serve (Linux's ``/proc``; none read elsewhere)."""
        return serving_command_lines(Path("/proc"), self.process.pid)

    def end_input(self) -> int:
        """Close the client's end of stdin, as a client that goes away does, and give the exit status."""
        assert self.process.stdin is not None
        self.process.stdin.close()
        return self.process.wait(WAIT_S)

    def kill(self) -> None:
        if self.process.poll() is None:
            os.killpg(self.process.pid, signal.SIGKILL)
            self.process.wait(WAIT_S)


def serving_command_lines(proc: Path, pid: int) -> list[str]:
    """The command line of each child of ``pid`` under ``proc`` that runs ``serve``. A task or process that exits
    mid-walk (``ENOENT``, ``ESRCH``) has no children, and is skipped."""
    tasks = proc / str(pid) / "task"
    if not tasks.is_dir():
        return []
    found = []
    with contextlib.suppress(OSError):
        for task in tasks.iterdir():
            try:
                children = (task / "children").read_text().split()
            except (FileNotFoundError, ProcessLookupError):
                continue
            for child in children:
                with contextlib.suppress(OSError):
                    line = (proc / child / "cmdline").read_bytes().replace(b"\0", b" ").decode()
                    if "serve" in line.split() or "'serve'" in line:
                        found.append(line)
    return found


@pytest.fixture
def servers() -> Iterator[list[Server]]:
    started: list[Server] = []
    yield started
    for each in started:
        each.kill()


def _answers(url: str) -> int | None:
    """The status ``GET /api/project`` of ``url`` gives, None when nothing listens there."""
    port = int(url.rstrip("/").rsplit(":", 1)[1])
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=WAIT_S)
    try:
        connection.request("GET", "/api/project")
        return connection.getresponse().status
    except ConnectionRefusedError:
        return None
    finally:
        connection.close()


def _listening_on_loopback_only(port: int) -> bool:
    """Whether every listening TCP socket of ``port`` is bound to 127.0.0.1 (Linux's ``/proc/net``)."""
    found = []
    for table in ("/proc/net/tcp", "/proc/net/tcp6"):
        for row in Path(table).read_text().splitlines()[1:]:
            local, state = row.split()[1], row.split()[3]
            address, hexport = local.split(":")
            if state == "0A" and int(hexport, 16) == port:
                found.append(address)
    return found == ["0100007F"]


def _server(tmp_path: Path, servers: list[Server], *extra: str) -> Server:
    lamp = _lamp(tmp_path)
    server = Server(["--project", str(lamp), *extra], _environ(tmp_path))
    servers.append(server)
    return server


def test_a_task_that_vanishes_between_the_listing_and_its_children_read_has_no_children(
    tmp_path: Path,
) -> None:
    """A fake ``/proc``: task 11 is listed but its ``children`` file is gone, as when the thread exits after the
    listing; task 10 has a serving child, and child 7 has exited too."""
    task = tmp_path / "5" / "task"
    (task / "10").mkdir(parents=True)
    (task / "11").mkdir()
    (task / "10" / "children").write_text("6 7 ")
    (tmp_path / "6").mkdir()
    (tmp_path / "6" / "cmdline").write_bytes(b"benchhand\0serve\0")

    assert serving_command_lines(tmp_path, 5) == ["benchhand serve "]
    assert serving_command_lines(tmp_path, 99) == []


def test_serve_start_gives_a_url_that_answers_once_and_serve_stop_ends_it(
    tmp_path: Path, servers: list[Server]
) -> None:
    server = _server(tmp_path, servers)

    first = server.call("serve.start")
    answered = _answers(first["url"])
    second = server.call("serve.start")
    children = server.serving_children()
    status = server.call("serve.status")
    port = URL.match(first["url"])
    loopback = port is not None and (
        sys.platform != "linux" or _listening_on_loopback_only(int(port.group(1)))
    )
    stopped = server.call("serve.stop")
    after = server.call("serve.status")
    gone = _answers(first["url"])
    again = server.call("serve.stop")

    assert URL.match(first["url"]) and first["started"] is True
    assert answered == 200
    assert second == {"url": first["url"], "started": False}
    assert children == []
    assert status == {"running": True, "url": first["url"]}
    assert loopback
    assert (stopped, after, gone, again) == (
        {"stopped": True},
        {"running": False, "url": None},
        None,
        {"stopped": False},
    )
    assert server.end_input() == 0


def test_mcp_with_serve_serves_the_project_and_stops_it_when_the_client_goes_without_serve_stop(
    tmp_path: Path, servers: list[Server]
) -> None:
    server = _server(tmp_path, servers, "--serve")

    url = server.logged_url()
    answered = _answers(url)
    status = server.call("serve.status")
    children = server.serving_children()
    code = server.end_input()

    assert answered == 200
    assert status == {"running": True, "url": url}
    assert children == []
    assert code == 0
    assert _answers(url) is None
    with pytest.raises(ProcessLookupError):
        os.killpg(server.process.pid, 0)  # the server's session holds no process any more
