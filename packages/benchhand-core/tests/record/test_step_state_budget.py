# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The order walk's per-step states are bounded (spec 006 verify review, bhn-mol-592.10; CWE-400): a step that changes
nothing shares its build's state with the step before it, and a walk whose states would pass `MAX_STEP_STATE`
references is refused with `assembly.too_large` before it makes the state that would pass it. Both records here are
at the caps of 5000 occurrences and 2000 steps."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from benchhand_core.record.model import as_json
from benchhand_core.record.rules import assembly_steps
from benchhand_core.record.rules.assembly import MAX_OCCURRENCES, MAX_STEPS, inventory
from benchhand_core.record.rules.assembly_steps import MAX_STEP_STATE, StepState
from benchhand_core.record.store import load_record

from .test_assembly_budget import edit_assembly


def _inspect(index: int) -> dict[str, Any]:
    return {
        "id": f"look{index}",
        "kind": "inspect",
        "part": "LMP-0001",
        "acceptance": {"kind": "inspected", "features": ["face"]},
    }


def _at_the_caps(root: Path, step: Any) -> None:
    """The lamp arm with MAX_OCCURRENCES occurrences, the ones past its own explicit occurrences `extra<n>` of the
    retaining ring (a part_local part, so placing it many times is valid), and MAX_STEPS steps, the ones past its own
    made by `step`."""

    def change(record: dict[str, Any]) -> None:
        implicit = sum(len(entry.get("parts") or []) for entry in record["subassemblies"])
        extra = [f"extra{index}" for index in range(MAX_OCCURRENCES - len(record["occurrences"]) - implicit)]
        record["occurrences"] += [{"id": ident, "PN": "LMP-0011"} for ident in extra]
        record["subassemblies"][1]["occurrences"] += [f"@{ident}" for ident in extra]
        record["operations"] += [step(index) for index in range(MAX_STEPS - len(record["operations"]))]

    edit_assembly(root, change)


def _retained(steps: tuple[StepState, ...]) -> int:
    """The references the distinct per-step states hold: a state two steps share counts once."""
    distinct = {id(state): state for step in steps for state in (step.present, step.closed)}
    return sum(
        len(state.own) + len(state.removed) if isinstance(state, assembly_steps.Present) else len(state)
        for state in distinct.values()
    )


def test_steps_that_change_nothing_share_their_state_so_a_record_at_the_caps_keeps_it_bounded(
    lamp_arm: Path,
) -> None:
    _at_the_caps(lamp_arm, _inspect)
    record = load_record(lamp_arm)
    placed, _ = inventory(record.assembly, record.parts)
    state = assembly_steps.sequence(assembly_steps.normalize(as_json(record.assembly)), placed)
    assert len(state.steps) == MAX_STEPS
    assert len(placed.occurrences) == MAX_OCCURRENCES
    assert not placed.refused
    assert _retained(state.steps) <= MAX_STEP_STATE
    assert (
        _retained(state.steps) < 20 * MAX_OCCURRENCES
    )  # the 9 lamp-arm steps each change it, the rest share
