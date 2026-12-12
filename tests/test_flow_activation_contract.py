# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""flow/activation 0.6.0: the variables each flow slot and rule-list kind sees (spec 001, FR-001, FR-004,
FR-014, FR-045, FR-057, FR-059, FR-060, FR-070, FR-071; spec 012, FR-030, FR-067).

Each activation is typed by the contracts generator's structural walk (``contracts_gen.cel_scopes``), as one
message per slot. Every member read of the prototype fixture's expressions and rule lists is then resolved
through those messages, so a variable the contract doesn't declare fails here before Phase 2's checker sees it.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_contracts import violations
from contracts_gen.cel_scopes import CelType, TypedScope, load_scope_file
from contracts_gen.sources import REPO_ROOT, SCHEMAS_OUT, load_contracts
from rule_lists import holds

PROTOTYPE = Path(__file__).parent / "fixtures" / "flow" / "prototype-412b5d9"
ACTIVATION_ID = "https://benchhand.github.io/benchhand/contracts/flow/activation.schema.json"
SCOPE_FILE = REPO_ROOT / "contracts" / "cel" / "scopes.yaml"

# The model each standalone slot of flow.yaml and each rule-list kind sees. The approval-scope selector's model
# is spec 012's (FR-067); its scope in contracts/cel/scopes.yaml comes with spec 002's bhn-efb0.
ACTIVATIONS = {
    "gate_requirement": "GateActivation",
    "edge_guard": "EdgeActivation",
    "void_scope": "VoidScopeActivation",
    "approval_scope_selector": "ReapprovalScopeActivation",
    "stage_check": "StageCheckActivation",
    "checks_by_iteration": "ChecksByIterationActivation",
    "dispatch": "DispatchActivation",
    "fidelity": "FidelityActivation",
    "rigor": "RigorActivation",
}
MACROS = frozenset({"all", "exists", "exists_one", "filter", "map"})
KEYWORDS = frozenset({"true", "false", "null", "in"})
_TOKEN = re.compile(
    r"""\s*(?:(?P<string>"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')|(?P<number>[0-9]+(?:\.[0-9]+)?)"""
    r"""|(?P<ident>[A-Za-z_][A-Za-z0-9_]*)|(?P<op>&&|\|\||==|!=|>=|<=|[-+*/%!<>?:.,()\[\]{}]))"""
)


def _schema() -> dict[str, Any]:
    return json.loads((files("benchhand_contracts") / "schemas/flow/activation.schema.json").read_text())


@pytest.fixture(scope="module")
def scopes(tmp_path_factory: pytest.TempPathFactory) -> dict[str, TypedScope]:
    """Each slot's activation, typed as one message by the generator's structural walk. The walk
    refuses a node with more than one shape, such as a oneOf with shaped branches, so this fixture fails then."""
    profile = yaml.safe_load(SCOPE_FILE.read_text(encoding="utf-8"))["profile"]
    scope_list = [
        {
            "name": f"flow.{slot}",
            "slot": slot,
            "variables": [{"name": "activation", "schema": ACTIVATION_ID, "pointer": f"/$defs/{model}"}],
            "omit": [],
        }
        for slot, model in ACTIVATIONS.items()
    ]
    path = tmp_path_factory.mktemp("scopes") / "scopes.yaml"
    path.write_text(
        yaml.safe_dump({"profile": profile, "scopes": scope_list}, sort_keys=False), encoding="utf-8"
    )
    typed = load_scope_file(path, load_contracts(REPO_ROOT / SCHEMAS_OUT)).scopes
    return {scope.name.removeprefix("flow."): scope for scope in typed}


# --- the member reads of an expression ---------------------------------------------------------------------


def _tokens(expression: str) -> list[str]:
    tokens, position = [], 0
    while expression[position:].strip():
        match = _TOKEN.match(expression, position)
        assert match is not None, f"untokenizable CEL at {position}: {expression!r}"
        tokens.append(match.group(match.lastgroup or ""))
        position = match.end()
    return tokens


@dataclass
class _Frame:
    """An open bracket: the variable a macro binds in it, and the type the expression continues with after it
    closes (a filter's list, a map index's value), if any."""

    bindings: dict[str, CelType | None] = field(default_factory=dict)
    then: CelType | None = None


