# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The prototype fixture's standalone expressions, evaluated on spec 002's typed scopes (spec 002, FR-034).

The cases moved here from `tests/test_flow_contract.py` and `tests/test_flow_activation_contract.py`, which ran
them with every variable untyped. Each expression goes verbatim through `celcheck check`, the compile tool, then
`CelHost.check` checks it against the scope of its slot, and it is evaluated on an activation the activation
contract accepts, so an expression that reads a field the contract doesn't declare fails here and no variable is
`dyn`. An expression that the presence lint refuses as the fixture spells it has two named cases: the verbatim form
is refused with the lint's code, and the guarded form is accepted and evaluated."""

from __future__ import annotations

import copy
import json
import subprocess
from collections.abc import Callable
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_contracts import violations
from benchhand_contracts.models.cel.bundle_schema import RuleListKind
from benchhand_contracts.models.cel.scope_schema import ScopeSlot
from benchhand_core.cel import CelHost
from benchhand_core.cel.bundle import Origin, RuleListSource
from benchhand_core.cel.host import PACKAGED_PROFILES
from benchhand_core.cel.rule_lists import evaluate_rule_list, load_rule_list

from .conftest import PROTOTYPE_FLOW, REPOSITORY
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


def _celcheck(celcheck: Path, scope: str, expression: str) -> tuple[int, list[dict[str, Any]]]:
    """`celcheck check` on `expression` in `scope`: the exit code and the findings it printed. Exit 2, an
    infrastructure error, fails the run."""
    manifest = Path(str(PACKAGED_PROFILES)) / f"{scope}.profile.json"
    done = subprocess.run(  # noqa: S603
        [celcheck, "check", "--scope", manifest, expression],
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    assert done.returncode in {0, 1} and done.stderr == "", done
    return done.returncode, [json.loads(line) for line in done.stdout.splitlines()]


type HoldsOn = Callable[[ScopeSlot, str, dict[str, Any]], bool]


@pytest.fixture(scope="module")
def holds_on(host: CelHost, celcheck: Path) -> HoldsOn:
    """Whether an expression holds on an activation. The compile tool accepts it verbatim first (`celcheck check`,
    the tool CI and an author run), then the host checks it in the slot's scope and evaluates it: the evaluation
    gives a bool and no UNKNOWN. The tool's verdict and the host's program depend on the expression and its slot
    alone, so each pair is checked once and evaluated on every activation."""
    programs: dict[tuple[ScopeSlot, str], Any] = {}

    def program_of(slot: ScopeSlot, expression: str) -> Any:
        if (slot, expression) not in programs:
            assert _celcheck(celcheck, SCOPES[slot], expression) == (0, [])
            checked = host.check(slot, expression)
            assert checked.program is not None, [issue.message for issue in checked.issues]
            programs[slot, expression] = host.program(checked.program.scope, checked.program)
        return programs[slot, expression]

    def holds_on(slot: ScopeSlot, expression: str, activation: dict[str, Any]) -> bool:
        evaluation = host.eval(program_of(slot, expression), activation)
        assert evaluation.unknown is None, evaluation.unknown
        assert isinstance(evaluation.value, bool), evaluation.value
        return evaluation.value

    return holds_on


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


def _staged_human_requirements(gate_id: str) -> list[str]:
    gate = next(gate for gate in _prototype()["gates"] if gate["id"] == gate_id)
    return list(gate["requires"]["human"])


@pytest.mark.parametrize("gate_id", STAGED_GATES)
def test_the_prototype_staged_human_requirements_pass_the_compile_tool_verbatim_but_the_version_read(
    celcheck: Path, gate_id: str
) -> None:
    # The fixture predates the presence lint (FR-031): a decision's version is optional, so reading it unguarded is
    # refused. The other four requirements are accepted exactly as the fixture spells them.
    verdicts = {text: _celcheck(celcheck, "flow.gate", text) for text in _staged_human_requirements(gate_id)}
    refused = {text: found for text, (code, found) in verdicts.items() if code == 1}
    assert [code for code, _ in verdicts.values()].count(0) == len(verdicts) - 1
    ((text, findings),) = refused.items()
    assert "d.version" in text
    assert [(found["code"], found["subject"]) for found in findings] == [
        ("cel.presence.unguarded", "flow.gate")
    ]
    assert f"column {text.index('d.version') + 1}:" in findings[0]["message"]


@pytest.mark.parametrize("gate_id", STAGED_GATES)
def test_the_guarded_form_of_the_prototype_staged_human_requirement_is_accepted_by_the_compile_tool(
    celcheck: Path, gate_id: str
) -> None:
    guarded = [_guarded(text) for text in _staged_human_requirements(gate_id)]
    assert guarded != _staged_human_requirements(gate_id)
    assert [_celcheck(celcheck, "flow.gate", text) for text in guarded] == [(0, [])] * len(guarded)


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
    holds_on: HoldsOn, gate_id: str, unproved: bool, answer: dict[str, Any], passes: bool
) -> None:
    # flow.md "Gate control" 3: the approval cites the provisional decision and, when the sweep left unproved
    # between-sample intervals, the DR that accepts them. The full sweep runs at L1 to L4, so each gate can.
    gate = next(gate for gate in _prototype()["gates"] if gate["id"] == gate_id)
    activation = _staged_human(gate, unproved=unproved, answer=answer)
    held = [
        holds_on(ScopeSlot.gate_requirement, _guarded(text), activation) for text in gate["requires"]["human"]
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
    holds_on: HoldsOn, findings: dict[str, Any] | None, holds: bool
) -> None:
    activation = _version_findings(findings)
    assert holds_on(ScopeSlot.gate_requirement, OPEN_MAJOR_FREE, activation) is holds


