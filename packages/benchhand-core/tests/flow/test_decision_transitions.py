# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Decisions for undeclared transitions (spec 012, AP-2; bead `bhn-ej4`): FR-016, FR-017, FR-054 and FR-063.

The writer refuses a gate decision whose gate and transition the loaded flow doesn't declare as an edge, and
validate reports one in the record as one error finding. A decision for one edge through a gate never stands for
another. The edgeless release decision has no transition and passes both. A gate decision in the 2.0.0 shape, with
no transition, loads with one warning and authorises no edge.

Every case runs the production path: the edges come from the loaded hybrid flow (`declared_edges`), the writer is
`FlowDecisionWriter` through the write boundary, and validate reads the record from disk. The expected findings are
written out, since the cad-flow oracle holds no transition. The oracle cases it does hold are ported:
`test_decision_records.py:190` (an unknown gate is refused and leaves the directory), `test_validate.py:463` (a decision
the reader refuses never approves) and `test_flow_profile_gate.py:182` (a cited decision that doesn't approve)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_contracts.models.flow.flow_schema import FlowEdge
from benchhand_contracts.models.record.decision_schema import GateDecision
from benchhand_core.flow.boundary import WriteBoundary, WriteOutcome
from benchhand_core.flow.decision_writer import DeclaredEdges, FlowDecisionWriter, declared_edges
from benchhand_core.gateflow.definition import Flow
from benchhand_core.record import documents
from benchhand_core.record.finding import Finding
from benchhand_core.record.model import Decision
from benchhand_core.record.rules import decisions
from benchhand_core.record.store import read_record
from benchhand_core.record.validate import validate

from .test_decision_request import _flow
from .test_decision_writer import tree

DIGEST = "ab" * 32
CHAT = {"channel": "chat", "by": "the user", "quote": "Yes, freeze the layout."}
BODY = "# Layout freeze of v3\n"
ONE = "design/decisions/DR-021-test.md"
PLANTED = "DR-021"


@pytest.fixture
def hybrid(hybrid_folder: Path) -> Flow:
    return _flow(hybrid_folder)


def _front(gate: str, stage: str, transition: dict[str, str] | None, **extra: Any) -> dict[str, Any]:
    front: dict[str, Any] = {
        "id": PLANTED,
        "kind": "gate",
        "title": "Layout freeze of v3",
        "date": "2026-12-11",
        "status": "approved",
        "gate": gate,
        "stage": stage,
        "version": "v3",
        "evidence_sha256": DIGEST,
        "approval": CHAT,
    }
    if transition is not None:
        front["transition"] = transition
    return front | extra


def _plant(root: Path, front: dict[str, Any], slug: str = "test") -> None:
    """A decision file put in place by hand, as an editor or an earlier tool would leave it."""
    text = f"---\n{yaml.safe_dump(front, sort_keys=False)}---\n\n{BODY}"
    (root / documents.DECISIONS_DIR / f"{front['id']}-{slug}.md").write_text(text, encoding="utf-8")


def _written(root: Path, front: dict[str, Any], edges: DeclaredEdges) -> WriteOutcome:
    decision = Decision("layout-freeze-of-v3", GateDecision.model_validate(front), BODY)
    with WriteBoundary(root, FlowDecisionWriter(edges)).write([]) as session:
        return session.commit(decision, {})


def _own(findings: list[Finding], path: str = ONE) -> list[tuple[str, str, str | None]]:
    return [(item.severity.value, item.code, item.pointer) for item in findings if item.path == path]


BACKWARD = ("layout_freeze", "parts", {"from": "parts", "to": "layout"})


def test_a_decision_for_an_undeclared_backward_gate_is_refused_when_written_and_a_finding_in_the_record(
    lamp_arm: Path, hybrid: Flow
) -> None:
    """IR-081: the writer refuses the backward gate and writes nothing; the same decision in the record is one
    error finding."""
    edges = declared_edges(hybrid)
    gate, stage, transition = BACKWARD
    before = tree(lamp_arm)

    outcome = _written(lamp_arm, _front(gate, stage, transition), edges)

    (refusal,) = outcome.findings
    assert not outcome.written and outcome.decision_id is None
    assert (refusal.code, refusal.pointer) == ("decision.transition_undeclared", "/transition")
    assert (
        refusal.message == "the loaded flow declares no edge from parts to layout through gate layout_freeze"
    )
    assert tree(lamp_arm) == before

    _plant(lamp_arm, _front(gate, stage, transition))
    findings = validate(lamp_arm, edges=edges)
    assert [(item.severity.value, item.code, item.path, item.pointer) for item in findings] == [
        ("error", "decision.transition_undeclared", ONE, "/transition")
    ]
    assert findings[0].subject == PLANTED
    assert findings[0].message == (
        "DR-021 names the edge parts to layout through gate layout_freeze, which the loaded flow doesn't declare"
    )


UNDECLARED = [
    pytest.param("layout_freeze", "parts", ("parts", "layout"), id="backward"),
    pytest.param("layout_freeze", "layout", ("layout", "detail"), id="an edge the gate doesn't pass through"),
    pytest.param("parts", "layout", ("layout", "parts"), id="another gate's edge"),
    pytest.param("layout_freeze", "layout", ("layout", "layout"), id="equal ends"),
    pytest.param("nowhere", "layout", ("layout", "parts"), id="a gate the flow doesn't declare"),
]


@pytest.mark.parametrize(("gate", "stage", "edge"), UNDECLARED)
def test_a_gate_decision_for_an_undeclared_transition_is_refused_and_leaves_the_directory(
    lamp_arm: Path, hybrid: Flow, gate: str, stage: str, edge: tuple[str, str]
) -> None:
    before = tree(lamp_arm)
    decisions_before = sorted(path.name for path in (lamp_arm / documents.DECISIONS_DIR).iterdir())

    outcome = _written(
        lamp_arm, _front(gate, stage, {"from": edge[0], "to": edge[1]}), declared_edges(hybrid)
    )

    (refusal,) = outcome.findings
    assert not outcome.written
    assert refusal.code == "decision.transition_undeclared" and refusal.pointer == "/transition"
    assert (
        refusal.message == f"the loaded flow declares no edge from {edge[0]} to {edge[1]} through gate {gate}"
    )
    assert refusal.path is not None and refusal.path.startswith(f"{documents.DECISIONS_DIR}/DR-011-")
    assert refusal.action and "transition" in refusal.action
    assert tree(lamp_arm) == before  # design/decisions/, the index included, is byte-identical
    assert sorted(path.name for path in (lamp_arm / documents.DECISIONS_DIR).iterdir()) == decisions_before


def test_a_writer_that_knows_no_edge_refuses_every_gate_decision_with_a_transition(lamp_arm: Path) -> None:
    before = tree(lamp_arm)

    outcome = _written(
        lamp_arm, _front("layout_freeze", "layout", {"from": "layout", "to": "parts"}), frozenset()
    )

    assert [finding.code for finding in outcome.findings] == ["decision.transition_undeclared"]
    assert tree(lamp_arm) == before


def test_validate_with_no_edges_reports_a_gate_decision_with_a_transition(lamp_arm: Path) -> None:
    _plant(lamp_arm, _front("layout_freeze", "layout", {"from": "layout", "to": "parts"}))

    assert _own(validate(lamp_arm)) == [("error", "decision.transition_undeclared", "/transition")]


def _with_edge(flow: Flow, edge: dict[str, str]) -> Flow:
    """`flow` with one more declared edge."""
    return flow.model_copy(update={"edges": [*flow.edges, FlowEdge.model_validate(edge)]})


def test_a_decision_for_one_edge_through_a_gate_does_not_authorise_another_edge_through_it(
    lamp_arm: Path, hybrid: Flow
) -> None:
    """FR-017: layout_freeze passes layout to parts. A flow that also passes it layout to detail declares both; the
    flow that declares one authorises the decision for that one only."""
    first = {"from": "layout", "to": "parts"}
    second = {"from": "layout", "to": "detail"}
    both = declared_edges(_with_edge(hybrid, {"from": "layout", "to": "detail", "gate": "layout_freeze"}))
    one = declared_edges(hybrid)
    assert both - one == {("layout_freeze", "layout", "detail")}

    assert _written(lamp_arm, _front("layout_freeze", "layout", first), one).written
    assert not _written(lamp_arm, _front("layout_freeze", "layout", second), one).written
    assert _written(lamp_arm, _front("layout_freeze", "layout", second), both).written

    other = "design/decisions/DR-012-layout-freeze-of-v3.md"
    assert _own(validate(lamp_arm, edges=both), other) == []
    assert _own(validate(lamp_arm, edges=one), other) == [
        ("error", "decision.transition_undeclared", "/transition")
    ]
    first_path = "design/decisions/DR-011-layout-freeze-of-v3.md"
    assert _own(validate(lamp_arm, edges=one), first_path) == []


def test_the_release_decision_with_no_transition_is_accepted_by_the_writer_and_by_validate(
    lamp_arm: Path, hybrid: Flow
) -> None:
    edges = declared_edges(hybrid)

    outcome = _written(lamp_arm, _front("release", "release", None), edges)

    assert outcome.written and outcome.findings == ()
    path = "design/decisions/DR-011-layout-freeze-of-v3.md"
    assert _own(validate(lamp_arm, edges=edges), path) == []


def test_a_gate_decision_in_the_2_0_0_shape_loads_with_one_warning_and_authorises_no_edge(
    lamp_arm: Path, hybrid: Flow
) -> None:
    """FR-063: no transition on a gate that sits on an edge is one warning naming the decision and its gate, and the
    writer still refuses a new one."""
    edges = declared_edges(hybrid)
    legacy = _front("layout_freeze", "layout", None)
    del legacy["evidence_sha256"]
    _plant(lamp_arm, legacy)

    read = read_record(lamp_arm)
    legacy_front = read.decisions[PLANTED].front
    assert read.errors == [] and isinstance(legacy_front, GateDecision) and legacy_front.transition is None
    findings = validate(lamp_arm, edges=edges)
    assert [(item.severity.value, item.code, item.path, item.pointer) for item in findings] == [
        ("warning", "decision.transition_missing", ONE, "/transition")
    ]
    assert findings[0].subject == PLANTED
    assert (
        findings[0].message
        == "DR-021 approves gate layout_freeze with no transition, so it authorises no edge"
    )

    before = tree(lamp_arm)
    refused = _written(lamp_arm, _front("layout_freeze", "layout", None), edges)
    assert [finding.code for finding in refused.findings] == ["decision.transition_missing"]
    assert tree(lamp_arm) == before


# --- a record the schema would refuse never crashes Validate (ADR-0017 bypass) --------------------------------


@pytest.mark.parametrize(
    ("transition", "expected"),
    [
        pytest.param(None, "decision.transition_missing", id="none"),
        pytest.param(7, "decision.reference", id="int"),
        pytest.param([], "decision.reference", id="list"),
        pytest.param({}, "decision.reference", id="dict"),
    ],
)
def test_a_transition_built_around_the_schema_is_one_finding_and_no_crash(
    lamp_arm: Path, hybrid: Flow, transition: Any, expected: str
) -> None:
    _plant(lamp_arm, _front("layout_freeze", "layout", {"from": "layout", "to": "parts"}))
    read = read_record(lamp_arm)
    front = read.decisions[PLANTED].front
    values = {name: getattr(front, name) for name in front.model_fields_set} | {"transition": transition}
    read.decisions[PLANTED] = Decision("test", GateDecision.model_construct(**values), BODY)

    findings = decisions.check(read, edges=declared_edges(hybrid))

    assert [(item.code, item.path) for item in findings if item.path == ONE] == [(expected, ONE)]


# --- the oracle ports ----------------------------------------------------------------------------------------


def test_a_decision_the_reader_refuses_never_approves_and_names_why(lamp_arm: Path) -> None:
    """`test_validate.py:463`: a gate decision with a status the contract refuses is unreadable, so the flow profile
    that cites it is not approved by it, and its own finding names the contract rule it breaks."""
    front = _front("layout_freeze", "layout", {"from": "layout", "to": "parts"}, status="accepted")
    _plant(lamp_arm, front)
    _cite_as_profile(lamp_arm, PLANTED)

    findings = validate(lamp_arm)

    refused = [item for item in findings if item.path == ONE]
    assert [(item.code, item.pointer) for item in refused] == [("record.schema", "/status")]
    assert "record/decision.schema.json" in refused[0].message
    cited = [item for item in findings if item.path == "design/product.yaml"]
    assert [(item.code, item.pointer) for item in cited] == [("decision.reference", "/flow/profile/decision")]
    assert not any(item.code == "decision.not_approving" for item in findings)


def test_a_cited_decision_that_does_not_approve_blocks_with_the_approvals_reason(lamp_arm: Path) -> None:
    """`test_flow_profile_gate.py:182`, on validate's existing rule: a flow profile that cites a proposed decision
    is one finding that says what approves."""
    design = {"id": PLANTED, "kind": "design", "title": "Profile", "date": "2026-12-11", "status": "proposed"}
    _plant(lamp_arm, design)
    _cite_as_profile(lamp_arm, PLANTED)

    (finding,) = [item for item in validate(lamp_arm) if item.path == "design/product.yaml"]

    assert (finding.code, finding.pointer, finding.subject) == (
        "decision.not_approving",
        "/flow/profile/decision",
        PLANTED,
    )
    assert finding.message == (
        "flow/profile cites DR-021, a design decision with status proposed; only an approving decision sets "
        "the flow profile: a gate approved or a design decision accepted"
    )


def _cite_as_profile(root: Path, decision: str) -> None:
    file = root / "design" / "product.yaml"
    product = yaml.safe_load(file.read_text(encoding="utf-8"))
    product["flow"]["profile"]["decision"] = decision
    file.write_text(yaml.safe_dump(product, sort_keys=False, allow_unicode=True), encoding="utf-8")
