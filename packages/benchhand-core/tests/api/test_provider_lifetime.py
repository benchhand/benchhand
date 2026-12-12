# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A provider's process lifetime with real processes (spec 010 FR-002, FR-004, FR-024, FR-025, SC-003).

The oracle cases are ported from the prototype's process_lifecycle tests: a family that ignores SIGTERM,
a server killed outright, and a worker whose server dies mid-call. Every wait has a bound: a test waits
for a state its fixture reports (a line on a pipe, a pipe's end of file, a process ending) and fails at
the bound. Whatever a test does, its fixtures kill the servers and every process it learned of.
"""

from __future__ import annotations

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
from pathlib import Path
from typing import Any

import pytest
from benchhand_core.providers import (
    ExitUnconfirmed,
    ProviderProcess,
    StderrReaderFailed,
    provider_environment,
)
from benchhand_core.providers import process as provider_process
from job_support import STARTUP_SECONDS, Pids, python, running, wait_until

HANG_WITH_CHILD = Path(__file__).resolve().parent.parent / "fixtures" / "hang_with_child.py"
GROUP_GONE_SECONDS = 10.0  # SC-003
KILL_SECONDS = 2.0
FLOOD = 1 << 20  # what the stderr flood writes, 1 MiB
# Research R17's allowlist, written out here apart from the module under test.
ALLOWED_NAMES = frozenset({
    "PATH", "HOME", "LANG", "LC_ALL", "LC_CTYPE", "TZ", "TMPDIR",
    "BENCHHAND_ENV_KEY", "BENCHHAND_PROVIDER_FILES", "FREECADCMD", "QT_QPA_PLATFORM",
})  # fmt: skip


@pytest.fixture(autouse=True)
def not_on_macos() -> None:
    """A real provider launch is refused on macOS until bead bhn-arv0.1 lands."""
    if sys.platform == "darwin":
        pytest.skip("bhn-arv0.1: a native provider is refused on macOS until then")


# The server: it starts the hung provider and prints the supervisor's pid and the provider's line,
# with `gil` also the provider's `gil` line, and with `call` writes a request the provider never
# answers, prints `requested` and waits for the answer. It then waits for its input to end.
SERVER = textwrap.dedent("""
    import sys
    from pathlib import Path
    from benchhand_core.providers import ProviderProcess
    provider = ProviderProcess([sys.executable, sys.argv[1], sys.argv[2]], project_root=Path(sys.argv[3]))
    line = provider.stdout.readline().decode().strip()
    print(provider.pid, line, flush=True)
    if sys.argv[2] == "gil":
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
# `shutdown` fixture holds open, so the fixture ends it even before its pid is known.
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
            with suppress(ExitUnconfirmed):  # the test asserts on the exit; this only cleans up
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
    ps = subprocess.run(["ps", "-A", "-o", "pid=,pgid=,stat="], capture_output=True, text=True, check=True)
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
    servers: list[subprocess.Popen[bytes]], tmp_path: Path, pids: Pids, mode: str, after: str
) -> tuple[subprocess.Popen[bytes], Family]:
    server = subprocess.Popen(
        [sys.executable, "-c", SERVER, str(HANG_WITH_CHILD), mode, str(tmp_path), after],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        bufsize=0,
        start_new_session=True,
    )
    servers.append(server)
    assert server.stdout is not None
    supervisor, _, line = line_within(server.stdout.fileno()).partition(" ")
    pids.known.append(int(supervisor))
    family = Family(int(supervisor), line)
    pids.known += [family.provider, family.child]
    expected = {"gil": "gil", "call": "requested"}
    for state in (mode, after):
        if state in expected:
            assert line_within(server.stdout.fileno()) == expected[state]
    return server, family


def kill_outright(server: subprocess.Popen[bytes]) -> None:
    """SIGKILL the server and its own group: nothing of it can clean up. Idempotent."""
    try:
        with suppress(ProcessLookupError):
            os.killpg(server.pid, signal.SIGKILL)
    finally:
        server.wait(STARTUP_SECONDS)
        for pipe in (server.stdin, server.stdout):
            if pipe is not None:
                pipe.close()


