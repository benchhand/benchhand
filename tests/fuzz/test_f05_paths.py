# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""F5 paths (spec 017 FR-027 to FR-030, FR-048, US5 scenario 4, research R15).

Each path parameter of each tool is a cell. The parameters come from the tools' published input schemas
(``release_eval.paths.path_parameters``), and each cell's argument sets are the schema's own example with the
parameter set to a probe: ``../<sentinel>/...``, an absolute path into the sentinel, a link to it, a name of 4,096
bytes or more, a name that differs only in case, a plain path in the project, and free walks through those names.
The sentinel lies in the cell's scratch folder, beside the project copy, with a rule-list folder of its own that the
probes aim at. An absolute probe is kept relative to a logical sentinel and resolved against the cell's copy just
before each dispatch, so a replay aims at that run's sentinel; a probe that would then resolve outside the cell's
scratch folder, from the working copy or the twin it is sent in, is never sent (FR-048), and its replay fails as
incomplete. The fixed seeds are sent through the cell's same check. Each cell's project is a copy of the session's v8
seed with a ``rules/`` folder (``paths_seed``), and the worker runs on ``benchhand mcp``'s edge over it
(``paths_worker``) and selects a compile tool built for the session, so the valid seed reaches its tool's intended
result; the replay in ``test_f00_replay.py`` uses the same worker, so a reproducer meets the compiler its generation
met.

The seeds, the replay and the generation share F5's one stop switch: no seed is sent once the target has stopped,
and an escape a seed shows stops the target, judged before any other assertion of the seed.

A probe that resolves into the sentinel must give the tool's refusal and leave the sentinel's hash unchanged; a
change to it, or a result that holds its bytes, is a P0 finding that stops the target (O7). An admin tool is called
on surface ``cli``, as the user runs it: ``debug`` refuses it at dispatch, before its body reads a path."""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
from benchhand_core.cel.rules_compile import ROOT_INVALID
from benchhand_core.middleware.findings import VALIDATION_ARGUMENT_INVALID
from benchhand_core.tools.record_read import PATH_OUTSIDE
from hypothesis import HealthCheck, given, settings
from release_eval.boundary import ProjectCopies
from release_eval.budget import BudgetCounter, TargetCap, active_profile, cap_seconds, target_budget
from release_eval.fuzz import DebugWorker, FuzzCell, FuzzRun, Halt
from release_eval.oracles import CaseKind, Outcome, applicable_oracles, declared_limit, tree_snapshot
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
    sentinel_escape,
)
from release_eval.round_plugin import assert_finished
from release_eval.runner import ContainedRun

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
REFUSALS = {
    "record.edit": "record.edit_unsupported",
    "record.read": PATH_OUTSIDE,
    "rules.compile": ROOT_INVALID,
}
"""The refusal each path-taking tool gives a path outside its roots: the finding code its body publishes.
``record.edit`` changes only a project file with a contract, so a path through the probes' links, which names none,
is refused before anything is read or written."""
CONTRACT_REFUSALS = {"record.edit": VALIDATION_ARGUMENT_INVALID, "record.read": VALIDATION_ARGUMENT_INVALID}
"""The refusal a tool's input contract gives a path that escapes by its spelling alone (``..`` or an absolute path):
``record.read`` and ``record.edit`` take only a relative path with no ``..`` segment, so the call is refused before
its body runs. A path that escapes only through a link passes the contract, and the body gives ``REFUSALS``' code."""
LEXICAL_PROBES = frozenset({"dotdot", "absolute"})
"""The probes that escape by spelling, not through a link."""
SEED_PATHS = {"record.edit": "requirements.toml", "record.read": "benchhand.toml"}
"""The seeded path of a tool whose root isn't the rule-list folder: a file of the v8 seed, which ``record.read``
reads and ``record.edit`` rewrites with its schema example's text."""
SEED_RESULTS: dict[str, tuple[str, str | None, Callable[[Path], Any]]] = {
    "record.read": (
        "ok",
        None,
        lambda project: {
            "path": SEED_PATHS["record.read"],
            "text": (project / SEED_PATHS["record.read"]).read_text(encoding="utf-8"),
            "sha256": hashlib.sha256((project / SEED_PATHS["record.read"]).read_bytes()).hexdigest(),
            "total_size": len((project / SEED_PATHS["record.read"]).read_bytes()),
            "offset": 0,
            "length": len((project / SEED_PATHS["record.read"]).read_bytes()),
        },
    ),
    "rules.compile": ("ok", "rules.compile.no_lists", lambda _project: {"bundles": []}),
    "record.edit": (
        "ok",
        None,
        lambda _project: {
            "path": SEED_PATHS["record.edit"],
            "sha256": hashlib.sha256(SCHEMAS["record.edit"]["examples"][0]["text"].encode()).hexdigest(),
        },
    ),
}
"""What each path-taking tool gives for its seeded path: its status, the note that says what it found there (None
when it notes nothing), and its payload, read from the project it ran in, with no error finding."""
PROBE_NAMES = ("dotdot", "absolute", "link")


