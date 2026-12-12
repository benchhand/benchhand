# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""record/rules/commitments.py through validate(): the latest freeze commitment and flow.frozen name the same
version and decision, and a commitment's basis names each item once (spec 001, FR-068 and FR-069)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_core.record.finding import Finding
from benchhand_core.record.validate import validate

FREEZE_SHA = "a" * 64
REPEAT_SHA = "b" * 64
OTHER_SHA = "c" * 64
SEALED_STEP = ".benchhand/sealed/v1/lamp-arm.step"
CODES = {"product.commitment_frozen_mismatch", "product.commitment_basis_duplicate"}


def write_freeze_decision(root: Path, decision: str) -> None:
    """An approved design_freeze gate decision with the owner's approval in chat."""
    front = {
        "id": decision,
        "title": "Freeze",
        "date": "2026-12-01",
        "kind": "gate",
        "status": "approved",
        "gate": "design_freeze",
        "stage": "design_freeze",
        "approval": {"channel": "chat", "by": "the owner", "quote": "Freeze it."},
    }
    text = f"---\n{yaml.safe_dump(front, sort_keys=False)}---\n\n# Freeze\n"
    (root / "design/decisions" / f"{decision}-freeze.md").write_text(text, encoding="utf-8")


def commitment(kind: str, version: str, decision: str, *items: str) -> dict[str, Any]:
    names = items or ("design/product.yaml",)
    return {
        "kind": kind,
        "version": version,
        "decision": decision,
        "basis": [{"item": name, "sha256": FREEZE_SHA} for name in names],
    }


def set_flow(root: Path, **fields: Any) -> None:
    file = root / "design/product.yaml"
    product = yaml.safe_load(file.read_text(encoding="utf-8"))
    product["flow"].update(fields)
    file.write_text(yaml.safe_dump(product, sort_keys=False, allow_unicode=True), encoding="utf-8")


def frozen(version: str, decision: str) -> dict[str, str]:
    return {"version": version, "manifest_sha256": FREEZE_SHA, "decision": decision}


def commitment_findings(root: Path) -> list[Finding]:
    findings = validate(root)
    # the freeze decision is in the 2.0.0 shape, with no transition: FR-063's warning has its own tests
    other = [finding for finding in findings if finding.code not in CODES | {"decision.transition_missing"}]
    assert other == []
    return [finding for finding in findings if finding.code in CODES]


def assert_quotes_none(finding: Finding, *values: str) -> None:
    """No field of the finding as it serializes, message, pointer and subject included, holds any of `values`."""
    serialized = finding.model_dump_json()
    for value in values:
        assert value not in serialized, value


@pytest.fixture
def decided(lamp_arm: Path) -> Path:
    """The lamp-arm record with two approved freeze decisions, DR-020 and DR-021."""
    write_freeze_decision(lamp_arm, "DR-020")
    write_freeze_decision(lamp_arm, "DR-021")
    return lamp_arm


def test_a_freeze_commitment_that_names_the_frozen_version_and_decision_gives_no_finding(
    decided: Path,
) -> None:
    set_flow(decided, frozen=frozen("v1", "DR-020"), commitments=[commitment("freeze", "v1", "DR-020")])
    assert commitment_findings(decided) == []


@pytest.mark.parametrize(
    ("version", "decision", "differ"),
    [
        ("v2", "DR-020", "version"),
        ("v1", "DR-021", "decision"),
        ("v2", "DR-021", "version and decision"),
    ],
)
def test_a_freeze_commitment_that_names_another_version_or_decision_is_one_finding(
    decided: Path, version: str, decision: str, differ: str
) -> None:
    set_flow(decided, frozen=frozen("v1", "DR-020"), commitments=[commitment("freeze", version, decision)])
    [finding] = commitment_findings(decided)
    assert (finding.code, finding.path, finding.pointer) == (
        "product.commitment_frozen_mismatch",
        "design/product.yaml",
        "/flow/commitments/0",
    )
    assert "freeze commitment" in finding.message
    assert f"a different {differ};" in finding.message
    for value in ("DR-020", "DR-021"):
        assert value not in finding.message
    assert_quotes_none(finding, FREEZE_SHA, "v1", "v2")


def test_only_the_latest_freeze_commitment_must_match_flow_frozen(decided: Path) -> None:
    earlier = commitment("freeze", "v1", "DR-020")
    latest = commitment("freeze", "v2", "DR-021")
    brief = commitment("brief", "v1", "DR-020", "requirement:REQ-001")
    set_flow(decided, frozen=frozen("v2", "DR-021"), commitments=[earlier, latest, brief])
    assert commitment_findings(decided) == []

    set_flow(decided, frozen=frozen("v1", "DR-020"))
    assert [finding.pointer for finding in commitment_findings(decided)] == ["/flow/commitments/1"]


