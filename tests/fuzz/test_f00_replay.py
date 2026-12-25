# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The corpus replay of every fuzz target (spec 017 FR-030, SEC-008): one test item, which runs before any
generation because the fuzz targets run serially and this file is collected first (lead ruling on bhn-ma9cz).
The committed corpus replays for every cell of every target, then the open findings' reproducers. Any failed or
incomplete replay fails this item; the generation items don't look at replays. F3 to F5 share their target's one stop
switch with their generation, so a replay that escapes stops that target's generation too, and a stopped target
ends its own replay without keeping the others from theirs. Each of their caps starts with its target's first
reproducer and is charged only while that target's reproducers replay, so another target's replay takes no time
from it. F5 replays with the worker it generates with, ``paths_worker``, which selects the compile tool built for
the session, so a reproducer meets the compiler its generation met."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from release_eval.budget import BudgetCounter
from release_eval.fuzz import DebugWorker, Halt, replay_roots, replay_targets
from test_f01_tool_arguments import SPEC_014, CellContext, build_f01_run, stdio_caller
from test_f02_record_files import READ_TOOL, RecordContext, build_f02_run
from test_f03_decision_policy import build_f03_run
from test_f04_cel import CelContext, build_f04_run
from test_f05_paths import F05, PathContext, build_f05_run
from test_f06_tree_damage import FAMILIES, Families, TreeContext, build_f06_run
from test_f07_git_states import GIT_FAMILIES, build_f07_run
from test_f08_concurrent_edits import build_f08_run
from test_f09_job_kills import build_f09_run
from test_f10_job_load import build_f10_run

pytestmark = [pytest.mark.fuzz, pytest.mark.eval_smoke]


def f05_replay(
    request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory, context: PathContext
) -> F05:
    """F5's replay run, on the worker its generation uses (``f05_run``)."""
    return build_f05_run(
        request.getfixturevalue("paths_worker"),
        request.getfixturevalue("paths_seed"),
        tmp_path_factory,
        context,
    )


def test_every_target_s_corpus_replays_before_any_generation(
    request: pytest.FixtureRequest,
    debug_worker: DebugWorker,
    seed_project: Path,
    tmp_path_factory: pytest.TempPathFactory,
) -> None:
    volatile = request.getfixturevalue("o6_volatile_fields")
    seed: int = request.getfixturevalue("fuzz_seed")
    halts: dict[str, Halt] = request.getfixturevalue("target_halts")
    counter = BudgetCounter()
    stdio = (
        stdio_caller(request.getfixturevalue("lane"), request.getfixturevalue("scratch_root"))
        if SPEC_014
        else None
    )
    context = CellContext(volatile, counter, seed, request.getfixturevalue("round_dir"))
    offered = debug_worker.offered(seed_project, 60.0)
    assert offered is not None, "the debug-entry worker listed no tools"
    f06 = TreeContext(Families.of(offered, FAMILIES), volatile, counter, seed, debug_worker)
    f07 = TreeContext(Families.of(offered, GIT_FAMILIES), volatile, counter, seed, debug_worker)
    runs = [
        build_f01_run(context, debug_worker, seed_project, tmp_path_factory, stdio),
        build_f02_run(
            debug_worker,
            seed_project,
            tmp_path_factory,
            RecordContext(volatile.get(READ_TOOL, frozenset()), counter, seed),
        ),
        build_f03_run(
            debug_worker,
            seed_project,
            tmp_path_factory,
            RecordContext(volatile.get(READ_TOOL, frozenset()), counter, seed),
            halts["F3"],
        ),
        build_f04_run(debug_worker, seed_project, tmp_path_factory, CelContext(counter, seed, halts["F4"])),
        f05_replay(request, tmp_path_factory, PathContext(volatile, counter, seed, halts["F5"])).run,
        build_f08_run(
            debug_worker, request.getfixturevalue("stampable_project"), tmp_path_factory, counter, seed
        ),
        build_f09_run(request.getfixturevalue("job_place"), seed_project, tmp_path_factory, counter, seed),
        build_f10_run(request.getfixturevalue("job_place"), seed_project, tmp_path_factory, counter, seed),
        build_f06_run(debug_worker, seed_project, tmp_path_factory, f06),
        build_f07_run(seed_project, tmp_path_factory, f07),
    ]
    try:
        problems = replay_targets(runs, replay_roots(os.environ))
    finally:
        if stdio is not None:
            stdio.close()

    assert problems == {}


def test_f5_replays_with_the_worker_its_generation_uses(
    request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory, debug_worker: DebugWorker
) -> None:
    """A reproducer replayed on another worker than ``paths_worker`` could miss the compile tool built for the
    session and pass as the named refusal of a missing one, without reaching what failed."""
    context = PathContext({}, BudgetCounter(), 0, Halt())
    paths_worker = request.getfixturevalue("paths_worker")

    replay = f05_replay(request, tmp_path_factory, context)

    assert replay.worker is paths_worker
    assert replay.worker is not debug_worker
