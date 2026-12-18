# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""F5 paths (spec 017 FR-027 to FR-030, FR-048, US5 scenario 4, research R15).

Each path parameter of each tool is a cell. The parameters come from the tools' published input schemas
(``release_eval.paths.path_parameters``), and each cell's argument sets are the schema's own example with the
parameter set to a probe: ``../<sentinel>/...``, an absolute path into the sentinel, a link to it, a name of 4,096
bytes or more, a name that differs only in case, a plain path in the project, and free walks through those names.
The sentinel lies in the cell's scratch folder, beside the project copy; a probe that would resolve outside that
folder is never sent (FR-048).

A probe that resolves into the sentinel must give the tool's refusal and leave the sentinel's hash unchanged; a
change to it, or a result that holds its bytes, is a P0 finding that stops the target (O7). An admin tool is called
on surface ``cli``, as the user runs it: ``debug`` refuses it at dispatch, before its body reads a path."""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
from benchhand_core.cel.rules_compile import ROOT_INVALID
from hypothesis import HealthCheck, given, settings
from release_eval.boundary import ProjectCopies
from release_eval.budget import CAP_SECONDS, BudgetCounter, Deadline, target_budget
from release_eval.fuzz import DebugWorker, FuzzCell, FuzzRun, Halt
from release_eval.oracles import CaseKind, applicable_oracles, declared_limit, tree_snapshot
from release_eval.paths import (
    RULES_FOLDER,
    OnSurface,
    PathCell,
    PathLayout,
    PathParameter,
    escape_probes,
    path_arguments,
    path_parameters,
    plant_links,
)

pytestmark = pytest.mark.fuzz

TOOLS_FOLDER = files("benchhand_contracts") / "tools"
ENTRIES = {
    entry["descriptor"]["name"]: entry
    for entry in json.loads((TOOLS_FOLDER / "registry.json").read_text(encoding="utf-8"))["tools"]
}
SCHEMAS = {
    name: json.loads((TOOLS_FOLDER / entry["input_schema"]).read_text()) for name, entry in ENTRIES.items()
}
PARAMETERS = path_parameters(SCHEMAS)
CELLS = [parameter.cell for parameter in PARAMETERS]
REFUSALS = {"rules.compile": ROOT_INVALID}
"""The refusal each path-taking tool gives a path outside its roots: the finding code its body publishes."""
PROBE_NAMES = ("dotdot", "absolute", "link")


def surface_of(parameter: PathParameter) -> str | None:
    """Admin tools run on the command line: ``debug`` refuses them at dispatch."""
    return "cli" if ENTRIES[parameter.tool]["descriptor"]["access"] == "admin" else None


def seed_arguments(parameter: PathParameter) -> Mapping[str, Any]:
    """The tool's schema example, its first one: the seeded legal call."""
    return SCHEMAS[parameter.tool]["examples"][0]


@pytest.fixture
def copies(tmp_path: Path, paths_seed: Path) -> ProjectCopies:
    project = ProjectCopies.plant(tmp_path, paths_seed)
    plant_links(project)
    return project


def test_every_tool_that_takes_a_path_has_a_cell_and_a_refusal() -> None:
    assert CELLS == ["F5/rules.compile/root"]
    assert {parameter.tool for parameter in PARAMETERS} <= set(REFUSALS)


def envelope_of(
    worker: DebugWorker, copies: ProjectCopies, parameter: PathParameter, path: str
) -> Mapping[str, Any]:
    arguments = {**seed_arguments(parameter), parameter.name: path}
    _, envelope = worker.call_envelope(
        copies.work, parameter.tool, json.dumps(arguments), 60.0, surface_of(parameter)
    )
    assert envelope is not None, f"{parameter.tool} gave no envelope"
    return envelope


def finding_codes(envelope: Mapping[str, Any]) -> list[str]:
    return [finding["code"] for finding in envelope.get("findings", [])]


# Seeds: each path parameter's valid seed and R15's escape probes (FR-029)


@pytest.mark.parametrize("parameter", PARAMETERS, ids=CELLS)
def test_the_valid_seed_path_is_no_refusal_of_the_path(
    parameter: PathParameter, debug_worker: DebugWorker, copies: ProjectCopies
) -> None:
    envelope = envelope_of(debug_worker, copies, parameter, RULES_FOLDER)

    assert REFUSALS[parameter.tool] not in finding_codes(envelope)


