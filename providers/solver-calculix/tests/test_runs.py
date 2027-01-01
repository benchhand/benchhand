# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Every run of a tool is bounded in time and output, single-threaded, and leaves no process behind."""

from __future__ import annotations

import contextlib
import json
import os
import signal
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
from benchhand_solver_calculix.runs import (
    SINGLE_THREAD,
    RunBounds,
    ToolNotStarted,
    ToolOutputOverflow,
    ToolTimeout,
    run_tool,
    single_thread_environment,
)
from conftest import stand_in
from wait_support import wait_until

PATIENCE = 60.0
"""How long a wait for a process to start or end may take before the test fails: a loaded host is slow, a hang is not."""
BOUNDS = RunBounds(timeout_s=30, max_output_bytes=1024)
SHORT = RunBounds(timeout_s=2.0, max_output_bytes=1024)
"""For a run that must pass its time bound, which its tool outlasts: a run that mustn't gets ``BOUNDS``, since a loaded host is slow to start."""


def _run(
    work: Path, program: Path, *args: str, bounds: RunBounds = BOUNDS, environ: dict[str, str] | None = None
):
    return run_tool([str(program), *args], cwd=work, environ=environ or {}, bounds=bounds)


def test_a_run_gives_its_exit_code_and_its_output_with_standard_error_after_it(tmp_path: Path) -> None:
    program = stand_in(
        tmp_path / "bin",
        "tool",
        "import sys\nprint('out', flush=True)\nprint('err', file=sys.stderr, flush=True)\nsys.exit(3)\n",
    )
    finished = _run(tmp_path, program)
    assert (finished.returncode, finished.output) == (3, b"out\nerr\n")


def test_a_run_past_its_time_bound_is_ended_with_fea_timeout_and_its_children_with_it(tmp_path: Path) -> None:
    pid_file = tmp_path / "child.pid"
    program = stand_in(
        tmp_path / "bin",
        "tool",
        f"""
        import subprocess, sys, time
        # A tool that outlasts its bound: the run must end it and its child, so both hang until they are ended.
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"])
        open({str(pid_file)!r}, "w").write(str(child.pid))
        time.sleep(600)
        """,
    )
    with pytest.raises(ToolTimeout) as refused:
        _run(tmp_path, program, bounds=SHORT)
    assert refused.value.code == "fea.timeout"
    child = int(pid_file.read_text())
    _wait_until_gone(child)
    assert not _alive(child)


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    try:
        state = Path(f"/proc/{pid}/stat").read_text().split()[2]
    except ProcessLookupError:
        return False  # reaped between the signal and the read
    except FileNotFoundError:
        # Reaped between the two as well, or a host with no /proc, where the signal is all there is to go on.
        return not Path("/proc/self/stat").exists()
    return state != "Z"


def test_a_run_that_writes_past_its_output_bound_is_ended_with_fea_solver_failed(tmp_path: Path) -> None:
    program = stand_in(
        tmp_path / "bin",
        "tool",
        # A tool that hangs after its flood: the output bound ends it, not its exit.
        "import sys, time\nsys.stdout.write('x' * 5000)\nsys.stdout.flush()\ntime.sleep(600)\n",
    )
    with pytest.raises(ToolOutputOverflow) as refused:
        _run(tmp_path, program, bounds=RunBounds(timeout_s=30, max_output_bytes=1024))
    assert refused.value.code == "fea.solver_failed"


def test_a_run_that_writes_past_its_bound_and_exits_at_once_is_refused_too(tmp_path: Path) -> None:
    program = stand_in(tmp_path / "bin", "tool", "import sys\nsys.stdout.write('x' * 5000)\n")
    with pytest.raises(ToolOutputOverflow):
        _run(tmp_path, program)


def test_a_program_that_can_not_be_started_is_fea_solver_failed(tmp_path: Path) -> None:
    missing = tmp_path / "no-such-tool"
    with pytest.raises(ToolNotStarted) as refused:
        _run(tmp_path, missing)
    assert refused.value.code == "fea.solver_failed"


