# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Validate on the citations of a gate decision (spec 012, B2; bead `bhn-mmr4h`): FR-051 and FR-072.

`relaxation` and `accepts_intervals` each name a decision. Validate gives one finding for a citation of no decision
(`decision.reference`), one for a decision that doesn't approve (`decision.not_approving`) and, for
`accepts_intervals`, one for a decision on another version (`decision.intervals_version`). The cad-flow oracle holds
no such case, so each expected value is written out here."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts.models.record.decision_schema import Status, Status1
from benchhand_core.record.model import Decision
from benchhand_core.record.rules import decisions
from benchhand_core.record.store import read_record
from benchhand_core.record.validate import validate

from .test_record_validate import write_decision

CHAT = {"channel": "chat", "by": "the user", "quote": "Yes."}
CODES = ("decision.reference", "decision.not_approving", "decision.intervals_version")
CITING = "design/decisions/DR-022-test.md"


def _gate(number: int, version: str | None, status: str = "approved", **extra: Any) -> dict[str, Any]:
    front: dict[str, Any] = {
        "id": f"DR-{number:03d}",
        "kind": "gate",
        "title": f"Detail {status}",
        "date": "2026-12-11",
        "status": status,
        "gate": "detail",
        "stage": "detail",
    }
    if version is not None:
        front["version"] = version
    if status == "approved":
        front["approval"] = CHAT
    return front | extra


Found = list[tuple[str, str | None, str | None]]


def _codes(root: Path) -> Found:
    """The citation findings of `root`, sorted and with every duplicate kept."""
    return sorted(
        (finding.code, finding.path, finding.pointer) for finding in validate(root) if finding.code in CODES
    )


def _cited(root: Path, citing: dict[str, Any]) -> Found:
    write_decision(root, citing)
    return _codes(root)


@pytest.mark.parametrize("field", ["relaxation", "accepts_intervals"])
def test_a_citation_of_a_decision_that_approves_on_the_same_version_is_no_finding(
    lamp_arm: Path, field: str
) -> None:
    write_decision(lamp_arm, _gate(21, "v3"))

    assert _cited(lamp_arm, _gate(22, "v3", **{field: "DR-021"})) == []


@pytest.mark.parametrize("field", ["relaxation", "accepts_intervals"])
def test_a_citation_of_no_decision_is_one_reference_finding(lamp_arm: Path, field: str) -> None:
    assert _cited(lamp_arm, _gate(22, "v3", **{field: "DR-077"})) == [
        ("decision.reference", CITING, f"/{field}")
    ]


@pytest.mark.parametrize("field", ["relaxation", "accepts_intervals"])
@pytest.mark.parametrize("status", ["provisional", "void"])
def test_a_citation_of_a_gate_decision_that_does_not_approve_is_one_finding(
    lamp_arm: Path, field: str, status: str
) -> None:
    write_decision(lamp_arm, _gate(21, "v3", status))

    assert _cited(lamp_arm, _gate(22, "v3", **{field: "DR-021"})) == [
        ("decision.not_approving", CITING, f"/{field}")
    ]


@pytest.mark.parametrize("status", ["proposed", "rejected"])
def test_a_citation_of_a_design_decision_that_does_not_accept_is_one_finding(
    lamp_arm: Path, status: str
) -> None:
    design = {"id": "DR-021", "kind": "design", "title": "Policy", "date": "2026-12-11", "status": status}
    write_decision(lamp_arm, design)

    assert _cited(lamp_arm, _gate(22, "v3", relaxation="DR-021")) == [
        ("decision.not_approving", CITING, "/relaxation")
    ]


def test_a_relaxation_may_cite_an_accepted_design_decision_that_names_no_version(lamp_arm: Path) -> None:
    design = {"id": "DR-021", "kind": "design", "title": "Relax", "date": "2026-12-11", "status": "accepted"}
    write_decision(lamp_arm, design)

    assert _cited(lamp_arm, _gate(22, "v3", relaxation="DR-021")) == []


