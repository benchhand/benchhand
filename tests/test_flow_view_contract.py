# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""flow/view 0.2.0: PhaseView, the read-only data of one phase's view (spec 001, FR-066 and FR-067;
docs/contract/flow-hybrid-delta.md, "contracts/flow/view.tsp").

Every field is a $ref to its owning contract (ADR-0017), and the root is one variant per FlowPhaseView value.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_contracts import violations
from benchhand_contracts.models.flow.view_schema import (
    IterationsAndCoverageView,
    ObligationsView,
    PacketsView,
    PhaseView,
    RisksAndOptionsView,
    TrialsView,
)
from benchhand_core.flow.limits import FlowLimits
from benchhand_core.record.migrate.sealed import upgrade_packet

VIEW_ID = "https://benchhand.github.io/benchhand/contracts/flow/view.schema.json"
FLOW_ID = "https://benchhand.github.io/benchhand/contracts/flow/flow.schema.json"
HYBRID_FLOW = Path(__file__).parent / "fixtures/flow/prototype-412b5d9/hybrid-flow.yaml"
VIEW_VALIDATOR = Path(__file__).resolve().parents[1] / "ui/shared/contracts/flow/view.validate.js"
needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="needs node")

VARIANTS = {
    "obligations": ("ObligationsView", ObligationsView),
    "risks_and_options": ("RisksAndOptionsView", RisksAndOptionsView),
    "iterations_and_coverage": ("IterationsAndCoverageView", IterationsAndCoverageView),
    "packets": ("PacketsView", PacketsView),
    "trials": ("TrialsView", TrialsView),
}
# The common fields' targets, in flow/flow, flow/activation and record/decision.
COMMON_REFS = {
    "view": "flow.schema.json#/$defs/FlowPhaseView",
    "phase": "flow.schema.json#/$defs/FlowPhase",
    "decisions_on_version": "#/$defs/OwnerDecision",
    "accepted_not_verified": "activation.schema.json#/$defs/ResultFacts",
    "findings_by_route": "#/$defs/FindingsOfActivity",
}
# Each view's own data. The iterations and coverage and the packets' entry criteria are flow/activation facts, and
# the packets are record/manufacturing-check-result (FR-067, amended 2026-12-03).
OWN_REFS: dict[str, dict[str, str]] = {
    "obligations": {
        "requirements": "../record/requirements.schema.json",
        "verification": "../record/verification-row.schema.json",
    },
    "risks_and_options": {
        "requirements": "../record/requirements.schema.json",
        "selection": "../record/manufacturing-selection.schema.json",
    },
    "iterations_and_coverage": {
        "iterations": "activation.schema.json#/$defs/ExpectedCheckFacts",
        "coverage": "activation.schema.json#/$defs/ResultFacts",
    },
    "packets": {
        "packets": "../record/manufacturing-check-result.schema.json",
        "release_checks": "activation.schema.json#/$defs/ExpectedCheckFacts",
        "release_results": "activation.schema.json#/$defs/ResultFacts",
        "failed": "activation.schema.json#/$defs/CheckId",
        "outputs": "activation.schema.json#/$defs/OutputFacts",
    },
    "trials": {"trials": "../record/trial.schema.json#/$defs/trial"},
}

ACCEPTED_ROW = {
    "check": "sweep.full",
    "bundle": ".benchhand/sealed/checks/v3/assembly-access",
    "obligation": "assembly.access@op:op-1",
    "outcome": "unknown",
    "due": True,
    "in_scope": True,
    "accepted_not_verified": True,
}
RELEASE_CHECK = {
    "check": "sweep.full",
    "iteration": "release",
    "present": True,
    "bound": True,
    "sealed": True,
    "complete": True,
}
SEALED_OUTPUT = {
    "path": "drawings/assembly/sheet-1.pdf",
    "sha256": "9b74c9897bac770ffc029102a200c5de4c5e7d1f3a2b6c8d9e0f1a2b3c4d5e6f",
    "sealed": True,
}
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
# A code that starts with no prefix of the hybrid profile's route table.
UNROUTED_FINDING = {
    **OPEN_FINDING,
    "id": "clearance_1",
    "code": "critique.mechanical.clearance",
    "severity": "minor",
}


