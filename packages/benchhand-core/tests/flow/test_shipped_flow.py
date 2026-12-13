# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The shipped flow profiles, flow/data/flow.yaml, flow/data/hybrid.yaml and flow/data/hybrid-2.yaml (spec 001, B3;
FR-002, FR-046, FR-057 to FR-060, FR-066 to FR-075; spec 013, FR-074 and FR-078).

Each test evaluates the loaded flow's checked programs against activations that the activation contract accepts,
so an expression that reads a field the contract doesn't declare fails here, as one that the late facts or the
mode don't reach does."""

from __future__ import annotations

import ast
import copy
import hashlib
import shutil
from collections.abc import Iterator, Mapping
from importlib.resources import files
from pathlib import Path
from typing import Any, NamedTuple, cast

import pytest
import yaml
from benchhand_contracts import schema_at, violations
from benchhand_contracts.models.cel.scope_schema import ScopeSlot
from benchhand_core import flow as flow_package
from benchhand_core.cel import CelHost
from benchhand_core.cel.findings import PRESENCE_UNGUARDED
from benchhand_core.flow.cel import FlowCel
from benchhand_core.flow.definition import FlowLoad, LoadedFlow
from benchhand_core.flow.limits import file_bound
from benchhand_core.flow.loader import BUNDLE_UNVERIFIED, EXPRESSION, FLOW_SCHEMA, load_flow
from benchhand_core.guide.fragments import FragmentInvalid, GuidePackage, GuideReader

from .conftest import PROTOTYPE_FLOW, REPOSITORY, SyntaxOnlyCel, verified_bundles

ACTIVATION = "https://benchhand.github.io/benchhand/contracts/flow/activation.schema.json"
STAGES: list[str] = schema_at(
    "https://benchhand.github.io/benchhand/contracts/record/common.schema.json#/$defs/stage"
)["enum"]
SHIPPED = files("benchhand_core.flow") / "data"
LEGACY, HYBRID, HYBRID_2 = "flow.yaml", "hybrid.yaml", "hybrid-2.yaml"
# The profiles an existing project stays pinned to, whose bytes never change (FR-002, FR-075).
PINNED = (LEGACY, HYBRID)
PROFILES = (*PINNED, HYBRID_2)
RULE_LISTS = ("checks-by-iteration.celpolicy", "dispatch.celpolicy", "fidelity.celpolicy", "rigor.celpolicy")
STAGED = "provisional+full+human"
KEY_GATES = {
    LEGACY: {"layout_freeze", "design_freeze", "release"},
    HYBRID: {"brief", "layout_freeze", "design_freeze", "release"},
    HYBRID_2: {"brief", "layout_freeze", "design_freeze", "release"},
}
# The prototype's checks_by_iteration list at the provisional iteration, on a version with no independent joint
# (tests/fixtures/flow/prototype-412b5d9/checks-by-iteration.celpolicy): the fast checks a staged gate's
# provisional step requires. evidence.check_stage_after_advance runs after the stage advances, so it is no
# prerequisite of the step and isn't in the set.
PROVISIONAL_CHECKS = (
    "validate.result",
    "render.visibility_result",
    "bom.result",
    "fits.stackup_result",
    "form_check.result",
    "static.result",
    "evidence.check_stage",
)
# Each late fact (FR-060), as the path an expression reads it by and where the test activation holds it.
LATE_FACTS = {
    "light_review.mechanical": ("light_review", "mechanical"),
    "light_review.dfm": ("light_review", "dfm"),
    "light_review.findings": ("light_review", "findings"),
    "critique.mechanical": ("critique", "mechanical"),
    "critique.dfm": ("critique", "dfm"),
    "critique.findings": ("critique", "findings"),
    "record.concept.handoff": ("record", "concept", "handoff"),
}
# spec 013's selection-currency fact (FR-074). Only hybrid revision 2's layout_freeze human step reads it, so it isn't
# in LATE_FACTS, whose test needs a reader in every profile; any read of it must be guarded all the same. Unguarded, a typed read of
# the absent fact gives false, so a negated read would pass: the CEL host's presence lint refuses one at load
# (spec 002, FR-031; tests/flow/test_transition.py).
SELECTION_CURRENT = "record.selection.current"


class Shipped(NamedTuple):
    name: str
    data: dict[str, Any]
    flow: LoadedFlow


def _source(name: str) -> bytes:
    return (SHIPPED / name).read_bytes()


def _load(name: str) -> Shipped:
    # STUB(bhn-6dy): the prototype's rule lists stand in for spec 002's shipped lists and bundles, which have the
    # file names the shipped flow gives them.
    load = load_flow(_source(name), cel=SyntaxOnlyCel(), rule_lists=verified_bundles(PROTOTYPE_FLOW))
    assert load.flow is not None, load.issues
    return Shipped(name, yaml.safe_load(_source(name)), load.flow)


@pytest.fixture(scope="module", params=PROFILES)
def shipped(request: pytest.FixtureRequest) -> Shipped:
    return _load(request.param)


@pytest.fixture(scope="module")
def legacy() -> Shipped:
    return _load(LEGACY)


@pytest.fixture(scope="module")
def hybrid() -> Shipped:
    return _load(HYBRID)


@pytest.fixture(scope="module")
def hybrid_2() -> Shipped:
    return _load(HYBRID_2)


def _prototype(name: str) -> dict[str, Any]:
    return yaml.safe_load((PROTOTYPE_FLOW / name).read_text(encoding="utf-8"))


# --- the activations ---------------------------------------------------------------------------------------


def _contract(model: str, activation: dict[str, Any]) -> dict[str, Any]:
    """`activation`, once the activation contract's `model` accepts it."""
    found = violations(f"{ACTIVATION}#/$defs/{model}", activation)
    assert found == [], [str(violation) for violation in found]
    return activation


