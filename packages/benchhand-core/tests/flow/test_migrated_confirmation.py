# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Confirming a migrated gate approval through `transition`, and the freeze refusal while one stays unconfirmed
(spec 012, AP-8, plan B10; FR-041, FR-042, FR-046, FR-061, FR-065, FR-066).

The cases run `transition` on a copy of the reference lamp-arm record with the flow of `test_freeze_check`: the
analysis gate is a single human gate, and the design freeze edge to release declares no gate, so nothing the freeze
writes confirms anything and only an earlier decision can lift the block (FR-064). The analysis gate's approval
DR-011 is on v1. A migrated gate approval DR-050 then joins the record, and the next human gate is the analysis gate
again, as a person can put the stage back by hand."""

from __future__ import annotations

from pathlib import Path

import pytest
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_core.flow.definition import LoadedFlow
from benchhand_core.flow.transition import transition
from record.evidence.conftest import build

from .test_approval_scope import _record
from .test_freeze_check import (
    FREEZE_EDGE,
    MIGRATED,
    _approved_at_analysis,
    _freeze_flow,
    _subjects,
)
from .test_transition import (
    _approval_request,
    _approve,
    _decision,
    _project,
    _stage_of,
    _state,
)

PRODUCT = "design/product.yaml"
DECISIONS = "design/decisions"
CONFIRMING_GATE = """---
id: DR-060
kind: gate
title: Gate that confirms
date: 2026-12-11
status: approved
gate: intent
stage: intent
version: v1
approval: {channel: chat, by: the owner, quote: Confirmed.}
scope:
  items: []
confirms: [DR-050]
---

# Gate that confirms
"""
CONFIRMING_DESIGN = """---
id: DR-060
kind: design
title: Design decision that confirms
date: 2026-12-11
status: STATUS
confirms: [DR-050]
---

# Design decision that confirms
"""
VOIDING = """---
id: DR-061
kind: gate
title: Void
date: 2026-12-11
status: void
gate: intent
stage: intent
supersedes: [DR-060]
---

