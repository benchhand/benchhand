# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The lowered recheck threshold a transition applies (spec 013, FR-026, FR-043 and FR-058; ADR-0019 section 2; lead
ruling 12-18; bead `bhn-mol-g7o.18`), on the reference lamp-arm record, whose `flow.recheck_from` is `layout`.

A proposal earlier than the recorded threshold is written with the design decision that records it, in the call's one
record transaction; an equal or later proposal writes nothing of its own; a call that writes nothing, or a write that
is refused, leaves the threshold where it was. The recheck decision approves nothing."""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
import rfc8785
import yaml
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.record.change_impact_schema import ChangeImpact
from benchhand_contracts.models.record.common_schema import Stage
from benchhand_contracts.models.record.decision_schema import DesignDecision
from benchhand_core.flow import transition as transition_module
from benchhand_core.flow.definition import LoadedFlow
from benchhand_core.flow.facts import NoLateFacts
from benchhand_core.flow.recheck_threshold import Lowered, lowered_threshold
from benchhand_core.flow.transition import TransitionState, transition
from benchhand_core.record.evidence.view import view
from benchhand_core.record.model import Decision
from benchhand_core.record.store import decision_from_text
from benchhand_core.record.validate import validate

from .test_transition import (
    PRODUCT,
    _approve_gates_before_bom,
    _bom_edge_flow,
    _decide,
    _derived_checks,
    _project,
    _record,
    _staged_record,
    _state,
    _written,
)
from .test_transition import intent_flow as intent_flow  # noqa: F401 - the fixture

INDEX = "design/decisions/index.md"
RECHECK_FILE = "design/decisions/DR-016-recheck-threshold.md"


def _impact(proposed: str | None) -> dict[str, Any]:
    """A `flow.impact` payload since v1 whose `proposed_recheck_from` is `proposed` (absent for None)."""
    payload: dict[str, Any] = {
        "since": {"version": "v1", "manifest_sha256": "a" * 64},
        "status": "impact",
        "incomplete": [],
        "recheck": {"status": "complete", "stages": ["intent", "layout"]},
        "changed": {"LMP-0002": ["geometry"], "LMP-0001": ["material", "geometry"]},
        "additions": ["LMP-0009"],
        "removals": ["IF-001"],
        "stale_obligations": {},
        "stale_evidence": {},
        "carry_forward": [],
        "selection": {"compared": True, "changed": False},
        "affected_parts": [],
        "truncated": {},
        "findings": [],
    }
    if proposed is not None:
        payload["proposed_recheck_from"] = proposed
    return payload


# The sha256 of the RFC 8785 canonical JSON of `_impact("intent")`.
INTENT_IMPACT = "e4b27d737f349aa0251445dc54f959ded88d9c66bffacb0b2c05d420d9e119b3"


class _Impact(NoLateFacts):
    """Spec 013's latest comparison: the payload `_impact(proposed)`."""

    def __init__(self, proposed: str | None) -> None:
        self.payload = _impact(proposed)

    def change_impact(self) -> ChangeImpact | None:
        return ChangeImpact.model_validate(self.payload)


def _flow_of(root: Path) -> dict[str, Any]:
    return yaml.safe_load((root / PRODUCT).read_text(encoding="utf-8"))["flow"]


def _bom_state(root: Path, flow_folder: Path, proposed: str | None) -> TransitionState:
    """The lamp-arm record at `bom`, every gate behind it approved, its plain edge to `analysis` open, and a
    comparison that proposes `proposed`."""
    flow = _bom_edge_flow(flow_folder)
    _approve_gates_before_bom(
        root, detail={"status": "approved", "transition": {"from": "detail", "to": "bom"}}
    )
    return replace(_state(root, flow), facts=_Impact(proposed))


def _decision(root: Path, path: str) -> Decision:
    return decision_from_text(Path(path).name, (root / path).read_text(encoding="utf-8"))


def _front(root: Path, path: str) -> dict[str, Any]:
    return _decision(root, path).front.model_dump(mode="json", by_alias=True, exclude_none=True)


def test_the_impact_digest_is_the_sha256_of_the_payloads_canonical_json() -> None:
    assert hashlib.sha256(rfc8785.dumps(_impact("intent"))).hexdigest() == INTENT_IMPACT


def test_a_lower_proposal_writes_its_decision_and_lowers_recheck_from_in_one_transaction(
    lamp_arm: Path, flow_folder: Path
) -> None:
    state = _bom_state(lamp_arm, flow_folder, "intent")
    before = _project(lamp_arm)

    result = transition(state, to=Stage.analysis)

    assert (result.status, result.stage, result.decision_id) == (EnvelopeStatus.ok, Stage.analysis, None)
    assert set(_written(before, lamp_arm)) == {PRODUCT, RECHECK_FILE, INDEX}
    assert (_flow_of(lamp_arm)["stage"], _flow_of(lamp_arm)["recheck_from"]) == ("analysis", "intent")
    assert _front(lamp_arm, RECHECK_FILE) == {
        "id": "DR-016",
        "kind": "design",
        "title": "Recheck from intent (was layout)",
        "date": "2026-12-11",
        "status": "accepted",
        "decision_makers": ["benchhand flow engine"],
        "recheck": {"from": "layout", "to": "intent", "impact": INTENT_IMPACT},
    }
    body = _decision(lamp_arm, RECHECK_FILE).body
    assert "Changed subjects: LMP-0001, LMP-0002." in body
    assert "Removed subjects: IF-001." in body
    assert f"the change impact since v1, sha256 {INTENT_IMPACT}" in body