def _fixture_expression(expressions: list[str], read: str) -> str:
    (found,) = [text for text in expressions if read in text]
    return found


# The fixture's own spellings, as flow.yaml writes them: the edge into design_freeze and the parts gate's full step.
CRITIQUE_GUARD = _fixture_expression(
    [edge["guard"] for edge in _prototype()["edges"] if edge.get("to") == "design_freeze"],
    "critique.findings",
)
LIGHT_REVIEW_FULL = _fixture_expression(
    [text for gate in _prototype()["gates"] for text in gate["requires"].get("full", [])],
    "light_review.findings",
)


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
    holds_on: HoldsOn, findings: dict[str, Any] | None, holds: bool
) -> None:
    activation = _critique(findings)
    assert holds_on(ScopeSlot.edge_guard, CRITIQUE_GUARD, activation) is holds
    assert holds_on(ScopeSlot.edge_guard, "has(critique.findings)", activation) is (findings is not None)


@pytest.mark.parametrize(
    ("findings", "holds"),
    [(None, False), ({"items": []}, True), ({"items": [{"severity": "MAJOR"}]}, False)],
)
def test_has_tells_light_review_findings_not_yet_returned_from_a_return_with_none(
    holds_on: HoldsOn, findings: dict[str, Any] | None, holds: bool
) -> None:
    activation = _light_review(findings)
    assert holds_on(ScopeSlot.gate_requirement, LIGHT_REVIEW_FULL, activation) is holds


# --- the VOID scope ----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("built_on", "reopened"),
    [({"built_on": "v3"}, True), ({"built_on": "v2"}, False), ({}, False)],
)
def test_the_void_scope_reopens_a_later_stage_built_on_the_voided_version(
    holds_on: HoldsOn, built_on: dict[str, str], reopened: bool
) -> None:
    activation = _contract(
        "VoidScopeActivation",
        {
            "stage": {"id": "detail", "index": 6, **built_on},
            "voided": {"stage": {"id": "layout", "index": 4}, "version": "v3"},
        },
    )
    assert holds_on(ScopeSlot.void_scope, _prototype()["void_scope"], activation) is reopened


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
    holds_on: HoldsOn, changed: list[dict[str, str]], affected: bool
) -> None:
    item = {"kind": "interface", "id": "IF-001", "fingerprint": SHA}
    activation = {"item": item, "change": {"items": changed}}
    assert violations(f"{ACTIVATION}#/$defs/ReapprovalScopeActivation", activation) == []
    expression = _flow_example()["reapproval_scope"]
    assert holds_on(ScopeSlot.approval_scope_selector, expression, activation) is affected