def assert_group_gone(group: int) -> float:
    """Wait for process group `group` to have no live process; fail at the SC-003 bound."""
    started = time.monotonic()
    assert wait_until(lambda: not group_members(group), GROUP_GONE_SECONDS), "the provider's group survived"
    return time.monotonic() - started


def test_terminating_kills_a_provider_family_that_ignores_sigterm(
    tmp_path: Path, pids: Pids, providers: list[ProviderProcess]
) -> None:
    provider, family = hung(tmp_path, pids, providers, grace_seconds=0.5)
    with provider:
        started = time.monotonic()
        code = provider.terminate()
        assert time.monotonic() - started < 5
        assert code == -signal.SIGKILL
        pids.assert_gone(family.provider, family.child)
        assert provider.terminate() == code  # idempotent


def test_a_provider_that_exits_takes_its_group_with_it(tmp_path: Path, pids: Pids) -> None:
    code = "import subprocess, sys; print(subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(600)']).pid)"
    with ProviderProcess(python(code), project_root=tmp_path) as provider:
        child = int(line_within(provider.stdout.fileno()))
        pids.known.append(child)
        assert provider.wait(STARTUP_SECONDS) == 0
        assert not running(child)  # the supervisor killed the group before it ended


def stop_supervisor(family: Family) -> None:
    os.kill(family.supervisor, signal.SIGSTOP)
    assert child_state(family.supervisor, os.WSTOPPED), "the supervisor did not stop"


def kill_supervisor(family: Family) -> None:
    os.kill(family.supervisor, signal.SIGKILL)
    assert child_state(family.supervisor, os.WEXITED), "the supervisor did not die"


