# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""validate() on a prototype record under hw/ with no design/ (spec 003, FR-002; bead bhn-86zf).

With legacy_record, the record-migration flag the edge decided, the record is read where it lies, read only, and
gives the findings of the same record under design/, each naming its file under hw/. With the flag off such a
project stays record.missing.
"""

from __future__ import annotations

import hashlib
import shutil
from datetime import date
from pathlib import Path

import yaml
from benchhand_core.record import documents
from benchhand_core.record.evidence.assess import assess
from benchhand_core.record.evidence.reader import read_built_version, version_digest
from benchhand_core.record.finding import Finding
from benchhand_core.record.rules.evidence_anchor import EVIDENCE_ANCHOR, LEGACY_UNCHECKED
from benchhand_core.record.store import load_record, read_record
from benchhand_core.record.validate import validate

from .evidence.conftest import write_yaml
from .evidence.digest_case import build_version, write_case


def _tree(root: Path) -> dict[str, str]:
    """Every file below `root` with its sha256."""
    return {
        path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def _at_hw(finding: Finding) -> Finding:
    """`finding` with its design/ path at its place under hw/."""
    if finding.path is None or not finding.path.startswith("design/"):
        return finding
    return finding.model_copy(update={"path": f"hw/{finding.path.removeprefix('design/')}"})


def _legacy_only(design_project: Path, target: Path) -> Path:
    """A project holding the record of `design_project` under hw/ and no design/."""
    shutil.copytree(design_project / "design", target / "hw")
    return target


def _with_findings(lamp_arm: Path) -> Path:
    """The lamp-arm record with a broken document, a part that breaks its contract and a decision misnamed, so
    the findings name files across the record."""
    design = lamp_arm / "design"
    (design / "interfaces.yaml").write_text("interfaces: [unclosed\n", encoding="utf-8")
    part = sorted((design / "parts").glob("*/part.yaml"))[0]
    part.write_text(part.read_text(encoding="utf-8") + "unknown_field: 1\n", encoding="utf-8")
    (design / "decisions").mkdir(exist_ok=True)
    (design / "decisions" / "not-a-decision.md").write_text("---\nid: DR-900\n---\n", encoding="utf-8")
    return lamp_arm


def test_validate_legacy_record_reads_an_hw_only_record_as_design_findings_at_hw(
    lamp_arm: Path, tmp_path: Path
) -> None:
    """The same tree under design/ and, alone, under hw/ with the flag on: equal findings once each design/ path
    is mapped to hw/. Codes, messages, pointers and lines are the design/ run's; nothing under hw/ changes and
    nothing is made beside it."""
    design_project = _with_findings(lamp_arm)
    legacy_project = _legacy_only(design_project, tmp_path / "legacy")
    before = _tree(legacy_project)
    on_design = validate(design_project)
    on_legacy = validate(legacy_project, legacy_record=True)
    assert on_legacy == [_at_hw(finding) for finding in on_design]
    paths = {finding.path for finding in on_legacy}
    assert "hw/interfaces.yaml" in paths
    assert not any(path.startswith("design/") for path in paths if path is not None)
    assert _tree(legacy_project) == before
    assert sorted(entry.name for entry in legacy_project.iterdir()) == ["hw"]


def test_validate_legacy_record_off_keeps_an_hw_only_record_missing(lamp_arm: Path, tmp_path: Path) -> None:
    legacy_project = _legacy_only(lamp_arm, tmp_path / "legacy")
    assert [(f.code, f.path) for f in validate(legacy_project)] == [("record.missing", documents.DESIGN)]


def test_validate_legacy_record_prefers_design_when_both_exist(lamp_arm: Path) -> None:
    """A converted project keeps hw/ beside design/: design/ is the record, with the flag on or off."""
    shutil.copytree(lamp_arm / "design", lamp_arm / "hw")
    (lamp_arm / "hw" / "interfaces.yaml").write_text("interfaces: [unclosed\n", encoding="utf-8")
    assert validate(lamp_arm, legacy_record=True) == validate(lamp_arm)


def test_validate_legacy_record_frozen_hw_only_record_refuses_its_anchor(
    lamp_arm: Path, tmp_path: Path
) -> None:
    """Pin of the gap STUB(bhn-kcveq): a frozen prototype record read from hw/ alone has its acceptance digest read
    at the design/ paths, so its anchor refuses (fail closed), where the same record under design/ verifies."""
    write_case(lamp_arm, built_as=3)
    record = load_record(lamp_arm)
    built = read_built_version(lamp_arm, record, "v1", shipped_guidelines=None, legacy_record=True)
    acceptance = assess(record, built, date(2026, 6, 1)).model_dump(mode="json")["acceptance"]
    product = lamp_arm / "design" / "product.yaml"
    data = yaml.safe_load(product.read_text(encoding="utf-8"))
    data["flow"]["frozen"] = {
        "version": "v1",
        "manifest_sha256": built.manifest_sha256,
        "decision": "DR-001",
        "evidence_sha256": acceptance["evidence_sha256"],
    }
    write_yaml(product, data)
    assert [f for f in validate(lamp_arm, legacy_record=True) if f.code == EVIDENCE_ANCHOR] == []
    legacy_project = tmp_path / "legacy"
    shutil.copytree(lamp_arm / "hw", legacy_project / "hw")
    shutil.copytree(lamp_arm / "design", legacy_project / "hw", dirs_exist_ok=True)
    [anchor] = [f for f in validate(legacy_project, legacy_record=True) if f.code == EVIDENCE_ANCHOR]
    assert (anchor.severity.value, anchor.path) == ("error", "hw/product.yaml")


def test_validate_legacy_record_frozen_hw_only_record_with_a_matching_anchor_is_refused(
    lamp_arm: Path, tmp_path: Path
) -> None:
    """STUB(bhn-kcveq): a complete frozen prototype record under hw/ that cites no design/ artifact forms a digest,
    and its anchor holds that digest, yet validation refuses the anchor: it can't be checked yet, never a pass."""
    part = lamp_arm / "design/parts/LMP-0010/part.yaml"
    data = yaml.safe_load(part.read_text(encoding="utf-8"))
    specification = data["procurement"]["specification"]
    del specification["artifact"]
    specification["url"] = "https://example.com/lmp-0010-insert-requirement.pdf"
    write_yaml(part, data)
    build_version(lamp_arm, "design", 3)
    legacy_project = tmp_path / "legacy"
    shutil.copytree(lamp_arm / "hw", legacy_project / "hw")
    shutil.copytree(lamp_arm / "design", legacy_project / "hw", dirs_exist_ok=True)
    read = read_record(legacy_project, from_legacy=True)
    assert read.errors == []
    digest = version_digest(legacy_project, read.record(), "v1", legacy_record=True).digest
    assert digest is not None
    product = legacy_project / "hw" / "product.yaml"
    data = yaml.safe_load(product.read_text(encoding="utf-8"))
    manifest = legacy_project / "hw/versions/v1/manifest.json"
    data["flow"]["frozen"] = {
        "version": "v1",
        "manifest_sha256": hashlib.sha256(manifest.read_bytes()).hexdigest(),
        "decision": "DR-001",
        "evidence_sha256": digest,
    }
    write_yaml(product, data)
    frozen = read_record(legacy_project, from_legacy=True).record()
    assert version_digest(legacy_project, frozen, "v1", legacy_record=True).digest == digest
    [anchor] = [f for f in validate(legacy_project, legacy_record=True) if f.code == EVIDENCE_ANCHOR]
    assert (anchor.severity.value, anchor.path, anchor.message) == (
        "error",
        "hw/product.yaml",
        LEGACY_UNCHECKED,
    )