class _Reads:
    """Resolves every member read of one expression against a typed scope, with the macro variables bound to
    their list's element type. ``unresolved`` names each read that reaches no declared field."""

    def __init__(self, scope: TypedScope, expression: str) -> None:
        self.messages = {message.full_name: message for message in scope.messages}
        self.root = scope.variables[0].type
        self.tokens = _tokens(expression)
        self.stack = [_Frame()]
        self.unresolved: list[str] = []
        index = 0
        while index < len(self.tokens):
            index = self._step(index)

    def _at(self, index: int) -> str:
        return self.tokens[index] if index < len(self.tokens) else ""

    def _step(self, index: int) -> int:
        token = self.tokens[index]
        if token in "([":
            self.stack.append(_Frame())
        elif token in ")]":
            frame = self.stack.pop()
            if frame.then is not None:
                return self._chain(frame.then, index + 1, "(...)")
        elif token == ".":
            self.unresolved.append(f"a select after {self._at(index - 1)!r}")
        elif re.fullmatch(r"[A-Za-z_]\w*", token) and token not in KEYWORDS and self._at(index + 1) != "(":
            bound, cel = self._variable(token)
            if bound and cel is None:
                return self._skip(index + 1)
            return self._chain(cel, index + 1, token)
        return index + 1

    def _variable(self, name: str) -> tuple[bool, CelType | None]:
        """Whether a macro binds ``name``, and its type. A variable bound over an unresolved list is ``None``,
        and its reads aren't reported again."""
        for frame in reversed(self.stack):
            if name in frame.bindings:
                return True, frame.bindings[name]
        return False, self._field(self.root, name)

    def _skip(self, index: int) -> int:
        """Step over the rest of a chain whose start the caller reported."""
        while self._at(index) == ".":
            if self._at(index + 2) == "(":
                variable = self._at(index + 3) if self._at(index + 1) in MACROS else ""
                self.stack.append(_Frame({variable: None} if variable else {}))
                return index + 4 if variable else index + 3
            index += 2
        return index

    def _field(self, cel: CelType | None, name: str) -> CelType | None:
        if cel is not None and cel.kind == "map":
            return cel.element
        if cel is None or cel.kind != "message":
            return None
        fields = {f.name: f.type for f in self.messages[cel.name].fields}
        return fields.get(name)

    def _chain(self, cel: CelType | None, index: int, path: str) -> int:
        while cel is not None and self._at(index) == "." and self._at(index + 2) != "(":
            path, cel = f"{path}.{self._at(index + 1)}", self._field(cel, self._at(index + 1))
            index += 2
        if cel is None:
            self.unresolved.append(path)
            return self._skip(index)
        if self._at(index) == "[":
            self.stack.append(_Frame(then=cel.element if cel.kind == "map" else None))
            return index + 1
        if self._at(index) == ".":
            return self._method(cel, index, path)
        return index

    def _method(self, receiver: CelType, index: int, path: str) -> int:
        name = self._at(index + 1)
        if name not in MACROS:
            self.stack.append(_Frame())
            return index + 3
        if receiver.kind != "list" or receiver.element is None:
            self.unresolved.append(f"{path}.{name}() on a {receiver.kind}")
            self.stack.append(_Frame({self._at(index + 3): None}))
            return index + 4
        variable = self._at(index + 3)
        self.stack.append(_Frame({variable: receiver.element}, receiver if name == "filter" else None))
        return index + 4


# --- the prototype fixture's expressions, by slot ----------------------------------------------------------


def _flow_expressions(flow: dict[str, Any]) -> Iterator[tuple[str, str, str]]:
    for g, gate in enumerate(flow["gates"]):
        for step, expressions in gate["requires"].items():
            for e, expression in enumerate(expressions):
                yield "gate_requirement", f"flow.yaml#/gates/{g}/requires/{step}/{e}", expression
    for e, edge in enumerate(flow["edges"]):
        if "guard" in edge:
            yield "edge_guard", f"flow.yaml#/edges/{e}/guard", edge["guard"]
    yield "void_scope", "flow.yaml#/void_scope", flow["void_scope"]
    for stage_class, condition in flow.get("stage_checks", {}).items():
        yield "stage_check", f"flow.yaml#/stage_checks/{stage_class}", condition


def _rule_list_expressions(flow: dict[str, Any]) -> Iterator[tuple[str, str, str]]:
    for kind, entry in flow["rules"].items():
        rule_list = yaml.safe_load((PROTOTYPE / entry["file"]).read_text(encoding="utf-8"))
        for c, choice in enumerate(rule_list["rule"]["match"]):
            for key in ("condition", "output", "explanation"):
                if key in choice:
                    yield kind, f"{entry['file']}#/rule/match/{c}/{key}", choice[key]


def _fixture_expressions() -> list[tuple[str, str, str]]:
    flow = yaml.safe_load((PROTOTYPE / "flow.yaml").read_text(encoding="utf-8"))
    return [*_flow_expressions(flow), *_rule_list_expressions(flow)]


FIXTURE_EXPRESSIONS = _fixture_expressions()


def test_each_slot_and_kind_has_its_activation_as_one_message(scopes: dict[str, TypedScope]) -> None:
    package = "benchhand.contracts.flow.activation"
    assert {slot: scope.variables[0].type.name for slot, scope in scopes.items()} == {
        slot: f"{package}.{model}" for slot, model in ACTIVATIONS.items()
    }


def test_the_fixture_has_an_expression_of_every_slot_but_the_stage_check_and_the_reapproval_scope() -> None:
    # The prototype has no stage checks and no reapproval_scope. test_flow_contract.py covers the stage checks'
    # shape, and the reapproval_scope tests below read the flow schema's example.
    assert {slot for slot, _, _ in FIXTURE_EXPRESSIONS} == set(ACTIVATIONS) - {
        "stage_check",
        "approval_scope_selector",
    }


