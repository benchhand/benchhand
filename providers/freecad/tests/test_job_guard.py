# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The job watchdog on its own, with no runner (spec 015, FR-031, FR-043, FR-047, FR-051, FR-066; task T014).

Each test starts ``job_guard.py`` as the runner will: ``python -I job_guard.py <fd> <program> ...`` in a session of its
own, with the read end of a pipe passed in and the write end held here (or by a stand-in provider process the test
kills). The stand-in ``freecadcmd`` is a small Python program that records its pid and open descriptors in a folder.
"""

from __future__ import annotations

import ast
import os
import signal
import subprocess
import sys
import textwrap
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest
from benchhand_cad_app_freecad import job_guard
from clock_support import SteppedClock
from wait_support import wait_until

GUARD = Path(job_guard.__file__)
WAIT = 10.0
GONE_WITHIN = 5.0

STAND_IN = textwrap.dedent(
    """
    import os, signal, subprocess, sys, time

    mode, folder = os.environ["STAND_IN_MODE"], os.environ["STAND_IN_DIR"]

    def note(name, text):
        with open(os.path.join(folder, name + ".tmp"), "w") as handle:
            handle.write(text)
        os.rename(os.path.join(folder, name + ".tmp"), os.path.join(folder, name))

    def is_open(fd):
        try:
            os.fstat(fd)
        except OSError:
            return False
        return True

    note("pid", str(os.getpid()))
    note("fds", ",".join(str(fd) for fd in range(3, 256) if is_open(fd)))
    if mode in ("ignore-term", "hang"):
        def on_term(_number, _frame):
            note("term", "1")
        signal.signal(signal.SIGTERM, on_term)
    if mode == "hang":
        helper = subprocess.Popen(
            [sys.executable, "-c", "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(600)"]
        )
        note("helper", str(helper.pid))
    if mode in ("slow-helper", "exit-slow-helper"):
        helper = subprocess.Popen([sys.executable, "-c", os.environ["STAND_IN_HELPER"]])
        while not os.path.exists(os.path.join(folder, "helper-ready")):
            time.sleep(0.01)
        note("helper", str(helper.pid))
    note("ready", "1")
    if mode == "exit-slow-helper":
        sys.exit(0)
    while True:
        time.sleep(0.1)
    """
)
"""``plain`` dies of ``SIGTERM``. ``ignore-term`` records it and keeps running. ``hang`` also keeps a helper that
ignores ``SIGTERM`` and holds the stand-in's stdout and stderr pipes, as a FreeCAD stuck before ``job_main.py`` might.
``slow-helper`` dies of ``SIGTERM`` at once, and keeps a helper whose ``SIGTERM`` handler takes half a second to
finish, then notes ``helper-done``. ``exit-slow-helper`` starts that helper and then exits on its own."""

SLOW_HELPER = textwrap.dedent(
    """
    import os, signal, time

    folder = os.environ["STAND_IN_DIR"]

    def on_term(_number, _frame):
        time.sleep(0.5)  # a cleanup that takes a while, well inside the grace
        with open(os.path.join(folder, "helper-done"), "w") as handle:
            handle.write("1")
        os._exit(0)

    signal.signal(signal.SIGTERM, on_term)
    open(os.path.join(folder, "helper-ready"), "w").close()
    while True:
        time.sleep(0.1)
    """
)

PROVIDER = textwrap.dedent(
    """
    import os, subprocess, sys, time

    guard, program = sys.argv[1], sys.argv[2]
    read_fd, write_fd = os.pipe()
    child = subprocess.Popen(
        [sys.executable, "-I", guard, str(read_fd), sys.executable, program],
        pass_fds=(read_fd,), start_new_session=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    os.close(read_fd)
    print(child.pid, flush=True)
    time.sleep(600)
    """
)
"""A stand-in provider: it holds the pipe's write end and starts the watchdog, then waits to be killed."""


def is_alive(pid: int) -> bool:
    """Whether ``pid`` is a running process; a zombie that nobody has reaped yet isn't one."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    state = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True, check=False)
    return bool(state.stdout.strip()) and not state.stdout.strip().startswith("Z")


@dataclass
class Job:
    """One watchdog and the folder its stand-in writes to."""

    folder: Path
    guard_pid: int = 0
    process: subprocess.Popen[bytes] | None = None
    """The watchdog, when this test started it; ``None`` when a stand-in provider did."""
    write_fd: int | None = None
    pids: set[int] = field(default_factory=set)

    def note(self, name: str) -> str:
        return (self.folder / name).read_text()

    def wait_ready(self) -> None:
        wait_until((self.folder / "ready").exists, WAIT, what="the stand-in freecadcmd to be ready")
        self.pids |= {int(self.note(name)) for name in ("pid", "helper") if (self.folder / name).exists()}

    def close_writer(self) -> None:
        if self.write_fd is not None:
            os.close(self.write_fd)
            self.write_fd = None

    def survivors(self) -> list[int]:
        return [pid for pid in self.pids | {self.guard_pid} if pid > 0 and is_alive(pid)]

    def stop(self) -> None:
        """Ask the watchdog to stop, as the provider will, and wait for it to be reaped."""
        assert self.process is not None
        self.process.send_signal(signal.SIGTERM)
        self.process.wait(timeout=WAIT)

    def assert_group_gone(self) -> None:
        wait_until(
            lambda: not self.survivors(),
            GONE_WITHIN,
            what=f"every process of the job's group to end ({self.survivors()})",
        )


@pytest.fixture
def stand_in(tmp_path: Path) -> Path:
    script = tmp_path / "freecadcmd.py"
    script.write_text(STAND_IN)
    return script


@pytest.fixture
def jobs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[[str, str], Job]]:
    """Make jobs; at the end, kill every group a test left and close every descriptor it kept."""
    made: list[Job] = []

    def make(name: str, mode: str) -> Job:
        folder = tmp_path / name
        folder.mkdir()
        monkeypatch.setenv("STAND_IN_DIR", str(folder))
        monkeypatch.setenv("STAND_IN_MODE", mode)
        monkeypatch.setenv("STAND_IN_HELPER", SLOW_HELPER)
        job = Job(folder)
        made.append(job)
        return job

    yield make
    for job in made:
        job.close_writer()
        for pid in job.pids:
            _kill(os.kill, pid)
        _kill(os.killpg, job.guard_pid)
        if job.process is not None:
            job.process.wait()
            for stream in (job.process.stdout, job.process.stderr):
                if stream is not None:
                    stream.close()


def _kill(send: Callable[[int, int], None], pid: int) -> None:
    if pid <= 0:  # 0 or less names the caller's own process group: pytest itself
        return
    try:
        send(pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def start(job: Job, stand_in: Path) -> None:
    """Start the watchdog as the runner will: its own session, the read end passed in, the write end kept here."""
    read_fd, job.write_fd = os.pipe()
    job.process = subprocess.Popen(
        [sys.executable, "-I", str(GUARD), str(read_fd), sys.executable, str(stand_in)],
        pass_fds=(read_fd,),
        start_new_session=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    os.close(read_fd)
    job.guard_pid = job.process.pid
    job.wait_ready()


def start_under_a_provider(job: Job, stand_in: Path) -> subprocess.Popen[str]:
    """Start the watchdog from a separate provider process, which the test can then kill outright."""
    provider = subprocess.Popen(
        [sys.executable, "-c", PROVIDER, str(GUARD), str(stand_in)],
        stdout=subprocess.PIPE,
        text=True,
    )
    assert provider.stdout is not None
    job.guard_pid = int(provider.stdout.readline())
    job.wait_ready()
    return provider


def test_job_ends_when_the_provider_is_killed(jobs: Callable[[str, str], Job], stand_in: Path) -> None:
    job = jobs("killed", "plain")
    provider = start_under_a_provider(job, stand_in)
    assert job.survivors() != []

    provider.kill()
    provider.wait()

    job.assert_group_gone()


def test_job_ends_when_the_provider_dies_before_job_main(
    jobs: Callable[[str, str], Job], stand_in: Path
) -> None:
    """The stand-in hangs as a FreeCAD stuck before the script would, ignores TERM, and its helper holds the pipes."""
    job = jobs("hung", "hang")
    provider = start_under_a_provider(job, stand_in)
    assert len(job.pids) == 2

    provider.kill()
    provider.wait()

    job.assert_group_gone()


def test_guard_stop_request(jobs: Callable[[str, str], Job], stand_in: Path) -> None:
    """TERM first, the fixed grace for a job that ignores it, then KILL; the watchdog is reaped by its parent."""
    job = jobs("stop", "ignore-term")
    start(job, stand_in)
    assert job.process is not None

    job.stop()
    status = job.process.returncode

    assert job.note("term") == "1"
    assert status == -signal.SIGKILL
    job.assert_group_gone()


def test_guard_stop_request_ends_a_job_that_exits_on_term(
    jobs: Callable[[str, str], Job], stand_in: Path
) -> None:
    """The real watchdog ends a job that dies of TERM: the group is gone and the watchdog died of KILL. That it
    took the group-empty path, not the whole grace, is read on a stepped clock below."""
    job = jobs("stop-plain", "plain")
    start(job, stand_in)
    assert job.process is not None

    job.stop()

    assert job.process.returncode == -signal.SIGKILL
    job.assert_group_gone()


class _Group:
    """What `_end_group` sees of its world on a stepped clock: the signals it sends to the group, the child it waits
    for and the processes the group holds besides the watchdog. `helpers_until` is when the last helper ends (None:
    never), `child_exits_at` when the child does (None: never)."""

    def __init__(
        self,
        clock: SteppedClock,
        monkeypatch: pytest.MonkeyPatch,
        *,
        child_exits_at: float | None,
        helpers_until: float | None,
    ) -> None:
        self.clock = clock
        self.child_exits_at = child_exits_at
        self.helpers_until = helpers_until
        self.signals: list[tuple[float, str]] = []
        self.signals_at_each_wait: list[list[str]] = []
        fake_os = SimpleNamespace(getpgrp=lambda: 4242, killpg=self.killpg, getpid=os.getpid)
        monkeypatch.setattr(job_guard, "os", fake_os)  # a real killpg would end the test run
        monkeypatch.setattr(job_guard, "time", clock)
        monkeypatch.setattr(job_guard, "_others_in_group", self.others_in_group)

    def killpg(self, group: int, number: int) -> None:
        assert group == 4242
        self.signals.append((self.clock.now, signal.Signals(number).name))

    def others_in_group(self, group: int) -> bool:
        assert group == 4242
        return self.helpers_until is None or self.clock.now < self.helpers_until

    def wait(self, timeout: float) -> int:
        """The child's `wait`: it returns when the child exits within `timeout`, else the whole `timeout` passes."""
        self.signals_at_each_wait.append([name for _, name in self.signals])
        if self.child_exits_at is not None and self.child_exits_at <= self.clock.now + timeout:
            self.clock.now = max(self.clock.now, self.child_exits_at)
            return 0
        self.clock.now += timeout
        raise subprocess.TimeoutExpired("program", timeout)

    def end(self) -> float:
        """Run `_end_group`; when it began."""
        began = self.clock.now
        assert job_guard._end_group(cast("subprocess.Popen[bytes]", SimpleNamespace(wait=self.wait))) == 1
        return began

    def kill_after(self, began: float) -> float:
        kills = [at for at, name in self.signals if name == "SIGKILL"]
        assert [name for _, name in self.signals] == ["SIGTERM", "SIGKILL"]
        return kills[0] - began


def test_end_group_kills_at_once_when_the_job_exits_on_term_and_leaves_no_helper(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A job that dies of TERM, with nothing else in the group, is not given the grace: KILL follows while the grace
    still has its whole length to run."""
    group = _Group(SteppedClock(), monkeypatch, child_exits_at=0.0, helpers_until=0.0)

    began = group.end()

    assert group.kill_after(began) < job_guard.GRACE_SECONDS
    assert group.signals_at_each_wait == [["SIGTERM"]]  # TERM went first, the wait came after it


def test_end_group_gives_a_helper_of_an_exited_job_the_time_it_needs_and_no_more(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The job is gone on TERM, its helper needs 0.5 s: KILL is not sent before the helper ends, and not after the
    grace runs out for a group that is empty."""
    group = _Group(SteppedClock(), monkeypatch, child_exits_at=0.0, helpers_until=1000.0 + 0.5)

    began = group.end()

    assert 0.5 <= group.kill_after(began) < job_guard.GRACE_SECONDS


def test_end_group_holds_its_kill_for_the_whole_grace_while_a_job_ignores_term(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A job that never ends, with a helper that never ends either: at the point the watchdog waits for the job, TERM
    has been sent and KILL has not; KILL goes once the whole grace has passed, not before."""
    group = _Group(SteppedClock(), monkeypatch, child_exits_at=None, helpers_until=None)

    began = group.end()

    assert group.signals_at_each_wait == [["SIGTERM"]]
    assert group.kill_after(began) == job_guard.GRACE_SECONDS


def test_end_group_holds_its_kill_for_a_helper_that_outlasts_the_exited_job_until_the_grace_is_over(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The job exits on TERM and a helper ignores it: the helper is watched for the grace, and KILL comes when the
    grace is over, with no sooner end in view."""
    group = _Group(SteppedClock(), monkeypatch, child_exits_at=0.0, helpers_until=None)
    steps: list[list[str]] = []
    group.clock.on_wait = lambda _seconds: steps.append([name for _, name in group.signals])

    began = group.end()

    assert steps
    assert all(seen == ["SIGTERM"] for seen in steps)  # at every step of the wait, TERM sent and KILL not
    assert group.kill_after(began) >= job_guard.GRACE_SECONDS


def test_guard_stop_request_gives_a_helper_the_grace_after_its_parent_exits_on_term(
    jobs: Callable[[str, str], Job], stand_in: Path
) -> None:
    """FR-066: the stand-in dies of TERM at once, and its helper's TERM handler needs half a second: the group gets
    KILL only after the helper has finished, within the grace."""
    job = jobs("stop-helper", "slow-helper")
    start(job, stand_in)
    job.stop()

    assert job.note("helper-done") == "1"
    job.assert_group_gone()


def test_a_job_that_exits_on_its_own_gives_its_helper_the_grace(
    jobs: Callable[[str, str], Job], stand_in: Path
) -> None:
    """The natural-exit path of FR-066: the stand-in exits by itself, leaving a helper whose TERM handler needs half a
    second. The watchdog's TERM, grace and KILL let the helper finish, and the group is gone after."""
    job = jobs("exit-helper", "exit-slow-helper")
    start(job, stand_in)
    assert job.process is not None

    assert job.process.wait(timeout=WAIT) == -signal.SIGKILL
    assert job.note("helper-done") == "1"
    job.assert_group_gone()


def test_guard_start_failure(tmp_path: Path) -> None:
    read_fd, write_fd = os.pipe()
    missing = tmp_path / "no-such-freecadcmd"
    try:
        done = subprocess.run(
            [sys.executable, "-I", str(GUARD), str(read_fd), str(missing)],
            pass_fds=(read_fd,),
            start_new_session=True,
            capture_output=True,
            text=True,
            timeout=WAIT,
            check=False,
        )
    finally:
        os.close(read_fd)
        os.close(write_fd)

    assert done.returncode == 127
    assert f"cannot start {missing}" in done.stderr
    assert "No such file" in done.stderr


def test_pipe_write_end_not_inherited(jobs: Callable[[str, str], Job], stand_in: Path) -> None:
    """FreeCAD holds no descriptor above 2, and no copy of the write end keeps the pipe open past its owner."""
    job = jobs("fds", "plain")
    start(job, stand_in)
    assert job.process is not None

    assert job.note("fds") == ""

    job.close_writer()
    assert job.process.wait(timeout=GONE_WITHIN) == -signal.SIGKILL
    job.assert_group_gone()


def test_stopping_one_job_leaves_a_sibling_running(jobs: Callable[[str, str], Job], stand_in: Path) -> None:
    first = jobs("first", "plain")
    start(first, stand_in)
    sibling = jobs("sibling", "plain")
    start(sibling, stand_in)

    first.stop()

    first.assert_group_gone()
    assert len(sibling.survivors()) == 2


def forbidden_imports(source: str) -> list[str]:
    """The imports (and string names handed to an import function) that name FreeCAD or the in-FreeCAD job script."""
    forbidden = ("FreeCAD", "benchhand_cad_app_freecad.job_main")
    found = []
    for node in ast.walk(ast.parse(source)):
        names: list[str] = []
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [node.module or "", *[f"{node.module}.{alias.name}" for alias in node.names]]
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            names = [node.value]
        found += [
            name for name in names if any(name == bad or name.startswith(bad + ".") for bad in forbidden)
        ]
    return found


@pytest.mark.parametrize(
    ("source", "found"),
    [
        (
            "import FreeCAD\nimport FreeCAD as App\nimport benchhand_cad_app_freecad.job_main",
            ["FreeCAD", "FreeCAD", "benchhand_cad_app_freecad.job_main"],
        ),
        ("from FreeCAD import Base", ["FreeCAD", "FreeCAD.Base"]),
        (
            "from benchhand_cad_app_freecad import job_main\nfrom benchhand_cad_app_freecad.job_main import run",
            [
                "benchhand_cad_app_freecad.job_main",
                "benchhand_cad_app_freecad.job_main",
                "benchhand_cad_app_freecad.job_main.run",
            ],
        ),
        ("import importlib\nimportlib.import_module('FreeCAD')", ["FreeCAD"]),
    ],
)
def test_guard_import_check_catches_freecad_and_job_main(source: str, found: list[str]) -> None:
    assert forbidden_imports(source) == found


def test_guard_imports_neither_freecad_nor_job_main() -> None:
    assert forbidden_imports(GUARD.read_text()) == []


def guarded_exit(tmp_path: Path, environ: dict[str, str]) -> None:
    """Run the watchdog on a program that exits 3 on its own, in ``tmp_path``, and wait for the watchdog's end."""
    read_fd, write_fd = os.pipe()
    try:
        guard = subprocess.Popen(
            [sys.executable, "-I", str(GUARD), str(read_fd), sys.executable, "-c", "import sys; sys.exit(3)"],
            pass_fds=(read_fd,),
            start_new_session=True,
            cwd=tmp_path,
            env=environ,
        )
        os.close(read_fd)
        guard.wait(timeout=WAIT + job_guard.GRACE_SECONDS)
    finally:
        os.close(write_fd)


def test_a_program_that_exits_on_its_own_leaves_its_status_in_the_file_the_runner_names(
    tmp_path: Path,
) -> None:
    """The watchdog's own end is SIGKILL, so the status of a ``freecadcmd`` that exited by itself is written where
    ``EXIT_STATUS_VARIABLE`` says, whole, for the probe that needs a clean exit (PR #1816 review r1)."""
    target = tmp_path / "status"
    guarded_exit(tmp_path, {**os.environ, job_guard.EXIT_STATUS_VARIABLE: str(target)})

    assert target.read_text(encoding="ascii") == "3"
    assert sorted(path.name for path in tmp_path.iterdir()) == ["status"]  # no partial file is left


def test_with_no_file_named_the_watchdog_writes_nothing(tmp_path: Path) -> None:
    environ = {key: value for key, value in os.environ.items() if key != job_guard.EXIT_STATUS_VARIABLE}
    guarded_exit(tmp_path, environ)

    assert list(tmp_path.iterdir()) == []
