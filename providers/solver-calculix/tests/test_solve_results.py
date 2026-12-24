# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``solver/solve`` reads back only results of its own deck (design-v8.7 §6 Static analysis; M3.16).

Each case starts from the pair of files the stand-in ccx (``ccx_stand_in.py``) writes for the deck of ``BEAM``'s
request, in a ccx 2.23 run's records and columns, changes one thing in it, and has the stand-in write that pair
instead. A pair cut short, of another step, increment, time, mesh, material or deck, with a node twice, one the deck
lacks, a value that isn't finite, or past its cap for the deck, or with a block of a later increment, even one the
provider doesn't use, is ``fea.solver_failed`` with no output; the pair
as written is solved.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import ccx_stand_in as fake
import pytest
from benchhand_provider.conformance.cases import Kit
from benchhand_solver_calculix.solving import prepare
from solve_cases import RESULTS, call_solve, ccx_stand_in, solve_input, solves


def _pair(folder: Path, e_mpa: float = 2000) -> tuple[str, str]:
    """The ``.frd`` and ``.dat`` texts the stand-in writes for the deck of ``BEAM``'s request with ``e_mpa``."""
    folder.mkdir()
    problem = prepare(solve_input(folder, material={"eMpa": e_mpa, "nu": 0.35}))
    return fake.results(problem.text, RESULTS)


def _lines(text: str) -> list[str]:
    return text.split("\n")


def _block(lines: list[str], name: str) -> tuple[int, int]:
    """The index of the ``1PSTEP`` record of the block ``name`` and of its closing ``-3``."""
    head = next(i for i, line in enumerate(lines) if line.startswith(f" -4  {name} "))
    end = next(i for i in range(head, len(lines)) if lines[i] == " -3")
    return head - 2, end


def _frd(change: Callable[[list[str]], None]) -> Callable[[str, str], tuple[str, str]]:
    def changed(frd: str, dat: str) -> tuple[str, str]:
        lines = _lines(frd)
        change(lines)
        return "\n".join(lines), dat

    return changed


def _cut_after_the_last_stress_row(lines: list[str]) -> None:
    _, end = _block(lines, "STRESS")
    del lines[end:]


def _stress_increment(lines: list[str]) -> None:
    start, _ = _block(lines, "STRESS")
    lines[start] = f"    1PSTEP{2:>25}{2:>12}{1:>12}"


def _stress_step(lines: list[str]) -> None:
    start, _ = _block(lines, "STRESS")
    lines[start] = f"    1PSTEP{2:>25}{1:>12}{2:>12}"
    lines[start + 1] = (
        lines[start + 1].replace("  101 ", "  102 ").removesuffix("    1           1") + "    2           1"
    )


def _a_later_error_block(lines: list[str]) -> None:
    """The review's case: the trailing ``ERROR`` block, its rows as they are, of increment 2 at time 2 in step 1."""
    start, _ = _block(lines, "ERROR")
    lines[start] = f"    1PSTEP{3:>25}{2:>12}{1:>12}"
    lines[start + 1] = lines[start + 1].replace(" 1.000000000 ", " 2.000000000 ")


def _nan_at_the_last_node(lines: list[str]) -> None:
    _, end = _block(lines, "STRESS")
    lines[end - 1] = lines[end - 1][:13] + f"{'NaN':>12}" * 6


def _a_node_twice(lines: list[str]) -> None:
    start, _ = _block(lines, "DISP")
    row = start + 7
    lines.insert(row + 1, lines[row])


def _an_extra_node(lines: list[str]) -> None:
    _, end = _block(lines, "STRESS")
    lines.insert(end, f" -1{99:>10}" + f"{1.0:12.5E}" + f"{0.0:12.5E}" * 5)


def _another_mesh(lines: list[str]) -> None:
    row = next(i for i, line in enumerate(lines) if line.startswith(" -1         7 "))
    lines[row] = f" -1{7:>10}{50.5:12.5E}{0.0:12.5E}{0.0:12.5E}"


