# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A recheck decision is audit only (spec 013, FR-043; lead ruling 12-18; bead `bhn-mol-g7o.18`, fix r2).

The schema leaves a design decision with `recheck` free to carry `accepts`, `confirms` or `migrated_gate`, so
record/decision stays an additive 2.2.0. The record refuses each pairing instead, with `decision.recheck_exclusive`:
every decision write through the record store (`save_decision`, and the flow engine's writer for a new decision and
an update) refuses it and writes nothing, and record validation reports a file written by hand. A stored
`flow.commitments[]` entry that cites a recheck record is `decision.not_approving`, through the same check
(`cites_approval`) the migration judges a commitment state by, and so is a not_applicable verification row that
stands on a recheck record alone, in validation and the evidence assessment (fix r3)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_contracts.models.record.decision_schema import DecisionFrontMatter
from benchhand_core.flow.decision_writer import FlowDecisionWriter
from benchhand_core.record.errors import RecordError
from benchhand_core.record.model import Decision
from benchhand_core.record.store import save_decision
from benchhand_core.record.validate import validate

from .test_record_commitments import commitment, set_flow, write_freeze_decision
from .test_record_validate import MATRIX, assessed, on_matrix, set_row, shown, write_decision

RECHECK = {
    "from": "layout",
    "to": "specify",
    "impact": "3f79bb7b435b05321651daefd374cdc681dc06faa65e374e38337b88ca046dea",
}
PAIRINGS: dict[str, Any] = {
    "accepts": {
        "requirement": "REQ-001",
        "obligation": "assembly.access@op:op-1",
        "version": "v1",
        "bundle": ".benchhand/sealed/checks/v1/assembly-access",
        "result": "9b74c9897bac770ffc029102a200c5de4c5e7d1f3a2b6c8d9e0f1a2b3c4d5e6f",
    },
    "confirms": ["DR-002"],
    "migrated_gate": {"from": "layout", "to": "parts"},
}
RECHECK_FILE = "design/decisions/DR-030-test.md"
EXCLUSIVE = "decision.recheck_exclusive"


def _front(**fields: Any) -> dict[str, Any]:
    return {
        "id": "DR-030",
        "kind": "design",
        "title": "Recheck from specify (was layout)",
        "date": "2026-12-18",
        "status": "accepted",
        "decision_makers": ["benchhand flow engine"],
        "recheck": RECHECK,
    } | fields


def _decision(**fields: Any) -> Decision:
    return Decision("test", DecisionFrontMatter.model_validate(_front(**fields)).root, "# Recheck\n")


def _files(root: Path) -> dict[str, bytes]:
    return {
        p.relative_to(root).as_posix(): p.read_bytes() for p in (root / "design").rglob("*") if p.is_file()
    }


def _found(root: Path, *codes: str) -> list[tuple[str, str | None, str | None]]:
    return sorted((f.code, f.path, f.pointer) for f in validate(root) if f.code in codes)


WRITES: dict[str, Callable[[Path, Decision], object]] = {
    "save_decision": save_decision,
    "the flow writer's new decision": lambda _root, decision: FlowDecisionWriter().render(decision),
    "the flow writer's update": lambda _root, decision: FlowDecisionWriter().render_update(decision),
}


@pytest.mark.parametrize("write", sorted(WRITES))
@pytest.mark.parametrize("field", sorted(PAIRINGS))
def test_every_decision_write_refuses_a_recheck_decision_beside_accepts_confirms_or_migrated_gate(
    lamp_arm: Path, field: str, write: str
) -> None:
    before = _files(lamp_arm)

    with pytest.raises(RecordError) as refused:
        WRITES[write](lamp_arm, _decision(**{field: PAIRINGS[field]}))

    assert (refused.value.code, refused.value.path) == (EXCLUSIVE, RECHECK_FILE)
    assert field in refused.value.message
    assert _files(lamp_arm) == before


