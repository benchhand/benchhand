# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The prototype fixture's standalone expressions, evaluated on spec 002's typed scopes (spec 002, FR-034).

The cases moved here from `tests/test_flow_contract.py` and `tests/test_flow_activation_contract.py`, which ran
them with every variable untyped. Each expression is checked once by `CelHost.check` against the scope of its
slot, and evaluated on an activation the activation contract accepts, so an expression that reads a field the
contract doesn't declare fails here and no variable is `dyn`."""

from __future__ import annotations

import copy
import json
from importlib.resources import files
from typing import Any

import pytest
import yaml
from benchhand_contracts import violations
from benchhand_contracts.models.cel.scope_schema import ScopeSlot
from benchhand_core.cel import CelHost

from .conftest import PROTOTYPE_FLOW
from .test_shipped_flow import LEGACY, _contract, _edge_activation, _gate_activation, _load

ACTIVATION = "https://benchhand.github.io/benchhand/contracts/flow/activation.schema.json"
SCOPES = {
    ScopeSlot.gate_requirement: "flow.gate",
    ScopeSlot.edge_guard: "flow.edge",
    ScopeSlot.void_scope: "flow.void_scope",
    ScopeSlot.approval_scope_selector: "flow.reapproval_scope",
}
SHA = "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08"
STAGED_GATES = ("layout_freeze", "parts", "detail", "analysis")


@pytest.fixture(scope="module")
def host() -> CelHost:
    return CelHost(SCOPES)


def _holds(host: CelHost, slot: ScopeSlot, expression: str, activation: dict[str, Any]) -> bool:
    """Whether `expression` holds on `activation`: it checks in the slot's scope, and its evaluation gives a bool
    and no UNKNOWN."""
    checked = host.check(slot, expression)
    assert checked.program is not None, [issue.message for issue in checked.issues]
    evaluation = host.eval(host.program(checked.program.scope, checked.program), activation)
    assert evaluation.unknown is None, evaluation.unknown
    assert isinstance(evaluation.value, bool), evaluation.value
    return evaluation.value


def _guarded(expression: str) -> str:
    """The fixture's expression with the has() guard the presence lint asks for (spec 002, FR-031): a decision's
    version is optional, and the fixture predates the lint. The shipped flow guards it the same way."""
    return expression.replace("d.version == version.label", "has(d.version) && d.version == version.label")


def _prototype() -> dict[str, Any]:
    return yaml.safe_load((PROTOTYPE_FLOW / "flow.yaml").read_text(encoding="utf-8"))


# --- a staged gate's human step ----------------------------------------------------------------------------


def _staged_human(gate: dict[str, Any], *, unproved: bool, answer: dict[str, Any]) -> dict[str, Any]:
    """A staged gate's human step on v3: DR-012 is its provisional decision, DR-013 accepts v3's intervals."""
    activation = copy.deepcopy(_gate_activation(_load(LEGACY), gate))
    activation["full_check"]["sweep"]["unproved_intervals"] = ["lid/base:10-20"] if unproved else []
    activation["provisional"] = {"id": "DR-012"}
    activation["decisions"] = {
        "items": [
            {"id": "DR-012", "accepts_unproved_intervals": False, "version": "v3"},
            {"id": "DR-013", "accepts_unproved_intervals": True, "version": "v3"},
        ]
    }
    activation["answer"] = {"present": True, **answer}
    return _contract("GateActivation", activation)


@pytest.mark.parametrize("gate_id", STAGED_GATES)
@pytest.mark.parametrize(
    ("unproved", "answer", "passes"),
    [
        pytest.param(
            False, {"approved": True, "cites": ["DR-012"]}, True, id="no-intervals-cites-the-provisional"
        ),
        pytest.param(
            True, {"approved": True, "cites": ["DR-012", "DR-013"]}, True, id="cites-the-interval-acceptance"
        ),
        pytest.param(True, {"approved": True, "cites": ["DR-012"]}, False, id="uncited-interval-acceptance"),
        pytest.param(False, {"approved": True, "cites": ["DR-013"]}, False, id="uncited-provisional"),
        pytest.param(False, {"approved": False, "cites": ["DR-012"]}, False, id="not-approved"),
    ],
)
def test_a_prototype_staged_human_gate_passes_only_on_an_approval_that_cites_its_decisions(
    host: CelHost, gate_id: str, unproved: bool, answer: dict[str, Any], passes: bool
) -> None:
    # flow.md "Gate control" 3: the approval cites the provisional decision and, when the sweep left unproved
    # between-sample intervals, the DR that accepts them. The full sweep runs at L1 to L4, so each gate can.
    gate = next(gate for gate in _prototype()["gates"] if gate["id"] == gate_id)
    activation = _staged_human(gate, unproved=unproved, answer=answer)
    held = [
        _holds(host, ScopeSlot.gate_requirement, _guarded(text), activation)
        for text in gate["requires"]["human"]
    ]
    assert all(held) is passes


# --- the findings a late return may not have built ---------------------------------------------------------

# FR-070: no open major finding on the version, fail-closed until the findings are built.
OPEN_MAJOR_FREE = (
    'has(version.findings) && !version.findings.items.exists(f, f.status == "open" && f.severity == "major")'
)
OPEN_FINDING = {
    "id": "overhang_1",
    "code": "process.fdm.overhang",
    "severity": "major",
    "outcome": "fail",
    "producer": {
        "bundle": ".benchhand/sealed/checks/v3/process-fdm",
        "manifest_sha256": "9b74c9897bac770ffc029102a200c5de4c5e7d1f3a2b6c8d9e0f1a2b3c4d5e6f",
    },
    "status": "open",
}


