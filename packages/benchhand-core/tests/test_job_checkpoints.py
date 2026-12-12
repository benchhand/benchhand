# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Spec 004's checkpoints (FR-039 to FR-042, SC-008), over synthetic units and the stand-in store.

The first test ports the prototype case `reference/skills/cad-motion/tests/test_motion.py:1300`,
`test_a_killed_sweep_resumes_from_its_committed_chunks_and_equals_an_uninterrupted_one`: the sweep is killed after
some chunks commit, a re-run measures no committed chunk again, and its result equals an uninterrupted run's.
"""

from __future__ import annotations

import pytest
from benchhand_core.jobs.checkpoints import (
    Checkpoints,
    CheckpointScope,
    CheckpointStore,
    MemoryCheckpointStore,
)
from pydantic import JsonValue

UNITS = [f"unit-{index}" for index in range(10)]
SCOPE = CheckpointScope(inputs_digest="inputs-a", code_digest="code-a")


class Interrupted(Exception):
    """Stands for the kill of the prototype case."""


class Sweep:
    """A synthetic long job: ten units, each computed once per call and counted."""

    def __init__(self) -> None:
        self.computed: list[str] = []

    def run(
        self,
        store: CheckpointStore,
        scope: CheckpointScope = SCOPE,
        *,
        stop_after: int | None = None,
    ) -> tuple[dict[str, JsonValue], int]:
        checkpoints = Checkpoints(store, scope)
        computed_here = 0
        for unit in UNITS:
            if checkpoints.done(unit):
                continue
            if computed_here == stop_after:
                raise Interrupted(unit)
            self.computed.append(unit)
            computed_here += 1
            checkpoints.record(unit, {"unit": unit, "square": len(self.computed) * 0 + int(unit[5:]) ** 2})
        return {unit: checkpoints.value(unit) for unit in UNITS}, checkpoints.resumed


def test_an_interrupted_run_resumes_its_recorded_units_and_equals_a_run_from_scratch() -> None:
    """Ports test_motion.py:1300: a ten-unit run interrupted after six re-runs four, reports resumed = 6, and
    its result equals a run from scratch (SC-008)."""
    store = MemoryCheckpointStore()
    first = Sweep()
    with pytest.raises(Interrupted):
        first.run(store, stop_after=6)
    assert first.computed == UNITS[:6]

    second = Sweep()
    result, resumed = second.run(store)
    scratch, scratch_resumed = Sweep().run(MemoryCheckpointStore())

    assert second.computed == UNITS[6:]
    assert resumed == 6
    assert result == scratch
    assert scratch_resumed == 0


def test_a_changed_inputs_digest_or_code_digest_reuses_nothing() -> None:
    """FR-040: a checkpoint is valid only for the same inputs and the same producing code."""
    store = MemoryCheckpointStore()
    Sweep().run(store)

    for other in (
        CheckpointScope(inputs_digest="inputs-b", code_digest="code-a"),
        CheckpointScope(inputs_digest="inputs-a", code_digest="code-b"),
    ):
        rerun = Sweep()
        result, resumed = rerun.run(store, other)
        assert rerun.computed == UNITS
        assert resumed == 0
        assert result == Sweep().run(MemoryCheckpointStore())[0]

    again = Sweep()
    assert again.run(store)[1] == len(UNITS)
    assert again.computed == []


def test_an_emptied_store_runs_every_unit_and_the_result_is_equal() -> None:
    """FR-041: a missing checkpoint costs time and doesn't change the result."""
    store = MemoryCheckpointStore()
    recorded, _ = Sweep().run(store)

    rerun = Sweep()
    result, resumed = rerun.run(MemoryCheckpointStore())

    assert rerun.computed == UNITS
    assert resumed == 0
    assert result == recorded


def test_an_unreadable_checkpoint_is_computed_again() -> None:
    """FR-041: a checkpoint that can't be read is as good as a missing one."""
    store = MemoryCheckpointStore()
    recorded, _ = Sweep().run(store)
    store.put(SCOPE, "unit-3", "{not json")

    rerun = Sweep()
    result, resumed = rerun.run(store)

    assert rerun.computed == ["unit-3"]
    assert resumed == len(UNITS) - 1
    assert result == recorded


def test_a_unit_recorded_in_this_run_is_done_but_not_resumed() -> None:
    """FR-042 counts the units taken from the store, not the ones the run computed."""
    checkpoints = Checkpoints(MemoryCheckpointStore(), SCOPE)
    assert not checkpoints.done("a")
    checkpoints.record("a", [1, {"b": None}])

    assert checkpoints.done("a")
    assert checkpoints.value("a") == [1, {"b": None}]
    assert checkpoints.resumed == 0


def test_a_unit_counts_once_however_often_it_is_asked_for() -> None:
    store = MemoryCheckpointStore()
    Checkpoints(store, SCOPE).record("a", 1)

    checkpoints = Checkpoints(store, SCOPE)
    assert checkpoints.done("a")
    assert checkpoints.done("a")
    assert checkpoints.resumed == 1