def test_a_recheck_decision_alone_is_written_and_validates(lamp_arm: Path) -> None:
    save_decision(lamp_arm, _decision())

    assert (lamp_arm / RECHECK_FILE).is_file()
    assert _found(lamp_arm, EXCLUSIVE, "decision.not_approving") == []


@pytest.mark.parametrize("field", sorted(PAIRINGS))
def test_validation_reports_a_hand_written_recheck_decision_beside_accepts_confirms_or_migrated_gate(
    lamp_arm: Path, field: str
) -> None:
    write_decision(lamp_arm, _front(**{field: PAIRINGS[field]}))

    assert _found(lamp_arm, EXCLUSIVE) == [(EXCLUSIVE, RECHECK_FILE, f"/{field}")]


def test_validation_reports_each_field_a_recheck_decision_carries(lamp_arm: Path) -> None:
    write_decision(lamp_arm, _front(**PAIRINGS))

    assert _found(lamp_arm, EXCLUSIVE) == [
        (EXCLUSIVE, RECHECK_FILE, f"/{field}") for field in sorted(PAIRINGS)
    ]


def test_a_stored_commitment_citing_a_recheck_record_is_not_approving(lamp_arm: Path) -> None:
    save_decision(lamp_arm, _decision())
    write_freeze_decision(lamp_arm, "DR-031")
    set_flow(
        lamp_arm, commitments=[commitment("approach", "v1", "DR-031"), commitment("approach", "v1", "DR-030")]
    )

    assert _found(lamp_arm, "decision.not_approving", "decision.reference") == [
        ("decision.not_approving", "design/product.yaml", "/flow/commitments/1/decision")
    ]


@pytest.mark.parametrize(
    ("reason", "decision", "found"),
    [
        ("", "DR-030", True),
        ("", "DR-004", False),
        ("The lamp has no mains inlet.", "DR-030", False),
    ],
    ids=["a recheck record alone", "an accepted decision alone", "a reason beside a recheck record"],
)
def test_a_not_applicable_row_on_a_recheck_record_alone_is_not_approving_in_validate_and_the_assessment(
    lamp_arm: Path, reason: str, decision: str, found: bool
) -> None:
    """The row contract lets a decision stand in for a reason; a recheck record approves nothing, so it can't."""
    save_decision(lamp_arm, _decision())
    set_row(lamp_arm, 2, "not_applicable", reason, decision)
    expected = [("decision.not_approving", "error", MATRIX, None, "/2/decision", "DR-030")] if found else []

    assert [shown(f) for f in validate(lamp_arm) if f.path == MATRIX] == expected
    assert on_matrix(assessed(lamp_arm)) == [(code, at, subject) for code, _, _, _, at, subject in expected]


@pytest.mark.parametrize(("cited", "blocks"), [("DR-010", False), ("DR-030", True)])
def test_validation_takes_no_auto_mode_from_a_relaxation_on_a_recheck_record(
    lamp_arm: Path, cited: str, blocks: bool
) -> None:
    """Validation resolves a gate's mode as the decision writer does (`effective_gate_mode`): an `auto` entry on a
    recheck record takes no effect, so the gate's approved decision needs its approval."""
    save_decision(lamp_arm, _decision())
    policy = {"policy_version": 1, "gates": {"parts": {"mode": "auto", "decision": cited}}}
    (lamp_arm / "design/policy.yaml").write_text(yaml.safe_dump(policy), encoding="utf-8")
    gate = {"kind": "gate", "status": "approved", "gate": "parts", "stage": "parts"}
    write_decision(lamp_arm, {"id": "DR-021", "title": "Parts", "date": "2026-11-21", **gate})

    missing = ("decision.approval_missing", "design/decisions/DR-021-test.md", "/approval")
    assert [
        (f.code, f.path, f.pointer)
        for f in validate(lamp_arm, asks_user={"parts": True})
        if f.code == "decision.approval_missing"
    ] == ([missing] if blocks else [])