# --- the prototype's rule lists, by the values they give ---------------------------------------------------

RULE_FILES = {kind: _prototype()["rules"][kind.value]["file"] for kind in RuleListKind}
SHIPPED_LISTS = REPOSITORY / "packages" / "benchhand-core" / "src" / "benchhand_core" / "flow" / "data"
FIDELITY_SCOPE = {ScopeSlot.fidelity: "rule_list.fidelity"}
STAGES = ("ground", "intent", "specify", "concept", "layout", "parts", "detail")
STAGES += ("bom", "analysis", "critique", "reconcile", "design_freeze", "release")
STAGE_ORDER = {"entries": {name: index for index, name in enumerate(STAGES)}}


@pytest.fixture(scope="module")
def prototype_fidelity(celcheck: Path, tmp_path_factory: pytest.TempPathFactory) -> tuple[CelHost, Any]:
    """The fixture's fidelity list, compiled by the tool as a provider's list and loaded by the host, once."""
    root, file = tmp_path_factory.mktemp("fidelity"), RULE_FILES[RuleListKind.fidelity]
    (root / file).write_bytes((PROTOTYPE_FLOW / file).read_bytes())
    manifest = Path(str(PACKAGED_PROFILES)) / "rule_list.fidelity.profile.json"
    done = subprocess.run(  # noqa: S603
        [celcheck, "compile", "--scope", manifest, "--kind", "fidelity", root / file],
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    assert (done.returncode, done.stdout, done.stderr) == (0, "", ""), done
    host = CelHost(FIDELITY_SCOPE)
    report = load_rule_list(
        host, RuleListSource(Origin.provider, RuleListKind.fidelity, file, root, "prototype")
    )
    assert report.findings == ()
    return host, report.lists[0]


@pytest.mark.parametrize(
    ("stage", "fidelity"),
    [
        ("concept", "F0"),
        ("layout", "F1"),
        ("parts", "F2"),
        ("detail", "F3"),
        ("analysis", "F3"),
        ("release", "F3"),
    ],
)
def test_the_prototype_fidelity_list_gives_the_value_of_each_output(
    prototype_fidelity: tuple[CelHost, Any], stage: str, fidelity: str
) -> None:
    # F1 at layout, F2 at parts, F3 from detail on, and the final F0: each output, as the evaluated value. A list
    # that gave "none" for any stage, as a fall-through list's no-match value, would give another value here.
    host, loaded = prototype_fidelity
    result = evaluate_rule_list(host, loaded, {"stage": stage, "stage_order": STAGE_ORDER})
    assert (result.value, result.unknown) == (fidelity, None)


def test_the_prototype_rule_lists_are_the_shipped_lists() -> None:
    # The shipped lists are the prototype's, comments aside, so the value cases of the shipped lists
    # (cel/test_shipped_rule_lists.py) hold for the dispatch, checks and rigor lists the fixture names. An
    # explanation gives a reason, not a value, and the shipped choices may add one, so the tables compare without it.
    for kind, file in RULE_FILES.items():
        prototype = yaml.safe_load((PROTOTYPE_FLOW / file).read_text(encoding="utf-8"))
        shipped = yaml.safe_load((SHIPPED_LISTS / file).read_text(encoding="utf-8"))
        for choice in prototype["rule"]["match"] + shipped["rule"]["match"]:
            choice.pop("explanation", None)
        assert prototype == shipped, kind