def test_a_freeze_commitment_without_flow_frozen_gives_no_finding(decided: Path) -> None:
    # A reopen clears flow.frozen while the commitment stays, invalidated (FR-069).
    set_flow(decided, commitments=[commitment("freeze", "v1", "DR-020")])
    assert commitment_findings(decided) == []


def test_flow_frozen_without_a_freeze_commitment_gives_no_validation_finding(decided: Path) -> None:
    # Under the hybrid profile this is a freeze without its owner act; the engine's invariant owns it (bhn-dak7).
    brief = commitment("brief", "v1", "DR-020", "requirement:REQ-001")
    set_flow(
        decided,
        definition={"id": "hybrid", "revision": 1},
        frozen=frozen("v1", "DR-020"),
        commitments=[brief],
    )
    assert commitment_findings(decided) == []


def basis(*entries: tuple[str, str]) -> list[dict[str, str]]:
    return [{"item": item, "sha256": sha} for item, sha in entries]


def test_a_basis_that_repeats_an_item_is_one_finding_at_its_first_repeat(decided: Path) -> None:
    brief = commitment("brief", "v1", "DR-020")
    brief["basis"] = basis(
        ("requirement:REQ-001", FREEZE_SHA),
        ("verification:REQ-001", OTHER_SHA),
        ("requirement:REQ-001", REPEAT_SHA),
        ("requirement:REQ-001", OTHER_SHA),
    )
    set_flow(decided, commitments=[brief])
    [finding] = commitment_findings(decided)
    assert (finding.code, finding.path, finding.pointer, finding.subject) == (
        "product.commitment_basis_duplicate",
        "design/product.yaml",
        "/flow/commitments/0/basis/2",
        "DR-020",
    )
    assert "brief commitment" in finding.message
    assert_quotes_none(finding, "requirement:REQ-001", "REQ-001", "v1", FREEZE_SHA, REPEAT_SHA, OTHER_SHA)


def test_a_repeated_sealed_path_is_located_by_the_pointer_and_never_quoted(decided: Path) -> None:
    # A sealed path carries its version, so the finding names neither the path nor the version.
    sealed = ".benchhand/sealed/v7/manifest.json"
    freeze = commitment("freeze", "v7", "DR-020", sealed, "design/product.yaml", sealed)
    set_flow(decided, frozen=frozen("v7", "DR-020"), commitments=[freeze])
    [finding] = commitment_findings(decided)
    assert (finding.code, finding.pointer) == (
        "product.commitment_basis_duplicate",
        "/flow/commitments/0/basis/2",
    )
    assert "freeze commitment" in finding.message
    assert_quotes_none(finding, sealed, "manifest.json", "v7", FREEZE_SHA)


def test_each_repeated_item_of_each_commitment_is_its_own_finding(decided: Path) -> None:
    approach = commitment("approach", "v1", "DR-020")
    approach["basis"] = basis(
        ("variant:chosen", FREEZE_SHA),
        ("interface:IF-001", FREEZE_SHA),
        ("variant:chosen", FREEZE_SHA),
        ("interface:IF-001", FREEZE_SHA),
    )
    freeze = commitment("freeze", "v1", "DR-020", SEALED_STEP, SEALED_STEP)
    set_flow(decided, frozen=frozen("v1", "DR-020"), commitments=[approach, freeze])
    findings = commitment_findings(decided)
    assert sorted((finding.pointer or "", finding.message) for finding in findings) == [
        (
            "/flow/commitments/0/basis/2",
            "the approach commitment at flow/commitments/0 repeats a basis item, which the pointer locates; "
            "each item appears once in a basis",
        ),
        (
            "/flow/commitments/0/basis/3",
            "the approach commitment at flow/commitments/0 repeats a basis item, which the pointer locates; "
            "each item appears once in a basis",
        ),
        (
            "/flow/commitments/1/basis/1",
            "the freeze commitment at flow/commitments/1 repeats a basis item, which the pointer locates; "
            "each item appears once in a basis",
        ),
    ]
    for finding in findings:
        assert_quotes_none(finding, "variant:chosen", "IF-001", SEALED_STEP, "v1", FREEZE_SHA)


def test_a_basis_whose_items_are_unique_gives_no_finding(decided: Path) -> None:
    brief = commitment("brief", "v1", "DR-020", "requirement:REQ-001", "verification:REQ-001")
    set_flow(decided, commitments=[brief])
    assert commitment_findings(decided) == []