def _record() -> dict[str, Any]:
    return {
        "use_case": {"present": True},
        "requirements": [{"id": "REQ-001", "binds_visibility": False}],
        "interfaces": {"present": True},
        "selection": {"decision": {"present": True}, "current": True},
        "concept": {"handoff": {"checked": True}},
        "bom": {"reconciled": True},
        "made_parts": [{"pn": "LMP-0001", "manufacturing_outputs": {"complete": True}}],
        "frozen": {"present": True},
        "flow": {"profile": []},
        "profile": {"findings": []},
    }


def _gate_states(shipped: Shipped, approved: bool = True) -> list[dict[str, Any]]:
    return [{"id": gate["id"], "kind": gate["kind"], "approved": approved} for gate in shipped.data["gates"]]


def _gate_activation(shipped: Shipped, gate: Mapping[str, Any]) -> dict[str, Any]:
    """A gate activation on which every requirement of every step of `gate` holds."""
    version = {
        "label": "v3",
        "fast_checks": [{"id": check, "status": "pass", "current": True} for check in PROVISIONAL_CHECKS],
        "provisional_checks": {"items": list(PROVISIONAL_CHECKS)},
        "drawings": [{"id": "DWG-001", "published": True}],
        "failed": [],
        "outputs": [],
        "expected_checks": [],
        "results": [],
    }
    full_check = {
        "status": "pass",
        "version": "v3",
        "cases": [{"kind": "joint_sweep", "status": "pass"}, {"kind": "fea", "status": "pass"}],
        "sweep": {"unproved_intervals": []},
    }
    return _contract(
        "GateActivation",
        {
            "gate": {"id": gate["id"], "kind": gate["kind"], "stage": gate["stage"]},
            "version": version,
            "full_check": full_check,
            "light_review": {
                "mechanical": {"returned": True},
                "dfm": {"returned": True},
                "findings": {"items": []},
            },
            "prev_human_gate": {"id": "intent", "kind": "single-human", "approved": True},
            "policy": {"mode": "ask", "rigor": "standard"},
            "answer": {"present": True, "approved": True, "cites": ["DR-001"]},
            "provisional": {"id": "DR-001"},
            "decisions": {"items": []},
            "gates": {"items": _gate_states(shipped)},
            "record": _record(),
            "unconfirmed_decisions": {"items": []},
            "commitments": {"items": []},
        },
    )


def _edge_activation() -> dict[str, Any]:
    """An edge activation on which every edge guard holds."""
    review = {"verdict": {"present": True}}
    critique = {
        "mechanical": review,
        "dfm": review,
        "findings": {"items": [{"disposition": {"present": True}}]},
    }
    return _contract("EdgeActivation", {"record": _record(), "critique": critique})


def _stage_check_activation(shipped: Shipped, stage: str, release_approved: bool) -> dict[str, Any]:
    gates = [
        {**state, "approved": release_approved} if state["id"] == "release" else state
        for state in _gate_states(shipped)
    ]
    activation = {
        "stage": {"id": stage, "index": STAGES.index(stage)},
        "gates": {"items": gates},
        "unconfirmed_decisions": {"items": []},
        "commitments": {"items": []},
    }
    return _contract("StageCheckActivation", activation)


def _without(activation: dict[str, Any], path: tuple[str, ...]) -> dict[str, Any]:
    """A copy of `activation` with the field at `path` absent."""
    absent = copy.deepcopy(activation)
    node = absent
    for key in path[:-1]:
        node = node[key]
    del node[path[-1]]
    return absent


def _eval(shipped: Shipped, pointer: str, activation: Mapping[str, Any]) -> object:
    """What the checked program at `pointer` gives: True or False, or the evaluation error's text."""
    return SyntaxOnlyCel().eval(shipped.flow.program(pointer), activation)


# --- the flow's expressions --------------------------------------------------------------------------------


class Requirement(NamedTuple):
    gate: dict[str, Any]
    step: str
    pointer: str
    text: str


def _requirements(shipped: Shipped) -> Iterator[Requirement]:
    for g, gate in enumerate(shipped.data["gates"]):
        for step, expressions in gate["requires"].items():
            for e, text in enumerate(expressions):
                yield Requirement(gate, step, f"/gates/{g}/requires/{step}/{e}", text)


class Guard(NamedTuple):
    edge: dict[str, Any]
    pointer: str
    text: str


def _guards(shipped: Shipped) -> Iterator[Guard]:
    for e, edge in enumerate(shipped.data["edges"]):
        if "guard" in edge:
            yield Guard(edge, f"/edges/{e}/guard", edge["guard"])


def _asks(gate: Mapping[str, Any]) -> bool:
    """Whether the gate's human step asks the user: absent asks_user means it does (FR-074)."""
    return bool(gate.get("asks_user", True))


def _human(shipped: Shipped, gate_id: str) -> list[Requirement]:
    return [r for r in _requirements(shipped) if r.gate["id"] == gate_id and r.step == "human"]


# --- loading -----------------------------------------------------------------------------------------------


@pytest.mark.parametrize("name", PROFILES)
def test_the_shipped_profile_loads_with_no_issue(name: str) -> None:
    load = load_flow(_source(name), cel=SyntaxOnlyCel(), rule_lists=verified_bundles(PROTOTYPE_FLOW))
    assert load.issues == ()
    assert load.flow is not None


