# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The memory limit's estimate and watchdog (``memory.py``, ``solve.py``): the estimate refuses a mesh over the
limit before the run starts, and the watchdog kills a run's child past the limit, with the one finding of
``provider.out_of_memory``. In process, with the limit lowered: no mesh within the caps of ``mesh.py`` reaches the
real one, which is the point of the caps."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from benchhand_provider import HookParamsBase, ProtocolError
from benchhand_topopt_scikit import memory, provider, solve
from benchhand_topopt_scikit.groups import cases_of, kept_elements, problem_of, read_group_map
from benchhand_topopt_scikit.mesh import MAX_ELEMENTS, MAX_NODES, read_mesh
from benchhand_topopt_scikit.outcomes import OutOfMemory, Unsolvable
from conftest import GROUP_MAP, MESH, cantilever_input

IDLE: Any = SimpleNamespace(raise_if_cancelled=lambda: None, progress=lambda **_: None)
"""A request's context that is never cancelled and drops its progress."""
ONE_ITERATION: Any = SimpleNamespace(max_iterations=1)
"""All of a problem that the hook's mapping of a run's end reads."""
MiB = 1024**2


def _problem(**changes: object) -> Any:
    mesh, digest = read_mesh(str(MESH))
    groups = read_group_map(str(GROUP_MAP), mesh, digest)
    request = cantilever_input(**changes)
    return problem_of(request, mesh, cases_of(request, groups, mesh), kept_elements(request, groups))


def _cantilever_estimate() -> int:
    mesh, _ = read_mesh(str(MESH))
    return memory.estimated_peak_bytes(len(mesh.element_ids), len(mesh.node_ids))


class Started(Exception):  # noqa: N818 - a marker, not a failure
    """The run would have started."""


def _density(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, limit: int) -> None:
    """The hook on the cantilever with the memory limit at ``limit``, its run replaced by :class:`Started`."""

    def started(*_: object, **__: object) -> None:
        raise Started

    monkeypatch.setattr(provider, "MEMORY_LIMIT_BYTES", limit)
    monkeypatch.setattr(solve, "optimise", started)
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    params = HookParamsBase.model_validate(
        {
            "projectRoot": str(tmp_path),
            "outDir": str(out_dir),
            "input": cantilever_input(field=str(out_dir / "density.vtu")),
        }
    )
    provider.density(params, IDLE)


def test_a_mesh_one_byte_over_the_estimate_is_refused_before_the_run_starts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    estimate = _cantilever_estimate()

    with pytest.raises(ProtocolError) as refused:
        _density(tmp_path, monkeypatch, estimate - 1)

    assert (refused.value.code, refused.value.message, refused.value.fix) == (
        "input-unsupported",
        provider.OUT_OF_MEMORY,
        provider.OUT_OF_MEMORY_FIX,
    )
    assert refused.value.detail == {"memoryLimitBytes": estimate - 1, "estimatedBytes": estimate}


def test_a_mesh_whose_estimate_is_the_limit_runs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(Started):
        _density(tmp_path, monkeypatch, _cantilever_estimate())


def test_every_mesh_within_the_caps_is_estimated_under_the_limit() -> None:
    """The caps of ``mesh.py`` and the limit agree: a valid mesh is refused by a cap, with its reason, before the
    estimate."""
    assert memory.estimated_peak_bytes(MAX_ELEMENTS, MAX_NODES) <= memory.MEMORY_LIMIT_BYTES


def test_the_estimate_holds_the_measured_peak_of_a_cube_of_100000_elements() -> None:
    """A 30 x 30 x 18 block of 5 mm cubes, each six tetrahedra: 97,200 elements and 18,259 nodes, measured at a peak
    of 2,693 MiB with a filter radius of 7.5 mm."""
    assert memory.estimated_peak_bytes(97_200, 18_259) >= 2693 * MiB


ALLOCATE = (
    "import sys, time\n"
    "block = bytearray({size})\n"
    "for at in range(0, len(block), 4096):\n"
    "    block[at] = 1\n"
    "time.sleep(120)\n"
)
"""A stand-in for the run's child: it touches ``size`` bytes, so they are resident, and waits, never answering."""

READERS = [
    pytest.param(True, id="/proc"),
    pytest.param(
        False, id="ps", marks=pytest.mark.skipif(shutil.which("ps") is None, reason="this system has no ps")
    ),
]


def _recording(monkeypatch: pytest.MonkeyPatch) -> list[subprocess.Popen[Any]]:
    """The processes started while it is in place, as they are started: the run's child first, then any ``ps``
    the watchdog runs."""
    started: list[subprocess.Popen[Any]] = []
    real = subprocess.Popen

    def popen(*args: Any, **kwargs: Any) -> subprocess.Popen[Any]:
        started.append(real(*args, **kwargs))
        return started[-1]

    monkeypatch.setattr(solve.subprocess, "Popen", popen)
    return started


