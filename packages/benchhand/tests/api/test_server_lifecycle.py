# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand mcp``'s shutdown with real processes (spec 014, FR-002, FR-006, SC-005; research R11; bead
bhn-q4i2r).

Each test runs ``benchhand mcp`` as its own process through ``benchhand.cli.main`` (``lifecycle_launcher.py``, which
only swaps in a flags file with ``kernel-tools`` on and, when asked, a blocking fixture body or a cleanup that holds
through the exit). The project is a copy of ``tests/fixtures/lamp-fdm`` with a saved version that no build has
built, so the server's ``project.open`` starts a ``model.build`` job, and that job starts the user's kernel provider,
``lifecycle_provider.py``: it installs its TERM handler, then, inside the ``kernel/build`` request, starts a helper
process and writes a file naming both, and never answers. That file is the barrier each test waits for. The test
process is the child subreaper of everything the server starts, so a process the server leaves behind, in whatever
session or group, stays its descendant and is found; an orphan that ended is a zombie until the reaper fixture
reaps it at the test's end, and it counts as ended. One test runs no server: ``lifecycle_signal_worker.py`` is the
shutdown's end signals alone, with a main thread parked in a read, for a signal that lands on another thread.

No test bounds how long anything takes: the exit deadline's arithmetic is ``test_lifecycle.py``'s, on a clock it
controls. A wait here is a watchdog, ``WATCHDOG_S``, which only fails a test that hangs. The one test whose claim
rests on a wait, the second signal's, has a grace longer than its watchdog, so only that signal can end it in time.

Over 1 s each: every test starts a server process and a provider. They run in the heavy tier
(``tests/heavy-tests.txt``). The ``--http`` token file isn't built yet (``bhn-soroj``), so no test here checks it."""

from __future__ import annotations

import contextlib
import ctypes
import fcntl
import json
import os
import platform
import queue
import shutil
import signal
import sqlite3
import subprocess
import sys
import threading
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any

import benchhand_core
import pytest
from benchhand.cli.edge import Edge, Host, build_edge
from benchhand.flags import file_provider
from benchhand.server.serve import SHUTTING_DOWN
from confirm_support import confirming
from test_server_build import H2D, _kernel_tools_on
from test_server_stdio import LAMP_FDM, Client
from wait_support import poll, wait_until

LAUNCHER = Path(__file__).with_name("lifecycle_launcher.py")
PROVIDER = Path(__file__).with_name("lifecycle_provider.py")
SIGNAL_WORKER = Path(__file__).with_name("lifecycle_signal_worker.py")
WATCHDOG_S = 60.0
"""The bound on every wait of this module, which only a hung server or provider reaches."""
POLL_S = 0.05
GRACE_CEILING_S = 160
"""``server.shutdown_grace_s``'s ceiling, 16 times its default: longer than ``WATCHDOG_S``."""
PR_SET_CHILD_SUBREAPER = 36

pytestmark = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="the child subreaper is Linux's")


def _manifest(mode: str, signals: Path) -> str:
    command = json.dumps([sys.executable, str(PROVIDER), mode, str(signals)])
    hooks = "".join(
        f'[[hooks]]\nkind = "kernel"\nid = "{hook}"\n\n' for hook in ("inspect", "export", "build")
    )
    return (
        f'name = "kernel-cadquery"\nversion = "1.0.0"\nkinds = ["kernel"]\ncommand = {command}\nresident = false\n\n'
        f'[protocol]\nmin = 1\nmax = 1\n\n{hooks}[environment]\nkind = "system"\n\n'
        "[needs]\nfreecad = false\nchromium = false\nnetwork = false\n"
    )


@dataclass(frozen=True)
class Live:
    """A running process this test's subreaper holds: its pid and command line."""

    pid: int
    command: str


@dataclass(frozen=True)
class Provider:
    """The fixture provider of a build, inside its ``kernel/build`` request, and the helper it started."""

    pid: int
    helper: int


def _subreaper(on: bool) -> None:
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(PR_SET_CHILD_SUBREAPER, int(on), 0, 0, 0) != 0:
        raise OSError(ctypes.get_errno(), "prctl(PR_SET_CHILD_SUBREAPER)")


