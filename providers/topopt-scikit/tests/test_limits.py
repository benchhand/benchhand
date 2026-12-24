# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The run's bounds that a request on the committed fixture can't reach: the density filter's pair limit, the
process's memory limit, the check that a solve is in equilibrium and the volume a published field may keep. In
process, with the limit or the solve's answer changed, since a request that reached them would need a mesh far
larger than the fixture or supports the group checks refuse first."""

from __future__ import annotations

import os
import subprocess
import sys
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
from benchhand_provider import HookResultBase, ProtocolError
from benchhand_topopt_scikit import memory, provider, run, solve
from benchhand_topopt_scikit.groups import cases_of, kept_elements, problem_of, read_group_map
from benchhand_topopt_scikit.mesh import read_mesh
from conftest import GROUP_MAP, MESH, cantilever_input

THREAD_POOLS = ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMBA_NUM_THREADS")


def _problem(**changes: object) -> run.Problem:
    mesh, digest = read_mesh(str(MESH))
    groups = read_group_map(str(GROUP_MAP), mesh, digest)
    request = cantilever_input(**changes)
    return problem_of(request, mesh, cases_of(request, groups, mesh), kept_elements(request, groups))


def test_the_neighbour_pairs_are_the_entries_a_brute_force_count_gives() -> None:
    centers = np.random.default_rng(7).uniform(0.0, 50.0, size=(400, 3))
    distances = np.linalg.norm(centers[:, None] - centers[None], axis=2)

    assert run.neighbour_pairs(centers, 8.0) == int((distances <= 8.0).sum())


def test_a_filter_radius_past_the_pair_limit_is_refused_before_its_matrix_is_built(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A radius that spans the mesh pairs every design element with every other: the square of their count."""
    monkeypatch.setattr(run, "MAX_FILTER_PAIRS", 1_000_000)

    def built(*_: object, **__: object) -> None:
        raise AssertionError("the filter's matrix was built")

    monkeypatch.setattr(run, "build_filter_matrix", built)

    with pytest.raises(run.TooLarge) as refused:
        run.Model(_problem(filterRadiusMm=1000.0))

    design = len(run.task_of(_problem()).design_elements)
    assert str(refused.value) == (
        f"a filterRadiusMm of 1000 gives the density filter {design**2} neighbour pairs, over the limit of 1000000: "
        "use a smaller radius or a coarser mesh"
    )


IDLE: Any = SimpleNamespace(raise_if_cancelled=lambda: None, progress=lambda **_: None)
"""A request's context that is never cancelled and drops its progress."""
ONE_ITERATION: Any = SimpleNamespace(max_iterations=1)
"""All of a problem that the hook's mapping of a run's end reads."""


def test_a_filter_over_its_pair_limit_is_invalid_params(monkeypatch: pytest.MonkeyPatch) -> None:
    def optimise(*_: object) -> None:
        raise run.TooLarge("over the limit")

    monkeypatch.setattr(solve, "optimise", optimise)

    with pytest.raises(ProtocolError) as refused:
        provider._optimised(ONE_ITERATION, IDLE)  # noqa: SLF001 - the hook's own mapping

    assert (refused.value.code, refused.value.message) == ("invalid-params", "over the limit")


def _python(code: str) -> subprocess.CompletedProcess[str]:
    """``code`` run by this interpreter with each thread pool at one thread, as ``__main__`` sets them."""
    env = {**os.environ, **dict.fromkeys(THREAD_POOLS, "1")}
    return subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=False, timeout=60, env=env
    )


def test_the_process_memory_limit_turns_an_allocation_past_it_into_a_memory_error() -> None:
    code = (
        "from benchhand_topopt_scikit.memory import limit_memory\n"
        "limit_memory(512 * 1024**2)\n"
        "import numpy\n"
        "try:\n"
        "    numpy.ones(1024**3 // 8)\n"
        "except MemoryError:\n"
        "    print('MemoryError')\n"
    )
    done = _python(code)

    assert (done.returncode, done.stdout.strip()) == (0, "MemoryError"), done.stderr


def test_a_lower_memory_limit_already_set_is_kept() -> None:
    code = (
        "import resource\n"
        "from benchhand_topopt_scikit.memory import limit_memory\n"
        "resource.setrlimit(resource.RLIMIT_DATA, (2**30, resource.RLIM_INFINITY))\n"
        "limit_memory()\n"
        "print(resource.getrlimit(resource.RLIMIT_DATA)[0])\n"
    )
    done = _python(code)

    assert done.stdout.strip() == str(2**30), done.stderr


@pytest.mark.parametrize(("platform", "starts"), [("darwin", True), ("linux", False)])
def test_a_data_limit_the_system_refuses_stops_the_provider_only_where_the_limit_is_enforced(
    monkeypatch: pytest.MonkeyPatch, platform: str, starts: bool
) -> None:
    """macOS refuses some ``RLIMIT_DATA`` values with a ``ValueError`` and enforces none (the module's
    docstring), which stopped the provider at start on the qualification's macOS leg."""

    def refused(which: int, limits: tuple[int, int]) -> None:
        raise ValueError("current limit exceeds maximum limit")

    monkeypatch.setattr(memory.resource, "setrlimit", refused)
    monkeypatch.setattr(memory.sys, "platform", platform)

    if starts:
        memory.limit_memory()
    else:
        with pytest.raises(ValueError, match="maximum limit"):
            memory.limit_memory()


def test_displacements_out_of_equilibrium_are_unsolvable_even_at_a_finite_compliance(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A singular solve can return finite numbers: the residual of the stiffness times them says they mean
    nothing."""
    model = run.Model(_problem())

    def garbage(field: np.ndarray, penalty: float, displacements: np.ndarray) -> np.ndarray:
        displacements[:] = 1.0
        return np.array([123.0])

    monkeypatch.setattr(model.fem, "objectives_multi_load", garbage)

    with pytest.raises(run.Unsolvable) as refused:
        model.compliance(np.ones(len(model.volumes)))

    assert "aren't in equilibrium" in str(refused.value)


def test_an_unsolvable_run_is_topopt_no_support_with_no_figures(monkeypatch: pytest.MonkeyPatch) -> None:
    def optimise(*_: object) -> None:
        raise run.Unsolvable("the solve isn't in equilibrium")

    monkeypatch.setattr(solve, "optimise", optimise)

    result = provider._optimised(ONE_ITERATION, IDLE)  # noqa: SLF001 - the hook's own mapping

    assert isinstance(result, HookResultBase)
    assert result.output == {"converged": False, "code": "topopt.no_support", "libraryVersion": "0.3.15"}
    assert result.artifacts == []


def test_the_starting_design_projects_to_the_design_share() -> None:
    model = run.Model(_problem(volumeFraction=0.8))
    share = model.design_fraction(0.8)
    rho = np.ones(len(model.volumes))
    rho[model.design] = run.unprojected(share)

    assert model.achieved(model.field(rho)) == pytest.approx(0.8, abs=1e-9)


def test_a_field_over_the_volume_fraction_is_never_published(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(run.Model, "updated", lambda self, rho, gradient, share: np.ones_like(rho))

    with pytest.raises(run.OverBudget) as refused:
        run.optimise(_problem(maxIterations=2), lambda _: None)

    assert str(refused.value).startswith("the run's field keeps ")
