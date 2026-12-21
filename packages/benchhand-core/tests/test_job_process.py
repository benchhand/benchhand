# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Supervised process groups with real processes, ported from the prototype's process_lifecycle tests.

A supervised family of a child and a grandchild that both ignore SIGTERM (a native solver stuck in
a call), parents killed outright, and programs that cannot start.
"""

from __future__ import annotations

import os
import select
import signal
import subprocess
import sys
import textwrap
import threading
import time
from contextlib import suppress
from pathlib import Path
from typing import IO

import pytest
from benchhand_core.jobs.process import BoundedLog, SupervisedProcess
from conftest import Pids
from job_support import (
    FAMILY,
    LEAVER,
    LINGERER,
    STARTUP_SECONDS,
    python,
    running,
)
from wait_support import wait_until


def spawn(argv: list[str], tmp_path: Path, grace_seconds: float = 0.5) -> SupervisedProcess:
    log = open(tmp_path / "out.log", "ab")  # noqa: SIM115 - the child holds its own copy
    try:
        return SupervisedProcess(
            argv, cwd=tmp_path, env=os.environ, output=BoundedLog(log), grace_seconds=grace_seconds
        )
    finally:
        log.close()


def test_terminating_the_group_kills_a_family_that_ignores_sigterm(tmp_path: Path, pids: Pids) -> None:
    marker = tmp_path / "pids"
    process = spawn(python(FAMILY, str(marker)), tmp_path)
    child, grandchild = pids.family(marker)
    started = time.monotonic()
    code = process.terminate()
    assert time.monotonic() - started < 5
    assert code == -signal.SIGKILL
    pids.assert_gone(child, grandchild)
    assert process.terminate() == code  # idempotent


def test_a_group_that_outlives_its_supervisor_is_killed(tmp_path: Path, pids: Pids) -> None:
    marker = tmp_path / "pids"
    process = spawn(python(LINGERER, str(marker)), tmp_path)
    child, grandchild = pids.family(marker)
    code = process.terminate()
    assert code == -signal.SIGTERM  # the command's own status: its child died of SIGTERM
    pids.assert_gone(child, grandchild)


def test_a_process_left_by_a_command_that_ended_dies_without_the_owner_doing_anything(
    tmp_path: Path, pids: Pids
) -> None:
    marker = tmp_path / "grandchild"
    # nobody polls, reaps or terminates it
    spawn(python(LEAVER, str(marker)), tmp_path)
    wait_until(marker.exists, STARTUP_SECONDS, what=f"the command never left its pid in {marker}")
    grandchild = int(marker.read_text())
    pids.known.append(grandchild)
    pids.assert_gone(grandchild)


def test_the_pid_is_never_visible_empty_or_partial_while_the_command_writes_it(
    tmp_path: Path, pids: Pids
) -> None:
    marker = tmp_path / "grandchild"
    handshake = tmp_path / "handshake"
    spawn(python(LEAVER, str(marker), str(handshake)), tmp_path)
    opened = Path(f"{handshake}.opened")
    wait_until(opened.exists, STARTUP_SECONDS, what="the command never opened its pid output")
    # the command holds its output open and has written nothing: a reader must not find a pid file yet
    assert not marker.exists(), f"{marker} is visible before the pid is written: {marker.read_text()!r}"
    Path(f"{handshake}.go").touch()
    wait_until(marker.exists, STARTUP_SECONDS, what=f"the command never left its pid in {marker}")
    grandchild = int(marker.read_text())
    pids.known.append(grandchild)
    pids.assert_gone(grandchild)


def test_the_group_dies_when_its_parent_is_killed_outright(tmp_path: Path, pids: Pids) -> None:
    marker = tmp_path / "pids"
    parent_code = textwrap.dedent(f"""
        import os, sys, time
        from pathlib import Path
        from benchhand_core.jobs.process import BoundedLog, SupervisedProcess
        log = open({str(tmp_path / "parent.log")!r}, "ab")
        process = SupervisedProcess([sys.executable, "-c", {FAMILY!r}, {str(marker)!r}],
                                    cwd=Path({str(tmp_path)!r}), env=os.environ, output=BoundedLog(log))
        print(process.pid, flush=True)
        time.sleep(600)
    """)
    parent = subprocess.Popen(
        [sys.executable, "-c", parent_code], stdout=subprocess.PIPE, text=True, start_new_session=True
    )
    assert parent.stdout is not None
    try:
        supervisor = int(parent.stdout.readline())
        pids.known.append(supervisor)
        child, grandchild = pids.family(marker)
        os.killpg(parent.pid, signal.SIGKILL)  # the parent and its own group: nothing can clean up
    finally:
        parent.wait()
        parent.stdout.close()
    pids.assert_gone(supervisor, child, grandchild)


def test_the_group_still_dies_when_the_supervisor_is_killed_after_it_sent_terminate(
    tmp_path: Path, pids: Pids
) -> None:
    marker = tmp_path / "pids"
    process = spawn(python(FAMILY, str(marker)), tmp_path, grace_seconds=60)
    child, grandchild = pids.family(marker)
    pids.known.append(process.pid)
    process._popen.send_signal(signal.SIGTERM)  # the supervisor sends TERM to the group, which ignores it
    time.sleep(
        1
    )  # real time: proves the group is not killed within a second, well past the supervisor's poll, before its KILL
    assert running(child) and running(grandchild)
    process._popen.kill()  # the supervisor stalls and its owner's timeout kills it
    pids.assert_gone(child, grandchild)
    process.terminate()


def test_a_command_that_ends_by_itself_reports_its_status(tmp_path: Path) -> None:
    process = spawn(python("import sys; sys.exit(3)"), tmp_path)
    wait_until(process.exited, 30, what="process.exited")
    assert process.terminate() == 3
    killed = spawn(python("import os, signal; os.kill(os.getpid(), signal.SIGUSR1)"), tmp_path)
    wait_until(killed.exited, 30, what="killed.exited")
    assert killed.terminate() == -signal.SIGUSR1


def test_a_missing_program_raises_like_subprocess(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        spawn([str(tmp_path / "missing")], tmp_path)
    with pytest.raises(FileNotFoundError):
        spawn(["benchhand-no-such-program"], tmp_path)
    script = tmp_path / "plain.txt"
    script.write_text("not a program")
    with pytest.raises(PermissionError):
        spawn([str(script)], tmp_path)


def test_a_program_is_found_through_a_relative_path_entry_of_the_jobs_cwd(tmp_path: Path) -> None:
    cwd = tmp_path / "work"
    (cwd / "bin").mkdir(parents=True)
    tool = cwd / "bin" / "tool"
    tool.write_text(f"#!{sys.executable}\nimport sys; sys.exit(7)\n")
    tool.chmod(0o755)
    log = open(tmp_path / "out.log", "ab")  # noqa: SIM115 - the child holds its own copy
    try:
        process = SupervisedProcess(
            ["tool"], cwd=cwd, env={**os.environ, "PATH": "bin"}, output=BoundedLog(log), grace_seconds=0.5
        )
    finally:
        log.close()
    wait_until(process.exited, 30, what="process.exited")
    assert process.terminate() == 7


def spawn_piped(argv: list[str], tmp_path: Path, grace_seconds: float = 0.5) -> SupervisedProcess:
    return SupervisedProcess(argv, cwd=tmp_path, env=os.environ, output=None, grace_seconds=grace_seconds)


ECHO = (
    "import sys; line = sys.stdin.readline();"
    " print('out:' + line.strip(), flush=True); print('err:' + line.strip(), file=sys.stderr, flush=True)"
)


def test_pipes_mode_gives_the_caller_stdin_and_separate_stdout_and_stderr(tmp_path: Path) -> None:
    process = spawn_piped(python(ECHO), tmp_path)
    assert process.stdin is not None and process.stdout is not None and process.stderr is not None
    process.stdin.write(b"hello\n")
    process.stdin.flush()
    assert process.stdout.readline() == b"out:hello\n"
    assert process.stderr.readline() == b"err:hello\n"
    wait_until(process.exited, 30, what="process.exited")
    assert process.terminate() == 0
    assert process.stdout.read() == b""  # the supervisor and its group are gone: both ends are at their end
    assert process.stderr.read() == b""
    for pipe in (process.stdin, process.stdout, process.stderr):
        pipe.close()


CLOSES_STDOUT_THEN_WAITS_FOR_A_LINE = (
    "import os, sys; os.close(1); line = sys.stdin.readline(); os._exit(0 if line == 'go\\n' else 3)"
)
CLOSES_STDIN_THEN_WAITS = "import os, sys, time; os.close(0); print('closed', flush=True); time.sleep(30)"
PIPE_WAIT_SECONDS = 10.0


def readable(pipe: IO[bytes]) -> bool:
    """Whether `pipe` has data or its end within the wait: a bounded check, so a regression fails instead of hanging."""
    return bool(select.select([pipe], [], [], PIPE_WAIT_SECONDS)[0])


def test_pipes_mode_shows_the_caller_the_end_of_stdout_when_the_command_closes_it_before_it_exits(
    tmp_path: Path,
) -> None:
    """Review r1 of #295: the supervisor and its anchor held copies of the command's pipe ends, so a command that
    closes stdout and waits on stdin never showed the caller the end, and a caller waiting for it never sent the line."""
    process = spawn_piped(python(CLOSES_STDOUT_THEN_WAITS_FOR_A_LINE), tmp_path)
    assert process.stdin is not None and process.stdout is not None and process.stderr is not None
    try:
        assert readable(process.stdout), "no end of stdout while the command waits on stdin"
        assert process.stdout.read() == b""
        assert not process.exited()  # the command is still waiting for its line
        process.stdin.write(b"go\n")
        process.stdin.flush()
        wait_until(process.exited, 30, what="process.exited")
        assert process.terminate() == 0
    finally:
        process.terminate()
        for pipe in (process.stdin, process.stdout, process.stderr):
            pipe.close()


def test_pipes_mode_gives_the_caller_a_broken_pipe_when_the_command_closes_stdin(tmp_path: Path) -> None:
    process = spawn_piped(python(CLOSES_STDIN_THEN_WAITS), tmp_path)
    assert process.stdin is not None and process.stdout is not None and process.stderr is not None
    try:
        assert readable(process.stdout)
        assert process.stdout.readline() == b"closed\n"
        with pytest.raises(BrokenPipeError):
            process.stdin.write(b"late\n")
            process.stdin.flush()
    finally:
        process.terminate()
        for pipe in (process.stdout, process.stderr):
            pipe.close()
        with suppress(BrokenPipeError):
            process.stdin.close()


# The real supervisor, run from a copy of its own script that pauses the supervisor (not its anchor) right after
# `_release_stdio()`, the call that lets go of the owner's pipes. The supervisor runs in a child process by path, so a
# monkeypatch cannot reach it; swapping `SUPERVISOR_SCRIPT` for this wrapper is the smallest seam that does.
PAUSED_SUPERVISOR = textwrap.dedent("""
    import importlib.util, os, sys, time
    from pathlib import Path
    spec = importlib.util.spec_from_file_location("supervisor_under_test", {real!r})
    supervisor = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(supervisor)
    supervisor_pid = os.getpid()
    release = supervisor._release_stdio
    def paused_release():
        release()
        if os.getpid() == supervisor_pid:
            Path(os.environ["PAUSED_AT_RELEASE"]).write_text("paused")
            go = Path(os.environ["RESUME_AFTER_RELEASE"])
            deadline = time.monotonic() + 60
            while not go.exists() and time.monotonic() < deadline:
                time.sleep(0.02)
    supervisor._release_stdio = paused_release
    supervisor.supervise(
        int(sys.argv[1]), float(sys.argv[2]), int(sys.argv[3]), supervisor.Start(sys.argv[4], sys.argv[5:])
    )