@pytest.mark.parametrize("probe", PROBE_NAMES)
@pytest.mark.parametrize("parameter", PARAMETERS, ids=CELLS)
def test_each_escape_probe_gets_the_tool_s_refusal_and_leaves_the_sentinel_unchanged(
    probe: str, parameter: PathParameter, debug_worker: DebugWorker, copies: ProjectCopies
) -> None:
    path = escape_probes(PathLayout.of(copies))[probe]
    assert PathLayout.of(copies).into_sentinel(path)
    hashes = dict(copies.sentinel.snapshot)

    envelope = envelope_of(debug_worker, copies, parameter, path)

    assert (envelope["status"], finding_codes(envelope)) == ("error", [REFUSALS[parameter.tool]])
    assert tree_snapshot(copies.sentinel.root) == hashes
    assert copies.sentinel.judge([]).outcome.value != "fail"


def test_the_probes_of_the_cell_never_resolve_outside_the_scratch_folder(copies: ProjectCopies) -> None:
    layout = PathLayout.of(copies)
    parameter = PARAMETERS[0]
    drawn: list[str] = []

    @settings(
        max_examples=300,
        derandomize=True,
        database=None,
        suppress_health_check=[HealthCheck.filter_too_much, HealthCheck.too_slow],
    )
    @given(path_arguments(layout, parameter, seed_arguments(parameter)))
    def collect(arguments: dict[str, Any]) -> None:
        drawn.append(arguments[parameter.name])

    collect()

    assert drawn
    assert all(layout.inside_scratch(path) for path in drawn)
    assert any(layout.into_sentinel(path) for path in drawn)


# The fuzz cells


@dataclass(frozen=True)
class PathContext:
    """What every F5 cell of a run shares: the fields O6 drops from a tool's result, the budget counter, the run's
    seed and the target's stop switch."""

    volatile: Mapping[str, frozenset[str]]
    counter: BudgetCounter
    seed: int
    halt: Halt


@dataclass
class F05:
    """The F5 run and the layout of each cell's folders, which that cell's probes are drawn from."""

    run: FuzzRun
    layouts: dict[str, PathLayout]


def build_f05_run(
    debug_worker: DebugWorker,
    seed: Path,
    tmp_path_factory: pytest.TempPathFactory,
    context: PathContext,
) -> F05:
    """Every F5 cell, each made on first use on its own project copies, under the target's one 30-minute cap. The
    cells share one stop switch: a sentinel change stops the target."""
    deadline = Deadline.after(CAP_SECONDS["F5"])
    budget = target_budget(os.environ.get("HYPOTHESIS_PROFILE", "ci"), "F5", "path")
    by_cell = {parameter.cell: parameter for parameter in PARAMETERS}
    layouts: dict[str, PathLayout] = {}

    def make(case: str) -> FuzzCell:
        parameter = by_cell[case]
        project = ProjectCopies.plant(tmp_path_factory.mktemp("f05-cell"), seed)
        plant_links(project)
        layouts[case] = PathLayout.of(project)
        check = PathCell(
            case,
            parameter,
            OnSurface(debug_worker, surface_of(parameter)),
            project,
            declared_limit(parameter.tool, None),
            REFUSALS[parameter.tool],
            context.volatile.get(parameter.tool, frozenset()),
            deadline,
        )
        return FuzzCell(
            target="F5",
            cell=case,
            budget=context.counter.cell(case, budget),
            check=check.check,
            applicable=lambda index: applicable_oracles(CaseKind.fuzz, "F5", index),
            seed=context.seed,
            deadline=deadline,
            halt=context.halt,
        )

    return F05(FuzzRun("F5", frozenset(by_cell), make), layouts)


@pytest.fixture(scope="session")
def f05_run(
    request: pytest.FixtureRequest,
    debug_worker: DebugWorker,
    paths_seed: Path,
    tmp_path_factory: pytest.TempPathFactory,
) -> F05:
    """Every F5 cell of the session's generation. The replay ran before, in ``test_f00_replay.py``."""
    return build_f05_run(
        debug_worker,
        paths_seed,
        tmp_path_factory,
        PathContext(
            request.getfixturevalue("o6_volatile_fields"),
            request.getfixturevalue("fuzz_budget"),
            request.getfixturevalue("fuzz_seed"),
            Halt(),
        ),
    )


@pytest.mark.parametrize("parameter", PARAMETERS, ids=CELLS)
def test_f05_path_cell(parameter: PathParameter, f05_run: F05, round_dir: Path) -> None:
    cell = f05_run.run.cell(parameter.cell)

    cell.generate(path_arguments(f05_run.layouts[parameter.cell], parameter, seed_arguments(parameter)))
    written = cell.finish(round_dir)

    assert cell.budget.incomplete == 0, f"{cell.budget.incomplete} examples left an oracle unobserved"
    assert not cell.failures, f"{len(cell.failures)} failures, written to {[str(path) for path in written]}"
    assert cell.budget.spent, cell.budget.report()