@pytest.mark.parametrize("name", PROFILES)
def test_without_spec_002s_bundles_only_the_rule_lists_are_refused(name: str) -> None:
    # STUB(bhn-6dy): production holds no bundle yet, so every list the flow names is refused, and nothing else is.
    load = load_flow(_source(name), cel=SyntaxOnlyCel())
    assert [(issue.code, issue.pointer) for issue in load.issues] == [
        (BUNDLE_UNVERIFIED, f"/rules/{kind}")
        for kind in ("checks_by_iteration", "dispatch", "fidelity", "rigor")
    ]


@pytest.mark.parametrize("name", PROFILES)
def test_the_shipped_profile_names_the_four_rule_lists_beside_it(name: str) -> None:
    rules = yaml.safe_load(_source(name))["rules"]
    assert sorted(entry["file"] for entry in rules.values()) == sorted(RULE_LISTS)
    assert {entry["rules_version"] for entry in rules.values()} == {1}


@pytest.mark.parametrize("name", PROFILES)
def test_the_shipped_profile_is_within_the_bounds(name: str) -> None:
    assert file_bound(name, _source(name)) is None


# --- the prototype's graph (FR-002, SC-002) ----------------------------------------------------------------


def _gate_ids(flow: Mapping[str, Any]) -> list[tuple[str, str, str]]:
    return [(gate["id"], gate["stage"], gate["kind"]) for gate in flow["gates"]]


def _edges(flow: Mapping[str, Any]) -> list[tuple[str, str, str | None]]:
    return [(edge["from"], edge["to"], edge.get("gate")) for edge in flow["edges"]]


def _guides(flow: Mapping[str, Any]) -> dict[str, dict[str, str]]:
    return {stage: entry["guides"] for stage, entry in flow["stages"].items()}


def test_the_legacy_profile_is_the_prototype_graph(legacy: Shipped) -> None:
    prototype = _prototype("flow.yaml")
    assert _guides(legacy.data) == _guides(prototype)
    assert list(legacy.data["stages"]) == STAGES
    assert _gate_ids(legacy.data) == _gate_ids(prototype)
    assert _edges(legacy.data) == _edges(prototype)
    assert legacy.data["void_scope"] == prototype["void_scope"]
    assert "phases" not in legacy.data


def test_the_hybrid_profile_keeps_the_graph_and_adds_the_brief(legacy: Shipped, hybrid: Shipped) -> None:
    assert _guides(hybrid.data) == _guides(legacy.data)
    assert _gate_ids(hybrid.data) == [("brief", "specify", "single-human"), *_gate_ids(legacy.data)]
    brief_edge = ("specify", "concept", None)
    assert _edges(hybrid.data) == [
        ("specify", "concept", "brief") if edge == brief_edge else edge for edge in _edges(legacy.data)
    ]
    assert hybrid.data["void_scope"] == legacy.data["void_scope"]
    assert hybrid.data["stage_checks"] == legacy.data["stage_checks"]


def test_the_hybrid_profile_has_the_prototypes_hybrid_wire_data(hybrid: Shipped) -> None:
    wire = _prototype("hybrid-flow.yaml")
    for key in ("phases", "commitments", "check_evidence", "finding_routes"):
        assert hybrid.data[key] == wire[key], key
    assert [(g["id"], g["asks_user"]) for g in hybrid.data["gates"]] == [
        (g["id"], g["asks_user"]) for g in wire["gates"]
    ]


@pytest.mark.parametrize("name", PINNED)
def test_no_pinned_profile_names_recheck_domains(name: str) -> None:
    # Spec 013 FR-078: each stage's recheck_domains goes in the new profile revision, and the pinned legacy and
    # hybrid revision 1 profiles keep their bytes, so no edit reopens a check it didn't before.
    stages = _load(name).flow.flow.stages
    assert {stage: getattr(stages, stage).recheck_domains for stage in STAGES} == dict.fromkeys(STAGES)


# The sha256 of each pinned profile's bytes on main before hybrid revision 2 shipped (bhn-mol-g7o.14).
PINNED_SHA256 = {
    LEGACY: "f067ee69820a6803b2d00768e13544d616c5cf558be3b19917a69061cece6f19",
    HYBRID: "551f5ddbd16fa74c068aa3cb1462afb306ef29e6d478762b2107f01217b2b755",
}


@pytest.mark.parametrize("name", PINNED)
def test_a_pinned_profile_keeps_its_bytes(name: str) -> None:
    # Spec 001 FR-002, FR-075 and spec 013 FR-074, FR-078: the new revision goes beside the pinned profiles, so a
    # project pinned to one runs as before.
    assert hashlib.sha256(_source(name)).hexdigest() == PINNED_SHA256[name]


# The prototype's DOMAIN_STAGE table at the reference commit 412b5d9 (skills/cad-record/scripts/impact.py lines 90 to
# 96, which reference/ doesn't hold): the earliest stage that accepts a fact of each fingerprint domain, so a change
# of it reopens that stage. It names occurrences and appearance too.
PROTOTYPE_DOMAIN_STAGE = {
    "use_case": "intent",
    "load": "intent",
    "environment": "intent",
    "criterion": "specify",
    "interface": "specify",
    "occurrences": "specify",
    "geometry": "layout",
    "material": "parts",
    "condition": "parts",
    "process": "parts",
    "route": "parts",
    "capability": "parts",
    "source": "parts",
    "setup": "detail",
    "orientation": "detail",
    "finish": "detail",
    "lot": "release",
    "appearance": "detail",
}


def _domain_stages(shipped: Shipped) -> dict[str, str]:
    """Each domain a stage of `shipped` lists in its recheck_domains, with that stage."""
    stages = shipped.flow.flow.stages
    return {
        domain.value: stage for stage in STAGES for domain in getattr(stages, stage).recheck_domains or ()
    }