@pytest.mark.parametrize(
    ("slot", "where", "expression"), FIXTURE_EXPRESSIONS, ids=[w for _, w, _ in FIXTURE_EXPRESSIONS]
)
def test_every_variable_the_prototype_fixture_reads_is_declared(
    scopes: dict[str, TypedScope], slot: str, where: str, expression: str
) -> None:
    assert _Reads(scopes[slot], expression).unresolved == []


@pytest.mark.parametrize(
    ("slot", "expression", "unresolved"),
    [
        ("gate_requirement", "record.colour.present", ["record.colour"]),
        ("gate_requirement", "nonesuch", ["nonesuch"]),
        ("gate_requirement", 'light_review.findings.items.exists(f, f.colour == "red")', ["f.colour"]),
        ("gate_requirement", "gates.items.filter(g, g.approved).all(g, g.colour)", ["g.colour"]),
        ("gate_requirement", "record.bom.all(b, b.reconciled)", ["record.bom.all() on a message"]),
        ("checks_by_iteration", 'stage_order.entries["layout"].index > 0', ["(...).index"]),
        ("dispatch", "has(operation.family)", ["operation.family"]),
        ("edge_guard", "answer.approved", ["answer"]),
        # A finding carries its effective disposition's status and decision, never the disposition row.
        ("gate_requirement", "version.findings.items.all(f, has(f.waiver))", ["f.waiver"]),
        # FR-067: the change is a message, never a bare list, and the gate activation gains no approvals.
        ("approval_scope_selector", "change.exists(c, c.id == item.id)", ["change.exists() on a message"]),
        (
            "approval_scope_selector",
            "change.items.exists(c, c.fingerprint != item.fingerprint)",
            ["c.fingerprint"],
        ),
        ("gate_requirement", "approvals.all(a, a.approved)", ["approvals"]),
    ],
)
def test_a_read_the_activation_doesnt_declare_is_unresolved(
    scopes: dict[str, TypedScope], slot: str, expression: str, unresolved: list[str]
) -> None:
    assert _Reads(scopes[slot], expression).unresolved == unresolved


# FR-070: no open major finding on the version, fail-closed until the findings are built.
OPEN_MAJOR_FREE = (
    'has(version.findings) && !version.findings.items.exists(f, f.status == "open" && f.severity == "major")'
)


@pytest.mark.parametrize(
    ("slot", "expression"),
    [
        # FR-057: the shipped release condition reads the release gate's approval from gates.
        ("stage_check", 'stage.id == "release" && gates.items.exists(g, g.id == "release" && g.approved)'),
        # FR-059: an open profile finding blocks the edge out of specify and every gate after it.
        ("edge_guard", "record.profile.findings.size() == 0"),
        ("gate_requirement", 'record.profile.findings.all(f, f.code != "")'),
        # FR-072: the exact-version facts the engine checks the freeze and issue invariant over.
        (
            "gate_requirement",
            "version.expected_checks.all(c, c.present && c.bound && c.sealed && c.complete)",
        ),
        ("stage_check", "version.results.all(r, !(r.due && r.in_scope) || r.outcome == 'pass')"),
        # FR-014: the fast checks a staged gate's provisional step requires.
        (
            "gate_requirement",
            "has(version.provisional_checks) && version.provisional_checks.items.all(id,"
            ' version.fast_checks.exists(c, c.id == id && c.status == "pass" && c.current))',
        ),
        ("stage_check", "version.outputs.all(o, o.sealed) && version.failed.size() == 0"),
        (
            "gate_requirement",
            "has(version.frozen) && version.frozen.manifest_sha256 == version.manifest_sha256",
        ),
        ("gate_requirement", "unconfirmed_decisions.items.size() == 0"),
        # FR-068, FR-069: each commitment's derived state on the version.
        (
            "gate_requirement",
            "commitments.items.all(c, c.current && !c.stale && !c.unconfirmed && c.changed_count == 0)",
        ),
        ("stage_check", 'commitments.items.exists(c, c.kind == "freeze" && c.version == version.label)'),
        # Each changed basis item is record/product's basis_item_name, a union of string branches.
        ("gate_requirement", 'commitments.items.all(c, !c.changed.exists(i, i.startsWith("requirement:")))'),
        # A rule that relies on the list being complete checks it against the count.
        ("gate_requirement", "commitments.items.all(c, c.changed.size() == c.changed_count)"),
        # FR-070, FR-071: the version's findings, each with its effective disposition and owning activity.
        ("gate_requirement", OPEN_MAJOR_FREE),
        (
            "stage_check",
            'version.findings.items.all(f, !has(f.activity) || f.activity.startsWith("detail/"))',
        ),
        ("gate_requirement", "version.findings.items.all(f, !has(f.attempts) || f.attempts < 3)"),
        (
            "gate_requirement",
            'version.findings.items.all(f, f.producer.bundle.startsWith(".benchhand/sealed/")'
            " && f.producer.manifest_sha256 != version.manifest_sha256)",
        ),
        (
            "stage_check",
            'version.findings.items.exists(f, f.code == "process.fdm.overhang" && f.outcome == "fail"'
            ' && f.id != "" && has(f.obligation) && has(f.decision))',
        ),
    ],
)
def test_the_release_check_the_profile_findings_and_the_version_facts_are_declared(
    scopes: dict[str, TypedScope], slot: str, expression: str
) -> None:
    assert _Reads(scopes[slot], expression).unresolved == []


