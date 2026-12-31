# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Guide units: a unit names one record item, and the guide lists only what the engine's state says concerns it
(spec 008, B5; FR-016, FR-017; SC-006; research R15; critique C5; checklist CHK029).

The record's items and each item's next actions come from the fixture engine of ``test_guide_service``.
STUB(bhn-zpzs): spec 001's engine replaces it."""

from __future__ import annotations

from typing import Any

from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction, EnvelopeStatus
from benchhand_contracts.models.record.common_schema import Stage
from benchhand_core.guide.service import ActionConcern, FlowState, NoProject, RecordItem, render_fragment
from benchhand_core.record.finding import Finding, Severity

from .test_guide_service import (
    LIVE_CHECK,
    GateRecord,
    action,
    call,
    job_handle,
    listed_by_fragment,
    read_gate_states,
)

DESIGNER = "cad-part-designer"
FIRST = RecordItem("part", "PN-0001")
SECOND = RecordItem("part", "PN-0002")
VARIANT = RecordItem("concept_variant", "A")
TWIN_PART = RecordItem("part", "PN-0003")
TWIN_VARIANT = RecordItem("concept_variant", "PN-0003")
ITEMS = [FIRST, SECOND, VARIANT, TWIN_PART, TWIN_VARIANT]

TRANSITION = action("flow.advance", {"gate": "parts"}, needs_user=True)
FIRST_VALIDATE = action(LIVE_CHECK, {"part": "PN-0001"})
FIRST_SHOW = action("record.edit", {"path": "parts/PN-0001/part.toml"})
SECOND_BLOCKER = action("record.write_decision", {"title": "PN-0002"}, needs_user=True)


def finding(code: str, subject: str | None) -> Finding:
    if subject is None:
        return Finding(code=code, severity=Severity.warning, path="design/parts", message=code)
    return Finding(code=code, severity=Severity.warning, path="design/parts", subject=subject, message=code)


def parts_state(**changes: Any) -> FlowState:
    """The parts stage. The parts gate concerns both parts, the detail gate only the second, and the intent gate
    the project as a whole; the first part's layout gate is approved. The transition result's actions come first
    globally, and each part has its own actions."""
    records = [
        GateRecord("parts", "open", items=(FIRST, SECOND)),
        GateRecord("detail", "open", items=(SECOND,)),
        GateRecord("layout_freeze", "approved", items=(FIRST,)),
        GateRecord("intent", "provisional", version="v1"),
    ]
    fields: dict[str, Any] = {
        "stage": Stage.parts,
        "gates": read_gate_states(records),
        "next_actions": [TRANSITION, SECOND_BLOCKER, action("record.read")],
        "checks": [LIVE_CHECK],
        "items": ITEMS,
        "item_actions": [
            ActionConcern(action=FIRST_VALIDATE, item=FIRST),
            ActionConcern(action=FIRST_SHOW, item=FIRST),
            ActionConcern(action=SECOND_BLOCKER, item=SECOND),
        ],
        "findings": [
            finding("record.part_incomplete", "PN-0001"),
            finding("record.part_incomplete", "PN-0002"),
            finding("record.bom_stale", None),
        ],
    }
    return FlowState(**(fields | changes))


def listed(actions: list[EnvelopeNextAction]) -> list[tuple[str, dict[str, Any] | None]]:
    return [(item.tool, item.arguments) for item in actions]


def gate_names(payload: dict[str, Any]) -> list[str]:
    return [gate["gate"] for gate in payload["open_gates"]]


def test_part_unit_narrows() -> None:
    result = call(parts_state(), role=DESIGNER, unit="PN-0001")
    envelope = result.envelope
    assert envelope.status is EnvelopeStatus.ok
    assert result.engine.reads == 1
    assert result.payload["unit"] == "PN-0001"
    assert result.payload["steps"] == render_fragment(Stage.parts, DESIGNER)
    assert result.payload["open_gates"] == [{"gate": "parts", "state": "open"}]
    assert [(item.code, item.subject) for item in envelope.findings] == [
        ("record.part_incomplete", "PN-0001")
    ]
    assert listed(envelope.next_actions) == listed([FIRST_VALIDATE, FIRST_SHOW])
    tools = [tool["tool"] for tool in result.payload["tools"]]
    assert "record.edit" not in listed_by_fragment(result.payload["steps"])
    assert "record.edit" in tools
    assert "record.write_decision" not in listed_by_fragment(result.payload["steps"])
    assert "record.write_decision" not in tools