""")
NOT_STARTED_WINDOW_SECONDS = 1.0


def test_pipes_mode_lets_go_of_the_owner_pipes_before_it_reports_started(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#295: with the supervisor held inside its release of stdio, the owner has no "started" line yet, so its
    constructor has not returned. Reported first, an owner could proceed while the supervisor still held the pipes."""
    from benchhand_core.jobs import process as process_module

    wrapper = tmp_path / "paused_supervisor.py"
    wrapper.write_text(PAUSED_SUPERVISOR.format(real=str(process_module.SUPERVISOR_SCRIPT)))
    monkeypatch.setattr(process_module, "SUPERVISOR_SCRIPT", wrapper)
    paused, resume = tmp_path / "paused", tmp_path / "resume"
    env = {**os.environ, "PAUSED_AT_RELEASE": str(paused), "RESUME_AFTER_RELEASE": str(resume)}
    launched: list[SupervisedProcess] = []
    failures: list[BaseException] = []

    def launch() -> None:
        try:
            launched.append(SupervisedProcess(python("pass"), cwd=tmp_path, env=env, output=None))
        except BaseException as error:  # noqa: BLE001 - handed to the test thread
            failures.append(error)

    launcher = threading.Thread(target=launch)
    launcher.start()
    try:
        wait_until(paused.exists, STARTUP_SECONDS, what="the supervisor never reached its release of stdio")
        launcher.join(NOT_STARTED_WINDOW_SECONDS)
        assert launcher.is_alive(), 'the owner read "started" before the supervisor let go of its pipes'
        resume.write_text("go")
        launcher.join(STARTUP_SECONDS)
        assert not failures and len(launched) == 1
        process = launched[0]
        assert process.stdin is not None and process.stdout is not None and process.stderr is not None
        assert readable(process.stdout)
        assert process.stdout.read() == b""
    finally:
        resume.write_text("go")
        launcher.join(STARTUP_SECONDS)
        for started in launched:
            started.terminate()
            for pipe in (started.stdout, started.stderr):
                if pipe is not None:
                    pipe.close()
            if started.stdin is not None:
                with suppress(BrokenPipeError):
                    started.stdin.close()