@pytest.mark.parametrize("model", ["GateActivation", "StageCheckActivation"])
def test_the_commitments_refer_to_the_record_commitment(model: str) -> None:
    definitions = _schema()["$defs"]
    assert definitions[model]["properties"]["commitments"]["$ref"] == "#/$defs/CommitmentStates"
    assert "commitments" in definitions[model]["required"]
    states = definitions["CommitmentStates"]
    assert states["properties"]["items"]["items"] == {"$ref": "#/$defs/CommitmentFacts"}
    assert states["required"] == ["items"]
    refs = {name: p.get("$ref") for name, p in definitions["CommitmentFacts"]["properties"].items()}
    assert refs["kind"] == "../record/decision.schema.json#/$defs/commitment_kind"
    assert refs["version"] == "../record/common.schema.json#/$defs/version"
    assert refs["decision"] == "../record/common.schema.json#/$defs/decision"
    changed = definitions["CommitmentFacts"]["properties"]["changed"]
    assert changed["items"] == {"$ref": "../record/product.schema.json#/$defs/basis_item_name"}
    commitment = {
        "kind": "brief",
        "version": "v4",
        "decision": "DR-012",
        "current": False,
        "stale": True,
        "unconfirmed": False,
        "changed_count": 3,
        "changed": ["requirement:REQ-001", ".benchhand/sealed/freeze/v4/drawing.pdf", "hw/cad/part.step"],
    }
    assert violations(f"{ACTIVATION_ID}#/$defs/CommitmentFacts", commitment) == []
    assert (
        violations(f"{ACTIVATION_ID}#/$defs/CommitmentFacts", {**commitment, "changed": ["notes.md"]}) != []
    )
    assert violations(f"{ACTIVATION_ID}#/$defs/CommitmentFacts", {**commitment, "kind": "intent"}) != []


COMMITMENT_FACTS = {
    "kind": "freeze",
    "version": "v4",
    "decision": "DR-012",
    "current": False,
    "stale": True,
    "unconfirmed": False,
    "changed_count": 1,
}


def test_the_changed_basis_items_may_be_omitted() -> None:
    """changed is optional: the schema can't make a positive changed_count require the list, so a producer
    supplies it and a rule that relies on it checks it against the count."""
    assert violations(f"{ACTIVATION_ID}#/$defs/CommitmentFacts", COMMITMENT_FACTS) == []


def test_the_changed_basis_items_refuse_a_repeated_item() -> None:
    once = {**COMMITMENT_FACTS, "changed": ["variant:chosen"]}
    twice = {**COMMITMENT_FACTS, "changed": ["variant:chosen", "variant:chosen"], "changed_count": 2}
    assert violations(f"{ACTIVATION_ID}#/$defs/CommitmentFacts", once) == []
    assert [
        v.schema_path.rsplit("/", 1)[-1] for v in violations(f"{ACTIVATION_ID}#/$defs/CommitmentFacts", twice)
    ] == ["uniqueItems"]


def _per_variable_scope(tmp_path: Path, slot: str, names: list[str]) -> TypedScope:
    """The production layout: each named top-level field of the slot's activation is a variable of its own."""
    profile = yaml.safe_load(SCOPE_FILE.read_text(encoding="utf-8"))["profile"]
    model = ACTIVATIONS[slot]
    variables = [
        {"name": n, "schema": ACTIVATION_ID, "pointer": f"/$defs/{model}/properties/{n}"} for n in names
    ]
    scope = {"name": f"flow.{slot}", "slot": slot, "variables": variables, "omit": []}
    path = tmp_path / "scopes.yaml"
    path.write_text(
        yaml.safe_dump({"profile": profile, "scopes": [scope]}, sort_keys=False), encoding="utf-8"
    )
    (typed,) = load_scope_file(path, load_contracts(REPO_ROOT / SCHEMAS_OUT)).scopes
    return typed


def _message_fields(scope: TypedScope, message: str) -> dict[str, bool]:
    found = {m.full_name: m for m in scope.messages}[f"benchhand.contracts.flow.activation.{message}"]
    return {f.name: f.required for f in found.fields}