def test_hybrid_revision_2_names_the_prototypes_domain_of_each_stage(hybrid_2: Shipped) -> None:
    named = [
        domain for entry in hybrid_2.data["stages"].values() for domain in entry.get("recheck_domains", ())
    ]

    assert _domain_stages(hybrid_2) == PROTOTYPE_DOMAIN_STAGE
    assert sorted(named) == sorted(PROTOTYPE_DOMAIN_STAGE)  # each domain at one stage only


REFERENCE_IMPACT_TESTS = REPOSITORY / "reference" / "skills" / "cad-record" / "tests" / "test_impact.py"
# The one domain each reference test that asserts an earliest stage changes, by the test's name.
REFERENCE_CHANGED_DOMAIN = {
    "test_a_grade_change_stales_engineering_fit_support_and_tests_not_geometry": "material",
    "test_an_orientation_change_stales_support_anisotropy_and_fit_and_reopens_its_approval": "orientation",
    "test_a_geometry_change_stales_the_readback": "geometry",
    "test_record_derived_obligations_are_recomputed_never_stale": "use_case",
}


def _earliest_stage(node: ast.AST) -> str | None:
    """The stage of a `self.assertEqual(result.earliest_stage, "<stage>")` call, else None."""
    if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and len(node.args) == 2):
        return None
    if node.func.attr != "assertEqual" or ast.unparse(node.args[0]) != "result.earliest_stage":
        return None
    stage = node.args[1]
    return stage.value if isinstance(stage, ast.Constant) and isinstance(stage.value, str) else None


def _reference_earliest_stages() -> dict[str, str]:
    """Each test of the reference impact tests that asserts an earliest stage, with that stage. The file is parsed,
    never imported."""
    tree = ast.parse(REFERENCE_IMPACT_TESTS.read_text(encoding="utf-8"))
    return {
        function.name: stage
        for function in ast.walk(tree)
        if isinstance(function, ast.FunctionDef)
        for stage in map(_earliest_stage, ast.walk(function))
        if stage is not None
    }


def test_hybrid_revision_2_reopens_the_stage_the_reference_impact_tests_expect(hybrid_2: Shipped) -> None:
    # reference/skills/cad-record/tests/test_impact.py: a grade change reopens parts, an orientation change detail,
    # a geometry change layout and a use-case change intent.
    expected = {REFERENCE_CHANGED_DOMAIN[name]: stage for name, stage in _reference_earliest_stages().items()}
    domain_stages = _domain_stages(hybrid_2)

    assert expected == {
        "material": "parts",
        "orientation": "detail",
        "geometry": "layout",
        "use_case": "intent",
    }
    assert {domain: domain_stages[domain] for domain in expected} == expected


def _without_revision_2(data: dict[str, Any]) -> dict[str, Any]:
    """hybrid revision 2's data without its recheck_domains and its layout_freeze selection-currency requirement."""
    data = copy.deepcopy(data)
    for entry in data["stages"].values():
        entry.pop("recheck_domains", None)
    (layout_freeze,) = [gate for gate in data["gates"] if gate["id"] == "layout_freeze"]
    layout_freeze["requires"]["human"].remove(f"has({SELECTION_CURRENT}) && {SELECTION_CURRENT}")
    return data


def test_hybrid_revision_2_is_revision_1_with_the_selection_currency_and_the_domains(
    hybrid: Shipped, hybrid_2: Shipped
) -> None:
    assert _without_revision_2(hybrid_2.data) == hybrid.data


@pytest.mark.parametrize(
    ("selection", "holds"),
    [
        ({"decision": {"present": True}, "current": True}, True),
        ({"decision": {"present": True}, "current": False}, False),
        ({"decision": {"present": True}}, False),
    ],
    ids=["current", "not current", "absent"],
)
def test_hybrid_revision_2_layout_freeze_needs_the_selection_to_be_current(
    hybrid_2: Shipped, selection: dict[str, Any], holds: bool
) -> None:
    # Spec 013 FR-044, FR-074: an absent fact fails the human step and never passes it.
    (gate,) = [g for g in hybrid_2.data["gates"] if g["id"] == "layout_freeze"]
    activation = _gate_activation(hybrid_2, gate)
    activation["record"]["selection"] = selection

    assert _human_holds(hybrid_2, gate, _contract("GateActivation", activation)) is holds


@pytest.mark.parametrize("name", PINNED)
def test_a_pinned_layout_freeze_reads_no_selection_currency(name: str) -> None:
    loaded = _load(name)
    (gate,) = [g for g in loaded.data["gates"] if g["id"] == "layout_freeze"]
    activation = _gate_activation(loaded, gate)
    del activation["record"]["selection"]["current"]

    assert _human_holds(loaded, gate, _contract("GateActivation", activation)) is True


_FLOW_HOST_SCOPES = {
    ScopeSlot.gate_requirement: "flow.gate",
    ScopeSlot.edge_guard: "flow.edge",
    ScopeSlot.void_scope: "flow.void_scope",
    ScopeSlot.stage_check: "flow.stage_check",
    ScopeSlot.approval_scope_selector: "flow.reapproval_scope",
}


def _host_load(source: bytes) -> FlowLoad:
    # STUB(bhn-6dy): the prototype's rule lists stand in for spec 002's shipped lists and bundles.
    host = cast(FlowCel, CelHost(_FLOW_HOST_SCOPES))
    return load_flow(source, cel=host, rule_lists=verified_bundles(PROTOTYPE_FLOW))


