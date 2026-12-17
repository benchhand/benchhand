# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What the recheck stamp and verify tests share: real git in a temporary repository, the fixture assessment a
gate decision approves, and the project they stamp (a synthetic rebuild of the prototype's
``fixtures/verify-project``)."""

from __future__ import annotations

import copy
import dataclasses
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
from benchhand_contracts.models.record.bundle_manifest_schema import BundleManifest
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


# The sealed manifest.json of v1 that the verify project commits, as fixed bytes: an assessment's version digest
# defaults to their sha256, so the stamp binds the version verify finds in the tree.
V1_MANIFEST = b'{\n "files": {},\n "parts": {},\n "version": "v1"\n}'
V1_MANIFEST_PATH = "hw/versions/v1/manifest.json"


def fixture_assessment(**changes: Any) -> EvidenceAssessment:
    """The published example assessment of v1, one due obligation at stage layout passing, with the digest of
    the v1 manifest and with ``changes``."""
    schema = files("benchhand_contracts") / "schemas" / "record" / "evidence-assessment.schema.json"
    wire = copy.deepcopy(json.loads(schema.read_text())["examples"][0])
    status = changes.pop("status", {})
    wire["statuses"][0].update(status)
    wire["statuses"][0]["obligation"].update(changes.pop("obligation", {}))
    wire["manifest_sha256"] = hashlib.sha256(V1_MANIFEST).hexdigest()
    wire.update(changes)
    return EvidenceAssessment.model_validate(wire)


APPROVED = fixture_assessment()


def digest(assessment: EvidenceAssessment) -> str:
    """The canonical digest a gate decision's ``evidence_sha256`` holds, computed here rather than by the code
    under test."""
    wire = assessment.model_dump(mode="json")
    if wire["accepted_not_verified"] is None:  # a field nobody set is no part of the digest
        del wire["accepted_not_verified"]
    for status in wire["statuses"]:
        if status["causes"] is None:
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


def write_v1_manifest(root: Path) -> None:
    """Write ``V1_MANIFEST`` at ``V1_MANIFEST_PATH`` under the project folder ``root``, unstaged."""
    (root / V1_MANIFEST_PATH).parent.mkdir(parents=True, exist_ok=True)
    (root / V1_MANIFEST_PATH).write_bytes(V1_MANIFEST)


def make_project(tmp_path: Path, template_design: Path, object_format: str | None = None) -> Path:
    """The verify project: the template record and v1's sealed manifest committed at stage ground, then the
    advance to detail and its gate decision staged."""
    root = tmp_path / "project"
    if not init(root, object_format):
        pytest.skip(f"the installed git can't make a {object_format} repository")
    shutil.copytree(template_design, root / documents.DESIGN)
    write_v1_manifest(root)
    git(root, "add", documents.DESIGN, V1_MANIFEST_PATH)
    git(root, "commit", "-q", "-m", "the record at ground")
    set_stage(root, "detail")
    save_decision(root, decision())
    git(root, "add", documents.DESIGN)
    return root


# The sealed project: the template record advanced to intent with its use case confirmed, and v1 built under hw/.
# The default assessment of v1 there, on DAY, computed on this branch: the decision approves it by this digest.
SEALED_ASSESSMENT_SHA256 = "474d0732c0ce167a17a6269d6e265370be844678d956eb0a6e4d084f9739ec4e"
_SEALED_DOCUMENTS = (
    "product.yaml",
    "requirements.yaml",
    "interfaces.yaml",
    "assembly.yaml",
    "manufacturing/capabilities.yaml",
    "manufacturing/materials.yaml",
    "manufacturing/selection.yaml",
)
_UNCONFIRMED = "use_case:\n  status: unknown\n  service_class: {status: unknown, reason: not recorded yet, question: Q-001}\n"
_CONFIRMED = (
    "use_case:\n  status: confirmed\n  decision: DR-001\n  service_class: {status: known, value: functional_demo, "
    "sources: [{kind: user, reference: the owner, origin: lead}], basis: user_declared}\n"
)


def _seal_v1(root: Path) -> None:
    """Build v1 as a build does: a snapshot of the record documents under hw/versions/v1/record and the
    manifest.json that lists each file of the version with its sha256."""
    version = root / "hw" / "versions" / "v1"
    for rel in _SEALED_DOCUMENTS:
        target = version / "record" / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(root / documents.DESIGN / rel, target)
    sealed = {
        path.relative_to(version).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(version.rglob("*"))
        if path.is_file()
    }
    manifest = BundleManifest(files=sealed, version="v1", parts={})
    wire = manifest.model_dump(mode="json", by_alias=True, exclude_none=True)
    (version / "manifest.json").write_text(json.dumps(wire, indent=1, sort_keys=True))


def make_sealed_project(tmp_path: Path, template_design: Path) -> Path:
    """The template record committed at ground, then staged: the advance to intent with the use case confirmed
    and no open question material, v1 built under hw/, and the approved ground gate decision of v1's default
    assessment. The record tests stamp it, and so does the release eval's F8 (spec 017)."""
    root = tmp_path / "sealed"
    assert init(root)
    shutil.copytree(template_design, root / documents.DESIGN)
    git(root, "add", documents.DESIGN)
    git(root, "commit", "-q", "-m", "the record at ground")
    set_stage(root, "intent")
    product = root / documents.PRODUCT.path
    product.write_text(product.read_text().replace(_UNCONFIRMED, _CONFIRMED, 1))
    requirements = root / documents.DESIGN / "requirements.yaml"
    text = requirements.read_text().replace("material_to_choice: true", "material_to_choice: false")
    requirements.write_text(text.replace("safety_relevant: true", "safety_relevant: false"))
    approved = decision(
        gate="ground",
        stage="ground",
        transition={"from": "ground", "to": "intent"},
        evidence_sha256=SEALED_ASSESSMENT_SHA256,
    )
    save_decision(root, dataclasses.replace(approved, slug="ground-gate"))
    _seal_v1(root)
    git(root, "add", documents.DESIGN, "hw")
    return root