def _version_findings(findings: dict[str, Any] | None) -> dict[str, Any]:
    activation = _gate_activation(_load(LEGACY), _prototype()["gates"][0])
    version = {key: value for key, value in activation["version"].items() if key != "findings"}
    activation["version"] = version if findings is None else {**version, "findings": findings}
    return _contract("GateActivation", activation)


@pytest.mark.parametrize(
    ("findings", "holds"),
    [
        (None, False),
        ({"items": []}, True),
        ({"items": [OPEN_FINDING]}, False),
        ({"items": [{**OPEN_FINDING, "status": "accepted_waiver"}]}, True),
        ({"items": [{**OPEN_FINDING, "severity": "minor"}]}, True),
    ],
)
def test_has_tells_version_findings_not_yet_built_from_a_version_with_none(
    host: CelHost, findings: dict[str, Any] | None, holds: bool
) -> None:
    activation = _version_findings(findings)
    assert _holds(host, ScopeSlot.gate_requirement, OPEN_MAJOR_FREE, activation) is holds


CRITIQUE_GUARD = "has(critique.findings) && critique.findings.items.all(f, f.disposition.present)"
MAJOR_FREE = '!light_review.findings.items.exists(f, f.severity == "MAJOR")'
LIGHT_REVIEW_FULL = f"has(light_review.findings) && {MAJOR_FREE}"


def _critique(findings: dict[str, Any] | None) -> dict[str, Any]:
    activation = _edge_activation()
    critique = {key: value for key, value in activation["critique"].items() if key != "findings"}
    activation["critique"] = critique if findings is None else {**critique, "findings": findings}
    return _contract("EdgeActivation", activation)


def _light_review(findings: dict[str, Any] | None) -> dict[str, Any]:
    activation = _gate_activation(_load(LEGACY), _prototype()["gates"][0])
    review = {key: value for key, value in activation["light_review"].items() if key != "findings"}
    activation["light_review"] = review if findings is None else {**review, "findings": findings}
    return _contract("GateActivation", activation)


@pytest.mark.parametrize(
    ("findings", "holds"),
    [
        (None, False),
        ({"items": []}, True),
        ({"items": [{"disposition": {"present": False}}]}, False),
    ],
)
def test_has_tells_critique_findings_not_yet_returned_from_a_return_with_none(
    host: CelHost, findings: dict[str, Any] | None, holds: bool
) -> None:
    activation = _critique(findings)
    assert _holds(host, ScopeSlot.edge_guard, CRITIQUE_GUARD, activation) is holds
    assert _holds(host, ScopeSlot.edge_guard, "has(critique.findings)", activation) is (findings is not None)


@pytest.mark.parametrize(
    ("findings", "holds"),
    [(None, False), ({"items": []}, True), ({"items": [{"severity": "MAJOR"}]}, False)],
)
def test_has_tells_light_review_findings_not_yet_returned_from_a_return_with_none(
    host: CelHost, findings: dict[str, Any] | None, holds: bool
) -> None:
    activation = _light_review(findings)
    assert _holds(host, ScopeSlot.gate_requirement, LIGHT_REVIEW_FULL, activation) is holds


# --- the VOID scope ----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("built_on", "reopened"),
    [({"built_on": "v3"}, True), ({"built_on": "v2"}, False), ({}, False)],
)
def test_the_void_scope_reopens_a_later_stage_built_on_the_voided_version(
    host: CelHost, built_on: dict[str, str], reopened: bool
) -> None:
    activation = _contract(
        "VoidScopeActivation",
        {
            "stage": {"id": "detail", "index": 6, **built_on},
            "voided": {"stage": {"id": "layout", "index": 4}, "version": "v3"},
        },
    )
    assert _holds(host, ScopeSlot.void_scope, _prototype()["void_scope"], activation) is reopened


# --- the reapproval scope ----------------------------------------------------------------------------------


def _flow_example() -> dict[str, Any]:
    """flow/flow's example flow, the one that sets reapproval_scope."""
    examples = json.loads((files("benchhand_contracts") / "examples/flow/flow.examples.json").read_text())
    (flow,) = [
        valid
        for case in examples["cases"]
        if case["schema_id"].endswith("/flow/flow.schema.json")
        for valid in case["valid"]
        if "reapproval_scope" in valid
    ]
    return flow


@pytest.mark.parametrize(
    ("changed", "affected"),
    [
        ([{"kind": "interface", "id": "IF-001"}], True),
        ([{"kind": "part", "id": "IF-001"}], False),
        ([{"kind": "interface", "id": "IF-002"}], False),
        ([], False),
    ],
    ids=["same-item", "other-kind", "other-item", "empty-change"],
)
def test_the_flow_examples_reapproval_scope_picks_the_item_the_change_holds(
    host: CelHost, changed: list[dict[str, str]], affected: bool
) -> None:
    item = {"kind": "interface", "id": "IF-001", "fingerprint": SHA}
    activation = {"item": item, "change": {"items": changed}}
    assert violations(f"{ACTIVATION}#/$defs/ReapprovalScopeActivation", activation) == []
    expression = _flow_example()["reapproval_scope"]
    assert _holds(host, ScopeSlot.approval_scope_selector, expression, activation) is affected