def test_hybrid_revision_2_loads_on_the_cel_host_through_the_presence_lint() -> None:
    guarded = _source(HYBRID_2)
    bare = guarded.replace(
        f"- has({SELECTION_CURRENT}) && {SELECTION_CURRENT}".encode(), b"- record.selection.current"
    )

    load = _host_load(guarded)
    refused = _host_load(bare)

    assert load.issues == ()
    assert load.flow is not None
    # The lint runs on the profile: without its has() guard the requirement is refused and the load stops.
    assert refused.flow is None
    assert [(issue.code, issue.pointer) for issue in refused.issues] == [
        (PRESENCE_UNGUARDED, "/gates/5/requires/human/5")
    ]


def _with_selector(text: str) -> FlowLoad:
    source = _source(HYBRID_2).replace(b"\nrules:\n", f"\nreapproval_scope: '{text}'\n\nrules:\n".encode(), 1)
    return _host_load(source)


def test_a_reapproval_scope_is_checked_at_load_against_the_selectors_scope() -> None:
    clean = _with_selector("change.items.exists(c, c.kind == item.kind && c.id == item.id)")
    unknown = _with_selector('item.nope == "x"')
    not_bool = _with_selector("change.items.size()")

    assert clean.issues == () and clean.flow is not None
    assert clean.flow.program("/reapproval_scope") is not None
    assert [(issue.code, issue.pointer) for issue in unknown.issues] == [(EXPRESSION, "/reapproval_scope")]
    assert [(issue.code, issue.pointer) for issue in not_bool.issues] == [(EXPRESSION, "/reapproval_scope")]


def test_each_gate_sits_on_at_most_one_edge(shipped: Shipped) -> None:
    on_edges = [edge["gate"] for edge in shipped.data["edges"] if "gate" in edge]
    assert len(on_edges) == len(set(on_edges))
    assert "release" not in on_edges


# --- every condition can hold ------------------------------------------------------------------------------


def test_every_requirement_holds_on_a_passing_activation(shipped: Shipped) -> None:
    for requirement in _requirements(shipped):
        activation = _gate_activation(shipped, requirement.gate)
        assert _eval(shipped, requirement.pointer, activation) is True, requirement.pointer


def test_every_edge_guard_holds_on_a_passing_activation(shipped: Shipped) -> None:
    for guard in _guards(shipped):
        assert _eval(shipped, guard.pointer, _edge_activation()) is True, guard.pointer


# --- the gate's mode (FR-002, FR-027, FR-029, FR-074) ------------------------------------------------------


def _human_holds(shipped: Shipped, gate: Mapping[str, Any], activation: Mapping[str, Any]) -> bool:
    return all(_eval(shipped, r.pointer, activation) is True for r in _human(shipped, gate["id"]))


def _with_mode(activation: dict[str, Any], mode: str, answer: dict[str, Any] | None) -> dict[str, Any]:
    changed = copy.deepcopy(activation)
    changed["policy"]["mode"] = mode
    if answer is None:
        del changed["answer"]
    else:
        changed["answer"] = answer
    return changed


DECLINED = {"present": True, "approved": False, "cites": ["DR-001"]}
APPROVED = {"present": True, "approved": True, "cites": ["DR-001"]}


def test_every_human_step_that_asks_reads_the_gates_mode(shipped: Shipped) -> None:
    for gate in shipped.data["gates"]:
        texts = [r.text for r in _human(shipped, gate["id"])]
        if _asks(gate):
            assert any("policy.mode" in text for text in texts), gate["id"]
        else:
            assert not any("policy.mode" in text or "answer" in text for text in texts), gate["id"]


def test_a_middle_gate_closes_under_auto_without_an_answer_and_asks_otherwise(legacy: Shipped) -> None:
    middle = [g for g in legacy.data["gates"] if g["id"] not in KEY_GATES[LEGACY]]
    assert [g["id"] for g in middle] == ["intent", "variant", "parts", "detail", "analysis"]
    for gate in middle:
        activation = _gate_activation(legacy, gate)
        assert _human_holds(legacy, gate, _with_mode(activation, "auto", None)), gate["id"]
        for mode in ("ask", "chat"):
            assert _human_holds(legacy, gate, _with_mode(activation, mode, APPROVED)), (gate["id"], mode)
            assert not _human_holds(legacy, gate, _with_mode(activation, mode, DECLINED)), (gate["id"], mode)
            assert not _human_holds(legacy, gate, _with_mode(activation, mode, None)), (gate["id"], mode)


def test_a_staged_human_step_needs_the_approval_to_cite_its_provisional_decision(shipped: Shipped) -> None:
    uncited = {"present": True, "approved": True, "cites": ["DR-002"]}
    for gate in shipped.data["gates"]:
        if gate["kind"] == STAGED and _asks(gate):
            activation = _with_mode(_gate_activation(shipped, gate), "ask", uncited)
            assert not _human_holds(shipped, gate, activation), gate["id"]


def test_the_legacy_layout_freeze_refuses_auto_at_the_human_step(legacy: Shipped) -> None:
    # FR-027 overrides the prototype, whose layout freeze closed under auto.
    gate = next(g for g in legacy.data["gates"] if g["id"] == "layout_freeze")
    activation = _gate_activation(legacy, gate)
    assert not _human_holds(legacy, gate, _with_mode(activation, "auto", None))
    assert not _human_holds(legacy, gate, _with_mode(activation, "auto", APPROVED))
    assert _human_holds(legacy, gate, _with_mode(activation, "ask", APPROVED))


def test_the_key_gates_need_the_users_approval_under_every_mode(shipped: Shipped) -> None:
    for gate in shipped.data["gates"]:
        if gate["id"] not in KEY_GATES[shipped.name]:
            continue
        activation = _gate_activation(shipped, gate)
        assert not _human_holds(shipped, gate, _with_mode(activation, "auto", None)), gate["id"]
        assert not _human_holds(shipped, gate, _with_mode(activation, "auto", APPROVED)), gate["id"]
        for mode in ("ask", "chat"):
            assert _human_holds(shipped, gate, _with_mode(activation, mode, APPROVED)), (gate["id"], mode)
            assert not _human_holds(shipped, gate, _with_mode(activation, mode, DECLINED)), (gate["id"], mode)