def _route(code: str) -> str | None:
    """The activity of the first route of the hybrid profile whose prefix starts `code`, as FindingFacts.activity
    holds it (FR-070)."""
    routes = yaml.safe_load(HYBRID_FLOW.read_text())["finding_routes"]
    return next((route["activity"] for route in routes if code.startswith(route["prefix"])), None)


def _by_route(*findings: dict[str, Any]) -> list[dict[str, Any]]:
    """The findings grouped by their FindingFacts.activity, a group without an activity for the unrouted ones."""
    groups: dict[str | None, list[dict[str, Any]]] = {}
    for finding in findings:
        groups.setdefault(finding.get("activity"), []).append(finding)
    return [
        {**({"activity": activity} if activity else {}), "findings": members}
        for activity, members in groups.items()
    ]


def _routed(finding: dict[str, Any]) -> dict[str, Any]:
    activity = _route(finding["code"])
    return {**finding, **({"activity": activity} if activity else {})}


def _schema() -> dict[str, Any]:
    return json.loads((files("benchhand_contracts") / "schemas/flow/view.schema.json").read_text())


def _published(contract: str) -> dict[str, Any]:
    return json.loads((files("benchhand_contracts") / f"schemas/{contract}.schema.json").read_text())


def _examples(contract: str) -> list[Any]:
    """The valid examples of a record contract's root, which its own contract tests hold valid."""
    cases = json.loads((files("benchhand_contracts") / f"examples/{contract}.examples.json").read_text())[
        "cases"
    ]
    return next(case["valid"] for case in cases if case["schema_id"].endswith(f"{contract}.schema.json"))


def _phase(view: str) -> dict[str, Any]:
    phases = yaml.safe_load(HYBRID_FLOW.read_text())["phases"]
    return next(phase for phase in phases if phase["view"] == view)


def _decision(decision_id: str) -> dict[str, Any]:
    return next(d for d in _examples("record/decision") if d["id"] == decision_id)


def _own_data(view: str) -> dict[str, Any]:
    if view == "obligations":
        return {
            "requirements": _examples("record/requirements")[0],
            "verification": _examples("record/verification-row"),
        }
    if view == "risks_and_options":
        return {
            "requirements": _examples("record/requirements")[0],
            "selection": _examples("record/manufacturing-selection")[0],
        }
    if view == "trials":
        return {"trials": _examples("record/trial")[0]["trials"]}
    if view == "iterations_and_coverage":
        return {
            "iterations": [{**RELEASE_CHECK, "iteration": "full"}, RELEASE_CHECK],
            "coverage": [ACCEPTED_ROW],
        }
    if view == "packets":
        return {
            "packets": _examples("record/manufacturing-check-result"),
            "release_checks": [RELEASE_CHECK],
            "release_results": [ACCEPTED_ROW],
            "failed": [],
            "outputs": [SEALED_OUTPUT],
        }
    return {}


def _view(view: str, change: dict[str, Any] | None = None) -> dict[str, Any]:
    instance = {
        "view": view,
        "phase": _phase(view),
        "decisions_on_version": [_decision("DR-014"), _decision("DR-020")],
        "accepted_not_verified": [ACCEPTED_ROW],
        "findings_by_route": _by_route(_routed(OPEN_FINDING), _routed(UNROUTED_FINDING)),
        **_own_data(view),
    }
    return {**instance, **(change or {})}


def _refs(properties: dict[str, Any]) -> dict[str, str]:
    """Each property's $ref target, read through an array's items."""
    return {name: node.get("$ref") or node["items"]["$ref"] for name, node in properties.items()}


def test_the_root_has_one_variant_per_flow_phase_view() -> None:
    schema = _schema()
    assert schema["oneOf"] == [{"$ref": f"#/$defs/{name}"} for name, _ in VARIANTS.values()]
    flow_views = _published("flow/flow")["$defs"]["FlowPhaseView"]["enum"]
    assert list(VARIANTS) == flow_views
    for view, (name, _) in VARIANTS.items():
        assert schema["$defs"][name]["properties"]["view"]["const"] == view


@pytest.mark.parametrize("view", VARIANTS)
def test_each_field_of_each_variant_refers_to_its_owning_contract(view: str) -> None:
    variant = _schema()["$defs"][VARIANTS[view][0]]
    assert variant["additionalProperties"] is False
    assert _refs(variant["properties"]) == {**COMMON_REFS, **OWN_REFS[view]}


