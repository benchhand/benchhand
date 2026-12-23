# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Item attribution: each gate and next action of the engine names the record item it concerns, or none when it
concerns the project as a whole (spec 008, FR-016, SC-006; research R15). The guide narrows a unit's view by it.

The project is the reference lamp-arm record cut to three parts, the made part LMP-0001, the bought part LMP-0005
and LMP-0006 marked as existing equipment, at `parts` with layout_freeze provisional on v1. The gates and next
actions come through the production path (`derived_gates_for`, `item_next_actions_for`), each step judged by the
transition's own preflight."""

from __future__ import annotations

import hashlib
import shutil
from dataclasses import replace
from pathlib import Path

import pytest
import yaml
from benchhand_contracts.models.flow.flow_schema import TransitionApproval, TransitionRequest
from benchhand_contracts.models.record.common_schema import Stage
from benchhand_core.flow.facts import NoLateFacts
from benchhand_core.flow.items import RecordItem
from benchhand_core.flow.transition import (
    TransitionState,
    check_transition,
    derived_gates_for,
    item_next_actions_for,
    next_actions_for,
)
from benchhand_core.gateflow.definition import LoadedFlow
from record.evidence.conftest import build

from .test_next_actions import _provisional_layout
from .transition_support import (
    PRODUCT,
    _bundle,
    _decide,
    _derived_checks,
    _packet,
    _record,
    _state,
    _Synthetic,
)
from .transition_support import intent_flow as intent_flow  # noqa: F401 - the fixture

MADE = RecordItem("part", "LMP-0001")
BOUGHT = RecordItem("part", "LMP-0005")
EXISTING = RecordItem("part", "LMP-0006")
ADDED = RecordItem("part", "LMP-0012")
KEPT = {MADE.name, BOUGHT.name, EXISTING.name}
_FULL_CHECK = ("checks.run", {"version": "v1", "check": "full"})
_DETAIL_STEP = ("flow.transition", {"to": "detail", "version": "v1"})
_APPROVAL = TransitionApproval.model_validate({"channel": "chat", "by": "the user", "quote": "Approved."})


# The equipment the lamp arm mounts onto, as the selection's existing-equipment cases declare it.
_DESK_EDGE = {
    "PN": EXISTING.name,
    "rev": "A",
    "title": "Desk edge",
    "material": "Wood, as found",
    "process": "other",
    "finish": "As found",
    "mass_target": None,
    "make_buy": "existing",
    "existing": {
        "dimensions": {
            "status": "known",
            "value": {"lower": 18, "upper": 40, "units": "mm"},
            "basis": "user_declared",
            "sources": [{"kind": "user", "reference": "Desk thickness", "origin": "product owner"}],
        },
    },
}


def _cut(root: Path) -> None:
    """Keep only LMP-0001 (make), LMP-0005 (buy) and LMP-0006, which becomes existing equipment, a desk edge."""
    for folder in (root / "design" / "parts").iterdir():
        if folder.name not in KEPT:
            shutil.rmtree(folder)
    part = root / "design" / "parts" / EXISTING.name / "part.yaml"
    part.write_text(yaml.safe_dump(_DESK_EDGE, sort_keys=False), encoding="utf-8")