def test_the_hybrid_agent_owned_steps_close_without_an_answer(hybrid: Shipped) -> None:
    agent_owned = [g for g in hybrid.data["gates"] if not _asks(g)]
    assert [g["id"] for g in agent_owned] == ["intent", "variant", "parts", "detail", "analysis"]
    for gate in agent_owned:
        assert _human_holds(hybrid, gate, _with_mode(_gate_activation(hybrid, gate), "ask", None)), gate["id"]


def test_a_staged_human_step_needs_the_unproved_intervals_accepted_on_its_version(shipped: Shipped) -> None:
    accepted_elsewhere = {"id": "DR-004", "version": "v2", "accepts_unproved_intervals": True}
    accepted_here = {**accepted_elsewhere, "version": "v3"}
    for gate in shipped.data["gates"]:
        if gate["kind"] != STAGED:
            continue
        activation = _gate_activation(shipped, gate)
        activation["full_check"]["sweep"]["unproved_intervals"] = ["pair-1:10-20"]
        activation["decisions"] = {"items": [accepted_elsewhere]}
        assert not _human_holds(shipped, gate, activation), gate["id"]
        activation["decisions"] = {"items": [accepted_here]}
        assert _human_holds(shipped, gate, _contract("GateActivation", activation)), gate["id"]


@pytest.mark.parametrize(
    "fast_checks",
    [
        [],
        [{"id": "validate", "status": "fail", "current": True}],
        [{"id": "validate", "status": "pass", "current": False}],
        [
            {"id": "validate", "status": "pass", "current": True},
            {"id": "build", "status": "unknown", "current": True},
        ],
    ],
    ids=["none", "failed", "stale", "one-unknown"],
)
def test_the_provisional_step_needs_every_fast_check_passed_and_current(
    shipped: Shipped, fast_checks: list[dict[str, Any]]
) -> None:
    for gate in shipped.data["gates"]:
        if gate["kind"] != STAGED:
            continue
        activation = _gate_activation(shipped, gate)
        activation["version"]["fast_checks"] = fast_checks
        _contract("GateActivation", activation)
        pointers = [r.pointer for r in _requirements(shipped) if r.gate is gate and r.step == "provisional"]
        assert not all(_eval(shipped, pointer, activation) is True for pointer in pointers), gate["id"]


def _provisional_refusals(
    shipped: Shipped, gate: Mapping[str, Any], activation: Mapping[str, Any]
) -> list[str]:
    """The pointers of `gate`'s provisional requirements that don't hold on `activation`."""
    _contract("GateActivation", dict(activation))
    return [
        r.pointer
        for r in _requirements(shipped)
        if r.gate is gate and r.step == "provisional" and _eval(shipped, r.pointer, activation) is not True
    ]


def _staged(shipped: Shipped) -> list[dict[str, Any]]:
    staged = [gate for gate in shipped.data["gates"] if gate["kind"] == STAGED]
    assert [gate["id"] for gate in staged] == ["layout_freeze", "parts", "detail", "analysis"]
    return staged


def test_the_provisional_step_passes_on_the_complete_required_set(shipped: Shipped) -> None:
    for gate in _staged(shipped):
        assert _provisional_refusals(shipped, gate, _gate_activation(shipped, gate)) == [], gate["id"]


@pytest.mark.parametrize("missing", PROVISIONAL_CHECKS)
def test_a_fast_check_set_missing_one_required_result_is_refused(shipped: Shipped, missing: str) -> None:
    # The fast checks that remain all passed and are current, so only the required-set requirement refuses.
    for gate in _staged(shipped):
        activation = _gate_activation(shipped, gate)
        checks = activation["version"]["fast_checks"]
        activation["version"]["fast_checks"] = [c for c in checks if c["id"] != missing]
        refusing = _provisional_refusals(shipped, gate, activation)
        assert len(refusing) == 1, (gate["id"], refusing)
        assert "version.provisional_checks" in _text(shipped, refusing[0]), gate["id"]


@pytest.mark.parametrize(
    "required",
    [
        {"id": "static.result", "status": "fail", "current": True},
        {"id": "static.result", "status": "unknown", "current": True},
        {"id": "static.result", "status": "pass", "current": False},
    ],
    ids=["failed", "unknown", "stale"],
)
def test_a_required_fast_check_that_didnt_pass_or_is_stale_is_refused(
    shipped: Shipped, required: dict[str, Any]
) -> None:
    # Both the every-fast-check requirement and the required-set requirement refuse it.
    for gate in _staged(shipped):
        activation = _gate_activation(shipped, gate)
        checks = activation["version"]["fast_checks"]
        activation["version"]["fast_checks"] = [required if c["id"] == required["id"] else c for c in checks]
        refusing = _provisional_refusals(shipped, gate, activation)
        assert len(refusing) == 2, (gate["id"], refusing)
        texts = [_text(shipped, pointer) for pointer in refusing]
        assert any("version.provisional_checks" in text for text in texts), gate["id"]


def test_the_provisional_step_is_refused_while_the_required_set_isnt_derived(shipped: Shipped) -> None:
    # STUB(bhn-bmzl): no producer fills version.provisional_checks yet, so every provisional step is refused.
    for gate in _staged(shipped):
        activation = _without(_gate_activation(shipped, gate), ("version", "provisional_checks"))
        refusing = _provisional_refusals(shipped, gate, activation)
        assert len(refusing) == 1, (gate["id"], refusing)
        assert "has(version.provisional_checks)" in _text(shipped, refusing[0]), gate["id"]