@pytest.mark.parametrize("proc", READERS)
def test_the_watchdog_kills_a_child_past_the_limit_and_gives_the_memory_finding(
    monkeypatch: pytest.MonkeyPatch, proc: bool
) -> None:
    """The stand-in takes 256 MiB against a limit of 128 MiB, read from ``/proc`` as on Linux or from ``ps`` as on
    macOS. It never reads the problem, so the hand-over must not hold the watchdog up either."""
    if proc and not Path("/proc/self/statm").exists():
        pytest.skip("this system has no /proc")
    monkeypatch.setattr(memory, "PROC", proc)
    started = _recording(monkeypatch)
    command = (sys.executable, "-c", ALLOCATE.format(size=256 * MiB))

    with pytest.raises(OutOfMemory) as stopped:
        solve.optimise(_problem(), lambda _: None, lambda: None, limit=128 * MiB, command=command)

    assert stopped.value.detail["memoryLimitBytes"] == 128 * MiB
    assert stopped.value.detail["residentBytes"] > 128 * MiB
    assert started[0].returncode == -9


def test_a_stop_by_the_watchdog_is_the_hook_memory_finding(monkeypatch: pytest.MonkeyPatch) -> None:
    detail = {"memoryLimitBytes": 128 * MiB, "residentBytes": 200 * MiB}

    def optimise(*_: object) -> None:
        raise OutOfMemory(detail)

    monkeypatch.setattr(solve, "optimise", optimise)

    with pytest.raises(ProtocolError) as refused:
        provider._optimised(ONE_ITERATION, IDLE)  # noqa: SLF001 - the hook's own mapping

    assert (refused.value.code, refused.value.message, refused.value.fix, refused.value.detail) == (
        "input-unsupported",
        provider.OUT_OF_MEMORY,
        provider.OUT_OF_MEMORY_FIX,
        detail,
    )


def _child_with(statement: str) -> tuple[str, ...]:
    """The real child, with ``run.optimise`` replaced by ``statement``'s function of the problem. The process is
    prepared before ``run`` loads numpy, as the child's own start does."""
    return (
        sys.executable,
        "-c",
        "from benchhand_topopt_scikit import startup\nstartup.prepare()\n"
        f"from benchhand_topopt_scikit import child, run\nrun.optimise = {statement}\nchild.main()\n",
    )


def test_an_allocation_the_child_process_limit_refuses_is_the_memory_finding() -> None:
    command = _child_with("lambda problem, report: bytearray(2**62)")

    with pytest.raises(OutOfMemory) as stopped:
        solve.optimise(_problem(), lambda _: None, lambda: None, command=command)

    assert stopped.value.detail == {"memoryLimitBytes": memory.MEMORY_LIMIT_BYTES}


def test_a_reason_the_child_gives_is_raised_as_its_own_kind() -> None:
    command = _child_with("lambda problem, report: (_ for _ in ()).throw(run.Unsolvable('no equilibrium'))")

    with pytest.raises(Unsolvable, match="^no equilibrium$"):
        solve.optimise(_problem(), lambda _: None, lambda: None, command=command)


def test_a_child_that_ends_without_its_answer_is_a_child_failure() -> None:
    command = (sys.executable, "-c", "import sys; sys.exit(3)")

    with pytest.raises(solve.ChildFailed, match="^the run's process ended with status 3 before it answered$"):
        solve.optimise(_problem(), lambda _: None, lambda: None, command=command)


class Cancelled(Exception):  # noqa: N818 - what the request's context raises, whatever it is
    """The request was cancelled."""


def test_a_cancelled_run_kills_its_child(monkeypatch: pytest.MonkeyPatch) -> None:
    """The real run of the cantilever, cancelled once it reports its first iteration."""
    started = _recording(monkeypatch)
    reported: list[int] = []

    def poll() -> None:
        if reported:
            raise Cancelled

    with pytest.raises(Cancelled):
        solve.optimise(_problem(maxIterations=200), reported.append, poll)

    assert reported[0] == 1
    assert started[0].returncode == -9


def test_an_unreadable_memory_while_the_child_runs_stops_the_run(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(solve, "resident_bytes", lambda _: None)
    command = (sys.executable, "-c", "import time; time.sleep(120)")

    with pytest.raises(solve.ChildFailed, match="^the run's memory can't be read"):
        solve.optimise(_problem(), lambda _: None, lambda: None, command=command)
