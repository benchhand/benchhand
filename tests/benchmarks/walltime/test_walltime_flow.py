# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Wall-time benchmarks of the flow engine on the lamp-arm record: the next actions of the project, its gates, and a
transition the engine refuses. Each call reads the record and judges the shipped flow with the real CEL host, so
they do filesystem work and run on the macro runners, not in simulation. The project is at a stage no decision
approves, so no call writes."""

from __future__ import annotations

from datetime import date
from importlib.resources import files
from pathlib import Path
from typing import cast

import pytest
from benchhand_contracts.models.cel.scope_schema import ScopeSlot
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.record.common_schema import Stage
from benchhand_core.cel import CelHost
from benchhand_core.flow.boundary import WriteBoundary
from benchhand_core.flow.cel import FlowCel
from benchhand_core.flow.decision_writer import FlowDecisionWriter, declared_edges
from benchhand_core.flow.transition import (
    TransitionState,
    next_actions_for,
    transition,
)
from flow.conftest import shipped_rule_lists  # pyright: ignore[reportMissingImports]
from flow.legacy_loader import load_flow  # pyright: ignore[reportMissingImports]
from pytest_codspeed import BenchmarkFixture

FLOW_SCOPES = {
    ScopeSlot.gate_requirement: "flow.gate",
    ScopeSlot.edge_guard: "flow.edge",
    ScopeSlot.void_scope: "flow.void_scope",
    ScopeSlot.stage_check: "flow.stage_check",
}


@pytest.fixture
def state(lamp_arm: Path) -> TransitionState:
    """The lamp-arm project under the shipped flow, judged by the CEL host."""
    host = CelHost(FLOW_SCOPES)
    source = (files("benchhand_core.flow") / "data" / "flow.yaml").read_bytes()
    loaded = load_flow(source, cel=cast(FlowCel, host), rule_lists=shipped_rule_lists()).flow
    assert loaded is not None
    writer = FlowDecisionWriter(declared_edges(loaded.flow))
    return TransitionState(WriteBoundary(lamp_arm, writer), loaded, cast(FlowCel, host), date(2026, 12, 11))


# walltime-justified: each call reads the record from disk and judges the flow with the CEL host, so file reads count
def test_next_actions_for_the_project(
    state: TransitionState, bench_arch: str, benchmark: BenchmarkFixture
) -> None:
    actions = benchmark(next_actions_for, state)
    assert actions


# walltime-justified: each call reads the record from disk and judges the flow with the CEL host, so file reads count
def test_a_refused_transition(state: TransitionState, bench_arch: str, benchmark: BenchmarkFixture) -> None:
    result = benchmark(transition, state, Stage.specify)
    assert result.status is EnvelopeStatus.refused