def test_the_helper_definitions_refer_to_their_owners() -> None:
    defs = _schema()["$defs"]
    assert defs["OwnerDecision"]["oneOf"] == [
        {"$ref": "../record/decision.schema.json#/$defs/gate_decision"},
        {"$ref": "../record/decision.schema.json#/$defs/design_decision"},
    ]
    assert _refs(defs["FindingsOfActivity"]["properties"]) == {
        "activity": "flow.schema.json#/$defs/FlowActivity",
        "findings": "activation.schema.json#/$defs/FindingFacts",
    }
    # Each target is a definition its owner publishes.
    decision_defs = _published("record/decision")["$defs"]
    assert {"gate_decision", "design_decision"} <= decision_defs.keys()
    assert {"ResultFacts", "FindingFacts", "ExpectedCheckFacts", "OutputFacts", "CheckId"} <= _published(
        "flow/activation"
    )["$defs"].keys()
    assert {"FlowPhase", "FlowPhaseView", "FlowActivity"} <= _published("flow/flow")["$defs"].keys()


@pytest.mark.parametrize("view", VARIANTS)
def test_a_view_of_each_phase_of_the_hybrid_flow_validates_and_reads_as_its_variant(view: str) -> None:
    instance = _view(view)
    assert violations(VIEW_ID, instance) == []
    parsed = PhaseView.model_validate(instance).root
    assert type(parsed) is VARIANTS[view][1]
    assert parsed.phase.view.value == view


@pytest.mark.parametrize(
    ("view", "change"),
    [
        # A view carries only its own data.
        ("packets", {"requirements": _examples("record/requirements")[0]}),
        ("trials", {"selection": _examples("record/manufacturing-selection")[0]}),
        ("risks_and_options", {"verification": []}),
        ("iterations_and_coverage", {"verification": []}),
        ("obligations", {"trials": []}),
        # The obligations view always lists the verification rows, empty before hw/verification.csv exists.
        ("obligations", {"verification": None}),
        ("trials", {"trials": None}),
        ("obligations", {"view": "risks_and_options"}),
        ("packets", {"view": "issue"}),
        # Each $ref binds its owner's shape.
        ("packets", {"phase": {**_phase("packets"), "view": "issue"}}),
        ("packets", {"decisions_on_version": [{**_decision("DR-014"), "status": "accepted"}]}),
        ("packets", {"accepted_not_verified": [{**ACCEPTED_ROW, "outcome": "inconclusive"}]}),
        ("obligations", {"verification": [{"requirement": "REQ-001"}]}),
        ("risks_and_options", {"selection": {"status": "assessed"}}),
        ("trials", {"trials": [{"id": "TR-001", "result": "pass"}]}),
        ("iterations_and_coverage", {"iterations": [{**RELEASE_CHECK, "iteration": "freeze"}]}),
        ("iterations_and_coverage", {"coverage": [{**ACCEPTED_ROW, "outcome": "not_assessed"}]}),
        ("packets", {"packets": [{**_examples("record/manufacturing-check-result")[0], "complete": "yes"}]}),
        ("packets", {"release_results": [{**ACCEPTED_ROW, "due": None}]}),
        ("packets", {"failed": ["sweep full"]}),
        ("packets", {"outputs": [{**SEALED_OUTPUT, "sha256": "9b74"}]}),
        # The entry criteria are the checks at the release iteration only (FR-072).
        ("packets", {"release_checks": [{**RELEASE_CHECK, "iteration": "design_freeze"}]}),
        # Each failed check once, as flow/activation's VersionFacts.failed holds it.
        ("packets", {"failed": ["sweep.full", "sweep.full"]}),
        # The issue view's entry criteria are required, each empty when it holds nothing.
        ("packets", {"release_checks": None}),
        ("packets", {"outputs": None}),
        ("iterations_and_coverage", {"coverage": None}),
        ("iterations_and_coverage", {"packets": []}),
        ("trials", {"release_checks": []}),
        ("packets", {"findings_by_route": [{"activity": "detail", "findings": [OPEN_FINDING]}]}),
        ("packets", {"findings_by_route": [{"findings": [{**OPEN_FINDING, "status": "waived"}]}]}),
        # A group of no findings isn't a group.
        ("packets", {"findings_by_route": [{"activity": "detail/cad-part-designer", "findings": []}]}),
        # blockers and commitments wait on flow/transition (bhn-p7y1): every variant is closed.
        ("packets", {"blockers": []}),
        ("trials", {"commitments": []}),
    ],
)
def test_a_view_refuses_data_its_variant_or_an_owner_doesnt_hold(view: str, change: dict[str, Any]) -> None:
    instance = {key: value for key, value in _view(view, change).items() if value is not None}
    assert violations(VIEW_ID, instance) != []