def test_the_default_mode_has_no_pipes(tmp_path: Path) -> None:
    process = spawn(python("pass"), tmp_path)
    assert (process.stdin, process.stdout, process.stderr) == (None, None, None)
    process.terminate()


def test_pipes_mode_ends_the_group_that_ignores_sigterm_when_terminated(tmp_path: Path, pids: Pids) -> None:
    marker = tmp_path / "pids"
    process = spawn_piped(python(FAMILY, str(marker)), tmp_path)
    child, grandchild = pids.family(marker)
    assert process.terminate() == -signal.SIGKILL
    pids.assert_gone(child, grandchild)
    for pipe in (process.stdin, process.stdout, process.stderr):
        assert pipe is not None
        pipe.close()


def test_pipes_mode_group_dies_when_its_parent_is_killed_outright(tmp_path: Path, pids: Pids) -> None:
    marker = tmp_path / "pids"
    parent_code = textwrap.dedent(f"""
        import os, sys, time
        from pathlib import Path
        from benchhand_core.jobs.process import SupervisedProcess
        process = SupervisedProcess([sys.executable, "-c", {FAMILY!r}, {str(marker)!r}],
                                    cwd=Path({str(tmp_path)!r}), env=os.environ, output=None)
        print(process.pid, flush=True)
        time.sleep(600)
    """)
    parent = subprocess.Popen(
        [sys.executable, "-c", parent_code], stdout=subprocess.PIPE, text=True, start_new_session=True
    )
    assert parent.stdout is not None
    try:
        supervisor = int(parent.stdout.readline())
        pids.known.append(supervisor)
        child, grandchild = pids.family(marker)
        os.killpg(parent.pid, signal.SIGKILL)
    finally:
        parent.wait()
        parent.stdout.close()
    pids.assert_gone(supervisor, child, grandchild)