# Void
"""
UNCONFIRMED = [("approval.unconfirmed", "DR-050")]


def _stage(root: Path, stage: str) -> None:
    """Put `flow.stage` at `stage` by hand, as a person could."""
    path = root / PRODUCT
    text = path.read_text(encoding="utf-8")
    current = _stage_of(root)
    path.write_text(text.replace(f"\n  stage: {current}\n", f"\n  stage: {stage}\n", 1), encoding="utf-8")
    assert _stage_of(root) == stage


def _put(root: Path, name: str, text: str) -> None:
    (root / DECISIONS / name).write_text(text, encoding="utf-8")


@pytest.fixture
def gateless_freeze(flow_folder: Path) -> LoadedFlow:
    """The freeze edge to release has no gate, so the freeze itself confirms nothing."""
    return _freeze_flow(flow_folder, FREEZE_EDGE)


@pytest.fixture
def migrated_at_freeze(lamp_arm: Path, gateless_freeze: LoadedFlow) -> Path:
    """Approved at analysis by DR-011 and put at the design freeze, with a migrated gate approval DR-050 added."""
    _approved_at_analysis(lamp_arm, gateless_freeze)
    _put(lamp_arm, "DR-050-migrated.md", MIGRATED)
    return lamp_arm


def _approve_analysis_again(root: Path, flow: LoadedFlow) -> str | None:
    """The next human gate, the analysis gate, approved on v2 as the owner would; the stage is back at the design
    freeze afterwards. Returns the decision it wrote."""
    _stage(root, "analysis")
    build(root, "v2")
    result = _approve(_state(root, flow), version="v2", request=_approval_request())
    assert result.status is EnvelopeStatus.ok and _stage_of(root) == "critique"
    _stage(root, "design_freeze")
    return result.decision_id


def test_approving_the_next_human_gate_writes_a_gate_decision_that_confirms_exactly_the_former_approval(
    migrated_at_freeze: Path, gateless_freeze: LoadedFlow
) -> None:
    decision_id = _approve_analysis_again(migrated_at_freeze, gateless_freeze)

    assert decision_id == "DR-051"
    front = _decision(migrated_at_freeze, "DR-051")
    assert (front.gate, front.confirms) == ("analysis", ["DR-050"])


def test_a_freeze_is_refused_naming_the_migrated_decision_until_a_gate_decision_confirms_it(
    migrated_at_freeze: Path, gateless_freeze: LoadedFlow
) -> None:
    before = _project(migrated_at_freeze)

    result = transition(_state(migrated_at_freeze, gateless_freeze))

    assert result.status is EnvelopeStatus.refused and result.decision_id is None
    assert _subjects(result.findings) == UNCONFIRMED
    assert result.reason is not None and "DR-050" in result.reason
    assert _project(migrated_at_freeze) == before
    assert _stage_of(migrated_at_freeze) == "design_freeze"


def test_the_freeze_goes_through_once_the_next_human_gate_confirmed_the_migrated_decision(
    migrated_at_freeze: Path, gateless_freeze: LoadedFlow
) -> None:
    _approve_analysis_again(migrated_at_freeze, gateless_freeze)

    result = transition(_state(migrated_at_freeze, gateless_freeze))

    assert (result.status, result.findings) == (EnvelopeStatus.ok, ())
    assert _stage_of(migrated_at_freeze) == "release"


def test_an_accepted_design_decisions_confirms_lifts_the_freeze_block_the_same_way(
    migrated_at_freeze: Path, gateless_freeze: LoadedFlow
) -> None:
    _put(migrated_at_freeze, "DR-060-design.md", CONFIRMING_DESIGN.replace("STATUS", "accepted"))

    result = transition(_state(migrated_at_freeze, gateless_freeze))

    assert (result.status, result.findings) == (EnvelopeStatus.ok, ())
    assert _stage_of(migrated_at_freeze) == "release"


def test_a_confirms_on_a_rejected_design_decision_lifts_nothing_at_the_freeze(
    migrated_at_freeze: Path, gateless_freeze: LoadedFlow
) -> None:
    _put(migrated_at_freeze, "DR-060-design.md", CONFIRMING_DESIGN.replace("STATUS", "rejected"))

    result = transition(_state(migrated_at_freeze, gateless_freeze))

    assert result.status is EnvelopeStatus.refused
    assert _subjects(result.findings) == UNCONFIRMED
    assert _stage_of(migrated_at_freeze) == "design_freeze"


def test_a_confirms_on_a_gate_decision_a_void_withdraws_lifts_nothing_at_the_freeze(
    migrated_at_freeze: Path, gateless_freeze: LoadedFlow
) -> None:
    _put(migrated_at_freeze, "DR-060-gate.md", CONFIRMING_GATE)
    _put(migrated_at_freeze, "DR-061-void.md", VOIDING)

    result = transition(_state(migrated_at_freeze, gateless_freeze))

    assert result.status is EnvelopeStatus.refused
    assert _subjects(result.findings) == UNCONFIRMED
    assert _stage_of(migrated_at_freeze) == "design_freeze"


def test_a_migrated_decision_listed_after_the_gate_card_refuses_the_approval_as_stale_and_writes_nothing(
    lamp_arm: Path, gateless_freeze: LoadedFlow
) -> None:
    _approved_at_analysis(lamp_arm, gateless_freeze)
    _stage(lamp_arm, "analysis")
    build(lamp_arm, "v2")
    state = _state(lamp_arm, gateless_freeze)
    card = transition(state, version="v2", request=_approval_request())
    assert card.gate_view is not None and card.gate_view.migrated_decisions == []
    _put(lamp_arm, "DR-050-migrated.md", MIGRATED)
    before = _project(lamp_arm)
    seen = _approval_request(listing_sha256=card.gate_view.listing_sha256)

    result = transition(state, version="v2", request=seen)

    assert result.status is EnvelopeStatus.refused and result.decision_id is None
    assert [f.code for f in result.findings] == ["approval.view_stale"]
    assert result.gate_view is not None and [m.id for m in result.gate_view.migrated_decisions] == ["DR-050"]
    assert _project(lamp_arm) == before
    assert _stage_of(lamp_arm) == "analysis"