@pytest.mark.parametrize(
    ("view", "phase_view"), [(view, other) for view in VARIANTS for other in VARIANTS if other != view]
)
def test_a_view_refuses_a_phase_of_another_view(view: str, phase_view: str) -> None:
    # Each half is valid alone: the phase is the profile's own, and the variant is complete. FR-067 names one view
    # per phase, so the two tags must agree.
    assert violations(f"{FLOW_ID}#/$defs/FlowPhase", _phase(phase_view)) == []
    assert violations(VIEW_ID, _view(view, {"phase": _phase(phase_view)})) != []


def test_the_findings_group_by_the_profiles_route_and_an_unrouted_code_has_no_activity() -> None:
    # The hybrid profile routes process. to parts/cad-dfm-reviewer, and no route's prefix starts critique.
    assert _view("packets")["findings_by_route"] == [
        {
            "activity": "parts/cad-dfm-reviewer",
            "findings": [{**OPEN_FINDING, "activity": "parts/cad-dfm-reviewer"}],
        },
        {"findings": [UNROUTED_FINDING]},
    ]


def test_the_packets_are_bounded_by_the_ceiling_of_their_limit() -> None:
    # flow.max_view_packets is tuned up to its ceiling (ADR-0024), so the wire takes as many and no more. The builder
    # refuses a view over the tuned value; the schema refuses one over the ceiling.
    ceiling = FlowLimits.ceiling("max_view_packets")
    assert (FlowLimits().max_view_packets, ceiling) == (200, 3_200)
    packet = _examples("record/manufacturing-check-result")[0]
    assert violations(VIEW_ID, _view("packets", {"packets": [packet] * ceiling})) == []
    assert violations(VIEW_ID, _view("packets", {"packets": [packet] * (ceiling + 1)})) != []


def test_the_packets_are_the_readers_validated_packets_upgraded_in_memory() -> None:
    # The evidence reader upgrades a prototype packet in memory before it checks it (record/evidence/reader.py), so
    # the view holds the upgraded copy. The raw prototype packet isn't a packet of the view.
    prototype = {**_examples("record/manufacturing-check-result")[0], "record_version": 2}
    assert violations(VIEW_ID, _view("packets", {"packets": [prototype]})) != []
    assert violations(VIEW_ID, _view("packets", {"packets": [upgrade_packet(prototype)]})) == []


@needs_node
def test_the_ajv_validator_accepts_each_variant_and_refuses_another_views_data() -> None:
    accepted = [_view(view) for view in VARIANTS]
    refused = [
        _view("packets", {"requirements": _examples("record/requirements")[0]}),
        _view("trials", {"findings_by_route": [{"findings": []}]}),
        _view("packets", {"phase": _phase("iterations_and_coverage")}),
        _view("iterations_and_coverage", {"phase": _phase("packets")}),
        _view("packets", {"release_checks": [{**RELEASE_CHECK, "iteration": "full"}]}),
    ]
    script = (
        'import { readFileSync } from "node:fs";\n'
        f"const {{ validate }} = await import({json.dumps(VIEW_VALIDATOR.as_uri())});\n"
        'const instances = JSON.parse(readFileSync(0, "utf8"));\n'
        "console.log(JSON.stringify(instances.map((instance) => validate(instance))));\n"
    )
    run = subprocess.run(
        ["node", "--input-type=module", "-e", script],
        input=json.dumps([*accepted, *refused]),
        capture_output=True,
        text=True,
        check=True,
    )
    assert json.loads(run.stdout) == [True] * len(accepted) + [False] * len(refused)
