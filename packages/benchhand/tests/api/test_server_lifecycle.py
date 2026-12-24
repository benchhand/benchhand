# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand mcp``'s shutdown with real processes (spec 014, FR-002, FR-006, SC-005; research R11; bead
bhn-q4i2r).

Each test runs ``benchhand mcp`` as its own process through ``benchhand.cli.main`` (``lifecycle_launcher.py``, which
only swaps in a flags file with ``kernel-tools`` on and, when asked, a blocking fixture body). The project is a copy of
``tests/fixtures/lamp-fdm`` with a saved version that no build has built, so the server's ``project.open`` starts a
``model.build`` job, and that job starts the user's kernel provider: a fixture that answers nothing and never reads
its input. The test process is the child subreaper of everything the server starts, so a process the server leaves
behind, in whatever session or group, stays its descendant and is found.

Every deadline is a spec deadline: the exit deadline is the signal's instant plus ``server.shutdown_grace_s`` plus
spec 004's stop allowance, and a supervisor's TERM-to-KILL grace plus its stop margin after the exit. ``SCHEDULING_S``
covers the process's own teardown and this test's polling, not the server's work.

Over 1 s each: every test starts a server process and a provider, and some wait out a 15 s window (SC-005). They run
in the heavy tier (``tests/heavy-tests.txt``). The ``--http`` token file isn't built yet (``bhn-soroj``), so no test
here checks it."""

from __future__ import annotations

import ctypes
import fcntl
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Any

import benchhand_core
import pytest
from benchhand.cli.edge import Host, build_edge
from benchhand.flags import file_provider
from benchhand_core.jobs.process import DEFAULT_GRACE_SECONDS, STOP_MARGIN_SECONDS
from test_server_build import H2D, _kernel_tools_on
from test_server_stdio import LAMP_FDM, Client

LAUNCHER = Path(__file__).with_name("lifecycle_launcher.py")
DEFAULT_GRACE_S = 10
"""``server.shutdown_grace_s``'s default (data-model.md)."""
STOP_ALLOWANCE_S = DEFAULT_GRACE_SECONDS + STOP_MARGIN_SECONDS
SC_005_S = 15.0
SCHEDULING_S = 1.0
START_S = 60.0
MARKER = "benchhand-lifecycle-fixture"
"""An argument of the fixture provider's command line, which finds its process."""
QUIET = "import time; time.sleep(600)"
"""A provider that answers nothing, never reads its input, and ends on SIGTERM."""
DEAF = "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(600)"
"""A provider that answers nothing, never reads its input, and ignores SIGTERM, so only SIGKILL ends it."""
PR_SET_CHILD_SUBREAPER = 36

pytestmark = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="the child subreaper is Linux's")


def _manifest(code: str) -> str:
    command = json.dumps([sys.executable, "-c", code, MARKER])
    hooks = "".join(
        f'[[hooks]]\nkind = "kernel"\nid = "{hook}"\n\n' for hook in ("inspect", "export", "build")
    )
    return (
        f'name = "kernel-cadquery"\nversion = "1.0.0"\nkinds = ["kernel"]\ncommand = {command}\nresident = false\n\n'
        f'[protocol]\nmin = 1\nmax = 1\n\n{hooks}[environment]\nkind = "system"\n\n'
        "[needs]\nfreecad = false\nchromium = false\nnetwork = false\n"
    )


@dataclass
class Live:
    """A process this test's subreaper holds: its pid and command line."""

    pid: int
    command: str


def _subreaper(on: bool) -> None:
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(PR_SET_CHILD_SUBREAPER, int(on), 0, 0, 0) != 0:
        raise OSError(ctypes.get_errno(), "prctl(PR_SET_CHILD_SUBREAPER)")


def _table() -> dict[int, tuple[int, str, str]]:
    """Every process by pid: its parent, its state and its command line."""
    found: dict[int, tuple[int, str, str]] = {}
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            stat = Path(f"/proc/{entry}/stat").read_text()
            command = (
                Path(f"/proc/{entry}/cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace")
            )
        except OSError:
            continue
        fields = stat.rsplit(")", 1)[1].split()
        found[int(entry)] = (int(fields[1]), fields[0], command)
    return found


def _descendants() -> tuple[list[Live], list[int]]:
    """The live descendants of this process and its zombie children, which it reaps."""
    table, me = _table(), os.getpid()
    live: list[Live] = []
    zombies: list[int] = []
    for pid, (_parent, state, command) in table.items():
        ancestor = pid
        while ancestor in table and ancestor > 1:
            ancestor = table[ancestor][0]
            if ancestor == me:
                if state == "Z":
                    zombies.append(pid)
                else:
                    live.append(Live(pid, command))
                break
    return live, zombies


