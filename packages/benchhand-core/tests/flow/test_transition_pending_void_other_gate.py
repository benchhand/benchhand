# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A step through another gate while a pending VOID the engine can't record holds layout_freeze (bhn-tw6t2, mutmut
"no tests"; FR-017, `_check_hidden`).

The step is judged against the record its write would leave: its decision under the next id and the stage it writes.
The caller's flow declares a layout-to-layout step through the intent gate, so no gate behind the stage is skipped
and the held gate's own step stays refused (`test_transition_void.py`). Such a step hides nothing and revives no
withdrawn approval, so it is taken, and the pending VOID stays pending after it."""

from __future__ import annotations

from pathlib import Path

import pytest
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.record.common_schema import Stage
from benchhand_core.gateflow.definition import LoadedFlow

from .test_transition_void import _unrecordable_layout
from .transition_support import (
    _approval_request,
    _approve,
    _decision,
    _gates,
    _project,
    _stage_of,
    _state,
    _with_edge,
    _written,
)
from .transition_support import flow as flow  # noqa: F401 - the fixture
from .transition_support import intent_flow as intent_flow  # noqa: F401 - the fixture

SAME_STAGE = {"from": "layout", "to": "layout", "gate": "intent"}


@pytest.mark.parametrize("design_freeze", [False, True], ids=["one-gate-open", "design-freeze-reopened"])
def test_a_step_through_another_gate_is_taken_and_leaves_the_pending_void_pending(
    lamp_arm: Path, intent_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch, *, design_freeze: bool
) -> None:
    _unrecordable_layout(lamp_arm, monkeypatch, design_freeze=design_freeze)
    flow = _with_edge(intent_flow, SAME_STAGE)
    before = _project(lamp_arm)
    open_before = {
        gate: state.state
        for gate, state in _gates(lamp_arm, flow, None, "v1", "v2").items()
        if state.state in ("open", "void")
    }
    assert open_before["layout_freeze"] == "void"

    result = _approve(_state(lamp_arm, flow), to=Stage.layout, version="v2", request=_approval_request())

    taken = "DR-015" if design_freeze else "DR-014"
    assert (result.status, result.decision_id) == (EnvelopeStatus.ok, taken), result.reason
    assert [finding.code for finding in result.findings] == []
    written = _decision(lamp_arm, taken)
    assert (written.gate, written.status.value, written.version) == ("intent", "approved", "v2")
    assert sorted(_written(before, lamp_arm)) == [
        f"design/decisions/{taken}-intent-approved-on-v2.md",
        "design/decisions/index.md",
        "design/product.yaml",
    ]
    assert _stage_of(lamp_arm) == "layout"
    after = _gates(lamp_arm, flow, None, "v1", "v2")
    assert {gate: after[gate].state for gate in open_before} == open_before
    assert (after["layout_freeze"].version, after["layout_freeze"].pending_void) == ("v1", True)