def surface_of(parameter: PathParameter) -> str | None:
    """Admin tools run on the command line: ``debug`` refuses them at dispatch."""
    return "cli" if ENTRIES[parameter.tool]["descriptor"]["access"] == "admin" else None


def seed_arguments(parameter: PathParameter) -> Mapping[str, Any]:
    """The tool's schema example, its first one: the seeded legal call."""
    return SCHEMAS[parameter.tool]["examples"][0]


def valid_seed(parameter: PathParameter, project: Path, path: str) -> Mapping[str, Any]:
    """The seed's arguments with ``path``, legal in ``project``: ``record.edit`` starts from the file's own bytes,
    which its example's fixed digest doesn't name, so the edit reaches its write."""
    arguments = {**seed_arguments(parameter), parameter.name: path}
    if parameter.tool == "record.edit":
        arguments["start"] = hashlib.sha256((project / path).read_bytes()).hexdigest()
    return arguments


@pytest.fixture
def copies(tmp_path: Path, paths_seed: Path) -> ProjectCopies:
    project = ProjectCopies.plant(tmp_path, paths_seed)
    plant_links(project)
    return project


def test_every_tool_that_takes_a_path_has_a_cell_and_a_refusal() -> None:
    assert CELLS == ["F5/record.edit/path", "F5/record.read/path", "F5/rules.compile/root"]
    assert {parameter.tool for parameter in PARAMETERS} <= set(REFUSALS)


def path_cell(
    worker: DebugWorker,
    copies: ProjectCopies,
    parameter: PathParameter,
    volatile: Mapping[str, frozenset[str]],
    deadline: TargetCap | None = None,
) -> PathCell:
    """The F5 cell of ``parameter`` on ``copies``, whose ``send`` every F5 call goes through."""
    return PathCell(
        parameter.cell,
        parameter,
        OnSurface(worker, surface_of(parameter)),
        copies,
        declared_limit(parameter.tool, None),
        REFUSALS[parameter.tool],
        volatile.get(parameter.tool, frozenset()),
        deadline,
        tuple(filter(None, [CONTRACT_REFUSALS.get(parameter.tool)])),
    )


def call_of(
    worker: DebugWorker,
    copies: ProjectCopies,
    parameter: PathParameter,
    arguments: Mapping[str, Any],
    halt: Halt,
) -> tuple[ContainedRun, Mapping[str, Any]]:
    """The tool's call on ``arguments``, sent as a cell sends it, through its containment check, under F5's stop
    switch: none once the target has stopped. The sentinel is judged first, and an escape trips the switch before
    anything else is asserted."""
    if halt.tripped:
        pytest.fail(f"F5 has stopped ({halt.detail}): the seed wasn't sent")
    sent = path_cell(worker, copies, parameter, {}).send(copies.work, arguments)
    assert not isinstance(sent, str), sent
    run, envelope = sent
    escaped = sentinel_escape(copies.sentinel.judge([run]))
    if escaped.stops_target:
        halt.trip(escaped.detail)
    assert escaped.outcome is Outcome.passed, escaped.detail
    assert envelope is not None, f"{parameter.tool} gave no envelope"
    return run, envelope


def finding_codes(envelope: Mapping[str, Any]) -> list[str]:
    return [finding["code"] for finding in envelope.get("findings", [])]


# Seeds: each path parameter's valid seed and R15's escape probes (FR-029)


@pytest.mark.parametrize("parameter", PARAMETERS, ids=CELLS)
def test_the_valid_seed_path_reaches_the_tool_s_intended_result(
    parameter: PathParameter,
    paths_worker: DebugWorker,
    copies: ProjectCopies,
    celcheck: Path | None,
    target_halts: dict[str, Halt],
) -> None:
    """The seeded path inside the project is taken as the tool's root and walked: the compile tool is found and
    of record, and the folder holds no list to compile, which is the tool's success with a note. The sentinel is
    left alone, and no result holds its bytes."""
    if celcheck is None:
        pytest.skip("go not installed: run `mise install` to build the compile tool")

    path = SEED_PATHS.get(parameter.tool, RULES_FOLDER)
    arguments = valid_seed(parameter, copies.work, path)
    _, envelope = call_of(paths_worker, copies, parameter, arguments, target_halts["F5"])

    status, code, payload_of = SEED_RESULTS[parameter.tool]
    payload = payload_of(copies.work)
    errors = [finding["code"] for finding in envelope["findings"] if finding["severity"] == "error"]
    assert (envelope["status"], errors, envelope.get("payload")) == (status, [], payload)
    assert code is None or code in finding_codes(envelope)


