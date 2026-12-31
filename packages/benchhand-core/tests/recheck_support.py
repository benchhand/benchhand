# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What the recheck stamp and verify tests shared, kept for the tests that still use it after ``recheck/`` went
(design-v8.7 §14, M5.7c): the shipped flags file, and the prototype-layout project the release eval's F8 seeds its
CLI-edge refusal from, in real git in a temporary repository. Its gate decision is a v8 decision file, written by
the v8 writer's own helpers, since the record store went in M5.7 slice (f)."""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

from benchhand_contracts.models.record.bundle_manifest_schema import BundleManifest
from benchhand_core.project.decisions import decision_digest, decision_file, render
from benchhand_core.record import documents
from repo_support import CHECKOUT, PACKAGES

REFERENCE = CHECKOUT / "reference"
TEMPLATE_HW = REFERENCE / "skills" / "cad-record" / "assets" / "project-template" / "hw"
FLAGS_FILE = PACKAGES / "benchhand" / "src" / "benchhand" / "flags.yaml"
IDENTITY = ("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false")
GIT_SECONDS = 60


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


def set_stage(root: Path, stage: str) -> None:
    product = root / documents.PRODUCT.path
    text = product.read_text()
    current = next(line for line in text.splitlines() if line.startswith("  stage: "))
    product.write_text(text.replace(f"{current}\n", f"  stage: {stage}\n", 1))


# The sealed project: the template record advanced to intent with its use case confirmed, and v1 built under hw/.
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
    and no open question material, v1 built under hw/, and the ground gate as an accepted v8 decision under
    decisions/. The release eval's F8 seeds its CLI-edge refusal from it: design/ alone makes it the prototype's
    layout (spec 017)."""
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
    approved = _ground_gate()
    path = root / decision_file(approved["id"], "ground-gate")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(render(approved, _GATE_BODY))
    _seal_v1(root)
    git(root, "add", documents.DESIGN, "hw", path.parent.name)
    return root


_GATE_BODY = "The ground gate of v1: the use case is confirmed and no open question is material.\n"


def _ground_gate() -> dict[str, Any]:
    """The accepted v8 decision of the advance ground -> intent, with the owner's approval bound to its digest."""
    document: dict[str, Any] = {
        "id": "DR-001",
        "title": "The ground gate",
        "status": "accepted",
        "date": "2026-12-10",
    }
    document["approval"] = {
        "by": "The owner",
        "channel": "chat",
        "quote": "Approved.",
        "at": "2026-12-10T10:00:00Z",
        "status": "accepted",
        "decision_sha256": decision_digest(document, _GATE_BODY),
    }
    return document