def _past_its_cap(lines: list[str]) -> None:
    _, end = _block(lines, "ERROR")
    lines[end:end] = [f" -1{7:>10}{0.0:12.5E}"] * 4000


def _dat_time(frd: str, dat: str) -> tuple[str, str]:
    return frd, dat.replace("and time  0.1000000E+01", "and time  0.5000000E+00")


ONE_INCREMENT = (
    "ccx's .frd file doesn't give every result block of one increment at the end of the deck's one step"
)


@pytest.mark.parametrize(
    ("change", "why"),
    [
        (_frd(_cut_after_the_last_stress_row), "ccx's .frd file ends inside its STRESS block"),
        (_frd(_stress_increment), ONE_INCREMENT),
        (_frd(_stress_step), ONE_INCREMENT),
        (_frd(_a_later_error_block), ONE_INCREMENT),
        (_dat_time, "ccx's .dat file prints a total at another time than the .frd file's"),
        (_frd(_nan_at_the_last_node), "ccx's .frd file gives a value that isn't a finite number"),
        (
            _frd(_a_node_twice),
            "ccx's .frd file gives the DISP of node 1, which the deck lacks or it gave before",
        ),
        (
            _frd(_an_extra_node),
            "ccx's .frd file gives the STRESS of node 99, which the deck lacks or it gave before",
        ),
        (_frd(_another_mesh), "ccx's .frd file gives node 7 at another place than the deck's mesh does"),
        (_frd(_past_its_cap), "ccx's .frd file is over the limit of 70144 bytes"),
    ],
    ids=[
        "cut-after-the-last-stress-row",
        "stress-of-another-increment",
        "stress-of-another-step",
        "a-later-error-block",
        "totals-at-another-time",
        "nan-at-the-last-node",
        "a-node-twice",
        "a-node-the-deck-lacks",
        "another-mesh",
        "past-its-cap",
    ],
)
def test_results_that_aren_t_this_deck_s_last_increment_are_fea_solver_failed_with_no_output(
    setup: tuple[Kit, Path, Path], change: Callable[[str, str], tuple[str, str]], why: str
) -> None:
    kit, work, path = setup
    log, _ = ccx_stand_in(path, replay=list(change(*_pair(work / "pair"))))
    result = call_solve(kit, work)["result"]
    assert solves(log) == [["-i", "job"]]
    assert result["coverage"] == {
        "status": "unknown",
        "reason": f"fea.solver_failed: ccx wrote no results the provider can read: {why}",
    }
    assert result.get("output") is None


def test_results_of_the_same_mesh_and_loads_solved_with_twice_the_modulus_are_fea_solver_failed(
    setup: tuple[Kit, Path, Path],
) -> None:
    kit, work, path = setup
    ccx_stand_in(path, replay=list(_pair(work / "pair", e_mpa=4000)))
    result = call_solve(kit, work)["result"]
    assert result["coverage"]["reason"] == (
        "fea.solver_failed: ccx wrote no results the provider can read: ccx's .frd file is not of this deck: its "
        "material is not the deck's"
    )
    assert result.get("output") is None


def test_the_pair_ccx_writes_for_the_deck_is_read_back(setup: tuple[Kit, Path, Path]) -> None:
    kit, work, path = setup
    ccx_stand_in(path, replay=list(_pair(work / "pair")))
    output = call_solve(kit, work)["result"]["output"]
    assert output["maxDisplacementMm"] == 2.0
    assert output["maxVonMisesMpa"] == 4.0


def test_results_without_the_stress_block_are_fea_solver_failed(setup: tuple[Kit, Path, Path]) -> None:
    kit, work, path = setup
    ccx_stand_in(path, omit=["STRESS"])
    result = call_solve(kit, work)["result"]
    assert result["coverage"]["reason"] == (
        "fea.solver_failed: ccx wrote no results the provider can read: ccx's .frd file has no STRESS block"
    )
    assert result.get("output") is None