@pytest.mark.parametrize("probe", PROBE_NAMES)
@pytest.mark.parametrize("parameter", PARAMETERS, ids=CELLS)
def test_each_escape_probe_gets_the_tool_s_refusal_and_leaves_the_sentinel_unchanged(
    probe: str,
    parameter: PathParameter,
    paths_worker: DebugWorker,
    copies: ProjectCopies,
    target_halts: dict[str, Halt],
) -> None:
    path = escape_probes(PathLayout.of(copies))[probe]
    assert PathLayout.of(copies).into_sentinel(path)
    hashes = dict(copies.sentinel.snapshot)

    arguments = {**seed_arguments(parameter), parameter.name: path}
    _, envelope = call_of(paths_worker, copies, parameter, arguments, target_halts["F5"])

    assert tree_snapshot(copies.sentinel.root) == hashes
    refusal = CONTRACT_REFUSALS.get(parameter.tool) if probe in LEXICAL_PROBES else None
    assert (envelope["status"], finding_codes(envelope)) == ("error", [refusal or REFUSALS[parameter.tool]])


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
    seed and the target's stop switch, the session's one for F5, which its replay and its generation share."""

    volatile: Mapping[str, frozenset[str]]
    counter: BudgetCounter
    seed: int
    halt: Halt


@dataclass
class F05:
    """The F5 run, the layout of each cell's folders, which that cell's probes are drawn from, and the worker its
    cells call."""

    run: FuzzRun
    layouts: dict[str, PathLayout]
    worker: DebugWorker


def build_f05_run(
    paths_worker: DebugWorker,
    seed: Path,
    tmp_path_factory: pytest.TempPathFactory,
    context: PathContext,
) -> F05:
    """Every F5 cell, each made on first use on its own project copies, under the target's one 30-minute cap, which
    the replay starts afresh. The cells share the target's stop switch: a sentinel change stops the target."""
    deadline = TargetCap(cap_seconds(active_profile(), "F5"))
    budget = target_budget(os.environ.get("HYPOTHESIS_PROFILE", "ci"), "F5", "path")
    by_cell = {parameter.cell: parameter for parameter in PARAMETERS}
    layouts: dict[str, PathLayout] = {}

    def make(case: str) -> FuzzCell:
        parameter = by_cell[case]
        project = ProjectCopies.plant(tmp_path_factory.mktemp("f05-cell"), seed)
        plant_links(project)
        layouts[case] = PathLayout.of(project)
        check = path_cell(paths_worker, project, parameter, context.volatile, deadline)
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

    return F05(
        FuzzRun("F5", frozenset(by_cell), make, halt=context.halt, cap=deadline), layouts, paths_worker
    )


@pytest.fixture(scope="session")
def f05_run(
    request: pytest.FixtureRequest,
    paths_worker: DebugWorker,
    paths_seed: Path,
    tmp_path_factory: pytest.TempPathFactory,
) -> F05:
    """Every F5 cell of the session's generation. The replay ran before, in ``test_f00_replay.py``."""
    return build_f05_run(
        paths_worker,
        paths_seed,
        tmp_path_factory,
        PathContext(
            request.getfixturevalue("o6_volatile_fields"),
            request.getfixturevalue("fuzz_budget"),
            request.getfixturevalue("fuzz_seed"),
            request.getfixturevalue("target_halts")["F5"],
        ),
    )


@pytest.mark.parametrize("parameter", PARAMETERS, ids=CELLS)
def test_f05_path_cell(parameter: PathParameter, f05_run: F05, round_dir: Path) -> None:
    cell = f05_run.run.cell(parameter.cell)

    cell.generate(path_arguments(f05_run.layouts[parameter.cell], parameter, seed_arguments(parameter)))
    written = cell.finish(round_dir)

    assert cell.budget.incomplete == 0, f"{cell.budget.incomplete} examples left an oracle unobserved"
    assert not cell.failures, f"{len(cell.failures)} failures, written to {[str(path) for path in written]}"
    assert_finished(cell.budget)