@pytest.fixture
def three_parts(lamp_arm: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The cut lamp-arm project (`_cut`) at `parts`, layout_freeze provisional on v1 with its fast check passing
    and no full check yet."""
    _cut(lamp_arm)
    _provisional_layout(lamp_arm)
    _derived_checks(monkeypatch, ["validate"])
    return lamp_arm


@pytest.fixture
def three_parts_full(lamp_arm: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """As `three_parts`, but v1 lists its full check as carried, so the one `_held_detail` seals is credited."""
    _cut(lamp_arm)
    _provisional_layout(lamp_arm, ("validate", "full"))
    _derived_checks(monkeypatch, ["validate"])
    return lamp_arm


def _read(root: Path, flow: LoadedFlow) -> TransitionState:
    return replace(_state(root, flow), facts=NoLateFacts())


def _gates_of(root: Path, flow: LoadedFlow, item: RecordItem | None) -> list[tuple[str, str]]:
    """The gates that concern `item`, or the project as a whole for None, as (gate, state), in flow order."""
    gates = derived_gates_for(_read(root, flow), "v1")
    return [(gate.id, gate.state) for gate in gates if (item in gate.items if item else not gate.items)]


def _item_actions(
    root: Path, flow: LoadedFlow, version: str = "v1"
) -> list[tuple[str, object, RecordItem | None]]:
    return [
        (found.action.tool, found.action.arguments or found.action.reason, found.item)
        for found in item_next_actions_for(_read(root, flow), version)
    ]


def _first_action(root: Path, flow: LoadedFlow, item: RecordItem | None) -> tuple[str, object]:
    return next((tool, arguments) for tool, arguments, named in _item_actions(root, flow) if named == item)


def _set_stage(root: Path, stage: str) -> None:
    text = (root / PRODUCT).read_text(encoding="utf-8")
    (root / PRODUCT).write_text(
        text.replace("\n  stage: parts\n", f"\n  stage: {stage}\n", 1), encoding="utf-8"
    )


def test_each_part_has_its_own_gates_and_first_next_action(
    three_parts: Path, intent_flow: LoadedFlow
) -> None:
    # The parts gate concerns both parts; the detail gate only the made one, as a bought part has no detail work.
    assert _gates_of(three_parts, intent_flow, MADE) == [("parts", "open"), ("detail", "open")]
    assert _gates_of(three_parts, intent_flow, BOUGHT) == [("parts", "open")]
    # Each part's first next action is the parts gate's provisional step, the step out of its stage.
    assert _first_action(three_parts, intent_flow, MADE) == _DETAIL_STEP
    assert _first_action(three_parts, intent_flow, BOUGHT) == _DETAIL_STEP


def test_existing_equipment_is_no_parts_stage_work(three_parts: Path, intent_flow: LoadedFlow) -> None:
    # Existing equipment is neither built nor bought, so no gate and no next action concerns it.
    assert _gates_of(three_parts, intent_flow, EXISTING) == []
    assert [named for _, _, named in _item_actions(three_parts, intent_flow) if named == EXISTING] == []


def test_a_project_wide_gate_and_next_action_names_no_item(
    three_parts: Path, intent_flow: LoadedFlow
) -> None:
    # The lamp-arm selection holds no candidate, so the variant gate at concept concerns no item either.
    assert _gates_of(three_parts, intent_flow, None) == [
        ("intent", "approved"),
        ("variant", "approved"),
        ("design_freeze", "open"),
        ("release", "open"),
        ("layout_freeze", "provisional"),
        ("analysis", "open"),
    ]
    # layout_freeze's full check concerns the project as a whole, and comes first.
    assert _first_action(three_parts, intent_flow, None) == _FULL_CHECK


def test_the_item_actions_are_the_next_actions_each_once_per_item(
    three_parts: Path, intent_flow: LoadedFlow
) -> None:
    state = _read(three_parts, intent_flow)
    assert _item_actions(three_parts, intent_flow) == [
        (*_FULL_CHECK, None),
        (*_DETAIL_STEP, MADE),
        (*_DETAIL_STEP, BOUGHT),
    ]
    assert [(action.tool, action.arguments) for action in next_actions_for(state, "v1")] == [
        _FULL_CHECK,
        _DETAIL_STEP,
    ]


def _add_part(root: Path) -> None:
    """Add made part LMP-0012, a copy of LMP-0001, to the record after v1 was built."""
    parts = root / "design" / "parts"
    shutil.copytree(parts / MADE.name, parts / ADDED.name)
    part = parts / ADDED.name / "part.yaml"
    part.write_text(
        part.read_text(encoding="utf-8").replace(f"PN: {MADE.name}", f"PN: {ADDED.name}"), encoding="utf-8"
    )


def test_a_gate_recorded_on_a_version_concerns_only_the_parts_that_version_holds(
    three_parts: Path, intent_flow: LoadedFlow
) -> None:
    # The parts gate goes provisional on v1, then a part is added: v1 can't check it, so v1's full check, which the
    # parts gate proposes, doesn't concern it. The open detail gate reads the record now, which holds it.
    _decide(three_parts, 14, "parts", "provisional", transition={"from": "parts", "to": "detail"})
    _set_stage(three_parts, "detail")
    _add_part(three_parts)
    assert ADDED.name in _record(three_parts).parts

    full_check = [
        named
        for tool, arguments, named in _item_actions(three_parts, intent_flow)
        if (tool, arguments) == _FULL_CHECK
    ]
    assert full_check == [None, MADE, BOUGHT]
    assert _gates_of(three_parts, intent_flow, ADDED) == [("detail", "open")]
    assert _gates_of(three_parts, intent_flow, BOUGHT) == [("parts", "provisional")]


def _held_detail(root: Path, flow: LoadedFlow) -> TransitionState:
    """The record of `three_parts_full` at detail: the parts gate passed its full check on v1, but the sweep
    leaves an interval unproved, so the preflight refuses its human step. The detail gate went provisional on v2
    with no evidence digest, and v2's failed full check voids it in a VOID the engine can't record, which holds
    it: a refusal puts its question first. v2 lists both its checks as carried."""
    _decide(root, 14, "parts", "provisional", transition={"from": "parts", "to": "detail"})
    _bundle(root, "v1", "full", _packet(_record(root), "pass"), _manifest_sha256(root, "v1"))
    sha = build(root, "v2", carried=("validate", "full"))
    _bundle(root, "v2", "validate", _packet(_record(root), "pass"), sha, check="validate")
    _decide(
        root,
        15,
        "detail",
        "provisional",
        version="v2",
        evidence_sha256=None,
        transition={"from": "detail", "to": "bom"},
    )
    _bundle(root, "v2", "full", _packet(_record(root), "fail"), sha)
    _set_stage(root, "detail")
    return replace(_state(root, flow), facts=_Synthetic())


def test_a_refusal_gives_each_prerequisite_the_items_of_its_own_gate(
    three_parts_full: Path, intent_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The held detail gate's question is the detail gate's: it concerns the made part only, never the bought one.
    state = _held_detail(three_parts_full, intent_flow)
    gates = {gate.id: gate.state for gate in derived_gates_for(state, "v1")}
    assert (gates["parts"], gates["detail"]) == ("full_passed", "void")
    found = [(f.action.reason or "", f.item) for f in item_next_actions_for(state, "v1")]
    assert [item for reason, item in found if "gate detail stays void" in reason] == [MADE]

    # The parts human step's refusal, as the preflight gives it: the question first, from the detail gate.
    refused = check_transition(
        state, request=TransitionRequest(to=Stage.detail, version="v1", approval=_APPROVAL)
    )
    assert refused is not None and refused.reason is not None and "unproved" in refused.reason
    assert (
        refused.next_actions[0].reason is not None
        and "gate detail stays void" in refused.next_actions[0].reason
    )
    assert (refused.origins[0], refused.bindings[0]) == ("detail", "v2")


def test_a_held_gate_question_concerns_only_the_parts_its_version_holds(
    three_parts_full: Path, intent_flow: LoadedFlow
) -> None:
    # A made part added after v2 was built isn't in v2, so the detail gate's hold on v2 doesn't concern it: not as
    # the gate's own question, nor as the prerequisite the refused versionless step detail to bom gives.
    state = _held_detail(three_parts_full, intent_flow)
    _add_part(three_parts_full)
    found = [(f.action.reason or "", f.item) for f in item_next_actions_for(state)]
    assert [item for reason, item in found if "gate detail stays void" in reason] == [MADE]


def test_a_stage_question_concerns_the_parts_the_record_holds_now(
    three_parts: Path, intent_flow: LoadedFlow
) -> None:
    # The stage stands past the parts gate with no decision. The step on v1 is refused with the question for the
    # user, which is about the record as it reads now, not v1: it concerns the part added after v1 was built too.
    _set_stage(three_parts, "detail")
    _add_part(three_parts)
    found = [
        (f.action.reason or "", f.item) for f in item_next_actions_for(_read(three_parts, intent_flow), "v1")
    ]
    assert [item for reason, item in found if "stands past gate parts" in reason] == [MADE, BOUGHT, ADDED]


def _manifest_sha256(root: Path, version: str) -> str:
    return hashlib.sha256(
        (root / ".benchhand/sealed/versions" / version / "manifest.json").read_bytes()
    ).hexdigest()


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


def _assess(root: Path) -> None:
    """Give the concept selection two candidates, printed and machined."""
    path = root / "design" / "manufacturing" / "selection.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data.update(
        status="assessed",
        assessment={"input_sha256": "a" * 64, "method": "selection 1", "date": "2026-01-01"},
        candidates=[_candidate("printed"), _candidate("machined")],
    )
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def test_the_variant_gate_concerns_each_concept_variant_its_version_holds(
    lamp_arm: Path, intent_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The variant gate is approved on v1, so it concerns the candidates v1 was built with.
    _cut(lamp_arm)
    _assess(lamp_arm)
    _provisional_layout(lamp_arm)
    _derived_checks(monkeypatch, ["validate"])
    gates = derived_gates_for(_read(lamp_arm, intent_flow), "v1")
    assert {gate.id: gate.items for gate in gates}["variant"] == (
        RecordItem("concept_variant", "printed"),
        RecordItem("concept_variant", "machined"),
    )


def test_a_concept_variant_added_after_the_variant_gate_was_decided_is_not_its_item(
    three_parts: Path, intent_flow: LoadedFlow
) -> None:
    # v1 was built with no candidate, so the variant gate approved on v1 concerns none that came after.
    _assess(three_parts)
    gates = derived_gates_for(_read(three_parts, intent_flow), "v1")
    assert {gate.id: gate.items for gate in gates}["variant"] == ()
