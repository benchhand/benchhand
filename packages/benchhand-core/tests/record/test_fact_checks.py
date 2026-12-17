# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""intent.number, intent.reference and intent.source_artifact on the facts of any part (rules/facts.py), ported
from prototype #333's test_existing_dimensions_are_checked_like_any_fact (merge 2ef059f8): a reversed range, an
undeclared assumption and a missing cited artifact on an existing part's dimensions are findings, as on any fact.
The same rule reaches the facts of a made part."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import yaml
from benchhand_contracts import Finding
from benchhand_core.record import documents
from benchhand_core.record.finding import Severity
from benchhand_core.record.validate import validate

MOUNT = "LMP-0090"
PART_YAML = f"design/parts/{MOUNT}/part.yaml"
ARTIFACT = f"parts/{MOUNT}/sources/desk.pdf"
CODES = ("intent.number", "intent.reference", "intent.source_artifact")
USER_SOURCE = {"kind": "user", "reference": "Desk thickness", "origin": "product owner"}


def dimensions(**changes: Any) -> dict[str, Any]:
    fact: dict[str, Any] = {
        "status": "known",
        "value": {"lower": 18, "upper": 40, "units": "mm"},
        "basis": "user_declared",
        "sources": [USER_SOURCE],
    }
    return fact | changes


def add_mount(root: Path, fact: dict[str, Any]) -> None:
    """Existing equipment MOUNT with `fact` as its dimensions, joined to the lamp arm's base plate by an interface
    so that no other rule has a finding on it."""
    folder = root / "design/parts" / MOUNT
    folder.mkdir(exist_ok=True)
    document = {
        "PN": MOUNT,
        "rev": "A",
        "title": "Synthetic part",
        "material": "PETG",
        "process": "other",
        "finish": "As printed",
        "mass_target": None,
        "make_buy": "existing",
        "existing": {"dimensions": fact},
    }
    (folder / "part.yaml").write_text(yaml.safe_dump(document), encoding="utf-8")
    edit(
        root,
        "assembly.yaml",
        lambda d: next(s for s in d["subassemblies"] if s["id"] == "base_sub")["parts"].append(MOUNT),
    )
    join = {
        "id": "IF-900",
        "from": "LMP-0001",
        "to": MOUNT,
        "type": "mounting",
        "description": "Synthetic mount",
    }
    edit(root, "interfaces.yaml", lambda d: d["interfaces"].append(join))


def edit(root: Path, name: str, change: Any) -> None:
    file = root / "design" / name
    document = yaml.safe_load(file.read_text(encoding="utf-8"))
    change(document)
    file.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")


def found(root: Path) -> list[Finding]:
    return [item for item in validate(root) if item.code in CODES]


def summary(findings: list[Finding]) -> list[tuple[str, Severity, str | None, str | None, str | None]]:
    return [(item.code, item.severity, item.path, item.pointer, item.subject) for item in findings]


def declare_assumption(root: Path, ident: str) -> None:
    assumption = {
        "id": ident,
        "text": "The desk is a standard one.",
        "origin": "The user's description",
        "reason": "Nothing else was said.",
        "owner": "lead",
        "validation": "Ask the user.",
        "status": "open",
    }
    edit(root, "requirements.yaml", lambda d: d.setdefault("assumptions", []).append(assumption))


def errors(root: Path) -> list[tuple[str, str | None]]:
    return [(item.code, item.pointer) for item in validate(root) if item.severity is Severity.error]


def test_existing_dimensions_a_declared_range_assumption_and_artifact_pass_until_the_bytes_change(
    lamp_arm: Path,
) -> None:
    declare_assumption(lamp_arm, "ASM-050")
    artifact = lamp_arm / "design" / ARTIFACT
    artifact.parent.mkdir(parents=True)
    artifact.write_bytes(b"desk datasheet")
    cited = {
        "kind": "datasheet",
        "reference": "Desk",
        "artifact": ARTIFACT,
        "sha256": hashlib.sha256(b"desk datasheet").hexdigest(),
    }
    add_mount(lamp_arm, dimensions(basis="assumed", assumption="ASM-050", sources=[USER_SOURCE, cited]))
    assert errors(lamp_arm) == []
    artifact.write_bytes(b"edited")
    assert errors(lamp_arm) == [("intent.source_artifact", "/existing/dimensions/sources/1/artifact")]