def test_a_lower_proposal_is_written_before_the_steps_own_decision(
    lamp_arm: Path, intent_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch
) -> None:
    _staged_record(lamp_arm)
    _derived_checks(monkeypatch, ["validate"])
    state = replace(_state(lamp_arm, intent_flow), facts=_Impact("specify"))

    result = transition(state, to=Stage.parts, version="v1")

    assert (result.status, result.decision_id, result.stage) == (EnvelopeStatus.ok, "DR-014", Stage.parts)
    assert (_flow_of(lamp_arm)["stage"], _flow_of(lamp_arm)["recheck_from"]) == ("parts", "specify")
    recheck = _front(lamp_arm, "design/decisions/DR-013-recheck-threshold.md")
    assert (recheck["title"], recheck["recheck"]["from"], recheck["recheck"]["to"]) == (
        "Recheck from specify (was layout)",
        "layout",
        "specify",
    )
    assert (
        _front(lamp_arm, "design/decisions/DR-014-layout-freeze-provisional-on-v1.md")["gate"]
        == "layout_freeze"
    )


@pytest.mark.parametrize("proposed", ["layout", "parts", None])
def test_an_equal_later_or_absent_proposal_writes_no_decision_and_keeps_recheck_from(
    lamp_arm: Path, flow_folder: Path, proposed: str | None
) -> None:
    state = _bom_state(lamp_arm, flow_folder, proposed)
    before = _project(lamp_arm)

    result = transition(state, to=Stage.analysis)

    assert (result.status, result.stage, result.decision_id) == (EnvelopeStatus.ok, Stage.analysis, None)
    assert set(_written(before, lamp_arm)) == {PRODUCT}
    assert (_flow_of(lamp_arm)["stage"], _flow_of(lamp_arm)["recheck_from"]) == ("analysis", "layout")


def test_a_refused_call_writes_no_lowered_threshold(lamp_arm: Path, flow_folder: Path) -> None:
    flow = _bom_edge_flow(flow_folder)
    _approve_gates_before_bom(lamp_arm, detail={"status": "provisional"})
    before = _project(lamp_arm)

    result = transition(replace(_state(lamp_arm, flow), facts=_Impact("intent")), to=Stage.analysis)

    assert result.status is EnvelopeStatus.refused
    assert _project(lamp_arm) == before


def _not_lowering(impact: ChangeImpact | None, recorded: Stage, today: Any) -> Lowered | None:
    """`lowered_threshold`, with the decision's pair turned into one that doesn't lower: an engine bug the writer
    catches."""
    found = lowered_threshold(impact, recorded, today)
    assert found is not None
    front = found.decision.front
    assert isinstance(front, DesignDecision) and front.recheck is not None
    bad = front.model_copy(update={"recheck": front.recheck.model_copy(update={"to": recorded})})
    return replace(found, decision=replace(found.decision, front=bad))


def test_a_lowered_threshold_whose_decision_is_refused_is_not_written(
    lamp_arm: Path, flow_folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = _bom_state(lamp_arm, flow_folder, "intent")
    before = _project(lamp_arm)
    lowering: Callable[..., Lowered | None] = _not_lowering
    monkeypatch.setattr(transition_module, "lowered_threshold", lowering)

    result = transition(state, to=Stage.analysis)

    assert result.status is EnvelopeStatus.error
    assert [(f.code, f.pointer) for f in result.findings] == [("decision.recheck_not_lower", "/recheck")]
    assert _project(lamp_arm) == before
    assert _flow_of(lamp_arm)["recheck_from"] == "layout"


def _cite_in_product(root: Path, key: str, value: dict[str, Any]) -> None:
    product = yaml.safe_load((root / PRODUCT).read_text(encoding="utf-8"))
    product["flow"][key] = value
    (root / PRODUCT).write_text(yaml.safe_dump(product, sort_keys=False), encoding="utf-8")


def test_a_recheck_decision_approves_nothing(lamp_arm: Path, flow_folder: Path) -> None:
    assert (
        transition(_bom_state(lamp_arm, flow_folder, "intent"), to=Stage.analysis).status is EnvelopeStatus.ok
    )
    record = _record(lamp_arm)
    assert record.decisions["DR-016"].front.status.value == "accepted"

    assert record.decisions["DR-016"].approves is False
    assert "DR-016" not in view(record).approved
    assert "DR-015" in view(record).approved

    _cite_in_product(lamp_arm, "frozen", {"version": "v1", "manifest_sha256": "b" * 64, "decision": "DR-016"})
    _cite_in_product(lamp_arm, "profile", {**_flow_of(lamp_arm)["profile"], "decision": "DR-016"})
    _decide(
        lamp_arm, 17, "detail", "approved", relaxation="DR-016", transition={"from": "detail", "to": "bom"}
    )
    refused = sorted(
        (finding.path, finding.pointer, finding.message)
        for finding in validate(lamp_arm)
        if finding.code == "decision.not_approving"
    )

    named = (
        "design decision with status accepted that records a lowered recheck threshold and approves nothing"
    )
    assert refused == [
        (
            "design/decisions/DR-017-detail-approved.md",
            "/relaxation",
            f"DR-017 cites DR-016 in relaxation, a {named}; the cited decision must approve: a gate approved or a "
            "design decision accepted",
        ),
        (
            PRODUCT,
            "/flow/frozen/decision",
            f"flow/frozen cites DR-016, a {named}; only an approving decision freezes a version: a gate approved or "
            "a design decision accepted",
        ),
        (
            PRODUCT,
            "/flow/profile/decision",
            f"flow/profile cites DR-016, a {named}; only an approving decision sets the flow profile: a gate "
            "approved or a design decision accepted",
        ),
    ]
