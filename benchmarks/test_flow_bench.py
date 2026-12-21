# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The flow engine (benchhand_core.flow.transition) on the converted lamp-arm record at its layout stage."""

from __future__ import annotations

from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_core.flow.transition import TransitionState, next_actions_for, transition
from pytest_codspeed import BenchmarkFixture


def test_flow_next_actions_for(benchmark: BenchmarkFixture, flow_state: TransitionState) -> None:
    assert next_actions_for(flow_state)  # the first call fills the parse cache and checks the setup
    benchmark(next_actions_for, flow_state)


def test_flow_transition_refused(benchmark: BenchmarkFixture, flow_state: TransitionState) -> None:
    """The stage is past gate intent with no decision that approves it, so the call refuses and writes nothing."""
    assert transition(flow_state).status is EnvelopeStatus.refused
    benchmark(transition, flow_state)