@pytest.mark.parametrize(
    ("slot", "late_fact", "message"),
    [("gate_requirement", "light_review", "LightReviewFacts"), ("edge_guard", "critique", "CritiqueFacts")],
)
def test_a_top_level_late_fact_is_always_bound_and_each_of_its_fields_is_optional(
    tmp_path: Path, slot: str, late_fact: str, message: str
) -> None:
    # FR-060: a scope variable is always bound and carries no presence, so the late fact is a required message
    # the engine binds as {} until its producer lands. Each field is optional, so has(critique.mechanical)
    # tells an absent review from a returned one, as has(operation.kind) does for dispatch.
    assert late_fact in _schema()["$defs"][ACTIVATIONS[slot]]["required"]
    scope = _per_variable_scope(tmp_path, slot, [late_fact])
    assert [(v.name, v.type.kind) for v in scope.variables] == [(late_fact, "message")]
    assert _message_fields(scope, message) == {"mechanical": False, "dfm": False, "findings": False}
    assert violations(f"{ACTIVATION_ID}#/$defs/{message}", {}) == []


def _published(contract: str) -> dict[str, Any]:
    return json.loads((files("benchhand_contracts") / f"schemas/{contract}.schema.json").read_text())


def test_each_finding_fact_refers_to_the_producer_finding_and_its_disposition() -> None:
    # FR-070, FR-071: an undispositioned finding has no findings.yaml row, so the fact takes the producer's
    # finding row for its identity and the findings record's definitions for the disposition. Each is a $ref.
    finding = _schema()["$defs"]["FindingFacts"]["properties"]
    common = "../record/common.schema.json#/$defs/"
    findings = "../record/manufacturing-findings.schema.json#/$defs/"
    refs = {name: node.get("$ref") for name, node in finding.items()}
    assert refs == {
        "id": f"{common}semantic_id",
        "code": f"{common}finding_code",
        "obligation": f"{common}obligation_id",
        "severity": f"{common}severity",
        "outcome": f"{common}outcome",
        "producer": f"{findings}producer_bundle",
        "status": f"{findings}finding_status",
        "decision": f"{common}decision",
        "activity": "flow.schema.json#/$defs/FlowActivity",
        "attempts": None,
    }
    # Each target is the definition its source contract uses: the disposition's producer and decision, and the
    # route's activity.
    disposition = _published("record/manufacturing-findings")["$defs"]["disposition"]["properties"]
    assert disposition["producer"]["$ref"] == "#/$defs/producer_bundle"
    assert disposition["decision"]["$ref"] == "common.schema.json#/$defs/decision"
    route = _published("flow/flow")["$defs"]["FindingRoute"]["properties"]["activity"]
    assert route["$ref"] == "#/$defs/FlowActivity"
    # attempts is a count with no contract maximum: K lives in the limit registry (ADR-0024).
    assert {k: v for k, v in finding["attempts"].items() if k != "description"} == {
        "type": "integer",
        "minimum": 0,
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


@pytest.mark.parametrize(
    ("change", "refused_at"),
    [
        ({}, []),
        ({"activity": "detail/cad-part-designer", "attempts": 0, "decision": "DR-020"}, []),
        ({"producer": {**OPEN_FINDING["producer"], "bundle": "hw/checks/v1/TST-0001"}}, []),
        ({"status": "waived"}, ["/status"]),
        # accepted_not_verified names a result row, never a finding, so it shows only on results[] (FR-071).
        ({"status": "accepted_not_verified"}, ["/status"]),
        ({"status": "accepted_waiver"}, []),
        ({"attempts": -1}, ["/attempts"]),
        ({"activity": "detail"}, ["/activity"]),
        ({"producer": {"bundle": ".benchhand/sealed/checks/v3/process-fdm"}}, ["/producer"]),
    ],
)
def test_a_finding_fact_takes_the_finding_statuses_and_a_routed_activity(
    change: dict[str, Any], refused_at: list[str]
) -> None:
    refused = violations(f"{ACTIVATION_ID}#/$defs/FindingFacts", {**OPEN_FINDING, **change})
    assert sorted({v.pointer for v in refused}) == refused_at


@pytest.mark.parametrize("slot", ["gate_requirement", "stage_check"])
def test_the_version_findings_are_an_optional_message_in_the_production_scope_layout(
    tmp_path: Path, slot: str
) -> None:
    # The production layout makes version a variable of its own. findings is an optional message wrapping its
    # items, so has(version.findings) tells findings not yet built from a version with none (ADR-0020).
    scope = _per_variable_scope(tmp_path, slot, ["version"])
    assert _message_fields(scope, "VersionFacts")["findings"] is False
    assert _message_fields(scope, "VersionFindings") == {"items": True}
    assert _message_fields(scope, "FindingFacts") == {
        "id": True,
        "code": True,
        "obligation": False,
        "severity": True,
        "outcome": True,
        "producer": True,
        "status": True,
        "decision": False,
        "activity": False,
        "attempts": False,
    }
    messages = {m.full_name: m for m in scope.messages}
    prefix = "benchhand.contracts.flow.activation."
    finding = {f.name: f.type.cel_name for f in messages[f"{prefix}FindingFacts"].fields}
    assert finding["status"] == finding["activity"] == "string"
    assert finding["attempts"] == "int"
    producer = {f.name: f.type.cel_name for f in messages[f"{prefix}FindingFacts"].fields}["producer"]
    assert producer == "benchhand.contracts.record.manufacturing_findings.ProducerBundle"
    bundle = {m.full_name: m for m in scope.messages}[producer]
    # producer.bundle is a union of string branches, which cel_scopes types as a string (bhn-kx84).
    assert {f.name: f.type.cel_name for f in bundle.fields} == {
        "bundle": "string",
        "manifest_sha256": "string",
    }


@pytest.mark.parametrize(
    ("version", "holds_"),
    [
        ({}, False),
        ({"findings": {"items": []}}, True),
        ({"findings": {"items": [OPEN_FINDING]}}, False),
        ({"findings": {"items": [{**OPEN_FINDING, "status": "accepted_waiver"}]}}, True),
        ({"findings": {"items": [{**OPEN_FINDING, "severity": "minor"}]}}, True),
    ],
)
def test_has_tells_version_findings_not_yet_built_from_a_version_with_none(
    version: dict[str, Any], holds_: bool
) -> None:
    assert holds(OPEN_MAJOR_FREE, {"version": version}) is holds_


FINDINGS_LISTS = [("LightReviewFacts", "LightReviewFindings"), ("CritiqueFacts", "CritiqueFindings")]


def test_the_provisional_checks_are_an_optional_message_of_check_ids(tmp_path: Path) -> None:
    # FR-014: the set is an optional message wrapping its items, so has(version.provisional_checks) tells a set
    # not yet derived from an empty one (ADR-0020), as with version.findings.
    scope = _per_variable_scope(tmp_path, "gate_requirement", ["version"])
    assert _message_fields(scope, "VersionFacts")["provisional_checks"] is False
    assert _message_fields(scope, "ProvisionalChecks") == {"items": True}
    messages = {m.full_name: m for m in scope.messages}
    checks = messages["benchhand.contracts.flow.activation.ProvisionalChecks"]
    assert {f.name: f.type.cel_name for f in checks.fields} == {"items": "list(string)"}


def test_the_provisional_checks_refuse_a_repeated_check() -> None:
    schema = f"{ACTIVATION_ID}#/$defs/ProvisionalChecks"
    assert violations(schema, {"items": ["static.result"]}) == []
    twice = violations(schema, {"items": ["static.result", "static.result"]})
    assert [v.schema_path.rsplit("/", 1)[-1] for v in twice] == ["uniqueItems"]


def test_the_check_id_is_a_bare_ref_to_the_common_check_id() -> None:
    # ADR-0017: the check id shape lives once, in common/check. CheckId keeps its published name with no sibling
    # keyword, so the alias rule reads the move as unchanged and a violation names the common definition.
    assert _schema()["$defs"]["CheckId"] == {"$ref": "../common/check.schema.json#/$defs/check_id"}
    assert {"type", "pattern"} <= _published("common/check")["$defs"]["check_id"].keys()
    schema = f"{ACTIVATION_ID}#/$defs/ProvisionalChecks"
    assert violations(schema, {"items": ["fea.stale_cases"]}) == []
    (bad,) = violations(schema, {"items": ["Fea.stale_cases"]})
    assert bad.schema_path.endswith("common/check.schema.json#/$defs/check_id/pattern")


@pytest.mark.parametrize(("model", "wrapper"), FINDINGS_LISTS)
def test_a_late_findings_list_is_an_optional_message_wrapping_its_items(model: str, wrapper: str) -> None:
    # ADR-0020 maps an array to a repeated field, which can't tell an omitted list from []. A message field keeps
    # presence, so the findings are an optional object holding items, never a bare array.
    definitions = _schema()["$defs"]
    assert definitions[model]["properties"]["findings"]["$ref"] == f"#/$defs/{wrapper}"
    assert "findings" not in definitions[model].get("required", [])
    assert definitions[wrapper]["type"] == "object"
    assert definitions[wrapper]["required"] == ["items"]
    assert definitions[wrapper]["properties"]["items"]["type"] == "array"


CRITIQUE_GUARD = "has(critique.findings) && critique.findings.items.all(f, f.disposition.present)"
MAJOR_FREE = '!light_review.findings.items.exists(f, f.severity == "MAJOR")'
LIGHT_REVIEW_FULL = f"has(light_review.findings) && {MAJOR_FREE}"


@pytest.mark.parametrize(
    ("expression", "data", "holds_"),
    [
        ("has(critique.findings)", {"critique": {}}, False),
        ("has(critique.findings)", {"critique": {"findings": {"items": []}}}, True),
        (CRITIQUE_GUARD, {"critique": {}}, False),
        (CRITIQUE_GUARD, {"critique": {"findings": {"items": []}}}, True),
        (CRITIQUE_GUARD, {"critique": {"findings": {"items": [{"disposition": {"present": False}}]}}}, False),
        (LIGHT_REVIEW_FULL, {"light_review": {}}, False),
        (LIGHT_REVIEW_FULL, {"light_review": {"findings": {"items": []}}}, True),
        (LIGHT_REVIEW_FULL, {"light_review": {"findings": {"items": [{"severity": "MAJOR"}]}}}, False),
    ],
)
def test_has_tells_findings_not_yet_returned_from_a_return_with_none(
    expression: str, data: dict[str, Any], holds_: bool
) -> None:
    # A dyn-map activation through cel-expr-python. Proving the same on proto descriptors is CP-5's (bhn-8un),
    # which loads the generated descriptor sets.
    assert holds(expression, data) is holds_


def test_the_fixture_guards_both_findings_lists() -> None:
    flow = yaml.safe_load((PROTOTYPE / "flow.yaml").read_text(encoding="utf-8"))
    guards = [edge["guard"] for edge in flow["edges"] if edge.get("to") == "design_freeze"]
    assert guards == [CRITIQUE_GUARD]
    parts = next(gate for gate in flow["gates"] if gate["id"] == "parts")
    assert LIGHT_REVIEW_FULL in parts["requires"]["full"]


def test_the_concept_handoff_is_an_optional_field_of_the_record_facts(tmp_path: Path) -> None:
    scope = _per_variable_scope(tmp_path, "edge_guard", ["record"])
    assert _message_fields(scope, "ConceptFacts") == {"handoff": False}


def test_the_void_scopes_built_on_is_optional_and_the_fixture_guards_it(tmp_path: Path) -> None:
    scope = _per_variable_scope(tmp_path, "void_scope", ["stage", "voided"])
    assert _message_fields(scope, "VoidScopeStage")["built_on"] is False
    flow = yaml.safe_load((PROTOTYPE / "flow.yaml").read_text(encoding="utf-8"))
    assert "has(stage.built_on)" in flow["void_scope"]


@pytest.mark.parametrize(
    ("built_on", "reopened"),
    [({"built_on": "v3"}, True), ({"built_on": "v2"}, False), ({}, False)],
)
def test_the_void_scope_reopens_a_later_stage_built_on_the_voided_version(
    built_on: dict[str, str], reopened: bool
) -> None:
    flow = yaml.safe_load((PROTOTYPE / "flow.yaml").read_text(encoding="utf-8"))
    data = {
        "stage": {"id": "detail", "index": 6, **built_on},
        "voided": {"stage": {"id": "layout", "index": 4}, "version": "v3"},
    }
    assert holds(flow["void_scope"], data) is reopened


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


def _approved_item() -> dict[str, Any]:
    """One approved item, from flow/flow's ApprovalScope example: an interface with no reapproves."""
    examples = json.loads((files("benchhand_contracts") / "examples/flow/flow.examples.json").read_text())
    scopes = [
        valid
        for case in examples["cases"]
        if case["schema_id"].endswith("/flow/flow.schema.json#/$defs/ApprovalScope")
        for valid in case["valid"]
    ]
    (item,) = [item for scope in scopes for item in scope["items"] if item["kind"] == "interface"]
    return item


REAPPROVAL_SCOPE = f"{ACTIVATION_ID}#/$defs/ReapprovalScopeActivation"


def test_the_reapproval_scope_activation_is_one_approved_item_and_the_change(tmp_path: Path) -> None:
    # FR-067: two variables, the approved item {kind, id, fingerprint} and the change, a message whose items
    # hold the {kind, id} of each item whose fingerprint differs. Each is a message, never a bare list.
    item = _approved_item()
    assert (
        violations(
            "https://benchhand.github.io/benchhand/contracts/flow/flow.schema.json#/$defs/ApprovedItem", item
        )
        == []
    )
    activation = {"item": item, "change": {"items": [{"kind": "part", "id": "LMP-0003"}]}}
    assert violations(REAPPROVAL_SCOPE, activation) == []

    scope = _per_variable_scope(tmp_path, "approval_scope_selector", ["item", "change"])
    assert [(v.name, v.type.kind) for v in scope.variables] == [("item", "message"), ("change", "message")]
    assert _message_fields(scope, "ReapprovalItem") == {"kind": True, "id": True, "fingerprint": True}
    assert _message_fields(scope, "ReapprovalChange") == {"items": True}
    assert _message_fields(scope, "ReapprovalChangedItem") == {"kind": True, "id": True}


def test_the_reapproval_scope_activation_refers_to_the_approved_item() -> None:
    definitions = _schema()["$defs"]
    assert definitions["ReapprovalScopeActivation"]["x-status"] == "provisional"
    top = definitions["ReapprovalScopeActivation"]
    assert (set(top["properties"]), set(top["required"])) == ({"item", "change"}, {"item", "change"})
    flow = _published("flow/flow")["$defs"]["ApprovedItem"]["properties"]
    for model in ("ReapprovalItem", "ReapprovalChangedItem"):
        properties = definitions[model]["properties"]
        assert properties["kind"] == {"$ref": "flow.schema.json#/$defs/ApprovedItemKind"}
        assert properties["id"] == flow["id"]
    assert definitions["ReapprovalItem"]["properties"]["fingerprint"] == {
        "$ref": "../record/common.schema.json#/$defs/sha256"
    }


@pytest.mark.parametrize(
    ("change", "refused"),
    [
        ([{"kind": "part", "id": "LMP-0003"}], "type"),
        ({"items": [{"kind": "drawing", "id": "DWG-001"}]}, "enum"),
        ({"items": [{"kind": "part", "id": ""}]}, "minLength"),
        ({"items": [{"kind": "part", "id": "LMP-0003"}, {"kind": "part", "id": "LMP-0003"}]}, "uniqueItems"),
    ],
    ids=["bare-list", "unknown-kind", "empty-id", "repeated-item"],
)
def test_the_reapproval_scope_activation_refuses_a_change_off_the_model(change: Any, refused: str) -> None:
    activation = {"item": _approved_item(), "change": change}
    assert [v.schema_path.rsplit("/", 1)[-1] for v in violations(REAPPROVAL_SCOPE, activation)] == [refused]


def test_the_reapproval_scope_activation_holds_no_reapproves() -> None:
    # The item is {kind, id, fingerprint}: the baseline decision an approval reapproves after isn't the selector's.
    activation = {"item": {**_approved_item(), "reapproves": "DR-013"}, "change": {"items": []}}
    assert [v.pointer for v in violations(REAPPROVAL_SCOPE, activation)] == ["/item"]


def test_the_flow_examples_reapproval_scope_reads_only_the_model(scopes: dict[str, TypedScope]) -> None:
    expression = _flow_example()["reapproval_scope"]
    assert _Reads(scopes["approval_scope_selector"], expression).unresolved == []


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
    changed: list[dict[str, str]], affected: bool
) -> None:
    activation = {"item": _approved_item(), "change": {"items": changed}}
    assert violations(REAPPROVAL_SCOPE, activation) == []
    assert holds(_flow_example()["reapproval_scope"], activation) is affected