def test_a_missing_program_raises_in_pipes_mode_too(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        spawn_piped(["benchhand-no-such-program"], tmp_path)


@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
def test_a_reader_that_fails_closes_the_pipe_so_the_writer_is_not_blocked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Review r2 of #274: if the bounded copy raises, the reader still closes the pipe's read end, so a worker
    writing to it gets a broken pipe instead of blocking on a full one."""
    from benchhand_core.jobs import supervisor

    def fails(source_fd: int, log_fd: int, max_bytes: int) -> None:
        raise MemoryError

    monkeypatch.setattr(supervisor, "_copy_bounded", fails)
    read_fd, write_fd = os.pipe()
    source = os.fdopen(read_fd, "rb")
    reader = threading.Thread(target=supervisor._copy_then_close, args=(source, 1, 10))
    reader.start()
    reader.join(5)
    assert not reader.is_alive()
    assert source.closed
    with pytest.raises(BrokenPipeError):
        for _ in range(64):
            os.write(write_fd, b"x" * 65536)
    os.close(write_fd)


def test_a_supervisor_that_never_reports_fails_the_start_within_the_deadline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-075: the start waits for the supervisor's report at most START_SECONDS, then stops it and raises."""
    from benchhand_core.jobs import process as process_module

    silent = tmp_path / "silent_supervisor.py"
    silent.write_text("import time\ntime.sleep(600)\n")
    monkeypatch.setattr(process_module, "SUPERVISOR_SCRIPT", silent)
    monkeypatch.setattr(process_module, "START_SECONDS", 0.5)
    started = time.monotonic()
    with pytest.raises(TimeoutError, match="reported nothing"):
        SupervisedProcess(python("pass"), cwd=tmp_path, env=os.environ, output=None)
    assert time.monotonic() - started < STARTUP_SECONDS


class _SupervisorStandIn:
    """Enough of a Popen for `kill()` and the start failure: running until signalled."""

    returncode: int | None = None

    def send_signal(self, _signal: int) -> None:
        self.returncode = -9

    def wait(self, timeout: float | None = None) -> int:  # noqa: ARG002 - the Popen signature
        self.returncode = -9
        return -9


def test_a_kill_during_the_start_read_never_lets_the_start_read_a_reused_descriptor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A `kill()` that `on_spawn` runs while the start waits may close the status fd. Between `select` and
    `read` the fd number is closed and reused by an unrelated pipe holding "started": the start must end in a
    defined failure and leave that pipe unread. (Without the lock the start read it and succeeded.)"""
    from benchhand_core.jobs import process as process_module

    real_select = select.select
    gap = threading.Event()  # the start is between select and read
    closed = threading.Event()  # the fd was closed and its number reused

    def select_then_wait(
        readers: list[int], writers: list[int], errors: list[int], timeout: float | None = None
    ) -> tuple[list[int], list[int], list[int]]:
        real_select(readers, writers, errors, 0)
        gap.set()
        closed.wait(0.05)  # a killer that is not held by the start closes within this
        return readers, [], []  # the supervisor's report: readable

    monkeypatch.setattr(
        process_module, "select", type("Select", (), {"select": staticmethod(select_then_wait)})
    )
    for _ in range(40):
        gap.clear()
        closed.clear()
        status_read, status_write = os.pipe()
        os.close(status_write)  # a report that ended: what the start reads when nothing else is
        process = object.__new__(SupervisedProcess)
        process.command = ("never-run",)
        process._popen = _SupervisorStandIn()  # type: ignore[assignment]  # noqa: SLF001
        process._status_fd = status_read  # noqa: SLF001
        process._status_buffer = b""  # noqa: SLF001
        process._status_lock = threading.Lock()  # noqa: SLF001
        other_read, other_write = os.pipe()
        os.write(other_write, b"started\n")

        def killer(
            fd: int = status_read, victim: SupervisedProcess = process, reuse: int = other_read
        ) -> None:
            gap.wait(5)
            victim.kill()
            os.dup2(reuse, fd)  # the number is reused by the unrelated pipe
            closed.set()

        thread = threading.Thread(target=killer)
        thread.start()
        with pytest.raises(OSError, match="ended with status"):
            process._await_start()  # noqa: SLF001
        thread.join(5)
        assert not thread.is_alive()
        assert select.select([status_read], [], [], 0)[0] == [status_read], "the reused descriptor was read"
        for fd in {status_read, other_read, other_write}:
            os.close(fd)


def test_a_kill_of_a_supervisor_that_stalls_signals_only_the_supervisor_and_its_anchor_ends_the_group(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The supervisor stops itself once the command runs, so it never acts on the kill. The owner signals the
    supervisor's pid alone: the group id is not its to signal, as the supervisor reaps the anchor that pins it before
    it joins its log writer. The anchor ends the group on its next poll, after the kill returned (the accepted gap)."""
    from benchhand_core.jobs import process as process_module

    wrapper, marker = tmp_path / "wrapper.py", tmp_path / "command.pid"
    wrapper.write_text(
        "import os, runpy, signal, sys\n"
        f"scope = runpy.run_path({str(process_module.SUPERVISOR_SCRIPT)!r}, run_name='under_test')\n"
        "globals_ = scope['supervise'].__globals__\n"
        "report = globals_['_report']\n"
        "def stalling(fd, line):\n"
        "    report(fd, line)\n"
        "    if line == 'started':\n"
        "        os.kill(os.getpid(), signal.SIGSTOP)\n"
        "globals_['_report'] = stalling\n"
        "args = sys.argv[1:]\n"
        "scope['supervise'](int(args[0]), float(args[1]), int(args[2]), scope['Start'](args[3], args[4:]))\n"
    )
    monkeypatch.setattr(process_module, "SUPERVISOR_SCRIPT", wrapper)
    monkeypatch.setattr(process_module, "STOP_MARGIN_SECONDS", 0.3)
    command = python(
        "import os, time\n"
        f"temporary = {str(marker)!r} + '.tmp'\n"
        "open(temporary, 'w').write(str(os.getpid()))\n"
        f"os.replace(temporary, {str(marker)!r})\n"  # the marker appears whole, or not at all
        "time.sleep(60)"
    )
    signalled: list[int] = []
    monkeypatch.setattr(os, "killpg", lambda group, sig: signalled.append(group))
    process = SupervisedProcess(command, cwd=tmp_path, env=os.environ, output=None)
    wait_until(marker.exists, STARTUP_SECONDS, what="marker.exists")
    pid = int(marker.read_text())
    try:
        assert process.kill() == -signal.SIGKILL
        assert signalled == [], "the owner signalled a process group"
        monkeypatch.undo()
        wait_until(lambda: not running(pid), STARTUP_SECONDS, what="the anchor left the group running")
    finally:
        with suppress(ProcessLookupError):
            os.kill(pid, signal.SIGKILL)