def test_what_the_caller_raises_while_the_run_goes_on_ends_the_tool_and_its_children(tmp_path: Path) -> None:
    pid_file = tmp_path / "pids"
    program = stand_in(
        tmp_path / "bin",
        "tool",
        f"""
        # A tool that runs until the caller's check ends it and its child.
        import os, subprocess, sys, time
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"])
        open({str(pid_file)!r}, "w").write(f"{{os.getpid()}} {{child.pid}}")
        time.sleep(600)
        """,
    )

    class Cancelled(Exception):
        pass

    def check() -> None:
        if pid_file.exists() and len(pid_file.read_text().split()) == 2:
            raise Cancelled

    with pytest.raises(Cancelled):
        run_tool([str(program)], cwd=tmp_path, environ={}, bounds=RunBounds(30, 1024), check=check)
    pids = [int(pid) for pid in pid_file.read_text().split()]
    for pid in pids:
        _wait_until_gone(pid)
    assert not any(_alive(pid) for pid in pids)


def _wait_until_gone(pid: int) -> None:
    """Return once ``pid`` no longer runs. A process that is never ended fails the test at ``PATIENCE``, which is a
    hang guard: no bound on the time it takes is asserted."""
    wait_until(lambda: not _alive(pid), PATIENCE, what=f"process {pid} to end")


def _wait_for(path: Path, process: subprocess.Popen[bytes]) -> None:
    """Return once ``path`` is there, failing at once if ``process`` ends first."""
    wait_until(lambda: path.exists() or process.poll() is not None, PATIENCE, what=f"{path.name} to appear")
    assert path.exists(), "the provider ended before the tool started"


def test_a_tool_that_floods_its_output_is_stopped_after_the_bound_and_most_of_it_never_written(
    tmp_path: Path,
) -> None:
    written = tmp_path / "written"
    program = stand_in(
        tmp_path / "bin",
        "tool",
        f"""
        import os
        record = os.open({str(written)!r}, os.O_WRONLY | os.O_CREAT)
        total = 0
        while True:
            total += 65536
            os.pwrite(record, f"{{total:>20}}".encode(), 0)  # what is about to be written, before it is
            os.write(1, b"x" * 65536)
        """,
    )
    with pytest.raises(ToolOutputOverflow):
        _run(tmp_path, program, bounds=RunBounds(timeout_s=30, max_output_bytes=1024))
    assert int(written.read_text()) <= 1 << 20
    assert list(tmp_path.glob("tmp*")) == []


PROVIDER_THAT_STARTS_A_TOOL = """
import sys
from pathlib import Path
from benchhand_solver_calculix.runs import RunBounds, run_tool

run_tool([sys.argv[1]], cwd=Path(sys.argv[2]), environ={}, bounds=RunBounds(120, 1024))
"""


def test_a_tool_is_ended_when_the_provider_that_started_it_is_killed(tmp_path: Path) -> None:
    pid_file = tmp_path / "pids"
    program = stand_in(
        tmp_path / "bin",
        "tool",
        f"""
        # A tool that runs until its provider is killed and the watchdog ends it and its child.
        import os, subprocess, sys, time
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
        open({str(pid_file)!r} + ".tmp", "w").write(f"{{os.getpid()}} {{child.pid}}")
        os.rename({str(pid_file)!r} + ".tmp", {str(pid_file)!r})
        time.sleep(120)
        """,
    )
    provider = subprocess.Popen(  # noqa: S603 - this interpreter and a fixed script
        [sys.executable, "-c", textwrap.dedent(PROVIDER_THAT_STARTS_A_TOOL), str(program), str(tmp_path)]
    )
    pids: list[int] = []
    try:
        _wait_for(pid_file, provider)
        pids = [int(pid) for pid in pid_file.read_text().split()]
        assert all(_alive(pid) for pid in pids)
        provider.send_signal(signal.SIGKILL)
        provider.wait()
        for pid in pids:
            _wait_until_gone(pid)
        assert not any(_alive(pid) for pid in pids)
    finally:
        _clean_up(provider, pids)


def _clean_up(provider: subprocess.Popen[bytes], pids: list[int]) -> None:
    provider.kill()
    provider.wait()
    for pid in pids:
        with contextlib.suppress(ProcessLookupError):
            os.kill(pid, signal.SIGKILL)


