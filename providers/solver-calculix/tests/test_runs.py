# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Every run of a tool is bounded in time and output, single-threaded, and leaves no process behind."""

from __future__ import annotations

import json
import os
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

BOUNDS = RunBounds(timeout_s=0.3, max_output_bytes=1024)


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
        _run(tmp_path, program)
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


def test_what_the_caller_raises_while_the_run_goes_on_ends_it(tmp_path: Path) -> None:
    program = stand_in(tmp_path / "bin", "tool", "import time\ntime.sleep(60)\n")

    class Cancelled(Exception):
        pass

    def check() -> None:
        raise Cancelled

    with pytest.raises(Cancelled):
        run_tool([str(program)], cwd=tmp_path, environ={}, bounds=RunBounds(30, 1024), check=check)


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
