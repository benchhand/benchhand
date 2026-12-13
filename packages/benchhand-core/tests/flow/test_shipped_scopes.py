# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The shipped flow profiles, the prototype's rule lists and the published contract examples check against spec
002's real flow and rule-list scopes (spec 002, FR-001, FR-002, FR-019, plan B7). Each expression goes through
``CelHost.check`` and must give its exact type: ``bool`` for a standalone slot and a condition, the kind's type
for an output, and ``string`` for an explanation. Each test counts the expressions it checks against a count read
from the document by another route, so an expression the walk misses fails it too."""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Iterator, Mapping
from importlib.resources import files
from pathlib import Path
from typing import Any
from urllib.parse import urldefrag, urljoin

import pytest
import yaml
from benchhand_contracts.models.cel.scope_schema import ScopeSlot
from benchhand_core.cel import CelHost
from benchhand_core.cel.findings import CHECK_OUTPUT_TYPE
from benchhand_core.cel.host import SLOT_OUTPUT_TYPES
from benchhand_core.flow.expressions import CEL_EXPRESSION, CEL_EXPRESSIONS, standalone_expressions
from benchhand_core.flow.loader import FLOW_SCHEMA, SLOTS

REPO_ROOT = Path(__file__).resolve().parents[4]
SHIPPED = files("benchhand_core.flow") / "data"
PROFILES = ("flow.yaml", "hybrid.yaml", "hybrid-2.yaml")
PROTOTYPE = REPO_ROOT / "tests" / "fixtures" / "flow" / "prototype-412b5d9"
CONTRACTS = files("benchhand_contracts")
CONTRACTS_BASE = "https://benchhand.github.io/benchhand/contracts/"
CONTRIBUTION_SCHEMA = f"{CONTRACTS_BASE}policy/contribution.schema.json"
SCOPES = {
    ScopeSlot.gate_requirement: "flow.gate",
    ScopeSlot.edge_guard: "flow.edge",
    ScopeSlot.void_scope: "flow.void_scope",
    ScopeSlot.stage_check: "flow.stage_check",
    ScopeSlot.checks_by_iteration: "rule_list.checks_by_iteration",
    ScopeSlot.dispatch: "rule_list.dispatch",
    ScopeSlot.fidelity: "rule_list.fidelity",
    ScopeSlot.rigor: "rule_list.rigor",
}
RULE_LISTS = {
    "checks-by-iteration.celpolicy": ScopeSlot.checks_by_iteration,
    "dispatch.celpolicy": ScopeSlot.dispatch,
    "fidelity.celpolicy": ScopeSlot.fidelity,
    "rigor.celpolicy": ScopeSlot.rigor,
}
STANDALONE = {ScopeSlot.gate_requirement, ScopeSlot.edge_guard, ScopeSlot.void_scope, ScopeSlot.stage_check}
Checked = tuple[str, ScopeSlot, str, str]
"""An expression to check: where it is, its slot, its text and the type it must give."""


@pytest.fixture(scope="module")
def host() -> CelHost:
    return CelHost(SCOPES)


def _failures(host: CelHost, expressions: list[Checked]) -> dict[str, tuple[str | None, list[str]]]:
    """Each expression that doesn't check in its slot's scope or doesn't give exactly its type. An output-type
    issue is left to the type comparison, so an explanation, whose type isn't its slot's, checks too."""
    failed: dict[str, tuple[str | None, list[str]]] = {}
    for where, slot, text, expected in expressions:
        result = host.check(slot, text)
        issues = [issue.message for issue in result.issues if issue.code != CHECK_OUTPUT_TYPE]
        # A bare empty list literal is list(dyn) on its own; in the compiled chain it takes the kind's element type.
        empty_list = text.strip() == "[]" and expected == "list(string)" and result.output_type == "list(dyn)"
        if issues or (result.output_type != expected and not empty_list):
            failed[where] = (result.output_type, issues)
    return failed


def _counts(expressions: list[Checked]) -> Counter[tuple[ScopeSlot, str]]:
    return Counter((slot, expected) for _, slot, _, expected in expressions)


# --- flow.yaml and policy contributions ----------------------------------------------------------------------


def _flow_expressions(document: Any, where: str) -> tuple[list[Checked], list[str]]:
    """The standalone expressions of a flow document by the loader's walk, and the pointers of those under the
    approval-scope selector, which has no scope yet and which the loader leaves unchecked."""
    found = [
        (item, SLOTS[item.pointer.split("/")[1]]) for item in standalone_expressions(FLOW_SCHEMA, document)
    ]
    checked = [
        (f"{where}{item.pointer}", slot, item.text, "bool")
        for item, slot in found
        if slot is not ScopeSlot.approval_scope_selector
    ]
    skipped = [item.pointer for item, slot in found if slot is ScopeSlot.approval_scope_selector]
    return checked, skipped


def _flow_counts(document: Mapping[str, Any]) -> Counter[tuple[ScopeSlot, str]]:
    """The expressions of a flow document, counted from its fields rather than by the schema walk."""
    counts: Counter[tuple[ScopeSlot, str]] = Counter()
    for gate in document.get("gates", []):
        for requirements in gate.get("requires", {}).values():
            counts[ScopeSlot.gate_requirement, "bool"] += len(requirements)
    counts[ScopeSlot.edge_guard, "bool"] += sum("guard" in edge for edge in document.get("edges", []))
    counts[ScopeSlot.void_scope, "bool"] += "void_scope" in document
    counts[ScopeSlot.stage_check, "bool"] += len(document.get("stage_checks", {}))
    return +counts


@pytest.mark.parametrize("profile", PROFILES)
def test_every_standalone_expression_of_a_shipped_profile_checks_as_bool_against_its_slots_scope(
    host: CelHost, profile: str
) -> None:
    document = yaml.safe_load((SHIPPED / profile).read_text(encoding="utf-8"))
    expressions, skipped = _flow_expressions(document, profile)

    assert {slot for _, slot, _, _ in expressions} == STANDALONE
    assert (_counts(expressions), skipped) == (_flow_counts(document), [])
    assert _failures(host, expressions) == {}


# --- rule lists ----------------------------------------------------------------------------------------------


def _rule_list_expressions(document: Mapping[str, Any], slot: ScopeSlot, where: str) -> list[Checked]:
    """Each condition as ``bool``, each output as the kind's type and each explanation as ``string`` (FR-019)."""
    expressions: list[Checked] = []
    for index, choice in enumerate(document["rule"]["match"]):
        expected = {"condition": "bool", "output": SLOT_OUTPUT_TYPES[slot], "explanation": "string"}
        expressions += [
            (f"{where}/rule/match/{index}/{key}", slot, choice[key], expected[key])
            for key in expected
            if key in choice
        ]
    return expressions


