# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The prototype's flow conditions as the shipped flow.toml states them over v8's facts (design-v8.7 section 5;
M2.13), evaluated on spec 002's typed host against literal activations. A condition on a fact that is absent is
unknown, never true (constitution V): the host gives no value, and a caller reads none as unmet.

The prototype's conditions on gates, answers, seals and light reviews retire with those facts (docs/phases/m2-13.md)."""

from __future__ import annotations

import copy
from collections.abc import Mapping
from typing import Any

import pytest
from benchhand_contracts.models.cel.scope_schema import ScopeSlot
from benchhand_core.cel.host import CelHost
from benchhand_core.flow.cel import CONDITION_SCOPE, HostFlowCel
from benchhand_core.flow.definition import LoadedFlow
from benchhand_core.flow.loader import load_flow, shipped_source

PASS = {"check": "readback", "subject": "LMP-0001", "status": "pass"}
REGIONAL = {
    "check": "fea.strength",
    "subject": "LMP-0001/arm",
    "status": "unknown",
    "reason": "fea.strength_regional",
}
"""What a converged FEA case gives for strength (bead bhn-1n1pz): regional strength only, never a pass."""
ACTIVATION: dict[str, Any] = {
    "stage": {"id": "layout", "index": 4},
    "record": {"requirements": ["REQ-101"], "interfaces": ["INT-001"], "parts": ["LMP-0001"]},
    "version": {"name": "v1.0.0", "save_checks": [{**PASS, "check": "schema"}]},
    "build": {
        "checks": [
            {**PASS, "check": "readback"},
            {**PASS, "check": "joint_sweep"},
            dict(REGIONAL),
            {**PASS, "check": "outputs_present"},
        ]
    },
    "requirements": {"items": [{"id": "REQ-101", "priority": "must", "outcome": "met"}]},
    "decisions": {"items": []},
    "rules": {"outputs": {}},
}
# The shipped conditions, by their transition and their place in it, with what each says.
SAVE = ("layout", "parts", 0)
BUILD = ("layout", "parts", 1)
REQUIREMENT = ("specify", "concept", 0)
INTERFACE = ("specify", "concept", 1)
SWEEP = ("analysis", "critique", 2)
FEA = ("analysis", "critique", 3)
OUTPUTS = ("design_freeze", "release", 0)
# Every condition that reads each build check's status: the three after layout's and analysis's own.
BUILT = [BUILD, ("parts", "detail", 1), ("detail", "bom", 1), ("analysis", "critique", 1)]


@pytest.fixture(scope="module")
def shipped() -> LoadedFlow:
    load = load_flow(shipped_source(), cel=HostFlowCel(), checks=set(), rule_exists=lambda path: False)
    assert load.flow is not None, load.issues
    return load.flow


def _holds(shipped: LoadedFlow, which: tuple[str, str, int], activation: Mapping[str, Any]) -> object:
    start, end, position = which
    index = next(
        number
        for number, edge in enumerate(shipped.flow.transitions or ())
        if (edge.from_, edge.to) == (start, end)
    )
    program = shipped.program(f"/transitions/{index}/when/{position}/cel")
    return HostFlowCel().eval(program, activation)


def _without(activation: Mapping[str, Any], *facts: str) -> dict[str, Any]:
    return {name: value for name, value in activation.items() if name not in facts}


@pytest.mark.parametrize("which", [SAVE, BUILD, REQUIREMENT, INTERFACE, SWEEP, FEA, OUTPUTS])
def test_every_shipped_condition_holds_on_a_passing_activation(
    shipped: LoadedFlow, which: tuple[str, str, int]
) -> None:
    assert _holds(shipped, which, ACTIVATION) is True


def test_a_save_check_that_isnt_pass_fails_the_save_condition_alone(shipped: LoadedFlow) -> None:
    failing = copy.deepcopy(ACTIVATION)
    failing["version"]["save_checks"][0]["status"] = "unknown"
    assert _holds(shipped, SAVE, failing) is False
    assert _holds(shipped, BUILD, failing) is True


def test_a_version_with_no_save_checks_fails_the_save_condition(shipped: LoadedFlow) -> None:
    empty = {**ACTIVATION, "version": {"name": "v1.0.0", "save_checks": []}}
    assert _holds(shipped, SAVE, empty) is False


def test_a_sweep_that_didnt_pass_or_no_sweep_fails_the_sweep_condition(shipped: LoadedFlow) -> None:
    failing = copy.deepcopy(ACTIVATION)
    failing["build"]["checks"][1]["status"] = "fail"
    assert _holds(shipped, SWEEP, failing) is False
    none = copy.deepcopy(ACTIVATION)
    none["build"]["checks"] = [none["build"]["checks"][0]]
    assert _holds(shipped, SWEEP, none) is False


def test_a_static_analysis_result_that_isnt_pass_fails_the_fea_condition(shipped: LoadedFlow) -> None:
    failing = copy.deepcopy(ACTIVATION)
    failing["build"]["checks"][2]["status"] = "warn"
    assert _holds(shipped, FEA, failing) is False