@pytest.mark.parametrize("cited_version", ["v2", "v4"])
def test_an_acceptance_on_another_version_is_one_intervals_version_finding(
    lamp_arm: Path, cited_version: str
) -> None:
    write_decision(lamp_arm, _gate(21, cited_version))

    assert _cited(lamp_arm, _gate(22, "v3", accepts_intervals="DR-021")) == [
        ("decision.intervals_version", CITING, "/accepts_intervals")
    ]


def test_an_acceptance_that_names_no_version_counts_as_another_version(lamp_arm: Path) -> None:
    design = {"id": "DR-021", "kind": "design", "title": "Accept", "date": "2026-12-11", "status": "accepted"}
    write_decision(lamp_arm, design)

    assert _cited(lamp_arm, _gate(22, "v3", accepts_intervals="DR-021")) == [
        ("decision.intervals_version", CITING, "/accepts_intervals")
    ]


@pytest.mark.parametrize(("accepted", "expected"), [("v3", []), ("v2", ["decision.intervals_version"])])
def test_an_acceptance_of_unproved_intervals_is_on_the_version_its_scope_names(
    lamp_arm: Path, accepted: str, expected: list[str]
) -> None:
    # FR-011: the decision the engine cites in accepts_intervals is on the version of its interval scope.
    design = {
        "id": "DR-021",
        "kind": "design",
        "title": "Accept",
        "date": "2026-12-11",
        "status": "accepted",
        "accepts_unproved_intervals": {"version": accepted},
    }
    write_decision(lamp_arm, design)

    found = _cited(lamp_arm, _gate(22, "v3", accepts_intervals="DR-021"))

    assert [code for code, _, _ in found] == expected


def test_a_relaxation_on_another_version_is_no_finding(lamp_arm: Path) -> None:
    """Only `accepts_intervals` is bound to the decision's own version (FR-051)."""
    write_decision(lamp_arm, _gate(21, "v2"))

    assert _cited(lamp_arm, _gate(22, "v3", relaxation="DR-021")) == []


def test_an_acceptance_on_another_version_that_does_not_approve_gives_both_findings(lamp_arm: Path) -> None:
    write_decision(lamp_arm, _gate(21, "v2", "provisional"))

    assert _cited(lamp_arm, _gate(22, "v3", accepts_intervals="DR-021")) == [
        ("decision.intervals_version", CITING, "/accepts_intervals"),
        ("decision.not_approving", CITING, "/accepts_intervals"),
    ]


def test_each_bad_citation_of_one_decision_is_its_own_finding(lamp_arm: Path) -> None:
    write_decision(lamp_arm, _gate(21, "v2"))

    findings = _cited(lamp_arm, _gate(22, "v3", relaxation="DR-077", accepts_intervals="DR-021"))

    assert findings == [
        ("decision.intervals_version", CITING, "/accepts_intervals"),
        ("decision.reference", CITING, "/relaxation"),
    ]


# --- two missing versions are no match (FR-051) ---------------------------------------------------------------


def test_a_versionless_gate_decision_citing_a_versionless_acceptance_is_one_intervals_version_finding(
    lamp_arm: Path,
) -> None:
    write_decision(lamp_arm, _gate(21, None))

    assert _cited(lamp_arm, _gate(22, None, accepts_intervals="DR-021")) == [
        ("decision.intervals_version", CITING, "/accepts_intervals")
    ]


def test_a_versionless_gate_decision_citing_an_acceptance_on_a_version_is_one_finding(lamp_arm: Path) -> None:
    write_decision(lamp_arm, _gate(21, "v3"))

    assert _cited(lamp_arm, _gate(22, None, accepts_intervals="DR-021")) == [
        ("decision.intervals_version", CITING, "/accepts_intervals")
    ]


# --- a record the schema would refuse never crashes Validate (ADR-0017 bypass) -------------------------------


