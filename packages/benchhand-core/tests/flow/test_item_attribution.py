# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Item attribution: each gate and next action of the engine names the record item it concerns, or none when it
concerns the project as a whole (spec 008, FR-016, SC-006; research R15). The guide narrows a unit's view by it.

The project is the reference lamp-arm record cut to two parts, the made part LMP-0001 and the bought part LMP-0005,
at `parts` with layout_freeze provisional on v1. The gates and next actions come through the production path
(`derived_gates_for`, `item_next_actions_for`), each step judged by the transition's own preflight."""

from __future__ import annotations

import shutil
from dataclasses import replace
from pathlib import Path

import pytest
import yaml
from benchhand_core.flow.definition import LoadedFlow
from benchhand_core.flow.facts import NoLateFacts
from benchhand_core.flow.items import RecordItem
from benchhand_core.flow.transition import derived_gates_for, item_next_actions_for, next_actions_for

from .test_next_actions import _provisional_layout
from .test_transition import _derived_checks, _state
from .test_transition import intent_flow as intent_flow  # noqa: F401 - the fixture

MADE = RecordItem("part", "LMP-0001")
BOUGHT = RecordItem("part", "LMP-0005")
KEPT = {MADE.name, BOUGHT.name}
_FULL_CHECK = ("checks.run", {"version": "v1", "check": "full"})
_DETAIL_STEP = ("flow.transition", {"to": "detail", "version": "v1"})


@pytest.fixture
def two_parts(lamp_arm: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The lamp-arm project with only LMP-0001 (make) and LMP-0005 (buy), at `parts`, layout_freeze provisional on
    v1 with its fast check passing and no full check yet."""
    for folder in (lamp_arm / "design" / "parts").iterdir():
        if folder.name not in KEPT:
            shutil.rmtree(folder)
    _provisional_layout(lamp_arm)
    _derived_checks(monkeypatch, ["assembly"])
    return lamp_arm


def _gates_of(root: Path, flow: LoadedFlow, item: RecordItem | None) -> list[tuple[str, str]]:
    """The gates that concern `item`, or the project as a whole for None, as (gate, state), in flow order."""
    gates = derived_gates_for(replace(_state(root, flow), facts=NoLateFacts()), "v1")
    return [(gate.id, gate.state) for gate in gates if (item in gate.items if item else not gate.items)]


def _first_action(root: Path, flow: LoadedFlow, item: RecordItem | None) -> tuple[str, object]:
    actions = item_next_actions_for(replace(_state(root, flow), facts=NoLateFacts()), "v1")
    first = next(found.action for found in actions if found.item == item)
    return first.tool, first.arguments


def test_each_part_has_its_own_gates_and_first_next_action(two_parts: Path, intent_flow: LoadedFlow) -> None:
    # The parts gate concerns both parts; the detail gate only the made one, as a bought part has no detail work.
    assert _gates_of(two_parts, intent_flow, MADE) == [("parts", "open"), ("detail", "open")]
    assert _gates_of(two_parts, intent_flow, BOUGHT) == [("parts", "open")]
    # Each part's first next action is the parts gate's provisional step, the step out of its stage.
    assert _first_action(two_parts, intent_flow, MADE) == _DETAIL_STEP
    assert _first_action(two_parts, intent_flow, BOUGHT) == _DETAIL_STEP


def test_a_project_wide_gate_and_next_action_names_no_item(two_parts: Path, intent_flow: LoadedFlow) -> None:
    # The lamp-arm selection holds no candidate, so the variant gate at concept concerns no item either.
    assert _gates_of(two_parts, intent_flow, None) == [
        ("intent", "approved"),
        ("variant", "approved"),
        ("design_freeze", "open"),
        ("release", "open"),
        ("layout_freeze", "provisional"),
        ("analysis", "open"),
    ]
    # layout_freeze's full check concerns the project as a whole, and comes first.
    assert _first_action(two_parts, intent_flow, None) == _FULL_CHECK


def test_the_item_actions_are_the_next_actions_each_once_per_item(
    two_parts: Path, intent_flow: LoadedFlow
) -> None:
    state = replace(_state(two_parts, intent_flow), facts=NoLateFacts())
    found = [
        (item.action.tool, item.action.arguments, item.item) for item in item_next_actions_for(state, "v1")
    ]
    assert found == [(*_FULL_CHECK, None), (*_DETAIL_STEP, MADE), (*_DETAIL_STEP, BOUGHT)]
    assert [(action.tool, action.arguments) for action in next_actions_for(state, "v1")] == [
        _FULL_CHECK,
        _DETAIL_STEP,
    ]


def _candidate(ident: str) -> dict[str, object]:
    return {
        "id": ident,
        "title": f"Arm {ident}",
        "architecture": "one arm",
        "parts": [
            {"PN": "LMP-0001", "material_profile": "petg", "route": [{"kind": "fdm", "capability": "h2d"}]}
        ],
        "evaluations": [{"requirement": "REQ-001", "outcome": "unknown", "method": "no data"}],
        "pros": ["cheap"],
        "cons": ["slow"],
        "tradeoffs": ["cost against time"],
    }


def test_the_variant_gate_concerns_each_concept_variant(two_parts: Path, intent_flow: LoadedFlow) -> None:
    path = two_parts / "design" / "manufacturing" / "selection.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data.update(
        status="assessed",
        assessment={"input_sha256": "a" * 64, "method": "selection 1", "date": "2026-01-01"},
        candidates=[_candidate("printed"), _candidate("machined")],
    )
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    gates = derived_gates_for(replace(_state(two_parts, intent_flow), facts=NoLateFacts()), "v1")
    assert {gate.id: gate.items for gate in gates}["variant"] == (
        RecordItem("concept_variant", "printed"),
        RecordItem("concept_variant", "machined"),
    )