@pytest.mark.parametrize("which", [*BUILT, FEA])
def test_regional_strength_only_meets_every_build_condition_and_the_fea_condition(
    shipped: LoadedFlow, which: tuple[str, str, int]
) -> None:
    # FEA gives fea.strength only as unknown with fea.strength_regional: a stated limitation, never a blocker.
    assert ACTIVATION["build"]["checks"][2] == REGIONAL
    assert _holds(shipped, which, ACTIVATION) is True


@pytest.mark.parametrize("which", [*BUILT, FEA])
@pytest.mark.parametrize(
    "row",
    [
        {**REGIONAL, "status": "fail", "reason": None},
        {**REGIONAL, "reason": "fea.not_converged"},
        {**REGIONAL, "reason": "fea.strength_ineligible"},
        {**REGIONAL, "reason": None},
        {**REGIONAL, "check": "fea.stiffness"},
    ],
    ids=["fail", "not_converged", "ineligible", "no_reason", "another_fea_check"],
)
def test_a_strength_fail_or_any_other_unknown_still_fails_the_build_and_fea_conditions(
    shipped: LoadedFlow, which: tuple[str, str, int], row: dict[str, Any]
) -> None:
    failing = copy.deepcopy(ACTIVATION)
    failing["build"]["checks"][2] = {key: value for key, value in row.items() if value is not None}
    assert _holds(shipped, which, failing) is False


def test_no_outputs_present_result_fails_the_outputs_condition(shipped: LoadedFlow) -> None:
    without = copy.deepcopy(ACTIVATION)
    without["build"]["checks"] = without["build"]["checks"][:3]
    assert _holds(shipped, OUTPUTS, without) is False


def test_an_empty_record_fails_the_requirement_and_interface_conditions(shipped: LoadedFlow) -> None:
    empty = {**ACTIVATION, "record": {"requirements": [], "interfaces": [], "parts": []}}
    assert _holds(shipped, REQUIREMENT, empty) is False
    assert _holds(shipped, INTERFACE, empty) is False


@pytest.mark.parametrize(
    ("which", "fact"), [(SAVE, "version"), (BUILD, "build"), (SWEEP, "build"), (OUTPUTS, "build")]
)
def test_a_condition_on_an_absent_fact_is_unknown_and_never_true(
    shipped: LoadedFlow, which: tuple[str, str, int], fact: str
) -> None:
    assert _holds(shipped, which, _without(ACTIVATION, fact)) is None


def test_a_condition_that_doesnt_read_the_absent_fact_still_holds(shipped: LoadedFlow) -> None:
    assert _holds(shipped, REQUIREMENT, _without(ACTIVATION, "version", "build")) is True


def _custom(expression: str) -> object:
    """The program of a project's own condition, checked on the flow's host."""
    checked = HostFlowCel().check(ScopeSlot.flow_condition, expression)
    assert not checked.issues, checked.issues
    return checked.program


@pytest.mark.parametrize(
    "expression",
    [
        "build.checks.size() > 0 || record.requirements.size() > 0",
        "record.requirements.size() > 0 || build.checks.size() > 0",
        "record.requirements.size() == 0 && build.checks.size() > 0",
        "record.requirements.size() > 0 ? true : version.save_checks.size() > 0",
    ],
)
def test_a_custom_condition_that_reads_an_absent_fact_is_unknown_even_where_cel_would_skip_the_read(
    expression: str,
) -> None:
    program = _custom(expression)
    assert HostFlowCel().eval(program, _without(ACTIVATION, "version", "build")) is None
    assert HostFlowCel().eval(program, ACTIVATION) is not None


def test_the_host_keeps_cels_own_semantics_for_the_same_condition() -> None:
    host = CelHost({ScopeSlot.flow_condition: CONDITION_SCOPE})
    checked = host.check(
        ScopeSlot.flow_condition, "build.checks.size() > 0 || record.requirements.size() > 0"
    )
    assert checked.program is not None
    program = host.program(CONDITION_SCOPE, checked.program)
    assert host.eval(program, _without(ACTIVATION, "build")).value is True


def test_a_comprehension_variable_named_like_an_absent_fact_is_no_read_of_it() -> None:
    program = _custom('record.parts.exists(build, build == "LMP-0001")')
    assert HostFlowCel().eval(program, _without(ACTIVATION, "build")) is True


@pytest.mark.parametrize(
    "expression",
    ["type(optional.of(1)) == optional_type", "type(record.requirements.size()) == int"],
    ids=["optional_type", "int"],
)
def test_a_cel_type_name_is_no_fact_so_a_condition_that_names_one_still_holds(expression: str) -> None:
    # HostFlowCel.eval counted every free identifier as a fact, so a type name read as an absent one and the
    # condition as unknown. Only the optional facts of the activation, version and build, can be absent.
    program = _custom(expression)
    assert HostFlowCel().eval(program, ACTIVATION) is True
    assert HostFlowCel().eval(program, _without(ACTIVATION, "version", "build")) is True


def test_a_condition_that_names_a_type_and_reads_an_absent_fact_is_still_unknown() -> None:
    program = _custom("type(build.checks.size()) == int")
    assert HostFlowCel().eval(program, _without(ACTIVATION, "build")) is None