def test_unit_action_turned_off_left_out() -> None:
    result = call(parts_state(checks_off=frozenset({LIVE_CHECK})), role=DESIGNER, unit="PN-0001")
    assert listed(result.envelope.next_actions) == listed([FIRST_SHOW])


def test_unit_unknown_refused() -> None:
    result = call(parts_state(), role=DESIGNER, unit="PN-0009")
    envelope = result.envelope
    assert envelope.status is EnvelopeStatus.refused
    assert [(item.code, item.subject) for item in envelope.findings] == [("guide.unit_unknown", "PN-0009")]
    assert envelope.reason is not None
    assert '"PN-0009"' in envelope.reason
    assert [(item.tool, item.arguments, item.needs_user) for item in envelope.next_actions] == [
        ("flow.guide", {"role": DESIGNER}, False)
    ]
    assert envelope.payload is None


def test_unit_unknown_without_project_refused() -> None:
    no_project = NoProject(next_actions=[action("project.open", {"path": "."}, needs_user=True)])
    envelope = call(no_project, unit="PN-0001").envelope
    assert envelope.status is EnvelopeStatus.refused
    assert [item.code for item in envelope.findings] == ["guide.unit_unknown"]
    assert listed(envelope.next_actions) == [("flow.guide", {})]


def test_unit_ambiguous_refused() -> None:
    envelope = call(parts_state(), role=DESIGNER, unit="PN-0003").envelope
    assert envelope.status is EnvelopeStatus.refused
    assert [(item.code, item.subject) for item in envelope.findings] == [("guide.unit_ambiguous", "PN-0003")]
    assert envelope.reason is not None
    assert 'part "PN-0003"' in envelope.reason
    assert 'concept variant "PN-0003"' in envelope.reason
    assert [(item.tool, item.arguments, item.needs_user) for item in envelope.next_actions] == [
        ("flow.guide", {"role": DESIGNER}, False)
    ]
    assert envelope.payload is None


def test_unrelated_global_blocker_excluded() -> None:
    whole = call(parts_state(), role=DESIGNER).envelope
    assert listed(whole.next_actions)[:2] == listed([TRANSITION, SECOND_BLOCKER])
    unit = call(parts_state(), role=DESIGNER, unit="PN-0001")
    assert listed([SECOND_BLOCKER])[0] not in listed(unit.envelope.next_actions)
    assert listed([TRANSITION])[0] not in listed(unit.envelope.next_actions)
    assert "intent" not in gate_names(unit.payload)
    assert "detail" not in gate_names(unit.payload)


def test_equal_argument_value_not_enough() -> None:
    """A global action whose argument equals the unit, but which the engine ties to no item, isn't the unit's."""
    lookalike = action("record.add_evidence", {"part": "PN-0001"})
    state = parts_state(
        next_actions=[lookalike, TRANSITION],
        item_actions=[ActionConcern(action=FIRST_SHOW, item=FIRST)],
    )
    envelope = call(state, role=DESIGNER, unit="PN-0001").envelope
    assert listed(envelope.next_actions) == listed([FIRST_SHOW])


def test_shared_gate_listed() -> None:
    first = call(parts_state(), role=DESIGNER, unit="PN-0001").payload
    second = call(parts_state(), role=DESIGNER, unit="PN-0002").payload
    assert gate_names(first) == ["parts"]
    assert gate_names(second) == ["parts", "detail"]


def test_nothing_for_unit() -> None:
    """With nothing open for the item, the guidance says so, and no other item's action or job follow-up shows."""
    result = call(parts_state(jobs=[job_handle("job-1")]), role="cad-concept-designer", unit="A")
    envelope = result.envelope
    assert envelope.status is EnvelopeStatus.ok
    assert result.payload["unit"] == "A"
    assert result.payload["open_gates"] == []
    assert envelope.next_actions == []
    assert [(item.code, item.subject, item.severity) for item in envelope.findings] == [
        ("guide.unit_nothing_open", "A", Severity.info)
    ]
    assert envelope.guidance is not None
    assert 'guide.unit_nothing_open on "A"' in envelope.guidance


def test_unit_and_global_compared_separately() -> None:
    """SC-006, in-process part: the global call's first action is the transition result's, and the unit call's is
    the engine's first action for the unit, though the two differ."""
    state = parts_state()
    whole = call(state, role=DESIGNER).envelope
    unit = call(state, role=DESIGNER, unit="PN-0002").envelope
    assert listed(whole.next_actions[:1]) == listed([state.next_actions[0]])
    assert listed(unit.next_actions[:1]) == listed([SECOND_BLOCKER])
    assert listed(whole.next_actions[:1]) != listed(unit.next_actions[:1])