def _rule_list_counts(document: Mapping[str, Any], slot: ScopeSlot) -> Counter[tuple[ScopeSlot, str]]:
    """The conditions, outputs and explanations of a rule list, counted as keys of its JSON text."""
    text = json.dumps(document)
    expected = {"condition": "bool", "output": SLOT_OUTPUT_TYPES[slot], "explanation": "string"}
    counts: Counter[tuple[ScopeSlot, str]] = Counter()
    for key, output_type in expected.items():
        counts[slot, output_type] += len(re.findall(rf'(?<!\\)"{key}":', text))
    return +counts


@pytest.mark.parametrize("rule_list", RULE_LISTS)
def test_every_condition_output_and_explanation_of_a_prototype_rule_list_checks_against_its_kinds_scope(
    host: CelHost, rule_list: str
) -> None:
    slot = RULE_LISTS[rule_list]
    document = yaml.safe_load((PROTOTYPE / rule_list).read_text(encoding="utf-8"))
    expressions = _rule_list_expressions(document, slot, rule_list)

    assert expressions
    assert _counts(expressions) == _rule_list_counts(document, slot)
    assert _failures(host, expressions) == {}


def test_the_dispatch_list_has_explanations_and_an_explanation_of_another_type_fails(host: CelHost) -> None:
    """FR-019: a dispatch explanation is a string; one changed to ``false`` is refused by the check above."""
    document = yaml.safe_load((PROTOTYPE / "dispatch.celpolicy").read_text(encoding="utf-8"))
    expressions = _rule_list_expressions(document, ScopeSlot.dispatch, "dispatch")
    assert sum(
        expected == "string" and where.endswith("/explanation") for where, _, _, expected in expressions
    )

    document["rule"]["match"][0]["explanation"] = "false"
    changed = _rule_list_expressions(document, ScopeSlot.dispatch, "dispatch")

    assert _failures(host, changed) == {"dispatch/rule/match/0/explanation": ("bool", [])}