def test_existing_dimensions_a_cited_artifact_path_with_a_nul_is_intent_source_artifact(
    lamp_arm: Path,
) -> None:
    """An escaped NUL in the path is a NUL in the string: it is no file, and validate() doesn't raise."""
    cited = {"kind": "datasheet", "reference": "Desk", "artifact": f"{ARTIFACT}\0x", "sha256": "a" * 64}
    add_mount(lamp_arm, dimensions(sources=[cited]))
    assert summary(found(lamp_arm)) == [
        (
            "intent.source_artifact",
            Severity.error,
            PART_YAML,
            "/existing/dimensions/sources/0/artifact",
            MOUNT,
        )
    ]


def test_existing_dimensions_a_reversed_range_is_intent_number(lamp_arm: Path) -> None:
    add_mount(lamp_arm, dimensions(value={"lower": 40, "upper": 18, "units": "mm"}))
    assert summary(found(lamp_arm)) == [
        ("intent.number", Severity.error, PART_YAML, "/existing/dimensions/value", MOUNT)
    ]


def test_existing_dimensions_an_undeclared_assumption_is_intent_reference(lamp_arm: Path) -> None:
    add_mount(lamp_arm, dimensions(basis="assumed", assumption="ASM-099"))
    assert summary(found(lamp_arm)) == [
        ("intent.reference", Severity.error, PART_YAML, "/existing/dimensions/assumption", MOUNT)
    ]


def test_existing_dimensions_a_missing_cited_artifact_is_intent_source_artifact(lamp_arm: Path) -> None:
    cited = {"kind": "datasheet", "reference": "Desk", "artifact": ARTIFACT, "sha256": "a" * 64}
    add_mount(lamp_arm, dimensions(sources=[USER_SOURCE, cited]))
    assert summary(found(lamp_arm)) == [
        (
            "intent.source_artifact",
            Severity.error,
            PART_YAML,
            "/existing/dimensions/sources/1/artifact",
            MOUNT,
        )
    ]


def test_existing_dimensions_a_cited_artifact_with_other_bytes_is_intent_source_artifact(
    lamp_arm: Path,
) -> None:
    artifact = lamp_arm / "design" / ARTIFACT
    artifact.parent.mkdir(parents=True)
    artifact.write_bytes(b"edited")
    cited = {"kind": "datasheet", "reference": "Desk", "artifact": ARTIFACT, "sha256": "a" * 64}
    add_mount(lamp_arm, dimensions(sources=[cited]))
    assert summary(found(lamp_arm)) == [
        (
            "intent.source_artifact",
            Severity.error,
            PART_YAML,
            "/existing/dimensions/sources/0/artifact",
            MOUNT,
        )
    ]


def test_a_made_part_fact_is_checked_like_any_fact(lamp_arm: Path) -> None:
    """The rule reads every fact of every part, not the existing dimensions alone: an unanswered question on a
    made part's unknown fact is intent.reference."""
    path = lamp_arm / "design/parts/LMP-0001/part.yaml"
    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    document["intent"]["functions"] = {"status": "unknown", "reason": "Not yet decided.", "question": "Q-099"}
    path.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")
    assert summary(found(lamp_arm)) == [
        (
            "intent.reference",
            Severity.error,
            "design/parts/LMP-0001/part.yaml",
            "/intent/functions/question",
            "LMP-0001",
        )
    ]


def test_an_assumption_cannot_resolve_when_requirements_does_not_read_and_the_check_says_so(
    lamp_arm: Path,
) -> None:
    add_mount(lamp_arm, dimensions(basis="assumed", assumption="ASM-099"))
    (lamp_arm / documents.REQUIREMENTS.path).unlink()
    findings = validate(lamp_arm)
    assert [item.code for item in findings if item.code == "intent.reference"] == []
    skipped = [
        item for item in findings if item.code == "record.check_skipped" and "fact reference" in item.message
    ]
    assert [(item.severity, item.path) for item in skipped] == [(Severity.info, "design/requirements.yaml")]