def test_an_assembly_wide_output_names_no_part() -> None:
    # FR-072: each drawing's sheets are outputs, and a top-level or subassembly sheet belongs to no made part.
    sheet = {"path": "drawings/assembly/sheet-1.pdf", "sha256": "a" * 64, "sealed": True}
    assert violations(f"{ACTIVATION_ID}#/$defs/OutputFacts", sheet) == []
    part_sheet = {**sheet, "part": "LMP-0002"}
    assert violations(f"{ACTIVATION_ID}#/$defs/OutputFacts", part_sheet) == []


@pytest.mark.parametrize(("model", "field_name"), [("GatePolicyFacts", "rigor"), ("RigorPolicy", "rigor")])
def test_the_rigor_refers_to_the_policy_rigor(model: str, field_name: str) -> None:
    assert (
        _schema()["$defs"][model]["properties"][field_name]["$ref"]
        == "../record/policy.schema.json#/$defs/rigor"
    )


OBJECT_MODELS = sorted(name for name, d in _schema()["$defs"].items() if "properties" in d)


@pytest.mark.parametrize("model", OBJECT_MODELS)
def test_each_model_refuses_an_extra_property(model: str) -> None:
    refused = violations(f"{ACTIVATION_ID}#/$defs/{model}", {"unexpected": True})
    assert [v.pointer for v in refused if v.schema_path.endswith(f"/$defs/{model}/additionalProperties")] == [
        ""
    ]