@pytest.mark.parametrize(("output", "output_type"), [("[1]", "list(int)"), ("'F1'", "string")])
def test_an_output_of_another_type_than_its_kinds_fails(host: CelHost, output: str, output_type: str) -> None:
    """The output's own type is compared, not that of an expression around it."""
    document = yaml.safe_load((PROTOTYPE / "checks-by-iteration.celpolicy").read_text(encoding="utf-8"))
    document["rule"]["match"][0]["output"] = output
    expressions = _rule_list_expressions(document, ScopeSlot.checks_by_iteration, "checks")

    failed = _failures(host, expressions)

    assert list(failed) == ["checks/rule/match/0/output"]
    assert failed["checks/rule/match/0/output"][0] == output_type


# --- the published contract examples ------------------------------------------------------------------------


def _locations(path: str) -> Iterator[tuple[str, str, Any]]:
    """Every published example of a schema, as its location's URI, where it is, and the instance: the ``examples``
    of the root and of each ``$defs`` node, and the valid cases of its conformance examples, each once per
    location."""
    schema = json.loads(CONTRACTS.joinpath("schemas", path).read_text(encoding="utf-8"))
    conformance = json.loads(
        CONTRACTS.joinpath("examples", path.replace(".schema.json", ".examples.json")).read_text(
            encoding="utf-8"
        )
    )
    located = [(schema["$id"], "", value) for value in schema.get("examples", [])]
    located += [
        (f"{schema['$id']}#/$defs/{name}", f"/$defs/{name}", value)
        for name, node in schema.get("$defs", {}).items()
        for value in node.get("examples", [])
    ]
    located += [
        (case["schema_id"], urldefrag(case["schema_id"]).fragment, value)
        for case in conformance["cases"]
        for value in case["valid"]
    ]
    seen: set[tuple[str, str]] = set()
    for index, (uri, fragment, value) in enumerate(located):
        key = (uri, json.dumps(value, sort_keys=True))
        if key not in seen:
            seen.add(key)
            yield uri, f"{path}#{fragment}[{index}]", value


def _published_examples(path: str) -> Iterator[tuple[str, Any]]:
    """The published examples of a schema's root."""
    root = f"{CONTRACTS_BASE}{path}"
    return ((where, value) for uri, where, value in _locations(path) if uri == root)


def _cel_bearing_contracts() -> set[str]:
    """Every published schema that types a node as a CEL expression, by ``$ref`` to ``Common.CelExpression`` or
    ``CelExpressions``, with ``common/cel`` itself."""
    root = CONTRACTS.joinpath("schemas")
    found = {"common/cel.schema.json"}
    for path in sorted(Path(str(root)).rglob("*.schema.json")):
        schema = json.loads(path.read_text(encoding="utf-8"))
        references = re.findall(r'"\$ref":\s*"([^"]+)"', path.read_text(encoding="utf-8"))
        if any(
            urljoin(schema["$id"], reference) in (CEL_EXPRESSION, CEL_EXPRESSIONS) for reference in references
        ):
            found.add(path.relative_to(Path(str(root))).as_posix())
    return found


MAPPED_CONTRACTS = {
    "flow/flow.schema.json": "each standalone slot of flow.yaml, by its field (flow/loader.py SLOTS)",
    "flow/rules.schema.json": "the rule-list kind the example is named after",
    "policy/contribution.schema.json": "gate requirement",
    "common/cel.schema.json": "gate requirement",
}
"""The scope each CEL-bearing contract's examples check against in this module."""