def _bypassed(front: Any, **fields: Any) -> Decision:
    """`front` with `fields` set around the schema, as `model_construct` does."""
    values = {name: getattr(front, name) for name in front.model_fields_set} | fields
    return Decision("test", type(front).model_construct(**values), "# T\n")


def _status_unset(front: Any) -> Decision:
    """`front` with no status set at all, around the schema."""
    values = {name: getattr(front, name) for name in front.model_fields_set if name != "status"}
    return Decision("test", type(front).model_construct(**values), "# T\n")


def _validated(root: Path, *edited: Decision) -> Found:
    """The citation findings after `edited` replace the decisions of the same id in the record as read."""
    read = read_record(root)
    for decision in edited:
        read.decisions[decision.id] = decision
    return sorted(
        (finding.code, finding.path, finding.pointer)
        for finding in decisions.check(read)
        if finding.code in CODES
    )


def _read_gate(root: Path, number: int, version: str | None, **extra: Any) -> Decision:
    write_decision(root, _gate(number, version, **extra))
    return read_record(root).decisions[f"DR-{number:03d}"]


WRONG = [
    pytest.param(7, id="int"),
    pytest.param([], id="list"),
    pytest.param({}, id="dict"),
    pytest.param({"decision": "DR-077"}, id="dict naming a decision"),
]


@pytest.mark.parametrize("field", ["relaxation", "accepts_intervals"])
@pytest.mark.parametrize("value", WRONG)
def test_a_citation_that_is_not_a_string_is_one_reference_finding(
    lamp_arm: Path, field: str, value: Any
) -> None:
    citing = _read_gate(lamp_arm, 22, "v3")

    assert _validated(lamp_arm, _bypassed(citing.front, **{field: value})) == [
        ("decision.reference", CITING, f"/{field}")
    ]


@pytest.mark.parametrize("field", ["relaxation", "accepts_intervals"])
def test_an_absent_citation_is_no_finding_even_when_set_to_none(lamp_arm: Path, field: str) -> None:
    citing = _read_gate(lamp_arm, 22, "v3")

    assert _validated(lamp_arm, _bypassed(citing.front, **{field: None})) == []


@pytest.mark.parametrize("field", ["relaxation", "accepts_intervals"])
@pytest.mark.parametrize("status", [None, 7, [], {}])
def test_a_cited_decision_whose_status_is_no_status_is_one_reference_finding(
    lamp_arm: Path, field: str, status: Any
) -> None:
    cited = _read_gate(lamp_arm, 21, "v3")
    citing = _read_gate(lamp_arm, 22, "v3", **{field: "DR-021"})

    assert _validated(lamp_arm, _bypassed(cited.front, status=status), citing) == [
        ("decision.reference", CITING, f"/{field}")
    ]


def _accepted(root: Path, **fields: Any) -> Decision:
    design = {"id": "DR-021", "kind": "design", "title": "Accept", "date": "2026-12-11", "status": "accepted"}
    write_decision(root, design)
    return _bypassed(read_record(root).decisions["DR-021"].front, **fields)


@pytest.mark.parametrize("accepts", [7, [], {}, "v3"], ids=["int", "list", "dict", "a version string"])
def test_an_acceptance_whose_scope_is_no_scope_is_one_reference_finding(lamp_arm: Path, accepts: Any) -> None:
    citing = _read_gate(lamp_arm, 22, "v3", accepts_intervals="DR-021")

    assert _validated(lamp_arm, _accepted(lamp_arm, accepts=accepts), citing) == [
        ("decision.reference", CITING, "/accepts_intervals")
    ]


def test_an_acceptance_whose_scope_is_none_names_no_version(lamp_arm: Path) -> None:
    citing = _read_gate(lamp_arm, 22, "v3", accepts_intervals="DR-021")

    assert _validated(lamp_arm, _accepted(lamp_arm, accepts=None), citing) == [
        ("decision.intervals_version", CITING, "/accepts_intervals")
    ]