def test_an_empty_required_set_leaves_only_the_fast_checks_requirement(shipped: Shipped) -> None:
    for gate in _staged(shipped):
        activation = _gate_activation(shipped, gate)
        activation["version"]["provisional_checks"] = {"items": []}
        assert _provisional_refusals(shipped, gate, activation) == [], gate["id"]
        activation["version"]["fast_checks"] = []
        assert _provisional_refusals(shipped, gate, activation) != [], gate["id"]


def _text(shipped: Shipped, pointer: str) -> str:
    return next(r.text for r in _requirements(shipped) if r.pointer == pointer)


# --- the stage checks (FR-046, FR-057) ---------------------------------------------------------------------


@pytest.mark.parametrize("stage", STAGES)
def test_the_stage_checks_allow_each_class_only_at_its_stages(shipped: Shipped, stage: str) -> None:
    approved = _stage_check_activation(shipped, stage, release_approved=True)
    assert _eval(shipped, "/stage_checks/seal", approved) is (STAGES.index(stage) >= STAGES.index("layout"))
    assert _eval(shipped, "/stage_checks/freeze", approved) is (stage == "design_freeze")
    assert _eval(shipped, "/stage_checks/release", approved) is (stage == "release")


def test_the_release_check_reads_the_release_gates_approval(shipped: Shipped) -> None:
    others_approved = _stage_check_activation(shipped, "release", release_approved=False)
    assert _eval(shipped, "/stage_checks/release", others_approved) is False


# --- the stage outputs (FR-058) ----------------------------------------------------------------------------


def test_the_stage_outputs(shipped: Shipped) -> None:
    outputs = {
        stage: entry["outputs"] for stage, entry in shipped.data["stages"].items() if "outputs" in entry
    }
    assert outputs == {
        "ground": ["product.yaml"],
        "specify": ["requirements.yaml", "interfaces.yaml", "verification.csv"],
        "layout": ["assembly.yaml", "bom.csv", "parts/"],
    }


# --- the profile findings (FR-059) -------------------------------------------------------------------------


def _from_specify_on(stage: str) -> bool:
    return STAGES.index(stage) >= STAGES.index("specify")


def test_only_the_edge_out_of_specify_and_the_gates_from_specify_on_read_the_profile_findings(
    shipped: Shipped,
) -> None:
    reading_guards = [(g.edge["from"], g.edge["to"]) for g in _guards(shipped) if "record.profile" in g.text]
    assert reading_guards == [("specify", "concept")]
    for gate in shipped.data["gates"]:
        reads = {r.step for r in _requirements(shipped) if r.gate is gate and "record.profile" in r.text}
        # Each step that advances the edge or approves the gate reads them; the full step says only when the
        # full check counts as done.
        approving = {"provisional", "human"} if gate["kind"] == STAGED else {"human"}
        expected = approving if _from_specify_on(gate["stage"]) else set()
        assert reads == expected, gate["id"]


def test_an_open_profile_finding_blocks_from_specify_on_and_nothing_earlier(shipped: Shipped) -> None:
    finding = [{"code": "profile.fdm.orientation"}]
    edge = _edge_activation()
    edge["record"]["profile"]["findings"] = finding
    for guard in _guards(shipped):
        blocked = (guard.edge["from"], guard.edge["to"]) == ("specify", "concept")
        assert _eval(shipped, guard.pointer, _contract("EdgeActivation", edge)) is not blocked, guard.pointer
    for gate in shipped.data["gates"]:
        activation = _gate_activation(shipped, gate)
        activation["record"]["profile"]["findings"] = finding
        _contract("GateActivation", activation)
        for step in gate["requires"]:
            if step == "full":
                continue
            holds = all(
                _eval(shipped, r.pointer, activation) is True
                for r in _requirements(shipped)
                if r.gate is gate and r.step == step
            )
            assert holds is not _from_specify_on(gate["stage"]), (gate["id"], step)


# --- the late facts (FR-060) -------------------------------------------------------------------------------


def _conditions_without(shipped: Shipped, path: tuple[str, ...]) -> Iterator[tuple[str, str, dict[str, Any]]]:
    """Each gate requirement and edge guard whose activation holds the fact at `path`: its pointer, its text, and
    its passing activation with that fact absent. A gate activation has no critique and an edge activation no
    light review."""
    if path[0] != "critique":
        for requirement in _requirements(shipped):
            activation = _without(_gate_activation(shipped, requirement.gate), path)
            yield requirement.pointer, requirement.text, _contract("GateActivation", activation)
    if path[0] != "light_review":
        for guard in _guards(shipped):
            yield guard.pointer, guard.text, _contract("EdgeActivation", _without(_edge_activation(), path))


@pytest.mark.parametrize("fact", LATE_FACTS)
def test_an_absent_late_fact_fails_each_condition_that_reads_it(shipped: Shipped, fact: str) -> None:
    reading = 0
    for pointer, text, activation in _conditions_without(shipped, LATE_FACTS[fact]):
        reads = fact in text
        reading += reads
        # False, not an evaluation error: the has() guard makes the absent fact fail the condition.
        assert _eval(shipped, pointer, activation) is (not reads), pointer
    assert reading > 0, f"no condition reads {fact}"


_HOST_SCOPES = {ScopeSlot.gate_requirement: "flow.gate", ScopeSlot.edge_guard: "flow.edge"}
# The bool read of each late fact: the field a rule reads on it.
LATE_FACT_READS = {
    "light_review.mechanical": "light_review.mechanical.returned",
    "light_review.dfm": "light_review.dfm.returned",
    "light_review.findings": "light_review.findings.items.size() > 0",
    "critique.mechanical": "critique.mechanical.verdict.present",
    "critique.dfm": "critique.dfm.verdict.present",
    "critique.findings": "critique.findings.items.size() > 0",
    "record.concept.handoff": "record.concept.handoff.checked",
}