def test_every_cel_bearing_contract_has_a_scope_mapping() -> None:
    """A contract that comes to hold a CEL expression fails here until its examples are checked against a scope."""
    assert _cel_bearing_contracts() == set(MAPPED_CONTRACTS)


@pytest.mark.parametrize("path", sorted(set(MAPPED_CONTRACTS) - {"common/cel.schema.json"}))
def test_no_defs_example_of_a_cel_bearing_contract_holds_an_unchecked_expression(path: str) -> None:
    """The root examples are checked below. An example of a ``$defs`` node is checked by no test here, so one that
    holds a CEL expression fails until its slot is mapped."""
    root = f"{CONTRACTS_BASE}{path}"
    unchecked = {
        where: [item.pointer for item in standalone_expressions(uri, value)]
        for uri, where, value in _locations(path)
        if uri != root and standalone_expressions(uri, value)
    }
    assert unchecked == {}


def test_every_cel_expression_of_the_published_flow_examples_checks_against_its_slots_scope(
    host: CelHost,
) -> None:
    expressions: list[Checked] = []
    expected: Counter[tuple[ScopeSlot, str]] = Counter()
    skipped: list[str] = []
    for where, document in _published_examples("flow/flow.schema.json"):
        checked, unscoped = _flow_expressions(document, where)
        expressions += checked
        skipped += unscoped
        expected += _flow_counts(document)

    assert expressions
    assert set(skipped) == {"/reapproval_scope"}
    assert _counts(expressions) == expected
    assert _failures(host, expressions) == {}


def test_every_cel_expression_of_the_published_rule_list_examples_checks_against_its_kinds_scope(
    host: CelHost,
) -> None:
    expressions: list[Checked] = []
    expected: Counter[tuple[ScopeSlot, str]] = Counter()
    for where, document in _published_examples("flow/rules.schema.json"):
        # The examples are named after their kind, as a list's reference in flow.yaml would give it.
        slot = ScopeSlot(document["name"])
        expressions += _rule_list_expressions(document, slot, where)
        expected += _rule_list_counts(document, slot)

    assert {slot for _, slot, _, _ in expressions} == set(RULE_LISTS.values())
    assert _counts(expressions) == expected
    assert _failures(host, expressions) == {}


def test_every_cel_expression_of_the_published_policy_contribution_examples_checks_as_a_gate_requirement(
    host: CelHost,
) -> None:
    """A contribution's gate requirements join the flow's own (docs/contract/policy.md)."""
    expressions: list[Checked] = []
    expected = 0
    for where, document in _published_examples("policy/contribution.schema.json"):
        for item in standalone_expressions(CONTRIBUTION_SCHEMA, document):
            assert item.pointer.startswith("/gates/"), item.pointer
            expressions.append((f"{where}{item.pointer}", ScopeSlot.gate_requirement, item.text, "bool"))
        expected += sum(len(lists) for gate in document.get("gates", {}).values() for lists in gate.values())

    assert expressions
    assert len(expressions) == expected
    assert _failures(host, expressions) == {}


def test_every_published_cel_expression_example_checks_as_a_gate_requirement(host: CelHost) -> None:
    """Every example of ``common/cel``, of its root and of ``$defs/CelExpression`` and ``CelExpressions``, reads a
    version's fast checks, which a gate requirement sees."""
    examples = list(_locations("common/cel.schema.json"))
    expressions: list[Checked] = []
    for uri, where, value in examples:
        texts = value if uri == CEL_EXPRESSIONS else [value]
        assert all(isinstance(text, str) for text in texts), where
        expressions += [
            (f"{where}/{index}", ScopeSlot.gate_requirement, text, "bool") for index, text in enumerate(texts)
        ]

    assert {uri for uri, _, _ in examples} >= {f"{CONTRACTS_BASE}common/cel.schema.json", CEL_EXPRESSION}
    assert _failures(host, expressions) == {}