def _reap(zombies: list[int]) -> None:
    for pid in zombies:
        try:
            os.waitpid(pid, os.WNOHANG)
        except ChildProcessError:
            continue


def _remaining(baseline: set[int]) -> list[Live]:
    """The processes the server started that still run, its own included."""
    live, zombies = _descendants()
    _reap(zombies)
    return [each for each in live if each.pid not in baseline]


@dataclass
class World:
    """A lamp-fdm copy with an unbuilt saved version, a user whose kernel is a fixture provider, and the host
    environment of a server process."""

    tmp_path: Path
    lamp: Path
    flags: Path
    environ: dict[str, str]
    baseline: set[int] = field(default_factory=set)


def _world(tmp_path: Path, provider: str) -> World:
    lamp = tmp_path / "lamp-fdm"
    shutil.copytree(LAMP_FDM, lamp)
    user = tmp_path / "xdg" / "benchhand"
    (user / "kernel").mkdir(parents=True)
    (user / "kernel" / "benchhand-provider.toml").write_text(_manifest(provider))
    (user / "benchhand.toml").write_text('[providers]\nmanifests = ["kernel/benchhand-provider.toml"]\n')
    environ = {
        "BENCHHAND_STATE_DIR": str(tmp_path / "state"),
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(tmp_path),
        "XDG_CONFIG_HOME": str(tmp_path / "xdg"),
    }
    if "PYTHONPATH" in os.environ:  # the server process runs the code this test imports
        environ["PYTHONPATH"] = os.environ["PYTHONPATH"]
    world = World(tmp_path, lamp.resolve(), _kernel_tools_on(tmp_path), environ)
    _save_a_version(world, user)
    return world


def _save_a_version(world: World, user: Path) -> None:
    """Open the lamp with ``init``, give it its printer and save a version, through an in-process server that ends
    before any build starts."""
    host = Host(
        cwd=world.lamp,
        user_config_dir=user,
        home=world.tmp_path,
        package_dir=Path(benchhand_core.__file__).parent,
        flag_provider=lambda: file_provider(world.flags),
        environ=world.environ,
    )
    edge = build_edge(None, host, server=True)
    client = Client(edge)
    try:
        for tool, arguments in (
            ("project.open", {"init": True}),
            ("machine.new", {"process": "fdm", "id": "h2d", "fields": H2D}),
            ("version.save", {"message": "The lamp", "op_id": "01JH0000000000000000000001"}),
        ):
            assert client.call(tool, arguments)["status"] == "ok", tool
        assert client.end_input() == 0
    finally:
        edge.close()