@pytest.mark.parametrize("accepts", [7, [], {}, None])
def test_a_relaxation_reads_no_version_from_the_cited_scope(lamp_arm: Path, accepts: Any) -> None:
    citing = _read_gate(lamp_arm, 22, "v3", relaxation="DR-021")

    assert _validated(lamp_arm, _accepted(lamp_arm, accepts=accepts), citing) == []


@pytest.mark.parametrize("version", [7, [], {}])
def test_a_cited_version_that_is_no_string_is_one_reference_finding(lamp_arm: Path, version: Any) -> None:
    cited = _read_gate(lamp_arm, 21, "v3")
    citing = _read_gate(lamp_arm, 22, "v3", accepts_intervals="DR-021")

    assert _validated(lamp_arm, _bypassed(cited.front, version=version), citing) == [
        ("decision.reference", CITING, "/accepts_intervals")
    ]


@pytest.mark.parametrize("version", [7, [], {}])
def test_a_citing_version_that_is_no_string_is_one_reference_finding(lamp_arm: Path, version: Any) -> None:
    _read_gate(lamp_arm, 21, "v3")
    citing = _read_gate(lamp_arm, 22, "v3", accepts_intervals="DR-021")

    assert _validated(lamp_arm, _bypassed(citing.front, version=version)) == [
        ("decision.reference", CITING, "/accepts_intervals")
    ]


CITED = "design/decisions/DR-021-test.md"


def test_a_gate_decision_whose_status_is_not_set_is_one_reference_finding(lamp_arm: Path) -> None:
    gate = _read_gate(lamp_arm, 21, "v3")

    assert _validated(lamp_arm, _status_unset(gate.front)) == [("decision.reference", CITED, None)]


@pytest.mark.parametrize("field", ["relaxation", "accepts_intervals"])
def test_a_cited_decision_whose_status_is_not_set_is_one_reference_finding(
    lamp_arm: Path, field: str
) -> None:
    citing = _read_gate(lamp_arm, 22, "v3", **{field: "DR-021"})

    assert _validated(lamp_arm, _status_unset(_accepted(lamp_arm).front), citing) == [
        ("decision.reference", CITING, f"/{field}")
    ]


@pytest.mark.parametrize("field", ["relaxation", "accepts_intervals"])
def test_a_gate_decision_with_a_design_status_never_approves(lamp_arm: Path, field: str) -> None:
    """The design enum's `accepted` is no gate status: one finding, never a pass."""
    cited = _read_gate(lamp_arm, 21, "v3")
    citing = _read_gate(lamp_arm, 22, "v3", **{field: "DR-021"})

    assert _validated(lamp_arm, _bypassed(cited.front, status=Status1.accepted), citing) == [
        ("decision.not_approving", CITING, f"/{field}")
    ]


def test_a_design_decision_with_a_gate_status_never_approves(lamp_arm: Path) -> None:
    citing = _read_gate(lamp_arm, 22, "v3", relaxation="DR-021")

    assert _validated(lamp_arm, _accepted(lamp_arm, status=Status.approved), citing) == [
        ("decision.not_approving", CITING, "/relaxation")
    ]


def test_a_flow_anchor_citing_a_decision_whose_status_is_not_set_is_one_finding(lamp_arm: Path) -> None:
    read = read_record(lamp_arm)
    assert read.product is not None
    anchored = {
        ref
        for key in ("frozen", "change", "profile")
        if (anchor := getattr(read.product.flow, key)) is not None and (ref := anchor.decision) is not None
    }
    assert anchored, "the lamp_arm product anchors no decision"
    for ref in anchored:
        read.decisions[ref] = _status_unset(read.decisions[ref].front)

    found = [
        finding
        for finding in decisions.check(read)
        if finding.pointer and finding.pointer.startswith("/flow")
    ]

    assert len(found) == len(anchored)
    assert {finding.code for finding in found} == {"decision.reference"}