def _stat(pid: int | str) -> str:
    """``/proc/<pid>/stat``. Its command name is any bytes another process on the host set, so it decodes leniently;
    the fields read here follow the name's last ``)``. Raises OSError once the process is gone."""
    return Path(f"/proc/{pid}/stat").read_bytes().decode(errors="replace")


def _table() -> dict[int, tuple[int, str, str]]:
    """Every process by pid: its parent, its state and its command line."""
    found: dict[int, tuple[int, str, str]] = {}
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            stat = _stat(entry)
            command = (
                Path(f"/proc/{entry}/cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace")
            )
        except OSError:
            continue
        fields = stat.rsplit(")", 1)[1].split()
        found[int(entry)] = (int(fields[1]), fields[0], command)
    return found


def _descendants() -> tuple[list[Live], list[int]]:
    """The running descendants of this process, and its descendants that ended and wait to be reaped."""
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


def _remaining(baseline: set[int]) -> list[Live]:
    """The processes the server started that still run, its own included. Nothing is reaped here: an ended
    process stays a zombie, which isn't running, so the server's own exit status stays its ``Popen``'s."""
    return [each for each in _descendants()[0] if each.pid not in baseline]


def _running(pid: int) -> bool:
    """Whether ``pid`` runs: it exists and isn't a zombie."""
    try:
        stat = _stat(pid)
    except OSError:
        return False
    return stat.rsplit(")", 1)[1].split()[0] != "Z"


def _kill_dispatched(pid: int) -> bool:
    """Whether a SIGKILL was sent to ``pid``: it ended (gone, or a zombie), or the kernel holds the signal pending
    for it, as it does between the send and the next time the process runs. A starved process can be listed for a
    while after the kill; this reads the kill's own record, so it needs no wait and no elapsed time. The ``deaf``
    helper takes SIGTERM and goes on, so only a KILL ends it."""
    try:
        status = Path(f"/proc/{pid}/status").read_text()
    except OSError:
        return True
    fields = dict(line.split(":\t", 1) for line in status.splitlines() if ":\t" in line)
    if fields["State"].startswith("Z"):
        return True
    return any(int(fields[name], 16) & (1 << (signal.SIGKILL - 1)) for name in ("SigPnd", "ShdPnd"))


def _eventually_gone(baseline: set[int]) -> list[Live]:
    """The processes of the session still running once none is, or once the watchdog ran out."""
    poll(lambda: not _remaining(baseline), WATCHDOG_S)
    return _remaining(baseline)


@dataclass
class World:
    """A lamp-fdm copy with an unbuilt saved version, a user whose kernel is the fixture provider, the folder the
    provider writes its signals in, and the host environment of a server process."""

    tmp_path: Path
    lamp: Path
    flags: Path
    signals: Path
    user: Path
    environ: dict[str, str]


def _world(tmp_path: Path, mode: str) -> World:
    lamp = tmp_path / "lamp-fdm"
    shutil.copytree(LAMP_FDM, lamp)
    signals = tmp_path / "signals"
    signals.mkdir()
    user = tmp_path / "xdg" / "benchhand"
    (user / "kernel").mkdir(parents=True)
    (user / "kernel" / "benchhand-provider.toml").write_text(_manifest(mode, signals))
    # only the fixture kernel is selected: a server whose project.open binds warms each runnable provider, and the
    # shipped ones would build their environments, and start the build tools' daemons, under this test's watch
    (user / "benchhand.toml").write_text(
        '[providers]\nmanifests = ["kernel/benchhand-provider.toml"]\nselect = ["kernel-cadquery"]\n'
    )
    environ = {
        "BENCHHAND_STATE_DIR": str(tmp_path / "state"),
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(tmp_path),
        "XDG_CONFIG_HOME": str(tmp_path / "xdg"),
    }
    if "PYTHONPATH" in os.environ:  # the server process runs the code this test imports
        environ["PYTHONPATH"] = os.environ["PYTHONPATH"]
    world = World(tmp_path, lamp.resolve(), _kernel_tools_on(tmp_path), signals, user, environ)
    _save_a_version(world)
    return world


