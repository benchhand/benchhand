# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""flow/flow 0.3.0: the hybrid profile's phases, asks_user, commitments, check evidence and finding routes
(docs/contract/flow-hybrid-delta.md; spec 001, FR-066, FR-068, FR-070, FR-072 and FR-074)."""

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
from benchhand_contracts.models.flow.flow_schema import Flow

FLOW_ID = "https://benchhand.github.io/benchhand/contracts/flow/flow.schema.json"
FIXTURES = Path(__file__).parent / "fixtures/flow/prototype-412b5d9"
FLOW_VALIDATOR = Path(__file__).resolve().parents[1] / "ui/shared/contracts/flow/flow.validate.js"
COMMITMENT_GATES = {
    "brief": "brief",
    "approach": "layout_freeze",
    "freeze": "design_freeze",
    "issue": "release",
}
needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="needs node")


def _hybrid() -> dict[str, Any]:
    return yaml.safe_load((FIXTURES / "hybrid-flow.yaml").read_text())


def _legacy() -> dict[str, Any]:
    return yaml.safe_load((FIXTURES / "flow.yaml").read_text())


def _defs() -> dict[str, Any]:
    return json.loads((files("benchhand_contracts") / "schemas/flow/flow.schema.json").read_text())["$defs"]


def _gate(flow: dict[str, Any], gate_id: str) -> dict[str, Any]:
    return next(gate for gate in flow["gates"] if gate["id"] == gate_id)


def test_the_hybrid_flow_validates() -> None:
    assert violations(FLOW_ID, _hybrid()) == []


def test_the_generated_model_reads_the_hybrid_flow() -> None:
    flow = Flow.model_validate(_hybrid())
    assert [phase.id for phase in flow.phases or []] == [
        "brief",
        "choose",
        "develop",
        "issue",
        "make_and_test",
    ]
    assert flow.commitments is not None
    assert flow.commitments.approach.gate == "layout_freeze"
    assert [item.value for item in flow.commitments.brief.items] == ["requirement", "verification"]


def test_the_legacy_flow_still_validates_and_carries_none_of_the_hybrid_fields() -> None:
    legacy = _legacy()
    assert violations(FLOW_ID, legacy) == []
    assert {"phases", "commitments", "check_evidence", "finding_routes"}.isdisjoint(legacy)
    assert all("asks_user" not in gate for gate in legacy["gates"])


# The schema can't check the delta's loader rules; these tests show the fixture follows them.
def test_the_hybrid_flow_puts_every_stage_in_exactly_one_phase() -> None:
    flow = _hybrid()
    placed = [stage for phase in flow["phases"] for stage in phase["stages"]]
    assert sorted(placed) == sorted(flow["stages"])


def test_the_hybrid_flow_asks_the_user_on_every_commitment_gate_and_on_no_other() -> None:
    flow = _hybrid()
    assert {kind: entry["gate"] for kind, entry in flow["commitments"].items()} == COMMITMENT_GATES
    asking = {gate["id"] for gate in flow["gates"] if gate["asks_user"]}
    assert asking == set(COMMITMENT_GATES.values())


def test_the_hybrid_flow_puts_the_brief_on_the_edge_out_of_specify_beside_its_guard() -> None:
    flow = _hybrid()
    edge = next(edge for edge in flow["edges"] if edge["from"] == "specify")
    assert edge["gate"] == "brief"
    assert "guard" in edge
    assert _gate(flow, "brief")["stage"] == "specify"


def test_every_hybrid_route_names_a_stage_and_a_role_its_guides_declare() -> None:
    flow = _hybrid()
    for route in flow["finding_routes"]:
        stage, role = route["activity"].split("/")
        assert role in flow["stages"][stage]["guides"]


def test_the_commitments_refer_to_the_decision_records_commitment_kind() -> None:
    assert _defs()["FlowCommitments"]["propertyNames"] == {
        "$ref": "../record/decision.schema.json#/$defs/commitment_kind"
    }


def test_check_evidence_is_keyed_by_the_activations_check_id() -> None:
    schema = json.loads((files("benchhand_contracts") / "schemas/flow/flow.schema.json").read_text())
    assert schema["properties"]["check_evidence"]["propertyNames"] == {
        "$ref": "activation.schema.json#/$defs/CheckId"
    }


def test_a_phase_covers_stages_of_the_record_enum() -> None:
    assert _defs()["FlowPhase"]["properties"]["stages"]["items"] == {
        "$ref": "../record/common.schema.json#/$defs/stage"
    }


def _with(change: Any) -> dict[str, Any]:
    flow = _hybrid()
    change(flow)
    return flow


def _drop_commitment(kind: str) -> Any:
    return lambda flow: flow["commitments"].pop(kind)


def _set(path: tuple[Any, ...] | str, value: Any) -> Any:
    keys = (path,) if isinstance(path, str) else path

    def change(flow: dict[str, Any]) -> None:
        node = flow
        for key in keys[:-1]:
            node = node[key]
        node[keys[-1]] = value

    return change


def _set_gate(gate_id: str, key: str, value: Any) -> Any:
    return lambda flow: _gate(flow, gate_id).__setitem__(key, value)


REFUSED = {
    "asks_user that isn't a boolean": _set_gate("brief", "asks_user", "yes"),
    "an empty phase list": _set("phases", []),
    "a phase view outside the five": _set(("phases", 0, "view"), "timeline"),
    "a phase stage outside the record enum": _set(("phases", 0, "stages"), ["ground", "make"]),
    "a phase stage listed twice": _set(("phases", 0, "stages"), ["ground", "ground"]),
    "a blank phase label": _set(("phases", 0, "label"), " "),
    "a dropped brief": _drop_commitment("brief"),
    "a dropped approach": _drop_commitment("approach"),
    "a dropped freeze": _drop_commitment("freeze"),
    "a dropped issue": _drop_commitment("issue"),
    "a fifth commitment": _set(("commitments", "trial"), {"gate": "release"}),
    "a brief without items": _set(("commitments", "brief"), {"gate": "brief"}),
    "an approach without items": _set(("commitments", "approach"), {"gate": "layout_freeze"}),
    "a freeze with items": _set(("commitments", "freeze", "items"), ["interface"]),
    "an issue with items": _set(("commitments", "issue", "items"), ["requirement"]),
    "an item kind that isn't a basis item": _set(("commitments", "brief", "items"), ["requirement", "part"]),
    "an item kind listed twice": _set(("commitments", "brief", "items"), ["requirement", "requirement"]),
    "a brief missing verification": _set(("commitments", "brief", "items"), ["requirement"]),
    "a brief with an approach kind": _set(("commitments", "brief", "items"), ["requirement", "interface"]),
    "a brief with an extra approach kind": _set(
        ("commitments", "brief", "items"), ["requirement", "verification", "interface"]
    ),
    "an approach missing variant": _set(("commitments", "approach", "items"), ["scores", "interface"]),
    "an approach with a brief kind": _set(
        ("commitments", "approach", "items"), ["variant", "scores", "requirement"]
    ),
    "a check evidence key that isn't a check id": _set(("check_evidence", "Sweep Full"), {"top": "motion"}),
    "check evidence under another bundle kind": _set(("check_evidence", "sweep.full", "top"), "renders"),
    "check evidence without its top": _set(("check_evidence", "drawings.all"), {}),
    "an unknown check evidence key": _set(("check_evidence", "drawings.all", "per"), "made_part"),
    "a route activity without a role": _set(("finding_routes", 0, "activity"), "detail"),
    "a route prefix that can't start a finding code": _set(("finding_routes", 0, "prefix"), "Assembly."),
    "a route without its activity": _set(("finding_routes", 0), {"prefix": "assembly."}),
}


@pytest.mark.parametrize("change", REFUSED.values(), ids=REFUSED.keys())
def test_a_hybrid_flow_that_breaks_the_shape_is_refused(change: Any) -> None:
    assert violations(FLOW_ID, _with(change)) != []


# The delta fixes each commitment's set of item kinds, not their order, and sets no spelling for a phase id and
# no minimum for the route table.
ACCEPTED = {
    "brief items in another order": _set(("commitments", "brief", "items"), ["verification", "requirement"]),
    "approach items in another order": _set(
        ("commitments", "approach", "items"), ["interface", "variant", "scores"]
    ),
    "an empty route table": _set("finding_routes", []),
    "a phase id with a hyphen": _set(("phases", 1, "id"), "choose-design"),
}


@pytest.mark.parametrize("change", ACCEPTED.values(), ids=ACCEPTED.keys())
def test_a_hybrid_flow_within_the_delta_validates(change: Any) -> None:
    assert violations(FLOW_ID, _with(change)) == []


def test_a_legacy_human_gate_may_set_asks_user_on_either_gate_kind() -> None:
    flow = _legacy()
    _gate(flow, "variant")["asks_user"] = False
    _gate(flow, "layout_freeze")["asks_user"] = True
    assert violations(FLOW_ID, flow) == []


@needs_node
def test_the_ajv_validator_accepts_the_hybrid_and_legacy_flows_and_refuses_each_broken_shape() -> None:
    accepted = [_hybrid(), _legacy(), *(_with(change) for change in ACCEPTED.values())]
    instances = [*accepted, *(_with(change) for change in REFUSED.values())]
    # The cases go on stdin: as one argv string they pass Linux's 128 KiB MAX_ARG_STRLEN.
    script = (
        'import { readFileSync } from "node:fs";\n'
        f"const {{ validate }} = await import({json.dumps(FLOW_VALIDATOR.as_uri())});\n"
        'const instances = JSON.parse(readFileSync(0, "utf8"));\n'
        "console.log(JSON.stringify(instances.map((instance) => validate(instance))));\n"
    )
    run = subprocess.run(
        ["node", "--input-type=module", "-e", script],
        input=json.dumps(instances),
        capture_output=True,
        text=True,
        check=True,
    )
    assert json.loads(run.stdout) == [True] * len(accepted) + [False] * len(REFUSED)