class Server:
    """``benchhand mcp`` as a process in the lamp, with its client's end of stdin and stdout."""

    def __init__(
        self, world: World, limits: list[str], stderr: int | IO[bytes], block: str | None = None
    ) -> None:
        environ = dict(world.environ)
        self.mark = world.tmp_path / "blocked"
        if block is not None:
            environ |= {"BLOCK_TOOL": block, "BLOCK_MARK": str(self.mark)}
        arguments = [arg for limit in limits for arg in ("--limit", limit)]
        self.process = subprocess.Popen(
            [sys.executable, str(LAUNCHER), str(world.flags), *arguments],
            cwd=world.lamp,
            env=environ,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=stderr,
            start_new_session=True,
        )
        self._next = 0
        self._replies: dict[int, dict[str, Any]] = {}
        self._arrived = threading.Condition()
        threading.Thread(target=self._read, daemon=True).start()
        self.request(
            "initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t"}}
        )
        self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def _read(self) -> None:
        assert self.process.stdout is not None
        for line in self.process.stdout:
            message = json.loads(line)
            with self._arrived:
                if isinstance(message.get("id"), int):
                    self._replies[message["id"]] = message
                self._arrived.notify_all()

    def send(self, message: dict[str, Any]) -> None:
        assert self.process.stdin is not None
        self.process.stdin.write(json.dumps(message).encode() + b"\n")
        self.process.stdin.flush()

    def ask(self, method: str, params: dict[str, Any]) -> int:
        self._next += 1
        self.send({"jsonrpc": "2.0", "id": self._next, "method": method, "params": params})
        return self._next

    def request(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        number = self.ask(method, params)
        with self._arrived:
            assert self._arrived.wait_for(lambda: number in self._replies, START_S), method
            return self._replies.pop(number)

    def call(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        return self.request("tools/call", {"name": tool, "arguments": arguments})["result"][
            "structuredContent"
        ]

    def end_input(self) -> None:
        assert self.process.stdin is not None
        self.process.stdin.close()

    def exited(self, within: float) -> tuple[int, float]:
        """The exit status, and the instant it was seen."""
        status = self.process.wait(within)
        return status, time.monotonic()


@pytest.fixture
def reaper() -> Iterator[set[int]]:
    """Make this process the subreaper of what the test starts, and kill and reap whatever is left at its end."""
    baseline = {each.pid for each in _descendants()[0]}
    _subreaper(True)
    try:
        yield baseline
    finally:
        for each in _remaining(baseline):
            try:
                os.kill(each.pid, signal.SIGKILL)
            except ProcessLookupError:
                continue
        time.sleep(0.2)
        _remaining(baseline)
        _subreaper(False)


def _building(world: World, reaper: set[int], *, limits: list[str] | None = None, **options: Any) -> Server:
    """A server whose ``project.open`` started the build job, whose provider runs."""
    world.baseline = reaper
    server = Server(world, limits or [], options.get("stderr", subprocess.DEVNULL), options.get("block"))
    opened = server.call("project.open", {})
    assert opened["status"] == "ok", opened
    deadline = time.monotonic() + START_S
    while not any(MARKER in each.command for each in _remaining(reaper)):
        assert time.monotonic() < deadline, "the build job's provider never started"
        time.sleep(0.1)
    return server


def _block(server: Server, tool: str) -> None:
    """Call ``tool``, whose fixture body blocks, and wait until it runs."""
    server.ask("tools/call", {"name": tool, "arguments": {}})
    deadline = time.monotonic() + START_S
    while not server.mark.exists():
        assert time.monotonic() < deadline, f"{tool} never ran"
        time.sleep(0.05)


def _end(server: Server, how: str) -> float:
    """End the server by ``how``, an end signal's name or ``eof``, and give the instant."""
    began = time.monotonic()
    if how == "eof":
        server.end_input()
    else:
        server.process.send_signal(getattr(signal, how))
    return began


def _exit_deadline(began: float, grace_s: float) -> float:
    return began + grace_s + STOP_ALLOWANCE_S + SCHEDULING_S


def _gone_by(reaper: set[int], instant: float) -> list[Live]:
    """The processes of the session still running once ``instant`` has passed, looked at until then."""
    while (left := _remaining(reaper)) and time.monotonic() < instant:
        time.sleep(0.1)
    return left


def test_sigint_ends_jobs_and_providers_and_exits_zero(tmp_path: Path, reaper: set[int]) -> None:
    """Ported from the prototype's ``test_cli_surface.py:257``: an interrupt ends the run; here it is a handled end
    signal, so the exit is 0 and the build job and its provider end with the server."""
    server = _building(_world(tmp_path, QUIET), reaper)

    began = _end(server, "SIGINT")
    status, at = server.exited(DEFAULT_GRACE_S + STOP_ALLOWANCE_S + START_S)

    assert status == 0
    assert at <= _exit_deadline(began, DEFAULT_GRACE_S)
    assert _remaining(reaper) == []


@pytest.mark.parametrize("how", ["eof", "SIGTERM", "SIGINT", "SIGHUP"])
def test_each_end_leaves_no_process_of_the_session_15_s_later(
    tmp_path: Path, reaper: set[int], how: str
) -> None:
    """SC-005, with the default limits."""
    server = _building(_world(tmp_path, QUIET), reaper)

    began = _end(server, how)
    status, _at = server.exited(DEFAULT_GRACE_S + STOP_ALLOWANCE_S + START_S)
    time.sleep(max(0.0, began + SC_005_S - time.monotonic()))

    assert status == 0
    assert _remaining(reaper) == []


def test_a_call_still_blocked_at_the_end_of_the_grace_does_not_keep_the_job_or_provider(
    tmp_path: Path, reaper: set[int]
) -> None:
    """A fixture body blocks for ever. The server ends its job and provider and exits 0 by the exit deadline, and
    names the abandoned call's tool alone on stderr."""
    stderr = tmp_path / "stderr"
    with stderr.open("wb") as sink:
        server = _building(
            _world(tmp_path, QUIET),
            reaper,
            limits=["server.shutdown_grace_s=1"],
            stderr=sink,
            block="flow.guide",
        )
        _block(server, "flow.guide")

        began = _end(server, "SIGTERM")
        status, at = server.exited(1 + STOP_ALLOWANCE_S + START_S)

    assert status == 0
    assert at <= _exit_deadline(began, 1)
    assert _remaining(reaper) == []
    text = stderr.read_text()
    assert [line for line in text.splitlines() if "abandoned" in line] == [
        "benchhand: abandoned a running flow.guide call at shutdown"
    ]
    assert "Traceback" not in text  # a cleanup that fails gives its step and error type alone (FR-005)


@pytest.mark.parametrize("signals", [1, 2])
def test_a_provider_that_answers_nothing_leaves_no_process_15_s_after_the_exit(
    tmp_path: Path, reaper: set[int], signals: int
) -> None:
    """On SIGTERM, and on a second SIGTERM right after the first (010 FR-024)."""
    server = _building(_world(tmp_path, QUIET), reaper)

    began = _end(server, "SIGTERM")
    if signals == 2:
        time.sleep(0.05)
        server.process.send_signal(signal.SIGTERM)
    status, at = server.exited(DEFAULT_GRACE_S + STOP_ALLOWANCE_S + START_S)

    assert status == 0
    assert at <= _exit_deadline(began, DEFAULT_GRACE_S)
    assert _gone_by(reaper, at + SC_005_S) == []


def test_a_normal_stop_leaves_no_process_of_the_session_when_the_server_exits(
    tmp_path: Path, reaper: set[int]
) -> None:
    """FR-006, normal stop: cleanup ends before the exit deadline, so nothing of the session outlives the server."""
    server = _building(_world(tmp_path, QUIET), reaper)

    began = _end(server, "eof")
    status, at = server.exited(DEFAULT_GRACE_S + STOP_ALLOWANCE_S + START_S)
    left = _remaining(reaper)

    assert status == 0
    assert at <= _exit_deadline(began, DEFAULT_GRACE_S)
    assert left == []


def test_a_forced_stop_ends_a_provider_that_ignores_term_within_its_supervisor_s_grace(
    tmp_path: Path, reaper: set[int]
) -> None:
    """FR-006, forced stop (security review S6): the provider ignores TERM. The server exits by the exit deadline;
    its group is gone once the supervisor's TERM-to-KILL grace and stop margin after the exit have passed."""
    server = _building(_world(tmp_path, DEAF), reaper, limits=["server.shutdown_grace_s=1"])

    began = _end(server, "SIGTERM")
    status, at = server.exited(1 + STOP_ALLOWANCE_S + START_S)

    assert status == 0
    assert at <= _exit_deadline(began, 1)
    assert _gone_by(reaper, at + STOP_ALLOWANCE_S + SCHEDULING_S) == []


def test_a_second_signal_exits_at_once(tmp_path: Path, reaper: set[int]) -> None:
    """A blocked call would hold the first signal's shutdown for the whole default grace; the second signal moves
    the exit deadline to now."""
    server = _building(_world(tmp_path, QUIET), reaper, block="flow.guide")
    _block(server, "flow.guide")

    began = _end(server, "SIGTERM")
    time.sleep(0.2)
    second = time.monotonic()
    server.process.send_signal(signal.SIGTERM)
    status, at = server.exited(DEFAULT_GRACE_S + STOP_ALLOWANCE_S + START_S)

    assert status == 0
    assert at <= second + SCHEDULING_S
    assert at < began + DEFAULT_GRACE_S


def _full_pipe() -> tuple[int, int]:
    """A pipe at its smallest capacity, which the caller fills once the server has started."""
    read, write = os.pipe()
    fcntl.fcntl(write, fcntl.F_SETPIPE_SZ, 4096)
    return read, write


def _fill(write: int) -> None:
    os.set_blocking(write, False)
    try:
        while True:
            os.write(write, b"x" * 4096)
    except BlockingIOError:
        return
    finally:
        os.set_blocking(write, True)


def test_a_stderr_nobody_reads_does_not_hold_the_exit_past_the_deadline(
    tmp_path: Path, reaper: set[int]
) -> None:
    """Once the server has started, its stderr pipe is full and nobody reads it: the abandoned call's line can't be
    written, and the exit still comes by the exit deadline."""
    read, write = _full_pipe()
    try:
        server = _building(
            _world(tmp_path, QUIET),
            reaper,
            limits=["server.shutdown_grace_s=1"],
            stderr=write,
            block="flow.guide",
        )
        _block(server, "flow.guide")
        _fill(write)

        began = _end(server, "SIGTERM")
        status, at = server.exited(1 + STOP_ALLOWANCE_S + START_S)
    finally:
        os.close(write)
        os.close(read)

    assert status == 0
    assert at <= _exit_deadline(began, 1)
