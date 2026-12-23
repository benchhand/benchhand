# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Every run of a tool is bounded in time and output, single-threaded, and leaves no process behind."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import textwrap
import time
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
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        open({str(pid_file)!r}, "w").write(str(child.pid))
        time.sleep(60)
        """,
    )
    with pytest.raises(ToolTimeout) as refused:
        _run(tmp_path, program, bounds=SHORT)
    assert refused.value.code == "fea.timeout"
    child = int(pid_file.read_text())
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and _alive(child):
        time.sleep(0.02)
    assert not _alive(child)


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    stat = Path(f"/proc/{pid}/stat")
    return not (stat.exists() and stat.read_text().split()[2] == "Z")


def test_a_run_that_writes_past_its_output_bound_is_ended_with_fea_solver_failed(tmp_path: Path) -> None:
    program = stand_in(
        tmp_path / "bin",
        "tool",
        "import sys, time\nsys.stdout.write('x' * 5000)\nsys.stdout.flush()\ntime.sleep(60)\n",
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
        import os, subprocess, sys, time
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        open({str(pid_file)!r}, "w").write(f"{{os.getpid()}} {{child.pid}}")
        time.sleep(60)
        """,
    )

    class Cancelled(Exception):
        pass

    def check() -> None:
        if pid_file.exists() and len(pid_file.read_text().split()) == 2:
            raise Cancelled

    with pytest.raises(Cancelled):
        run_tool([str(program)], cwd=tmp_path, environ={}, bounds=RunBounds(30, 1024), check=check)
    assert [_gone(int(pid)) for pid in pid_file.read_text().split()] == [True, True]


def _gone(pid: int, seconds: float = 5.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if not _alive(pid):
            return True
        time.sleep(0.02)
    return False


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
    try:
        deadline = time.monotonic() + 15
        while not pid_file.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        pids = [int(pid) for pid in pid_file.read_text().split()]
        assert all(_alive(pid) for pid in pids)
        provider.send_signal(signal.SIGKILL)
        provider.wait(timeout=10)
        assert [_gone(pid, seconds=10) for pid in pids] == [True, True]
    finally:
        provider.kill()
        provider.wait()
        for pid in locals().get("pids", []):
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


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
