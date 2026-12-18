# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Next actions from the gate state (spec 001, FR-038 to FR-041; research R13; US6; SC-007), on the reference
lamp-arm record. Each case puts a copy of the record in one gate state, through the decisions, the stage and the
check bundles a project holds, derives the gate state as a call reads it (`gate_context`), and asks the engine for its
next actions. The cases after a refusal run `transition` first, so the gate state is the one the refused call left."""

from __future__ import annotations

from pathlib import Path

import pytest
from benchhand_contracts import violations
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction
from benchhand_contracts.models.record.common_schema import Stage
from benchhand_core.flow.definition import LoadedFlow
from benchhand_core.flow.facts import FactReader, NoLateFacts
from benchhand_core.flow.next_actions import next_actions, stage_findings, stage_line, unapproved_edges
from benchhand_core.flow.transition import transition
from record.evidence.conftest import build_legacy as build

from .test_transition import (
    PRODUCT,
    _at,
    _bundle,
    _decide,
    _derive,
    _packet,
    _record,
    _refused_with,
    _stage_of,
    _staged_record,
    _state,
)
from .test_transition import intent_flow as intent_flow  # noqa: F401 - the fixture

NEXT_ACTION = (
    "https://benchhand.github.io/benchhand/contracts/envelope/envelope.schema.json#/$defs/EnvelopeNextAction"
)


def _next(
    root: Path, flow: LoadedFlow, version: str | None, *labels: str, reader: FactReader | None = None
) -> tuple[EnvelopeNextAction, ...]:
    """The next actions of the record at `root` as a call on `version` reads it, its versions `labels` read."""
    context = _derive(root, flow, reader or NoLateFacts(), *labels)
    return next_actions(context, version)


def _calls(actions: tuple[EnvelopeNextAction, ...]) -> list[tuple[str, dict[str, str] | None, bool]]:
    return [(action.tool, action.arguments, action.needs_user) for action in actions]


def _valid(actions: tuple[EnvelopeNextAction, ...]) -> None:
    """Each action validates as `EnvelopeNextAction` on the wire."""
    for action in actions:
        wire = action.model_dump(mode="json", exclude_none=True)
        assert violations(NEXT_ACTION, wire) == [], wire


def _provisional_layout(root: Path) -> str:
    """The record at `parts`: the gates before layout_freeze approved, v1 built with its fast check passing, and
    layout_freeze's provisional decision DR-013 on v1 for its edge; returns v1's manifest sha256."""
    sha = _staged_record(root)
    _decide(root, 13, "layout_freeze", "provisional", transition={"from": "layout", "to": "parts"})
    _at(root, "parts")
    return sha


# --- after a refusal (FR-039; SC-007) ----------------------------------------------------------------------------


def test_after_a_transition_refused_past_a_missing_step_the_first_action_is_that_step_with_its_to_and_version(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    _at(lamp_arm, "intent")
    build(lamp_arm)
    refused = transition(_state(lamp_arm, intent_flow), to=Stage.concept, version="v1")
    _refused_with(refused, stage="intent")

    actions = _next(lamp_arm, intent_flow, "v1", "v1")

    assert _calls(actions) == [("flow.transition", {"to": "specify", "version": "v1"}, True)]
    assert actions[0].reason == "Take the next step: intent to specify through gate intent."
    _valid(actions)


def test_on_a_stage_edited_past_unapproved_gates_the_first_action_is_the_first_missing_step(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    # flow.stage edited by hand to detail, past intent, variant and layout_freeze, none of them approved.
    _at(lamp_arm, "detail")
    build(lamp_arm)
    refused = transition(_state(lamp_arm, intent_flow), to=Stage.release, version="v1")
    _refused_with(refused, stage="detail")

    actions = _next(lamp_arm, intent_flow, "v1", "v1")

    assert _calls(actions) == [("flow.transition", {"to": "specify", "version": "v1"}, True)]
    assert actions[0].reason == "Take the missing step: intent to specify through gate intent."
    _valid(actions)


def test_a_human_gate_refused_without_an_approval_names_its_transition_and_needs_the_user(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    _at(lamp_arm, "intent")
    build(lamp_arm)
    refused = transition(_state(lamp_arm, intent_flow), to=Stage.specify, version="v1")
    _refused_with(refused, stage="intent")
    assert [finding.code for finding in refused.findings] == ["decision.approval_missing"]

    actions = _next(lamp_arm, intent_flow, "v1", "v1")

    assert _calls(actions) == [("flow.transition", {"to": "specify", "version": "v1"}, True)]
    _valid(actions)


# --- after a check (FR-040) --------------------------------------------------------------------------------------


def test_a_passing_full_check_that_leaves_a_human_gate_open_lists_its_transition_first_needing_the_user(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    sha = _provisional_layout(lamp_arm)
    _bundle(lamp_arm, "v1", "full", _packet(_record(lamp_arm), "pass"), sha)

    actions = _next(lamp_arm, intent_flow, "v1", "v1")

    # layout_freeze's human step on its provisional version, then the provisional step of parts, out of the stage.
    assert _calls(actions) == [
        ("flow.transition", {"to": "parts", "version": "v1"}, True),
        ("flow.transition", {"to": "detail", "version": "v1"}, False),
    ]
    assert actions[0].reason == (
        "Take the human step the passing full check opened: layout to parts through gate layout_freeze."
    )
    _valid(actions)


def test_before_the_full_check_passes_a_provisional_gate_lists_its_full_check(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    _provisional_layout(lamp_arm)

    actions = _next(lamp_arm, intent_flow, "v1", "v1")

    assert _calls(actions) == [
        ("checks.run", {"version": "v1", "check": "full"}, False),
        ("flow.transition", {"to": "detail", "version": "v1"}, False),
    ]
    _valid(actions)


def test_passing_fast_checks_on_a_staged_gate_list_the_provisional_step_with_its_version_first_without_the_user(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    _staged_record(lamp_arm)  # at layout, v1's fast check `assembly` passing, layout_freeze open

    actions = _next(lamp_arm, intent_flow, "v1", "v1")

    assert _calls(actions) == [("flow.transition", {"to": "parts", "version": "v1"}, False)]
    assert actions[0].reason == "Take the next step: layout to parts through gate layout_freeze."
    _valid(actions)


# --- after a VOID (FR-017; critique C6) --------------------------------------------------------------------------


def test_after_a_pending_void_the_first_action_is_the_reopened_gates_step_on_a_new_version(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    sha = _provisional_layout(lamp_arm)
    _bundle(lamp_arm, "v1", "full", _packet(_record(lamp_arm), "fail"), sha)
    build(lamp_arm, "v2")

    on_v2 = _next(lamp_arm, intent_flow, "v2", "v1", "v2")
    on_v1 = _next(lamp_arm, intent_flow, "v1", "v1", "v2")

    # The failing full check voids layout_freeze on v1 and reads the stage back at layout; v1 never passes again,
    # so a result on v1 names no version.
    assert _stage_of(lamp_arm) == "parts"
    assert _calls(on_v2) == [("flow.transition", {"to": "parts", "version": "v2"}, False)]
    assert (
        on_v2[0].reason == "Take the reopened gate's first step: layout to parts through gate layout_freeze."
    )
    assert _calls(on_v1) == [("flow.transition", {"to": "parts"}, False)]
    _valid((*on_v2, *on_v1))


def test_after_a_recorded_void_the_first_action_is_the_reopened_gates_step(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    # layout_freeze provisional (DR-013) and approved (DR-014) on v1, parts approved on v1 (DR-015), then
    # layout_freeze voided on v1 (DR-016), which reopens parts; the VOID left the stage at layout.
    _staged_record(lamp_arm)
    _decide(lamp_arm, 13, "layout_freeze", "provisional", transition={"from": "layout", "to": "parts"})
    _decide(lamp_arm, 14, "layout_freeze", "approved", transition={"from": "layout", "to": "parts"})
    _decide(lamp_arm, 15, "parts", "approved", transition={"from": "parts", "to": "detail"})
    _decide(
        lamp_arm,
        16,
        "layout_freeze",
        "void",
        supersedes=["DR-013"],
        transition={"from": "layout", "to": "parts"},
    )
    build(lamp_arm, "v2")

    actions = _next(lamp_arm, intent_flow, "v2", "v1", "v2")

    assert _calls(actions) == [("flow.transition", {"to": "parts", "version": "v2"}, False)]
    assert (
        actions[0].reason
        == "Take the reopened gate's first step: layout to parts through gate layout_freeze."
    )
    _valid(actions)


def test_a_gate_whose_pending_void_the_engine_cant_record_is_never_named_and_asks_the_user(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    # DR-013 holds no evidence digest (the 2.0.0 shape), so the VOID v1's failed full check forms can't be recorded.
    sha = _staged_record(lamp_arm)
    _decide(
        lamp_arm,
        13,
        "layout_freeze",
        "provisional",
        evidence_sha256=None,
        transition={"from": "layout", "to": "parts"},
    )
    _at(lamp_arm, "parts")
    _bundle(lamp_arm, "v1", "full", _packet(_record(lamp_arm), "fail"), sha)

    actions = _next(lamp_arm, intent_flow, "v2", "v1")

    assert _calls(actions) == [("flow.guide", None, True)]
    assert actions[0].reason.startswith("Ask the user how to go on: gate layout_freeze stays void on v1")
    assert "The hold ends once a VOID of DR-013 is on the record" in actions[0].reason
    _valid(actions)


# --- the engine's findings (FR-041) ------------------------------------------------------------------------------


def test_every_engine_finding_of_a_stage_past_unapproved_gates_carries_its_subject_and_path_line(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    _at(lamp_arm, "detail")

    refused = transition(_state(lamp_arm, intent_flow), to=Stage.release)
    context = _derive(lamp_arm, intent_flow, NoLateFacts())
    behind = unapproved_edges(intent_flow, context.gates, Stage.detail)
    found = stage_findings(behind, stage_line((lamp_arm / PRODUCT).read_text(encoding="utf-8")))

    expected = [
        ("flow.stage.unapproved", "intent", "design/product.yaml", 12),
        ("flow.stage.unapproved", "variant", "design/product.yaml", 12),
        ("flow.stage.unapproved", "layout_freeze", "design/product.yaml", 12),
        ("flow.stage.unapproved", "parts", "design/product.yaml", 12),
    ]
    assert [(f.code, f.subject, f.path, f.line) for f in refused.findings] == expected
    assert [(f.code, f.subject, f.path, f.line) for f in found] == expected


@pytest.mark.parametrize(
    "text", [None, "flow: [", "flow:\n  recheck_from: layout\n"], ids=["none", "bad", "absent"]
)
def test_no_stage_line_is_named_that_the_text_cant_tell(text: str | None) -> None:
    assert stage_line(text) is None