def _in_process(world: World) -> tuple[Client, Edge]:
    """An in-process server in the lamp, built as ``benchhand mcp`` builds it, with the world's host, and its
    edge."""
    host = Host(
        cwd=world.lamp,
        user_config_dir=world.user,
        home=world.tmp_path,
        package_dir=Path(benchhand_core.__file__).parent,
        flag_provider=lambda: file_provider(world.flags),
        environ=world.environ,
    )
    edge = build_edge(None, host, server=True)
    return Client(edge), edge


def _save_a_version(world: World) -> None:
    """Open the lamp with ``init``, give it its printer and save a version, through an in-process server that ends
    before any build starts."""
    client, edge = _in_process(world)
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


@dataclass(frozen=True)
class Options:
    """How a server process runs: its ``--limit`` values, its stderr, the tool whose body blocks, and whether its
    cleanup holds through the exit."""

    limits: tuple[str, ...] = ()
    stderr: int | IO[bytes] = subprocess.DEVNULL
    block: str | None = None
    hold_cleanup: bool = False
    launcher: Path = LAUNCHER
    """The script that starts the server: ``lifecycle_launcher.py``, or one that wraps it."""
    environ: tuple[tuple[str, str], ...] = ()
    """Further variables of the server process's environment."""


class Server:
    """``benchhand mcp`` as a process in the lamp, with its client's end of stdin and stdout."""

    def __init__(self, world: World, options: Options) -> None:
        environ = dict(world.environ)
        self.mark = world.tmp_path / "blocked"
        self.cleanup = world.tmp_path / "cleanup"
        if options.block is not None:
            environ |= {"BLOCK_TOOL": options.block, "BLOCK_MARK": str(self.mark)}
        if options.hold_cleanup:
            environ["BLOCK_CLEANUP"] = str(self.cleanup)
        environ |= dict(options.environ)
        arguments = [arg for limit in options.limits for arg in ("--limit", limit)]
        self.process = subprocess.Popen(
            [sys.executable, str(options.launcher), str(world.flags), *arguments],
            cwd=world.lamp,
            env=environ,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=options.stderr,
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

    def reply(self, number: int, within: float) -> dict[str, Any] | None:
        """The reply to request ``number`` once it came, or None if it didn't come ``within`` seconds."""
        with self._arrived:
            if not self._arrived.wait_for(lambda: number in self._replies, within):
                return None
            return self._replies.pop(number)

    def request(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        reply = self.reply(self.ask(method, params), WATCHDOG_S)
        assert reply is not None, method
        return reply

    def call(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        return confirming(self.ask_tool, tool, arguments)

    def ask_tool(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        return self.request("tools/call", {"name": tool, "arguments": arguments})["result"][
            "structuredContent"
        ]

    def end_input(self) -> None:
        assert self.process.stdin is not None
        self.process.stdin.close()

    def exited(self) -> int:
        """The exit status, once the server exited; the watchdog fails a server that never does."""
        return self.process.wait(WATCHDOG_S)


@pytest.fixture
def reaper() -> Iterator[set[int]]:
    """Make this process the subreaper of what the test starts, and kill and reap whatever is left at its end."""
    baseline = {each.pid for each in _descendants()[0]}
    _subreaper(True)
    try:
        yield baseline
    finally:
        for each in _remaining(baseline):
            with contextlib.suppress(ProcessLookupError):
                os.kill(each.pid, signal.SIGKILL)
        poll(lambda: not _remaining(baseline), WATCHDOG_S)
        for pid in _descendants()[1]:
            with contextlib.suppress(ChildProcessError):
                os.waitpid(pid, os.WNOHANG)
        _subreaper(False)


def _provider(world: World, known: frozenset[int] = frozenset()) -> Provider:
    """The fixture provider inside its ``kernel/build`` request, once it said so, other than those in ``known``."""
    entered: list[Provider] = []

    def in_its_request() -> bool:
        for found in sorted(world.signals.glob("*.json")):
            named = json.loads(found.read_text())
            if named["provider"] not in known:
                entered.append(Provider(named["provider"], named["helper"]))
                return True
        return False

    wait_until(in_its_request, WATCHDOG_S, what="the build job's provider to enter its kernel request")
    return entered[0]


def _building(world: World, options: Options | None = None) -> tuple[Server, Provider]:
    """A server whose ``project.open`` started the build job, whose provider is inside its kernel request."""
    server = Server(world, options or Options())
    opened = server.call("project.open", {})
    assert opened["status"] == "ok", opened
    return server, _provider(world)


def _block(server: Server, tool: str) -> None:
    """Call ``tool``, whose fixture body blocks, and wait until it runs."""
    server.ask("tools/call", {"name": tool, "arguments": {}})
    wait_until(server.mark.exists, WATCHDOG_S, what=f"{tool} to run")


def _end(server: Server, how: str) -> None:
    """End the server by ``how``, an end signal's name or ``eof``."""
    if how == "eof":
        server.end_input()
    else:
        server.process.send_signal(getattr(signal, how))


def _shutting_down(server: Server) -> None:
    """Wait until the server's shutdown has begun: a ``tools/call`` is refused, as one after intake stopped is. A
    probe the server took before that may wait behind a blocked call; it is abandoned, and the next probe goes."""

    def refused() -> bool:
        reply = server.reply(server.ask("tools/call", {"name": "project.open", "arguments": {}}), POLL_S * 4)
        if reply is not None and "error" in reply:
            assert reply["error"]["message"] == SHUTTING_DOWN, reply
            return True
        return False

    wait_until(refused, WATCHDOG_S, what="the server's shutdown to begin")


@pytest.mark.parametrize("how", ["eof", "SIGTERM", "SIGINT", "SIGHUP"])
def test_each_end_stops_the_job_provider_and_helper_before_the_exit_and_exits_zero(
    tmp_path: Path, reaper: set[int], how: str
) -> None:
    """FR-006, normal stop, and SC-005 for each end; SIGINT ported from the prototype's ``test_cli_surface.py:257``,
    where an interrupt ends the run: here it is a handled end signal, so the exit is 0. The provider is inside a
    kernel request and has a helper; cleanup ends both before the server exits, so nothing of the session outlives
    it."""
    world = _world(tmp_path, "quiet")
    server, _provider_of = _building(world)

    _end(server, how)

    assert server.exited() == 0
    assert _remaining(reaper) == []


def test_a_call_still_blocked_at_the_end_of_the_grace_does_not_keep_the_job_or_provider(
    tmp_path: Path, reaper: set[int]
) -> None:
    """A fixture body blocks for ever. The server ends its job, provider and helper, exits 0, and names the
    abandoned call's tool alone on stderr."""
    stderr = tmp_path / "stderr"
    world = _world(tmp_path, "quiet")
    with stderr.open("wb") as sink:
        options = Options(limits=("server.shutdown_grace_s=1",), stderr=sink, block="flow.guide")
        server, _provider_of = _building(world, options)
        _block(server, "flow.guide")

        _end(server, "SIGTERM")
        status = server.exited()

    assert status == 0
    assert _remaining(reaper) == []
    text = stderr.read_text()
    assert [line for line in text.splitlines() if "abandoned" in line] == [
        "benchhand: abandoned a running flow.guide call at shutdown"
    ]
    assert "Traceback" not in text  # a cleanup that fails gives its step and error type alone (FR-005)


@pytest.mark.parametrize("signals", [1, 2])
def test_a_provider_that_answers_nothing_leaves_no_process_after_the_exit(
    tmp_path: Path, reaper: set[int], signals: int
) -> None:
    """On SIGTERM, and on a second SIGTERM once the first began the shutdown, which may exit before cleanup ends:
    then the supervisors end what is left (010 FR-024)."""
    world = _world(tmp_path, "quiet")
    server, _provider_of = _building(world)

    _end(server, "SIGTERM")
    if signals == 2:
        _shutting_down(server)
        server.process.send_signal(signal.SIGTERM)

    assert server.exited() == 0
    assert _eventually_gone(reaper) == []


def test_a_helper_that_goes_on_after_its_sigterm_is_killed_before_the_exit(
    tmp_path: Path, reaper: set[int]
) -> None:
    """FR-006, normal stop, with the KILL fallback (PR #1203 review fix1): cleanup stops the provider, and its
    supervisor sends the group SIGTERM, which the ``deaf`` helper takes and goes on after; the KILL after the grace
    ends it, and the server exits 0 with nothing of the session left. The ordering is the claim, and a forced stop,
    where the supervisor's KILL comes after the exit, ends the group too: so the KILL's dispatch is read at the
    exit, from the kernel's record of it (``_kill_dispatched``). SIGKILL ends a process when the kernel next runs
    it, not when it is sent, so a helper starved of CPU is still listed for a moment after the exit: the check then
    waits for the group to be gone (``_eventually_gone``) instead of reading the table once. The provider's
    shutdown timer is 1 s, so the host's handshake is short and the TERM that the helper's marker proves is not
    cut off by a KILL that comes with no TERM before it."""
    world = _world(tmp_path, "deaf")
    server, provider = _building(world, Options(limits=("providers.shutdown_timeout_s=1",)))

    _end(server, "SIGTERM")

    assert server.exited() == 0
    assert _kill_dispatched(provider.helper)  # before the exit, not by the supervisors after it
    assert _eventually_gone(reaper) == []
    assert json.loads((world.signals / f"{provider.helper}.term").read_text()) == {"mode": "deaf"}


def _builds(lamp: Path) -> list[dict[str, Any]]:
    """Every model/build row of the project's jobs journal, read straight from the file, in start order."""
    connection = sqlite3.connect(lamp / ".benchhand" / "jobs.sqlite")
    try:
        found = connection.execute("SELECT entry FROM jobs ORDER BY rowid").fetchall()
    finally:
        connection.close()
    entries = [json.loads(entry) for (entry,) in found]
    return [entry for entry in entries if entry["kind"] == "model/build"]


@pytest.mark.parametrize("mode", ["quiet", "deaf"])
def test_a_forced_stop_leaves_its_job_to_the_supervisors_and_a_restart_credits_nothing_of_it(
    tmp_path: Path, reaper: set[int], mode: str
) -> None:
    """FR-006, forced stop (security review S6; PR #1203 review r1, P2): both cleanup steps hold through the exit,
    so the server's own cleanup never reaches the job, the provider in its kernel request or its helper. The
    server still exits 0 by its exit deadline, and the supervisors end all three once their owner is gone. With
    ``deaf`` the helper takes the supervisor's SIGTERM and goes on, so only the KILL after the grace ends it (PR
    #1203 review fix1). A later server's open of the same project then finds the job interrupted with no result,
    and queues its version again."""
    world = _world(tmp_path, mode)
    server, first = _building(world, Options(limits=("server.shutdown_grace_s=1",), hold_cleanup=True))
    [job] = _builds(world.lamp)

    _end(server, "SIGTERM")

    assert server.exited() == 0
    assert sorted(server.cleanup.read_text().splitlines()) == ["job service", "provider"]
    assert _eventually_gone(reaper) == []
    assert not (_running(first.pid) or _running(first.helper))
    if mode == "deaf":  # the helper took its TERM and went on: the KILL ended it
        assert json.loads((world.signals / f"{first.helper}.term").read_text()) == {"mode": "deaf"}
    restarted, edge = _in_process(world)
    try:
        assert restarted.call("project.open", {})["status"] == "ok"
        old = restarted.call("jobs.status", {"job_id": job["jobId"]})
        result = restarted.call("jobs.result", {"job_id": job["jobId"]})
        again = [row for row in _builds(world.lamp) if row["jobId"] != job["jobId"]]
        _provider(world, frozenset({first.pid}))
        assert restarted.end_input() == 0
    finally:
        edge.close()

    assert (old["status"], old["payload"]["status"], old["payload"]["resultPath"]) == (
        "ok",
        "interrupted",
        None,
    )
    assert (result["status"], [finding["code"] for finding in result["findings"]]) == (
        "refused",
        ["jobs.not_finalised"],
    )
    assert not (world.lamp / ".benchhand" / "tmp" / f"job-{job['jobId']}" / "receipt.json").exists()
    assert [row["arguments"]["version"] for row in again] == [job["arguments"]["version"]]
    assert _eventually_gone(reaper) == []


def test_a_second_signal_exits_while_a_call_holds_the_grace(tmp_path: Path, reaper: set[int]) -> None:
    """A blocked call holds the first signal's shutdown for the whole grace, here its ceiling, longer than the
    watchdog: only the second signal, which moves the exit deadline to now, ends the server in time."""
    world = _world(tmp_path, "quiet")
    options = Options(limits=(f"server.shutdown_grace_s={GRACE_CEILING_S}",), block="flow.guide")
    server, _provider_of = _building(world, options)
    _block(server, "flow.guide")

    _end(server, "SIGTERM")
    _shutting_down(server)
    server.process.send_signal(signal.SIGTERM)

    assert server.exited() == 0
    assert _eventually_gone(reaper) == []


READ_SYSCALL = {"x86_64": "0", "aarch64": "63"}
"""``read``'s number in ``/proc/<pid>/task/<tid>/syscall``, by machine."""


def _parked_in_read(pid: int, fd: int) -> bool:
    """Whether the main thread of ``pid`` is inside ``read`` of ``fd`` right now: the kernel's own record of the
    syscall it blocks in, which ``running`` or another call's number doesn't match."""
    try:
        fields = Path(f"/proc/{pid}/task/{pid}/syscall").read_text().split()
    except (FileNotFoundError, ProcessLookupError):
        return False
    return fields[:1] == [READ_SYSCALL[platform.machine()]] and int(fields[1], 16) == fd


def _tgkill(pid: int, tid: int, number: signal.Signals) -> None:
    libc = ctypes.CDLL(None, use_errno=True)
    assert libc.tgkill(pid, tid, number) == 0, os.strerror(ctypes.get_errno())


@pytest.mark.skipif(
    platform.machine() not in READ_SYSCALL, reason="the syscall number of read isn't known here"
)
def test_a_second_signal_the_kernel_gives_to_a_worker_thread_exits_while_the_main_thread_is_parked() -> None:
    """Python runs a signal's handler on the main thread only. With the main thread parked in a read nothing
    answers, a signal the kernel gives to another thread reaches Python's handler never; only the wakeup
    descriptor, written by the C handler on the thread that took it, carries it. The first signal goes to the main
    thread, which takes it out of its read and back in; once it is parked again, the second goes to a thread that
    lives to the end, and the process, whose grace outlasts the watchdog, must exit 0. Two signals, and a wakeup
    descriptor nothing reads, leave it to the watchdog."""
    process = subprocess.Popen(
        [sys.executable, str(SIGNAL_WORKER)], stdout=subprocess.PIPE, text=True, start_new_session=True
    )
    said: queue.Queue[str] = queue.Queue()

    def relay() -> None:
        assert process.stdout is not None
        for line in process.stdout:
            said.put(line.strip())
        said.put("")

    threading.Thread(target=relay, daemon=True).start()

    def next_line(prefix: str) -> str:
        line = said.get(timeout=WATCHDOG_S)
        assert line.startswith(prefix), line
        return line.removeprefix(prefix).strip()

    try:
        worker = int(next_line("worker"))
        fd = int(next_line("reading"))
        wait_until(lambda: _parked_in_read(process.pid, fd), WATCHDOG_S, what="the main thread to read")
        _tgkill(process.pid, process.pid, signal.SIGTERM)
        next_line("shutting down")
        wait_until(lambda: _parked_in_read(process.pid, fd), WATCHDOG_S, what="the main thread to read again")
        _tgkill(process.pid, worker, signal.SIGTERM)

        assert process.wait(WATCHDOG_S) == 0
    finally:
        process.kill()
        process.wait()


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


def test_a_stderr_nobody_reads_does_not_hold_the_exit(tmp_path: Path, reaper: set[int]) -> None:
    """Once the server has started, its stderr pipe is full and nobody reads it: the abandoned call's line can't be
    written, and the exit still comes."""
    read, write = _full_pipe()
    world = _world(tmp_path, "quiet")
    try:
        options = Options(limits=("server.shutdown_grace_s=1",), stderr=write, block="flow.guide")
        server, _provider_of = _building(world, options)
        _block(server, "flow.guide")
        _fill(write)

        _end(server, "SIGTERM")
        status = server.exited()
    finally:
        os.close(write)
        os.close(read)

    assert status == 0
    assert _eventually_gone(reaper) == []