def test_what_a_tool_started_is_ended_when_the_provider_is_killed_and_the_tool_then_exits(
    tmp_path: Path,
) -> None:
    """The watchdog looks for the provider after the tool has ended too: the tool's child would run on otherwise."""
    pid_file, go = tmp_path / "pids", tmp_path / "go"
    program = stand_in(
        tmp_path / "bin",
        "tool",
        f"""
        # The tool's child hangs until the watchdog ends it, which is what the test looks for.
        import os, subprocess, sys, time
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
        open({str(pid_file)!r} + ".tmp", "w").write(str(child.pid))
        os.rename({str(pid_file)!r} + ".tmp", {str(pid_file)!r})
        # The tool ends when the test says (`go`), after the provider is dead: a child process polls its own gate.
        while not os.path.exists({str(go)!r}):
            time.sleep(0.001)
        """,
    )
    provider = subprocess.Popen(  # noqa: S603 - this interpreter and a fixed script
        [sys.executable, "-c", textwrap.dedent(PROVIDER_THAT_STARTS_A_TOOL), str(program), str(tmp_path)]
    )
    pids: list[int] = []
    try:
        _wait_for(pid_file, provider)
        pids = [int(pid_file.read_text())]
        provider.send_signal(signal.SIGKILL)
        provider.wait()
        go.touch()
        _wait_until_gone(pids[0])
        assert not _alive(pids[0])
    finally:
        _clean_up(provider, pids)


PROVIDER_THAT_DIES_AS_IT_STARTS_A_TOOL = """
import os, sys
from pathlib import Path
from benchhand_solver_calculix import runs

started = runs.subprocess.Popen


def start_and_die(*args, **kwargs):
    watchdog = started(*args, **kwargs)
    Path(sys.argv[3]).write_text(str(watchdog.pid))
    os._exit(0)


runs.subprocess.Popen = start_and_die
runs.run_tool([sys.argv[1]], cwd=Path(sys.argv[2]), environ={}, bounds=runs.RunBounds(120, 1024))
"""


def test_a_watchdog_whose_provider_is_gone_before_it_looks_ends_its_session(tmp_path: Path) -> None:
    """The provider dies as soon as it has started the watchdog, before the watchdog can ask who its parent is: the
    watchdog knows the provider's id from its arguments, so it sees the provider as gone."""
    pid_file, watchdog_file = tmp_path / "pids", tmp_path / "watchdog.pid"
    program = stand_in(
        tmp_path / "bin",
        "tool",
        f"""
        # A tool that runs until the watchdog ends its session: the provider dies before the watchdog looks.
        import os, subprocess, sys, time
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"])
        open({str(pid_file)!r} + ".tmp", "w").write(f"{{os.getpid()}} {{child.pid}}")
        os.rename({str(pid_file)!r} + ".tmp", {str(pid_file)!r})
        time.sleep(600)
        """,
    )
    script = textwrap.dedent(PROVIDER_THAT_DIES_AS_IT_STARTS_A_TOOL)
    provider = subprocess.run(  # noqa: S603 - this interpreter and a fixed script
        [sys.executable, "-c", script, str(program), str(tmp_path), str(watchdog_file)], check=False
    )
    assert provider.returncode == 0
    watchdog = int(watchdog_file.read_text())
    _wait_until_gone(watchdog)
    started = [int(pid) for pid in pid_file.read_text().split()] if pid_file.exists() else []
    try:
        assert not any(_alive(pid) for pid in started)
    finally:
        for pid in started:
            with contextlib.suppress(ProcessLookupError):
                os.kill(pid, signal.SIGKILL)


def test_the_program_sees_exactly_the_environment_it_is_given_with_one_thread(tmp_path: Path) -> None:
    program = stand_in(
        tmp_path / "bin", "tool", "import json, os\nprint(json.dumps(dict(os.environ), sort_keys=True))\n"
    )
    finished = _run(tmp_path, program, environ=single_thread_environment({"LANG": "C"}))
    seen = json.loads(finished.output)
    assert {name: value for name, value in seen.items() if name not in {"PWD", "LC_CTYPE"}} == {
        "LANG": "C",
        **SINGLE_THREAD,
    }
