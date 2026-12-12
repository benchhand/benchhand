# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What the recheck stamp and verify tests share: real git in a temporary repository, the fixture assessment a
gate decision approves, and the project they stamp (a synthetic rebuild of the prototype's
``fixtures/verify-project``)."""

from __future__ import annotations

import copy
import hashlib
import json
import shutil
import subprocess
from collections.abc import Callable
from datetime import date
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import EvidenceAssessment
from benchhand_contracts.models.record.decision_schema import GateDecision
from benchhand_core.recheck.stamp import PinnedRecord
from benchhand_core.record import documents
from benchhand_core.record.model import Decision
from benchhand_core.record.store import save_decision

REFERENCE = Path(__file__).resolve().parents[3] / "reference"
TEMPLATE_HW = REFERENCE / "skills" / "cad-record" / "assets" / "project-template" / "hw"
FLAGS_FILE = Path(__file__).resolve().parents[2] / "benchhand" / "src" / "benchhand" / "flags.yaml"
IDENTITY = ("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false")
GIT_SECONDS = 60
DAY = date(2026, 12, 10)

Assessor = Callable[[PinnedRecord, date], EvidenceAssessment]


def git(root: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(root), *IDENTITY, *args],
        capture_output=True,
        text=True,
        check=True,
        timeout=GIT_SECONDS,
    )
    return done.stdout.strip()


def init(root: Path, object_format: str | None = None) -> bool:
    """A repository at ``root`` on branch main; False when the installed Git can't make ``object_format``."""
    root.mkdir(parents=True, exist_ok=True)
    chosen = [f"--object-format={object_format}"] if object_format else []
    made = subprocess.run(
        ["git", "-C", str(root), "init", "-q", "-b", "main", *chosen],
        capture_output=True,
        check=False,
        timeout=GIT_SECONDS,
    )
    return made.returncode == 0


def fixture_assessment(**changes: Any) -> EvidenceAssessment:
    """The published example assessment of v1, one due obligation at stage layout passing, with ``changes``."""
    schema = files("benchhand_contracts") / "schemas" / "record" / "evidence-assessment.schema.json"
    wire = copy.deepcopy(json.loads(schema.read_text())["examples"][0])
    status = changes.pop("status", {})
    wire["statuses"][0].update(status)
    wire["statuses"][0]["obligation"].update(changes.pop("obligation", {}))
    wire.update(changes)
    return EvidenceAssessment.model_validate(wire)


APPROVED = fixture_assessment()


def digest(assessment: EvidenceAssessment) -> str:
    """The canonical digest a gate decision's ``evidence_sha256`` holds, computed here rather than by the code
    under test."""
    wire = assessment.model_dump(mode="json")
    for status in wire["statuses"]:
        if status["causes"] is None:  # a field nobody set is no part of the digest
            del status["causes"]
    dumped = json.dumps(wire, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(dumped.encode()).hexdigest()


def returning(assessment: EvidenceAssessment) -> Assessor:
    def assessor(_pinned: PinnedRecord, _today: date) -> EvidenceAssessment:
        return assessment

    return assessor


APPROVING = returning(APPROVED)


def decision(decision_id: str = "DR-001", **front: Any) -> Decision:
    """The approved parts gate decision of the advance parts -> detail, of v1 and the approved assessment."""
    fields = {
        "id": decision_id,
        "kind": "gate",
        "title": "The parts gate",
        "date": "2026-12-10",
        "status": "approved",
        "gate": "parts",
        "stage": "parts",
        "version": "v1",
        "transition": {"from": "parts", "to": "detail"},
        "evidence_sha256": digest(APPROVED),
        **front,
    }
    present = {name: value for name, value in fields.items() if value is not None}
    return Decision(slug="parts-gate", front=GateDecision.model_validate(present), body="Approved.\n")


def set_stage(root: Path, stage: str) -> None:
    product = root / documents.PRODUCT.path
    text = product.read_text()
    current = next(line for line in text.splitlines() if line.startswith("  stage: "))
    product.write_text(text.replace(f"{current}\n", f"  stage: {stage}\n", 1))


def make_project(tmp_path: Path, template_design: Path, object_format: str | None = None) -> Path:
    """The verify project: the template record committed at stage ground, then the advance to detail and its
    gate decision staged."""
    root = tmp_path / "project"
    if not init(root, object_format):
        pytest.skip(f"the installed git can't make a {object_format} repository")
    shutil.copytree(template_design, root / documents.DESIGN)
    git(root, "add", documents.DESIGN)
    git(root, "commit", "-q", "-m", "the record at ground")
    set_stage(root, "detail")
    save_decision(root, decision())
    git(root, "add", documents.DESIGN)
    return root