def _scope_of(fact: str) -> ScopeSlot:
    """The slot whose activation holds `fact`: a gate activation has no critique and an edge activation no light
    review."""
    return ScopeSlot.edge_guard if fact.startswith("critique.") else ScopeSlot.gate_requirement


@pytest.mark.parametrize("fact", LATE_FACT_READS)
def test_the_presence_lint_refuses_a_bare_read_of_each_late_fact_and_passes_a_guarded_one(fact: str) -> None:
    host = CelHost(_HOST_SCOPES)
    read = LATE_FACT_READS[fact]

    bare = host.check(_scope_of(fact), read)
    guarded = host.check(_scope_of(fact), f"has({fact}) && {read}")

    assert [(issue.code, issue.line, issue.column) for issue in bare.issues] == [(PRESENCE_UNGUARDED, 1, 1)]
    assert guarded.issues == ()


def test_every_shipped_read_of_a_late_fact_passes_the_presence_lint(shipped: Shipped) -> None:
    """The lint decides it where it covers the field (spec 002, FR-031), so no rule reads one without its has()."""
    host = CelHost(_HOST_SCOPES)
    facts = (*LATE_FACTS, SELECTION_CURRENT)
    reads = [
        (ScopeSlot.gate_requirement, requirement.text)
        for requirement in _requirements(shipped)
        if any(fact in requirement.text for fact in facts)
    ] + [
        (ScopeSlot.edge_guard, guard.text)
        for guard in _guards(shipped)
        if any(fact in guard.text for fact in facts)
    ]

    assert reads
    for slot, text in reads:
        assert host.check(slot, text).issues == (), text


# --- the VOID scope ----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("stage", "built_on", "reopened"),
    [("detail", "v3", True), ("detail", "v2", False), ("detail", None, False), ("layout", "v3", False)],
)
def test_the_void_scope_reopens_a_later_stage_built_on_the_voided_version(
    shipped: Shipped, stage: str, built_on: str | None, reopened: bool
) -> None:
    scope_stage: dict[str, Any] = {"id": stage, "index": STAGES.index(stage)}
    if built_on is not None:
        scope_stage["built_on"] = built_on
    voided = {"stage": {"id": "parts", "index": STAGES.index("parts")}, "version": "v3"}
    activation = _contract("VoidScopeActivation", {"stage": scope_stage, "voided": voided})
    assert _eval(shipped, "/void_scope", activation) is reopened


# --- the guide fragment names ------------------------------------------------------------------------------


def test_every_guide_reference_matches_the_fragment_pattern(shipped: Shipped) -> None:
    fragment = f"{FLOW_SCHEMA}#/$defs/FlowGuideFragment"
    references = [ref for entry in shipped.data["stages"].values() for ref in entry["guides"].values()]
    assert references
    for reference in references:
        assert violations(fragment, reference) == [], reference
    assert violations(fragment, "guides/Parts.md") != []


def _missing_fragments(flow: Mapping[str, Any], package: GuidePackage) -> list[str]:
    """Each guide fragment `flow` names that the package's guide reader can't resolve to a file and a heading,
    as `stage.role: fragment`."""
    reader = GuideReader(package, lambda _read: None)
    missing: list[str] = []
    for stage, entry in flow["stages"].items():
        for role, fragment in entry["guides"].items():
            try:
                reader.fragment(fragment)
            except FragmentInvalid:
                missing.append(f"{stage}.{role}: {fragment}")
    return missing


def test_guide_fragments_resolve(shipped: Shipped) -> None:
    """Spec 008 FR-021: every fragment the shipped flow names is a file and heading of the packaged guides."""
    assert any(entry["guides"] for entry in shipped.data["stages"].values())
    assert _missing_fragments(shipped.data, GuidePackage.shipped()) == []


def test_a_guide_fragment_without_its_file_or_heading_is_named(shipped: Shipped, tmp_path: Path) -> None:
    root = tmp_path / "package"
    shutil.copytree(Path(flow_package.__file__).parent, root / "flow")
    guides = root / "flow" / "data" / "guides"
    (guides / "parts.md").unlink()
    concept = guides / "concept.md"
    concept.write_text("# Concept\n", encoding="utf-8")
    missing = _missing_fragments(shipped.data, GuidePackage(root=root))
    assert "parts.lead: guides/parts.md" in missing
    assert "parts.cad-part-designer: guides/parts.md#part-unit" in missing
    assert "concept.cad-concept-designer: guides/concept.md#variant-unit" in missing
    assert not any(line.startswith("ground.") for line in missing)


def test_the_stage_outputs_of_the_loaded_shipped_flow_are_the_shipped_map_and_no_engine_evaluation_runs() -> (
    None
):
    """FR-014: the one map-building function reads the loaded definition and evaluates nothing."""
    from benchhand_core.record.rules.stage_documents import shipped_stage_outputs, stage_outputs

    class Refusing(SyntaxOnlyCel):
        def eval(self, program: object, activation: Mapping[str, object]) -> object:
            raise AssertionError("the stage-output map evaluated an expression")

    load = load_flow(_source(LEGACY), cel=Refusing(), rule_lists=verified_bundles(PROTOTYPE_FLOW))
    assert load.flow is not None, load.issues
    assert stage_outputs(load.flow.flow) == shipped_stage_outputs()
    assert shipped_stage_outputs()["parts/"] == "layout"