@pytest.mark.parametrize(
    ("model", "key", "value", "key_type"),
    [
        ("StageOrder", "nowhere", 0, "record/common.schema.json#/$defs/stage/enum"),
        (
            "GateApprovals",
            "Not-A-Gate",
            {"approved": True},
            "record/common.schema.json#/$defs/gate_id/pattern",
        ),
    ],
)
def test_a_map_refuses_a_key_outside_its_key_type(model: str, key: str, value: Any, key_type: str) -> None:
    refused = violations(f"{ACTIVATION_ID}#/$defs/{model}", {key: value})
    assert [v.schema_path.rsplit("contracts/", 1)[1] for v in refused] == [key_type]


def _property_names(node: Any) -> Iterator[str]:
    if isinstance(node, dict):
        yield from node.get("properties", {})
        for child in node.values():
            yield from _property_names(child)
    elif isinstance(node, list):
        for child in node:
            yield from _property_names(child)


def test_no_model_declares_a_when_and_every_activation_has_a_slot() -> None:
    # FR-004: the flow contract has no when field (ledger 001-M4). Every activation model is the model of one
    # slot or rule-list kind.
    definitions = _schema()["$defs"]
    assert "when" not in set(_property_names(definitions))
    assert {name for name in definitions if name.endswith("Activation")} == set(ACTIVATIONS.values())


def test_the_dispatch_activation_references_the_record_obligation_and_always_binds_the_operation() -> None:
    dispatch = _schema()["$defs"]["DispatchActivation"]
    assert dispatch["properties"]["obligation"] == {"$ref": "../record/common.schema.json#/$defs/obligation"}
    assert sorted(dispatch["required"]) == ["obligation", "operation"]
    missing = violations(f"{ACTIVATION_ID}#/$defs/DispatchOperation", {})
    assert missing == []