def child_state(pid: int, state: int, seconds: float = KILL_SECONDS) -> bool:
    """Wait for this process's child `pid` to reach `state` (stopped or ended) without reaping it.
    A tight loop of non-blocking peeks: a signal takes effect within microseconds, well inside the
    supervisor anchor's poll period."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if os.waitid(os.P_PID, pid, state | os.WNOHANG | os.WNOWAIT) is not None:  # pyright: ignore[reportAttributeAccessIssue]
            return True
    return False


def ended_now(fd: int) -> bool:
    """Whether the pipe `fd` reads from is at end of file now, without waiting: every process that
    held its write end (the supervisor, its anchor, the provider and the provider's child) is gone."""
    while select.select([fd], [], [], 0)[0]:
        if not os.read(fd, 65536):
            return True
    return False


def kill_anchor(family: Family) -> None:
    """Kill the supervisor's anchor, the leader of the provider's group, so that it cannot kill the
    group: only the host's own group kill can. (A stopped anchor would not do: when its group is
    orphaned the kernel sends it SIGCONT.)"""
    os.kill(family.group, signal.SIGKILL)
    assert wait_until(lambda: not running(family.group)), "the anchor did not die"


def both(*states: Callable[[Family], None]) -> Callable[[Family], None]:
    def apply(family: Family) -> None:
        for state in states:
            state(family)

    return apply


SUPERVISOR_STATES: dict[str, Callable[[Family], None]] = {
    "healthy": lambda family: None,
    "stopped": stop_supervisor,
    "dead": kill_supervisor,
    "anchor-dead": kill_anchor,
    "stopped-anchor-dead": both(kill_anchor, stop_supervisor),
    "dead-anchor-dead": both(kill_anchor, kill_supervisor),
}


@pytest.mark.parametrize("ending", ["kill", "close"])
@pytest.mark.parametrize("state", list(SUPERVISOR_STATES))
def test_the_provider_is_dead_when_kill_or_close_returns(
    tmp_path: Path, pids: Pids, providers: list[ProviderProcess], state: str, ending: str
) -> None:
    provider, family = hung(tmp_path, pids, providers)
    with provider:
        watch = os.dup(provider.stdout.fileno())  # close() closes the caller's copy
        try:
            SUPERVISOR_STATES[state](family)
            started = time.monotonic()
            getattr(provider, ending)()
            took = time.monotonic() - started
            alive = [name for name in ("provider", "child") if running(getattr(family, name))]
            assert ended_now(watch), f"the family outlived the teardown ({took:.2f} s, alive: {alive})"
        finally:
            os.close(watch)
        assert not running(family.provider), "the provider outlived the teardown"
        assert not running(family.child), "the provider's child outlived the teardown"
        assert not running(family.supervisor)


def test_a_supervisor_stuck_after_sigkill_cannot_block_the_teardown(
    tmp_path: Path, pids: Pids, providers: list[ProviderProcess], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(provider_process, "TEARDOWN_SECONDS", 0.5)
    provider, family = hung(tmp_path, pids, providers)
    with provider:
        with monkeypatch.context() as stuck:  # no signal takes effect, as with a process in the kernel
            stuck.setattr(os, "kill", lambda pid, sig: None)
            stuck.setattr(os, "killpg", lambda group, sig: None)
            started = time.monotonic()
            with pytest.raises(ExitUnconfirmed) as unconfirmed:
                provider.kill()
            assert time.monotonic() - started < KILL_SECONDS
        assert str(unconfirmed.value) == ExitUnconfirmed.message  # a fixed sentence, no value
        assert provider.kill() == -signal.SIGKILL  # the retry, with signals working again, confirms
        assert not running(family.provider)


def test_concurrent_teardowns_agree_on_one_status(
    tmp_path: Path, pids: Pids, providers: list[ProviderProcess]
) -> None:
    provider, family = hung(tmp_path, pids, providers)
    with provider:
        endings = [provider.kill, provider.kill, provider.terminate, provider.wait]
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


@pytest.mark.parametrize("ending", ["kill", "close"])
def test_a_detached_process_holding_stderr_makes_the_exit_unconfirmed(
    pids: Pids, providers: list[ProviderProcess], shutdown: Path, monkeypatch: pytest.MonkeyPatch, ending: str
) -> None:
    monkeypatch.setattr(provider_process, "TEARDOWN_SECONDS", 0.5)
    provider = spawn(providers, python(DETACHER, str(shutdown)), project_root=shutdown.parent)
    pids.known.append(int(line_within(provider.stdout.fileno())))  # outside the group: bhn-arv0
    started = time.monotonic()
    with pytest.raises(ExitUnconfirmed) as unconfirmed:
        getattr(provider, ending)()  # the deadline ran out: something outlived the teardown
    assert type(unconfirmed.value) is ExitUnconfirmed
    assert provider.stderr.wait_closed(0), "the stderr reader outlived the teardown"
    assert time.monotonic() - started < 3 * 0.5 + KILL_SECONDS
    with pytest.raises(ExitUnconfirmed):
        provider.kill()  # still unconfirmed: the end of file was never seen


def test_the_shutdown_channel_ends_a_detached_process_whose_pid_was_never_recorded(
    tmp_path: Path, providers: list[ProviderProcess]
) -> None:
    channel, held = open_channel(tmp_path)
    try:
        provider = spawn(providers, python(DETACHER, str(channel)), project_root=tmp_path)
        detached = int(line_within(provider.stdout.fileno()))  # observed only, never recorded for cleanup
    finally:
        os.close(held)  # what the fixture does, whatever the test reached
    ended = wait_until(lambda: not running(detached), KILL_SECONDS)
    if not ended:
        os.kill(detached, signal.SIGKILL)
    assert ended, "the detached process outlived its shutdown channel"


def test_a_failed_stderr_reader_is_reported_apart_from_the_exit(
    tmp_path: Path, providers: list[ProviderProcess], monkeypatch: pytest.MonkeyPatch
) -> None:
    reading = threading.Event()

    def broken(_ring: provider_process.StderrRing, _poller: object) -> bool:
        reading.set()
        raise OSError("the pipe broke")

    monkeypatch.setattr(provider_process.StderrRing, "_read_some", broken)
    provider = spawn(providers, python("pass"), project_root=tmp_path)
    assert reading.wait(KILL_SECONDS)
    with pytest.raises(StderrReaderFailed) as failed:
        provider.kill()
    assert str(failed.value) == StderrReaderFailed.message


@pytest.mark.parametrize(
    "status",
    [b"ended \n", b"ended\nended\n", b"ended", b"Ended\n", b"x\nended\n", b"ended\n" + b"x" * 300],
)
def test_a_status_record_that_is_not_exactly_ended_leaves_the_exit_unconfirmed(
    tmp_path: Path, providers: list[ProviderProcess], status: bytes
) -> None:
    provider = spawn(providers, python("pass"), project_root=tmp_path)

    def supervisor_done() -> bool:
        with provider._lock:
            return not provider._read_status()[0]  # its status fd ended: every record it sent is in

    assert wait_until(supervisor_done, STARTUP_SECONDS)
    assert provider._status == b"ended\n"  # the supervisor's own record, exact
    with provider._lock:
        provider._status = status  # swapped for a malformed one
    with pytest.raises(ExitUnconfirmed):
        provider.wait(STARTUP_SECONDS)
    with pytest.raises(ExitUnconfirmed):
        provider.kill()


def held_status_pipe(provider: ProviderProcess) -> int:
    """Swap the provider's status fd for a pipe whose write end the test holds, as a process that
    outlived the supervisor and still holds the status pipe would. The write end."""
    read_fd, write_fd = os.pipe()
    os.set_blocking(read_fd, False)
    with provider._lock:
        assert provider._status_fd is not None
        os.close(provider._status_fd)
        provider._status_fd = read_fd
    return write_fd


@pytest.mark.parametrize(
    ("record", "ends"),
    [(b"", False), (b"bogus\n", False), (b"bogus\n", True), (b"", True)],
    ids=["nothing, still held", "a malformed record, still held", "a malformed record, then its end",
         "nothing, then its end"],
)  # fmt: skip
def test_a_retry_after_a_failed_close_confirms_only_from_a_status_end_of_file_it_read(
    tmp_path: Path,
    providers: list[ProviderProcess],
    monkeypatch: pytest.MonkeyPatch,
    record: bytes,
    ends: bool,
) -> None:
    monkeypatch.setattr(provider_process, "TEARDOWN_SECONDS", 0.5)
    provider = spawn(providers, python("pass"), project_root=tmp_path)
    writers = [held_status_pipe(provider)]
    real_stop = provider.stderr.stop

    def stop_once_the_record_is_in(timeout: float = 5.0) -> bool:
        monkeypatch.setattr(provider.stderr, "stop", real_stop)  # once
        os.write(writers[0], record)  # comes in after the close's last confirming read
        if ends:
            os.close(writers.pop())
        return real_stop(timeout)

    monkeypatch.setattr(provider.stderr, "stop", stop_once_the_record_is_in)
    try:
        with pytest.raises(ExitUnconfirmed):
            provider.close()  # the status pipe had not reached its end of file
        assert provider.stderr.reached_end_of_file, "stderr ended: only the status record is missing"
    finally:
        for writer in writers:
            os.close(writer)  # an end of file now, but on a pipe the close already shut
    if ends and not record:  # the close read the end of file before it shut the fd: a fact
        assert provider.kill() in (0, -signal.SIGKILL)  # confirmed: no ExitUnconfirmed
        return
    with pytest.raises(ExitUnconfirmed):
        provider.kill()
    with pytest.raises(ExitUnconfirmed):
        provider.wait(STARTUP_SECONDS)


def test_a_status_the_reap_returns_after_the_deadline_leaves_the_exit_unconfirmed(
    tmp_path: Path, pids: Pids, providers: list[ProviderProcess], monkeypatch: pytest.MonkeyPatch
) -> None:
    provider, family = hung(tmp_path, pids, providers)
    monkeypatch.setattr(provider_process, "TEARDOWN_SECONDS", 0.2)
    real_poll = provider._popen.poll
    calls: list[float] = []

    def late_poll() -> int | None:
        if not calls:  # the first poll after the kill comes back once the deadline has passed
            os.waitid(os.P_PID, provider.pid, os.WEXITED | os.WNOWAIT)  # the supervisor is dead  # pyright: ignore[reportAttributeAccessIssue]
            time.sleep(0.3)
        calls.append(time.monotonic())
        return real_poll()

    monkeypatch.setattr(provider._popen, "poll", late_poll)
    with pytest.raises(ExitUnconfirmed):
        provider.kill()  # a reap the poll reports after the deadline is late
    assert provider._popen.returncode is not None, "the late poll did reap the supervisor"
    assert wait_until(lambda: not running(family.provider), KILL_SECONDS)


def test_a_wait_whose_reap_comes_after_its_timeout_times_out(
    tmp_path: Path, providers: list[ProviderProcess], monkeypatch: pytest.MonkeyPatch
) -> None:
    provider = spawn(providers, python("pass"), project_root=tmp_path)
    real_poll = provider._popen.poll

    def late_poll() -> int | None:
        os.waitid(os.P_PID, provider.pid, os.WEXITED | os.WNOWAIT)  # the supervisor is dead  # pyright: ignore[reportAttributeAccessIssue]
        time.sleep(0.2)
        return real_poll()

    monkeypatch.setattr(provider._popen, "poll", late_poll)
    with pytest.raises(subprocess.TimeoutExpired):
        provider.wait(0.1)
    assert provider.wait(0) == 0  # reaped before this call: within its deadline


def test_the_teardown_deadline_is_pinned() -> None:
    assert provider_process.TEARDOWN_SECONDS == 5.0
    source = Path(provider_process.__file__).read_text()
    assert "# STUB(bhn-mol-psm3.7): the teardown deadline" in source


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
    ps = subprocess.run(["ps", "-A", "-o", "stat=,args="], capture_output=True, text=True, check=True)
    assert not [row for row in ps.stdout.splitlines() if marker in row and not row.startswith("Z")]


def test_the_group_dies_when_its_server_is_killed_outright(
    tmp_path: Path, pids: Pids, servers: list[subprocess.Popen[bytes]]
) -> None:
    server, family = start_server(servers, tmp_path, pids, "sleep", "sleep")
    kill_outright(server)
    pids.assert_gone(family.supervisor, family.provider, family.child)


def test_a_provider_dies_with_its_server_killed_mid_call(
    tmp_path: Path, pids: Pids, servers: list[subprocess.Popen[bytes]]
) -> None:
    server, family = start_server(servers, tmp_path, pids, "sleep", "call")
    server.kill()  # the server alone, waiting on the provider's answer
    pids.assert_gone(family.supervisor, family.provider, family.child)


@pytest.mark.parametrize("run", range(20))
def test_no_group_process_is_left_after_the_server_is_killed_outright(
    tmp_path: Path, pids: Pids, servers: list[subprocess.Popen[bytes]], run: int
) -> None:
    server, family = start_server(servers, tmp_path, pids, "sleep", "sleep")
    assert sorted(group_members(family.group)) == sorted([family.group, family.provider, family.child])
    kill_outright(server)
    assert assert_group_gone(family.group) < GROUP_GONE_SECONDS


def test_a_provider_holding_the_gil_dies_with_its_killed_server(
    tmp_path: Path, pids: Pids, servers: list[subprocess.Popen[bytes]]
) -> None:
    server, family = start_server(servers, tmp_path, pids, "gil", "sleep")
    kill_outright(server)
    assert_group_gone(family.group)


def test_a_provider_runs_in_the_project_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root, elsewhere = tmp_path / "project", tmp_path / "elsewhere"
    root.mkdir()
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    with ProviderProcess(python("import os; print(os.getcwd())"), project_root=root) as provider:
        assert Path(read_to_end(provider.stdout.fileno()).decode().strip()) == root.resolve()
        assert provider.wait(STARTUP_SECONDS) == 0


def test_a_provider_sees_only_the_allowlisted_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BENCHHAND_TEST_SECRET", "s")
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.invalid")
    monkeypatch.setenv("TZ", "UTC")
    host = {"BENCHHAND_ENV_KEY": "k"}
    printer = python("import os, sys; sys.stdout.write('\\0'.join(os.environ))")
    with ProviderProcess(printer, project_root=tmp_path, host_variables=host) as provider:
        names = set(read_to_end(provider.stdout.fileno()).decode().split("\0"))
        assert provider.wait(STARTUP_SECONDS) == 0
    assert "BENCHHAND_TEST_SECRET" not in names and "HTTPS_PROXY" not in names
    assert {"BENCHHAND_ENV_KEY", "PATH", "HOME", "TZ"} <= names
    assert names <= ALLOWED_NAMES, f"names outside R17: {sorted(names - ALLOWED_NAMES)}"


def test_a_native_provider_gets_exactly_the_approved_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # With no locale set, the supervisor's interpreter coerces LC_CTYPE (PEP 538), and on macOS it
    # gains __CF_USER_TEXT_ENCODING. A native child shows whatever reaches it.
    for name in ("LANG", "LC_ALL", "LC_CTYPE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("BENCHHAND_TEST_SECRET", "s")
    monkeypatch.setenv("TZ", "UTC\nFAKE_NAME=x")  # a value with a line that reads like a name
    host = {"BENCHHAND_ENV_KEY": "k"}
    with ProviderProcess(["/usr/bin/env", "-0"], project_root=tmp_path, host_variables=host) as provider:
        entries = read_to_end(provider.stdout.fileno()).decode().split("\0")
        assert provider.wait(STARTUP_SECONDS) == 0
    seen = {name: value for name, _, value in (entry.partition("=") for entry in entries if entry)}
    expected = provider_environment(host)
    # Names only in what an assertion can show: the values may be the host's own.
    assert sorted(seen) == sorted(expected), f"names outside R17: {sorted(set(seen) - ALLOWED_NAMES)}"
    differing = sorted(name for name in seen if seen[name] != expected[name])
    assert not differing, f"values differ for: {differing}"
    assert set(seen) <= ALLOWED_NAMES


def test_a_variable_the_host_does_not_set_is_refused_before_anything_starts(tmp_path: Path) -> None:
    marker = tmp_path / "started"
    with pytest.raises(ValueError, match="HTTPS_PROXY"):
        ProviderProcess(
            python(f"open({str(marker)!r}, 'w')"), project_root=tmp_path, host_variables={"HTTPS_PROXY": "p"}
        )
    assert not marker.exists()
    with pytest.raises(ValueError, match="BENCHHAND_TEST_SECRET"):
        provider_environment({"BENCHHAND_TEST_SECRET": "s"})


class NoSpawn:
    """A `subprocess.Popen` stand-in: a refused start must fork nothing."""

    def __init__(self, *_args: object, **_options: object) -> None:
        raise AssertionError("a refused provider start forked a process")


@pytest.mark.parametrize("text", ["a\0b", "a\ud800b"], ids=["a NUL", "unencodable"])
@pytest.mark.parametrize("where", ["host variable", "inherited variable", "command"])
def test_a_value_an_exec_cannot_take_is_refused_before_anything_forks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, text: str, where: str
) -> None:
    host = {"BENCHHAND_ENV_KEY": text} if where == "host variable" else {}
    command = python("pass", text) if where == "command" else python("pass")
    monkeypatch.setattr(provider_process.subprocess, "Popen", NoSpawn)
    with pytest.raises(ValueError) as refused:
        if where == "inherited variable":
            provider_environment({}, {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "TZ": text})
        else:
            ProviderProcess(command, project_root=tmp_path, host_variables=host)
    assert text not in str(refused.value)  # a fixed message: names at most, never the value
    assert "NUL or an unencodable character" in str(refused.value)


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
    assert provider_process.STDERR_RING_BYTES == 64 * 1024
    assert provider_process.STDERR_TAIL_BYTES == 4 * 1024
    written = random.Random(7).randbytes(FLOOD)
    with flood(tmp_path, providers) as provider:
        assert provider.stderr.contents() == written[-64 * 1024 :]
        assert provider.stderr.tail() == written[-4 * 1024 :]


def test_kill_ends_a_provider_that_never_reads_and_has_filled_its_output(tmp_path: Path) -> None:
    with ProviderProcess(python(FILLER), project_root=tmp_path) as provider:
        assert wait_until(lambda: provider.stderr.contents() == b"full\n", STARTUP_SECONDS)
        fill(provider.stdin.fileno())  # the provider's input is full too
        writing = threading.Event()
        writer = threading.Thread(target=write_until_broken, args=(provider, writing), daemon=True)
        writer.start()
        assert writing.wait(KILL_SECONDS)  # a protocol write the provider never reads, about to block
        started = time.monotonic()
        provider.kill()
        assert time.monotonic() - started < KILL_SECONDS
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
