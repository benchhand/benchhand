# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A provider's process lifetime with real processes (spec 010 FR-002, FR-004, FR-022, FR-024, SC-003).

The oracle cases are ported from the prototype's process_lifecycle tests: a family that ignores SIGTERM,
a server killed outright, and a worker whose server dies mid-call. Every wait has a bound: a test waits
for a state its fixture reports (a line on a pipe, a pipe's end of file, a process ending) and fails at
the bound. Whatever a test does, its fixtures kill the servers and every process it learned of.
"""

from __future__ import annotations

import json
import os
import random
import select
import signal
import subprocess
import sys
import textwrap
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import suppress
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from benchhand_contracts.models.provider.settings_schema import ProviderSettings
from benchhand_core.config import ConfigPaths, load_config, resolve_limits
from benchhand_core.config.limits import REGISTRY
from benchhand_core.config.provider_limits import stderr_sizes
from benchhand_core.jobs import process as job_process
from benchhand_core.providers import ProviderProcess, provider_environment
from benchhand_core.providers import process as provider_process
from job_support import STARTUP_SECONDS, Pids, python, running, wait_until

HANG_WITH_CHILD = Path(__file__).resolve().parent.parent / "fixtures" / "hang_with_child.py"
GROUP_GONE_SECONDS = 10.0  # the test's own watchdog: an observation bound, not part of SC-003
KILL_SECONDS = 2.0
FLOOD = 1 << 20  # what the stderr flood writes, 1 MiB
STALL_SECONDS = 0.5  # a heartbeat that stays still this long shows a GIL hold


@pytest.fixture(autouse=True)
def short_stop_margin(monkeypatch: pytest.MonkeyPatch) -> None:
    """A stopped supervisor is killed after the grace and this margin; a test should not wait out the default."""
    monkeypatch.setattr(job_process, "STOP_MARGIN_SECONDS", 0.5)


# The server: it starts the provider (the command is JSON in argv[1]) and prints the supervisor's pid and the
# provider's first line, with `gil` also the provider's `gil` line, and with `call` writes a request the
# provider never answers, prints `requested` and waits for the answer. It then waits for its input to end.
SERVER = textwrap.dedent("""
    import json, sys
    from pathlib import Path
    from benchhand_core.providers import ProviderProcess
    provider = ProviderProcess(json.loads(sys.argv[1]), project_root=Path(sys.argv[2]))
    line = provider.stdout.readline().decode().strip()
    print(provider.pid, line, flush=True)
    if sys.argv[3] == "gil":
        print(provider.stdout.readline().decode().strip(), flush=True)
    if sys.argv[4] == "call":
        provider.stdin.write(b'{"jsonrpc": "2.0", "id": 1, "method": "check"}\\n')
        print("requested", flush=True)
        provider.stdout.readline()
    sys.stdin.buffer.read()
""")
# Writes FLOOD seeded random bytes to standard error in one write, then ends.
FLOODER = (
    "import random, sys; sys.stderr.buffer.write(random.Random(7).randbytes(1 << 20)); sys.stderr.flush()"
)
# Ignores SIGTERM, fills its standard output without blocking, says `full` on standard error once
# the pipe takes no more, and then blocks writing to it, never reading its input.
FILLER = textwrap.dedent("""
    import os, signal
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    os.set_blocking(1, False)
    try:
        while True:
            os.write(1, b"x" * 65536)
    except BlockingIOError:
        pass
    os.set_blocking(1, True)
    os.write(2, b"full\\n")
    while True:
        os.write(1, b"x" * 65536)
""")
# Starts a process that leaves the group with setsid and keeps standard error open, prints its pid
# and hangs. The detached process ends when the shutdown channel it was given ends: a FIFO the test's
# `shutdown` fixture holds open, so the fixture ends it even when the test never recorded its pid.
DETACHER = textwrap.dedent("""
    import subprocess, sys, time
    WATCH = (
        "import os, sys; fd = os.open(sys.argv[1], os.O_RDONLY | os.O_NONBLOCK); os.set_blocking(fd, True)\\n"
        "while os.read(fd, 1): pass"
    )
    detached = subprocess.Popen([sys.executable, "-c", WATCH, sys.argv[1]], start_new_session=True)
    print(detached.pid, flush=True)
    time.sleep(600)
""")
# Says `ready`, then reads its input to the end (FR-022: a provider exits as soon as its input closes) and
# says `eof` before it exits.
READER = "import sys; print('ready', flush=True); sys.stdin.buffer.read(); print('eof', flush=True)"
# Records on TERM that it cleaned up and exits; records its pid when it runs. argv: cleaned marker, ready marker.
CLEANER = (
    "import os, signal, sys, time; "
    "signal.signal(signal.SIGTERM, lambda *_: (open(sys.argv[1], 'w').write('cleaned'), os._exit(0))); "
    "open(sys.argv[2], 'w').write(str(os.getpid())); print('ready', flush=True); time.sleep(600)"
)


def open_channel(folder: Path) -> tuple[Path, int]:
    """A FIFO in `folder`, and a writer the caller holds: a watcher blocks until it is closed."""
    channel = folder / "shutdown"
    os.mkfifo(channel)
    return channel, os.open(channel, os.O_RDWR | os.O_NONBLOCK)


@pytest.fixture
def shutdown(tmp_path: Path) -> Iterator[Path]:
    """A FIFO held open from before the spawn: closing it ends every process that watches it."""
    channel, held = open_channel(tmp_path)
    try:
        yield channel
    finally:
        os.close(held)


class Family:
    """The pids a hung provider reported: the supervisor, the provider, its group and its child."""

    def __init__(self, supervisor: int, line: str) -> None:
        self.supervisor = supervisor
        self.provider, self.group, self.child = (int(field) for field in line.split())


def line_within(fd: int, seconds: float = STARTUP_SECONDS) -> str:
    """One line from `fd`, read a byte at a time; fails when no whole line comes within `seconds`."""
    deadline = time.monotonic() + seconds
    data = bytearray()
    while not data.endswith(b"\n"):
        ready, _, _ = select.select([fd], [], [], max(deadline - time.monotonic(), 0))
        assert ready, "no line came in time"
        byte = os.read(fd, 1)
        assert byte, "the pipe ended before a whole line"
        data += byte
    return data.decode().strip()


def read_to_end(fd: int, seconds: float = STARTUP_SECONDS) -> bytes:
    """Everything `fd` delivers up to its end of file; fails when that does not come within `seconds`."""
    deadline = time.monotonic() + seconds
    data = bytearray()
    while True:
        ready, _, _ = select.select([fd], [], [], max(deadline - time.monotonic(), 0))
        assert ready, "the pipe did not end in time"
        chunk = os.read(fd, 65536)
        if not chunk:
            return bytes(data)
        data += chunk


@pytest.fixture
def providers() -> Iterator[list[ProviderProcess]]:
    """The providers a test starts, closed at the end whatever the test did, from their spawn on."""
    started: list[ProviderProcess] = []
    try:
        yield started
    finally:
        for provider in started:
            with suppress(subprocess.TimeoutExpired):  # the test asserts on the exit; this only cleans up
                provider.close()


def spawn(providers: list[ProviderProcess], command: list[str], **options: Any) -> ProviderProcess:
    """A provider, registered for cleanup before anything can fail."""
    provider = ProviderProcess(command, **options)
    providers.append(provider)
    return provider


def hung(
    tmp_path: Path,
    pids: Pids,
    providers: list[ProviderProcess],
    mode: str = "sleep",
    grace_seconds: float = provider_process.DEFAULT_GRACE_SECONDS,
) -> tuple[ProviderProcess, Family]:
    provider = spawn(
        providers,
        [sys.executable, str(HANG_WITH_CHILD), mode],
        project_root=tmp_path,
        grace_seconds=grace_seconds,
    )
    pids.known.append(provider.pid)
    family = Family(provider.pid, line_within(provider.stdout.fileno()))
    pids.known += [family.provider, family.child]
    return provider, family


def group_members(group: int) -> list[int]:
    """The live processes in process group `group`; a zombie has ended."""
    ps = subprocess.run(
        ["ps", "-A", "-o", "pid=,pgid=,stat="], capture_output=True, text=True, check=True, timeout=10
    )
    rows = (line.split() for line in ps.stdout.splitlines())
    return [
        int(row[0]) for row in rows if len(row) == 3 and int(row[1]) == group and not row[2].startswith("Z")
    ]


@pytest.fixture
def servers(pids: Pids) -> Iterator[list[subprocess.Popen[bytes]]]:
    """The servers a test starts, killed with their groups at the end whatever the test did."""
    started: list[subprocess.Popen[bytes]] = []
    try:
        yield started
    finally:
        for server in started:
            kill_outright(server)


def start_server(
    servers: list[subprocess.Popen[bytes]], tmp_path: Path, command: list[str], mode: str, after: str
) -> tuple[subprocess.Popen[bytes], int, str]:
    """A server that runs `command` as a provider. Its supervisor's pid and the provider's first line."""
    server = subprocess.Popen(
        [sys.executable, "-c", SERVER, json.dumps(command), str(tmp_path), mode, after],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        bufsize=0,
        start_new_session=True,
    )
    servers.append(server)
    assert server.stdout is not None
    supervisor, _, line = line_within(server.stdout.fileno()).partition(" ")
    expected = {"gil": "gil", "call": "requested"}
    for state in (mode, after):
        if state in expected:
            assert line_within(server.stdout.fileno()) == expected[state]
    return server, int(supervisor), line


def start_hung_server(
    servers: list[subprocess.Popen[bytes]], tmp_path: Path, pids: Pids, mode: str, after: str
) -> tuple[subprocess.Popen[bytes], Family]:
    """A server whose provider is the hung family; for `gil`, once the provider's GIL hold is in effect."""
    heartbeat = tmp_path / "heartbeat"
    command = [sys.executable, str(HANG_WITH_CHILD), mode, str(heartbeat)]
    server, supervisor, line = start_server(servers, tmp_path, command, mode, after)
    pids.known.append(supervisor)
    family = Family(supervisor, line)
    pids.known += [family.provider, family.child]
    if mode == "gil":
        assert_hold_in_effect(heartbeat)
    return server, family


def assert_hold_in_effect(heartbeat: Path) -> None:
    """The provider printed `gil` just before its hold begins; its heartbeat thread needs the GIL, so a counter
    that stays still for STALL_SECONDS shows that the hold is in effect. Fails when it never does."""
    last, since = None, time.monotonic()
    deadline = since + STARTUP_SECONDS
    while time.monotonic() < deadline:
        count = heartbeat.read_text() if heartbeat.exists() else None
        if count != last:
            last, since = count, time.monotonic()
        elif last and time.monotonic() - since >= STALL_SECONDS:
            return
        # the heartbeat counter is sampled; a stall is a counter that stays still, which only time shows
        time.sleep(0.05)
    raise AssertionError("the provider's heartbeat never stopped: its GIL hold did not begin")


def kill_outright(server: subprocess.Popen[bytes]) -> float:
    """SIGKILL the server and its own group: nothing of it can clean up. Idempotent. When it was sent."""
    killed = time.monotonic()
    try:
        with suppress(ProcessLookupError, PermissionError):  # macOS: EPERM for a group that has just ended
            os.killpg(server.pid, signal.SIGKILL)
    finally:
        server.wait(STARTUP_SECONDS)
        for pipe in (server.stdin, server.stdout):
            if pipe is not None:
                pipe.close()
    return killed


def assert_group_gone(group: int, since: float) -> None:
    """Wait for process group `group` to have no live process; fail at the watchdog bound, counted from `since`: the
    time of the SIGKILL, or of the call that was to end the group, so no wait before this one restarts it."""
    assert wait_until(lambda: not group_members(group), GROUP_GONE_SECONDS - (time.monotonic() - since)), (
        "the provider's group survived"
    )


def returns_within_the_watchdog(call: Callable[[], Any]) -> Any:
    """What `call` returns, or what it raises; fails when it has not ended within GROUP_GONE_SECONDS, a hang."""
    outcome: list[tuple[bool, Any]] = []

    def run() -> None:
        try:
            outcome.append((True, call()))
        except BaseException as error:  # handed to the caller below
            outcome.append((False, error))

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(GROUP_GONE_SECONDS)
    assert outcome, "the call did not end: it hangs"
    returned, value = outcome[0]
    if not returned:
        raise value
    return value


def test_terminating_kills_a_provider_family_that_ignores_sigterm(
    tmp_path: Path, pids: Pids, providers: list[ProviderProcess]
) -> None:
    provider, family = hung(tmp_path, pids, providers, grace_seconds=0.5)
    with provider:
        code = provider.terminate()
        assert code == -signal.SIGKILL
        pids.assert_gone(family.provider, family.child)
        assert provider.terminate() == code  # idempotent


def test_a_provider_that_exits_takes_its_group_with_it(tmp_path: Path, pids: Pids) -> None:
    code = "import subprocess, sys; print(subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(600)']).pid)"
    with ProviderProcess(python(code), project_root=tmp_path) as provider:
        child = int(line_within(provider.stdout.fileno()))
        pids.known.append(child)
        assert provider.wait(STARTUP_SECONDS) == 0
        assert wait_until(lambda: not running(child), KILL_SECONDS), "the supervisor left the group's child"


def test_the_default_grace_of_a_provider_process_is_two_seconds() -> None:
    assert provider_process.DEFAULT_GRACE_SECONDS == 2.0


def test_kill_stops_a_hung_provider_with_no_term_grace(
    tmp_path: Path, pids: Pids, providers: list[ProviderProcess]
) -> None:
    """A protocol deadline ran out: the supervisor kills the group now, with no TERM grace. The grace is an hour, so a
    kill that waited it out would not return within the watchdog."""
    provider, family = hung(tmp_path, pids, providers, grace_seconds=3600.0)
    with provider:
        started = time.monotonic()
        code = returns_within_the_watchdog(provider.kill)
        assert code == -signal.SIGKILL
        assert_group_gone(family.group, started)
        assert provider.kill() == code  # idempotent


def stop_supervisor(family: Family) -> None:
    os.kill(family.supervisor, signal.SIGSTOP)
    assert wait_until(lambda: stopped(family.supervisor), KILL_SECONDS), "the supervisor did not stop"


def stopped(pid: int) -> bool:
    ps = subprocess.run(
        ["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True, check=False, timeout=10
    )
    return ps.stdout.strip().startswith("T")


def kill_supervisor(family: Family) -> None:
    os.kill(family.supervisor, signal.SIGKILL)


SUPERVISOR_STATES: dict[str, Callable[[Family], None]] = {
    "healthy": lambda family: None,
    "stopped": stop_supervisor,
    "dead": kill_supervisor,
}


@pytest.mark.parametrize("ending", ["terminate", "close"])
@pytest.mark.parametrize("state", list(SUPERVISOR_STATES))
def test_the_provider_family_is_gone_soon_after_terminate_or_close_returns(
    tmp_path: Path, pids: Pids, providers: list[ProviderProcess], state: str, ending: str
) -> None:
    """FR-024: the supervisor ends the group (TERM, grace, KILL), and a supervisor that is stopped or dead is
    killed and reaped within a bound, its anchor ending the group."""
    provider, family = hung(tmp_path, pids, providers, grace_seconds=0.3)
    with provider:
        SUPERVISOR_STATES[state](family)

        def ended_and_gone() -> None:
            started = (
                time.monotonic()
            )  # the one watchdog: the group is gone within it, whatever was waited for first
            getattr(provider, ending)()
            assert not running(family.supervisor), "the supervisor was not reaped"
            assert_group_gone(family.group, started)

        returns_within_the_watchdog(ended_and_gone)
        assert not running(family.provider) and not running(family.child)


def test_close_does_not_wait_for_a_detached_process_that_holds_stderr(
    pids: Pids, providers: list[ProviderProcess], shutdown: Path
) -> None:
    """FR-024: a descendant that left the group isn't tracked, and shutdown doesn't wait for the pipe's end of
    file. The provider is gone, the reader stopped, and the detached process still runs."""
    provider = spawn(providers, python(DETACHER, str(shutdown)), project_root=shutdown.parent)
    detached = int(line_within(provider.stdout.fileno()))
    returns_within_the_watchdog(provider.close)
    assert provider.stderr.wait_closed(0), "the stderr reader was left running"
    assert running(detached), "the detached process was ended: it is not tracked"
    pids.known.append(detached)  # the shutdown fixture ends it; this is the fallback


def test_wait_takes_a_timeout_and_gives_up_at_it(
    tmp_path: Path, pids: Pids, providers: list[ProviderProcess]
) -> None:
    provider, _ = hung(tmp_path, pids, providers, grace_seconds=0.3)
    with pytest.raises(TypeError):
        provider.wait()  # type: ignore[call-arg]
    with pytest.raises(subprocess.TimeoutExpired) as raised:
        provider.wait(0.05)
    assert raised.value.timeout == 0.05  # the caller's budget, not a longer one


class VirtualSupervisorWait:
    """The clock and the wait for the supervisor's report of `job_process`, with no wall time: a wait that finds
    nothing takes the whole of its timeout on the virtual clock."""

    def __init__(self) -> None:
        self.now = 0.0

    def select(
        self, _reading: object, _writing: object, _failing: object, timeout: float
    ) -> tuple[list[int], list[int], list[int]]:
        self.now += timeout
        return [], [], []


def test_a_supervisor_that_never_reports_fails_the_start_and_leaves_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    silent = tmp_path / "silent_supervisor.py"
    silent.write_text("import time\ntime.sleep(600)\n")
    monkeypatch.setattr(job_process, "SUPERVISOR_SCRIPT", silent)
    monkeypatch.setattr(job_process, "START_SECONDS", 0.1)
    virtual = VirtualSupervisorWait()
    monkeypatch.setattr(job_process, "time", SimpleNamespace(monotonic=lambda: virtual.now))
    monkeypatch.setattr(job_process, "select", SimpleNamespace(select=virtual.select))
    before = sorted(os.listdir("/dev/fd"))
    with pytest.raises(TimeoutError, match=r"within 0\.1 s"):
        returns_within_the_watchdog(lambda: ProviderProcess(python("pass"), project_root=tmp_path))
    assert virtual.now == pytest.approx(0.1)  # it gave up when its start timer ran out, not later
    assert sorted(os.listdir("/dev/fd")) == before


def test_concurrent_teardowns_agree_on_one_status(
    tmp_path: Path, pids: Pids, providers: list[ProviderProcess]
) -> None:
    provider, family = hung(tmp_path, pids, providers, grace_seconds=0.5)
    with provider:
        endings = [provider.terminate, provider.terminate, lambda: provider.wait(STARTUP_SECONDS)]
        barrier = threading.Barrier(len(endings))
        codes: list[int] = []

        def end(ending: Callable[[], int]) -> None:
            barrier.wait(KILL_SECONDS)
            codes.append(ending())

        threads = [threading.Thread(target=end, args=(ending,), daemon=True) for ending in endings]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(STARTUP_SECONDS)
        assert not any(thread.is_alive() for thread in threads)
        assert codes == [-signal.SIGKILL] * len(endings)
        assert not running(family.provider)


def test_closing_the_input_of_a_provider_that_reads_it_ends_it_without_a_signal(
    tmp_path: Path, providers: list[ProviderProcess]
) -> None:
    """FR-022: a provider exits as soon as its standard input closes. It is blocked reading when the host closes it."""
    provider = spawn(providers, python(READER), project_root=tmp_path)
    assert line_within(provider.stdout.fileno()) == "ready"  # it is reading now
    provider.stdin.close()
    assert line_within(provider.stdout.fileno()) == "eof"
    assert provider.wait(STARTUP_SECONDS) == 0  # its own exit, not a signal's


def test_an_ordinary_end_of_file_leaves_no_fd_open(tmp_path: Path) -> None:
    before = sorted(os.listdir("/dev/fd"))
    provider = ProviderProcess(python("pass"), project_root=tmp_path)
    try:
        assert provider.stderr.wait_closed(STARTUP_SECONDS)  # the reader ended at end of file
        assert provider.wait(STARTUP_SECONDS) == 0
        provider.stdin.close()
        provider.stdout.close()
        assert sorted(os.listdir("/dev/fd")) == before
    finally:
        provider.close()


def test_a_reader_that_cannot_start_leaves_no_process_and_no_fd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    marker = str(tmp_path / "reader-refused")
    before = sorted(os.listdir("/dev/fd"))

    def refuse(_thread: threading.Thread) -> None:
        raise RuntimeError("can't start new thread")

    with monkeypatch.context() as refusing:
        refusing.setattr(threading.Thread, "start", refuse)
        with pytest.raises(RuntimeError, match="new thread"):
            ProviderProcess(python("import time; time.sleep(600)", marker), project_root=tmp_path)
    assert sorted(os.listdir("/dev/fd")) == before
    ps = subprocess.run(
        ["ps", "-A", "-o", "stat=,args="], capture_output=True, text=True, check=True, timeout=10
    )
    assert not [row for row in ps.stdout.splitlines() if marker in row and not row.startswith("Z")]


def test_the_group_dies_when_its_server_is_killed_outright(
    tmp_path: Path, pids: Pids, servers: list[subprocess.Popen[bytes]]
) -> None:
    server, family = start_hung_server(servers, tmp_path, pids, "sleep", "sleep")
    kill_outright(server)
    pids.assert_gone(family.supervisor, family.provider, family.child)


def test_a_provider_dies_with_its_server_killed_mid_call(
    tmp_path: Path, pids: Pids, servers: list[subprocess.Popen[bytes]]
) -> None:
    server, family = start_hung_server(servers, tmp_path, pids, "sleep", "call")
    server.kill()  # the server alone, waiting on the provider's answer
    pids.assert_gone(family.supervisor, family.provider, family.child)


def test_no_group_process_is_left_after_the_server_is_killed_outright(
    tmp_path: Path, pids: Pids, servers: list[subprocess.Popen[bytes]]
) -> None:
    """SC-003: one real SIGKILL of a server with a hung provider that has a child; the whole group ends within the watchdog bound."""
    server, family = start_hung_server(servers, tmp_path, pids, "sleep", "sleep")
    assert sorted(group_members(family.group)) == sorted([family.group, family.provider, family.child])
    killed = kill_outright(server)
    assert_group_gone(family.group, killed)


def test_a_provider_holding_the_gil_dies_with_its_killed_server(
    tmp_path: Path, pids: Pids, servers: list[subprocess.Popen[bytes]]
) -> None:
    server, family = start_hung_server(servers, tmp_path, pids, "gil", "sleep")
    killed = kill_outright(server)
    assert_group_gone(family.group, killed)


def test_a_provider_that_answers_term_runs_its_cleanup_when_its_server_is_killed_outright(
    tmp_path: Path, pids: Pids, servers: list[subprocess.Popen[bytes]]
) -> None:
    """FR-024: losing the server is TERM, a grace period, then KILL, so a provider can clean up."""
    cleaned, ready = tmp_path / "cleaned", tmp_path / "ready"
    _, supervisor, line = start_server(
        servers, tmp_path, python(CLEANER, str(cleaned), str(ready)), "sleep", "sleep"
    )
    assert line == "ready"
    pids.known += [supervisor, int(ready.read_text())]
    kill_outright(servers[-1])
    assert wait_until(cleaned.exists, KILL_SECONDS), "the provider was killed without a chance to clean up"
    pids.assert_gone(supervisor, int(ready.read_text()))


def test_a_provider_runs_in_the_project_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root, elsewhere = tmp_path / "project", tmp_path / "elsewhere"
    root.mkdir()
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    with ProviderProcess(python("import os; print(os.getcwd())"), project_root=root) as provider:
        assert Path(read_to_end(provider.stdout.fileno()).decode().strip()) == root.resolve()
        assert provider.wait(STARTUP_SECONDS) == 0


ENV_PRINTER = ["/usr/bin/env", "-0"]  # prints exactly the environment it was given, and adds nothing


def environment_of(
    tmp_path: Path, parent: dict[str, str], monkeypatch: pytest.MonkeyPatch, **options: Any
) -> dict[str, str]:
    """What a provider that prints its environment sees, started while the host's own environment is `parent`."""
    monkeypatch.setattr(os, "environ", parent)
    with ProviderProcess(ENV_PRINTER, project_root=tmp_path, **options) as provider:
        entries = read_to_end(provider.stdout.fileno()).decode().split("\0")
        assert provider.wait(STARTUP_SECONDS) == 0
    return {name: value for name, _, value in (entry.partition("=") for entry in entries if entry)}


def test_a_provider_gets_exactly_the_environment_fr_002_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    parent = {
        # the fixed default set, and what its wildcards cover
        "PATH": "/usr/bin:/bin", "HOME": "/home/h", "USER": "u", "LANG": "C.UTF-8", "TZ": "UTC",
        "TMPDIR": "/tmp", "TERM": "xterm", "DISPLAY": ":0", "WAYLAND_DISPLAY": "wayland-0",
        "SSL_CERT_FILE": "/c/file", "SSL_CERT_DIR": "/c/dir",
        "LC_ALL": "C.UTF-8", "LC_MESSAGES": "C", "XDG_RUNTIME_DIR": "/run/u", "XDG_CONFIG_HOME": "/cfg",
        "BENCHHAND_PROJECT_HINT": "p",
        # a host-set variable: the parent's value never reaches the provider
        "BENCHHAND_ENV_KEY": "parent-key", "BENCHHAND_PROVIDER_FILES": "parent-files",
        "FREECADCMD": "parent-freecad", "QT_QPA_PLATFORM": "parent-qt",
        # the user's passthrough, and names that no rule passes
        "MY_PASSTHROUGH": "mine", "HTTPS_PROXY": "http://proxy.invalid", "PROVIDER_TEST_SECRET": "s",
        "LANGUAGE": "en", "TESTBENCHHAND_X": "x",
    }  # fmt: skip
    host = {"BENCHHAND_ENV_KEY": "host-key", "QT_QPA_PLATFORM": "offscreen"}
    seen = environment_of(
        tmp_path, parent, monkeypatch, host_variables=host, env_passthrough=["MY_PASSTHROUGH", "NOT_SET"]
    )
    assert seen == {
        "PATH": "/usr/bin:/bin", "HOME": "/home/h", "USER": "u", "LANG": "C.UTF-8", "TZ": "UTC",
        "TMPDIR": "/tmp", "TERM": "xterm", "DISPLAY": ":0", "WAYLAND_DISPLAY": "wayland-0",
        "SSL_CERT_FILE": "/c/file", "SSL_CERT_DIR": "/c/dir",
        "LC_ALL": "C.UTF-8", "LC_MESSAGES": "C", "XDG_RUNTIME_DIR": "/run/u", "XDG_CONFIG_HOME": "/cfg",
        "BENCHHAND_PROJECT_HINT": "p",
        "BENCHHAND_ENV_KEY": "host-key", "BENCHHAND_PROVIDER_FILES": "parent-files",
        "QT_QPA_PLATFORM": "offscreen",
        "MY_PASSTHROUGH": "mine",
    }  # fmt: skip


def test_a_provider_starts_with_an_empty_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """When the host sets none of the names, the provider gets an empty environment, and an absolute command runs."""
    assert environment_of(tmp_path, {"HTTPS_PROXY": "p"}, monkeypatch) == {}


def test_provider_environment_selects_names_and_lets_the_host_win() -> None:
    inherited = {
        "PATH": "p",
        "LC_TIME": "t",
        "XDG_DATA_HOME": "d",
        "BENCHHAND_X": "x",
        "OTHER": "o",
        "PICK": "k",
    }
    assert provider_environment({"PATH": "host"}, ["PICK", "MISSING"], inherited) == {
        "PATH": "host", "LC_TIME": "t", "XDG_DATA_HOME": "d", "BENCHHAND_X": "x", "PICK": "k",
    }  # fmt: skip


def flood(tmp_path: Path, providers: list[ProviderProcess]) -> ProviderProcess:
    """Run FLOODER to its end; it never blocks on its standard error."""
    provider = spawn(providers, python(FLOODER), project_root=tmp_path)
    assert provider.wait(STARTUP_SECONDS) == 0
    assert provider.stderr.wait_closed(STARTUP_SECONDS)
    return provider


def test_a_provider_flooding_stderr_never_blocks_and_the_ring_keeps_the_last_bytes(
    tmp_path: Path, providers: list[ProviderProcess], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(provider_process, "STDERR_RING_BYTES", 1000)
    monkeypatch.setattr(provider_process, "STDERR_TAIL_BYTES", 100)
    written = random.Random(7).randbytes(FLOOD)
    with flood(tmp_path, providers) as provider:
        assert provider.stderr.contents() == written[-1000:]
        assert provider.stderr.tail() == written[-100:]


def test_the_ring_and_the_tail_have_research_r9s_defaults(
    tmp_path: Path, providers: list[ProviderProcess]
) -> None:
    """The sizes are the registry entries' defaults (bhn-mol-psm3.7), which a provider's ring then keeps."""
    entries = {entry.name: entry for entry in REGISTRY.entries()}
    assert provider_process.STDERR_RING_BYTES == entries["providers.stderr_ring_bytes"].default == 64 * 1024
    assert provider_process.STDERR_TAIL_BYTES == entries["providers.stderr_tail_bytes"].default == 4 * 1024
    written = random.Random(7).randbytes(FLOOD)
    with flood(tmp_path, providers) as provider:
        assert provider.stderr.contents() == written[-64 * 1024 :]
        assert provider.stderr.tail() == written[-4 * 1024 :]


def test_the_resolved_stderr_settings_size_the_ring_and_the_tail(
    tmp_path: Path, providers: list[ProviderProcess]
) -> None:
    """A project's `stderr_tail_bytes = 1` and `stderr_ring_bytes = 65536` reach the provider's ring, never the
    defaults (FR-072, FR-074)."""
    project_file = tmp_path / "benchhand.toml"
    project_file.write_text("stderr_ring_bytes = 65536\nstderr_tail_bytes = 1\n", encoding="utf-8")
    paths = ConfigPaths(user_file=tmp_path / "none.toml", project_file=project_file, home=tmp_path)
    loaded = load_config(
        paths,
        schema_id="https://benchhand.dev/contracts/provider/settings.schema.json",
        model=ProviderSettings,
        limit_paths=[("stderr_ring_bytes",), ("stderr_tail_bytes",)],
    )
    layers = [
        replace(
            layer,
            values={"providers": layer.values},
            positions={("providers", *k): v for k, v in layer.positions.items()},
        )
        for layer in loaded.layers
    ]
    sizes = stderr_sizes(resolve_limits(layers))
    assert sizes == (65536, 1)
    written = random.Random(7).randbytes(FLOOD)
    provider = spawn(
        providers,
        python(FLOODER),
        project_root=tmp_path,
        stderr_sizes=sizes,
    )
    assert provider.wait(STARTUP_SECONDS) == 0
    assert provider.stderr.wait_closed(STARTUP_SECONDS)
    assert provider.stderr.contents() == written[-65536:]
    assert provider.stderr.tail() == written[-1:]
    assert len(provider.stderr.tail()) == 1


def test_terminate_ends_a_provider_that_never_reads_and_has_filled_its_output(tmp_path: Path) -> None:
    with ProviderProcess(python(FILLER), project_root=tmp_path, grace_seconds=0.3) as provider:
        assert wait_until(lambda: provider.stderr.contents() == b"full\n", STARTUP_SECONDS)
        fill(provider.stdin.fileno())  # the provider's input is full too
        writing = threading.Event()
        writer = threading.Thread(target=write_until_broken, args=(provider, writing), daemon=True)
        writer.start()
        assert writing.wait(KILL_SECONDS)  # a protocol write the provider never reads, about to block
        provider.terminate()
        writer.join(KILL_SECONDS)
        assert not writer.is_alive()


def fill(fd: int) -> None:
    """Write to `fd` until its pipe takes no more, without blocking."""
    os.set_blocking(fd, False)
    try:
        with suppress(BlockingIOError):
            while True:
                os.write(fd, b"y" * 65536)
    finally:
        os.set_blocking(fd, True)


def write_until_broken(provider: ProviderProcess, writing: threading.Event) -> None:
    writing.set()
    try:
        while True:
            provider.stdin.write(b"y" * 65536)
    except OSError:
        pass  # the provider is gone


def test_a_missing_provider_program_raises_like_subprocess(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        ProviderProcess([str(tmp_path / "missing")], project_root=tmp_path)
