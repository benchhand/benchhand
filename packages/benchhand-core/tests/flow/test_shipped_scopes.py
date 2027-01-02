# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The shipped flow's conditions against the `flow.condition` scope (design-v8.7 section 5, Flow graph; M2.13;
spec 002, FR-014 and FR-036): each checks as bool on the real host, and the scope reads the fields of
`FlowConditionActivation` and no others."""

from __future__ import annotations

import tomllib

import pytest
from benchhand_contracts import schema_at
from benchhand_contracts.models.cel.scope_schema import ScopeSlot
from benchhand_core.cel import CelHost
from benchhand_core.cel.host import PACKAGED_PROFILES
from benchhand_core.cel.profile import read_scope_declaration
from benchhand_core.flow.cel import CONDITION_SCOPE, HostFlowCel
from benchhand_core.flow.loader import load_flow, shipped_source

ACTIVATION = "https://benchhand.dev/contracts/flow/activation.schema.json"
FACTS = ["stage", "record", "version", "build", "requirements", "decisions", "rules"]


def _shipped_conditions() -> list[tuple[str, str]]:
    load = load_flow(shipped_source(), cel=HostFlowCel(), checks=set(), rule_exists=lambda path: False)
    flow = load.flow.flow if load.flow is not None else None
    assert flow is not None, load.issues
    return [
        (f"/transitions/{index}/when/{position}/cel", condition.cel)
        for index, edge in enumerate(flow.transitions or ())
        for position, condition in enumerate(edge.when or ())
    ]


def test_every_shipped_condition_checks_as_bool_against_the_flow_condition_scope() -> None:
    host = CelHost({ScopeSlot.flow_condition: CONDITION_SCOPE})
    conditions = _shipped_conditions()
    written = [
        f"/transitions/{index}/when/{position}/cel"
        for index, edge in enumerate(tomllib.loads(shipped_source().decode())["transitions"])
        for position, _condition in enumerate(edge.get("when", ()))
    ]
    assert written and [pointer for pointer, _text in conditions] == written
    for pointer, text in conditions:
        result = host.check(ScopeSlot.flow_condition, text)
        assert (result.issues, result.output_type) == ((), "bool"), pointer
        assert result.program is not None, pointer


def test_the_flow_condition_scope_reads_the_seven_facts_of_section_5() -> None:
    declaration = read_scope_declaration(PACKAGED_PROFILES, CONDITION_SCOPE)
    assert declaration.slot is ScopeSlot.flow_condition
    assert [variable.name for variable in declaration.variables] == FACTS
    model = schema_at(ACTIVATION)["$defs"]["FlowConditionActivation"]
    assert list(model["properties"]) == FACTS
    assert model["required"] == ["stage", "record", "requirements", "decisions", "rules"]


@pytest.mark.parametrize(
    "fact", ["use_case", "profile", "gates", "critique", "light_review", "answer", "policy"]
)
def test_a_fact_v8_dropped_is_no_field_of_the_scope(fact: str) -> None:
    result = HostFlowCel().check(ScopeSlot.flow_condition, f"{fact}.present")
    assert result.program is None and result.issues


def test_a_published_example_activation_is_one_the_scope_accepts() -> None:
    example = schema_at(ACTIVATION)["$defs"]["FlowConditionActivation"]["examples"][0]
    cel = HostFlowCel()
    program = cel.check(
        ScopeSlot.flow_condition, 'rules.outputs.fidelity == "F1" && stage.index == 2'
    ).program
    assert cel.eval(program, example) is True
