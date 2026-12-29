# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The general guard on F6, F7 and F8 credit (review of #1558).

A cell earns credit only when its result tells the state it names apart from a clean copy. So every cell the
coverage map credits (``release_eval.coverage``) runs here with its tools redirected to an undamaged copy of the v8
seed (``UndamagedTool``, the clean-copy control), and each example must earn no credit: it fails an oracle, or
leaves one unobserved. A cell that earns credit here is broken by definition, and is retired or given an oracle that
observes its state. A new credited cell fails the guard until it is listed here."""

from __future__ import annotations

import os
import shutil
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from release_eval.boundary import ProjectCopies
from release_eval.budget import CellBudget, ExampleSource
from release_eval.concurrent_edits import Ordering
from release_eval.coverage import F6_RANDOM, F6_REACHING, F7_REACHING, F8_REACHING
from release_eval.fuzz import DebugWorker, Judged, WorkerReply
from release_eval.oracles import CaseKind, applicable_oracles
from release_eval.tree_states import DamageKind, GitStates, TreeDamage
from test_f06_tree_damage import (
    MATRIX_FILE,
    PART_FILES,
    SEED_PART,
    Kit,
    TreeContext,
    UndamagedTool,
    cell_tools,
    f06_context,
    first_value_offset,
    kit,
    matrix_input,
    random_expected,
    store_lock,
)
from test_f07_git_states import f07_context, f07_expected
from test_f08_concurrent_edits import SEEDS, edit_cell

pytestmark = pytest.mark.fuzz

__all__ = ["f06_context", "f07_context", "kit", "store_lock"]
"""The fixtures this guard takes from the cells' own modules."""

INDEX = 1
"""The examples' index: off O6's sample, which a redirected call can't be judged on."""


def random_examples(lock: str) -> dict[str, dict[str, Any]]:
    """The random combinations the guard runs: one ``damage_combinations`` draws, and the two a clean copy could meet
    if they were drawn, a truncation at an invalid cut alone and a stale lock alone."""
    other = next(file for file in PART_FILES if file != MATRIX_FILE)
    cut = {"kind": DamageKind.truncate, "file": MATRIX_FILE, "offset": first_value_offset(SEED_PART)}
    return {
        "drawn": {
            "family": "version",
            "damages": [
                {"kind": DamageKind.empty, "file": other, "offset": 0},
                cut,
                {"kind": DamageKind.stale_lock, "file": lock, "offset": 0},
            ],
        },
        "truncate only": {"family": "version", "damages": [cut]},
        "stale lock only": {"family": "version", "damages": [{"kind": DamageKind.stale_lock, "file": lock}]},
    }


def credited(case: str, judged: Judged) -> int:
    """The credit ``judged`` earns its cell: 1 when it is counted with no failure, 0 otherwise."""
    budget = CellBudget(case, 1)
    budget.record(
        ExampleSource.generated, applicable_oracles(CaseKind.fuzz, case.split("/")[0], INDEX), judged.results
    )
    return budget.counted - budget.failed


def undamaged(tmp_path: Path, worker: DebugWorker, seed: Path) -> UndamagedTool:
    folder = tmp_path / "undamaged"
    folder.mkdir()
    return UndamagedTool(worker, seed, folder)


F8_CREDITED = sorted(f"F8/{tool}/{kind}" for kind, tools in F8_REACHING.items() for tool in tools)


def test_every_credited_f8_cell_is_an_interleaving_the_guard_can_redirect() -> None:
    """The F6 and F7 cases below are drawn from the coverage map itself, so a newly credited cell runs here; the F8
    control redirects one call and its save, so a newly credited two-session cell fails here until it has one."""
    assert all(case.endswith("/interleaving") for case in F8_CREDITED)
    assert {case.split("/")[1] for case in F8_CREDITED} <= set(SEEDS)


@pytest.mark.parametrize("case", sorted(F6_REACHING))
def test_an_f6_matrix_cell_earns_no_credit_from_a_clean_copy(case: str, kit: Kit, tmp_path: Path) -> None:
    kind, family = case.split("/")[1:]
    if kind == DamageKind.unreadable and os.geteuid() == 0:
        pytest.skip("root reads any file, so chmod 000 damages nothing")
    control = undamaged(tmp_path, kit.worker, kit.seed)
    cell = kit.cell(case, cell_tools(case), tmp_path / "cell", control)

    judged = cell.check(matrix_input(kind, family, kit.context.seed, kit.lock), INDEX)

    assert credited(case, judged) == 0, judged.results


@pytest.mark.parametrize("example", ["drawn", "truncate only", "stale lock only"])
def test_an_f6_random_combination_earns_no_credit_from_a_clean_copy(
    example: str, kit: Kit, tmp_path: Path
) -> None:
    control = undamaged(tmp_path, kit.worker, kit.seed)
    copies = ProjectCopies.plant(tmp_path / "cell", kit.seed)
    damage = TreeDamage(kit.seed, copies.work.parent, PART_FILES, kit.lock)
    cell = kit.context.check(
        F6_RANDOM, cell_tools(F6_RANDOM), copies, damage.prepare, random_expected(kit.lock), caller=control
    )

    judged = cell.check(random_examples(kit.lock)[example], INDEX)

    assert credited(F6_RANDOM, judged) == 0, judged.results


@pytest.mark.parametrize("case", sorted(F7_REACHING))
def test_an_f7_cell_earns_no_credit_from_a_clean_copy(
    case: str, f07_context: TreeContext, v8_worker: DebugWorker, v8_seed_project: Path, tmp_path: Path
) -> None:
    state, family = case.split("/")[1:]
    control = undamaged(tmp_path, v8_worker, v8_seed_project)
    copies = ProjectCopies.plant(tmp_path / "cell", v8_seed_project)
    states = GitStates(v8_seed_project, copies.work.parent, MATRIX_FILE)
    cell = f07_context.check(
        case, {family: F7_REACHING[case]}, copies, states.prepare, f07_expected, caller=control
    )

    judged = cell.check({"family": family, "state": state}, INDEX)

    assert credited(case, judged) == 0, judged.results


@dataclass
class UndamagedSaver:
    """F8's clean-copy control: the call and the editor's save run on an undamaged copy of the seed, so the cell's
    own copy sees neither."""

    worker: DebugWorker
    seed: Path
    folder: Path

    def call_saving(
        self, project: Path, tool: str, arguments: str, save: Mapping[str, Any], deadline_seconds: float
    ) -> WorkerReply:
        clean = self.folder / f"undamaged-{len(list(self.folder.iterdir()))}"
        shutil.copytree(self.seed, clean, symlinks=True)
        return self.worker.call_saving(clean, tool, arguments, save, deadline_seconds)


@pytest.mark.parametrize(
    "example",
    [
        *({"ordering": ordering.value} for ordering in (Ordering.before, Ordering.during, Ordering.after)),
        {"ordering": "random", "delay": 0.0},
    ],
    ids=["before", "during", "after", "random"],
)
@pytest.mark.parametrize("case", F8_CREDITED)
def test_an_f8_cell_earns_no_credit_from_a_clean_copy(
    case: str, example: dict[str, Any], v8_worker: DebugWorker, v8_seed_project: Path, tmp_path: Path
) -> None:
    folder = tmp_path / "undamaged"
    folder.mkdir()
    copies = ProjectCopies.plant(tmp_path / "cell", v8_seed_project)
    cell = edit_cell(
        case, SEEDS[case.split("/")[1]], UndamagedSaver(v8_worker, v8_seed_project, folder), copies
    )

    judged = cell.check(example, INDEX)

    assert credited(case, judged) == 0, judged.results
