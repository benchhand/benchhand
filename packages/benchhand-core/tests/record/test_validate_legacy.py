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

import pytest
import yaml
from benchhand_core.record import documents
from benchhand_core.record.evidence.assess import assess
from benchhand_core.record.evidence.reader import BuiltVersionError, read_legacy_built_version, version_digest
from benchhand_core.record.finding import Finding
from benchhand_core.record.rules.evidence_anchor import CHANGED, EVIDENCE_ANCHOR
from benchhand_core.record.store import read_record
from benchhand_core.record.validate import validate

from .evidence.conftest import write_yaml
from .evidence.digest_case import write_case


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


def _frozen_hw_only(lamp_arm: Path, target: Path) -> Path:
    """A project holding the lamp-arm record under hw/ and no design/, as the prototype lays it out: the case's
    sealed v1 and capture beside it, frozen at v1 with the anchor the assessment forms over its hw/ files, which a
    `from_legacy` read names there. The case's check packet is removed: no seal carried it, so with it the
    assessment forms no anchor (audit G2, bhn-nshgn)."""
    shutil.copytree(lamp_arm / "design", target / "hw")
    write_case(target, "hw", built_as=3)
    shutil.rmtree(target / "hw/checks")
    read = read_record(target, from_legacy=True)
    assert read.errors == []
    built = read_legacy_built_version(target, read.record(), "v1", shipped_guidelines=None)
    acceptance = assess(read.record(), built, date(2026, 6, 1)).model_dump(mode="json")["acceptance"]
    assert acceptance["status"] == "formed"
    product = target / "hw" / "product.yaml"
    data = yaml.safe_load(product.read_text(encoding="utf-8"))
    manifest = target / "hw/versions/v1/manifest.json"
    data["flow"]["frozen"] = {
        "version": "v1",
        "manifest_sha256": hashlib.sha256(manifest.read_bytes()).hexdigest(),
        "decision": "DR-001",
        "evidence_sha256": acceptance["evidence_sha256"],
    }
    write_yaml(product, data)
    return target


def _anchors(root: Path, *, legacy_record: bool = True) -> list[Finding]:
    return [f for f in validate(root, legacy_record=legacy_record) if f.code == EVIDENCE_ANCHOR]


def test_validate_legacy_record_frozen_hw_only_record_verifies_its_anchor_against_its_hw_files(
    lamp_arm: Path, tmp_path: Path
) -> None:
    """A frozen prototype record under hw/ alone, with the flag on: the digest is formed over its own hw/ files, so
    its anchor holds, and nothing under hw/ changes and nothing is made beside it."""
    legacy_project = _frozen_hw_only(lamp_arm, tmp_path / "legacy")
    before = _tree(legacy_project)
    assert _anchors(legacy_project) == []
    assert _tree(legacy_project) == before
    assert sorted(entry.name for entry in legacy_project.iterdir()) == ["hw"]


def test_validate_legacy_record_frozen_hw_only_record_digest_names_its_files_under_hw(
    lamp_arm: Path, tmp_path: Path
) -> None:
    """The inventory behind the anchor holds the ledger files, sources and cited bundles at their hw/ paths."""
    legacy_project = _frozen_hw_only(lamp_arm, tmp_path / "legacy")
    read = read_record(legacy_project, from_legacy=True)
    built = read_legacy_built_version(legacy_project, read.record(), "v1", shipped_guidelines=None)
    inventory = assess(read.record(), built, date(2026, 6, 1)).model_dump(mode="json")["acceptance"][
        "inventory"
    ]
    assert sorted(inventory) == [
        "hw/captures/v1/bench/manifest.json",
        "hw/docs/readback.txt",
        "hw/manufacturing/evidence.yaml",
        "hw/manufacturing/sources/curves/creep.csv",
        "hw/manufacturing/sources/datasheet.txt",
        "hw/parts/LMP-0001/sources/coupon.txt",
        "hw/parts/LMP-0010/sources/lampholder-insert-requirement.md",
        "hw/verification.csv",
    ]


def test_validate_legacy_record_frozen_hw_only_record_refuses_a_changed_hw_file(
    lamp_arm: Path, tmp_path: Path
) -> None:
    """The anchor is not vacuous: a source file edited under hw/ after the freeze changes the digest."""
    legacy_project = _frozen_hw_only(lamp_arm, tmp_path / "legacy")
    source = legacy_project / "hw/manufacturing/sources/curves/creep.csv"
    source.write_text("hours,strain\n0,1\n", encoding="utf-8")
    [anchor] = _anchors(legacy_project)
    assert (anchor.severity.value, anchor.path, anchor.message) == (
        "error",
        "hw/product.yaml",
        CHANGED,
    )


def test_validate_legacy_record_frozen_hw_only_record_with_the_flag_off_opens_no_hw_file(
    lamp_arm: Path, tmp_path: Path, hw_opens: list[str]
) -> None:
    """With the flag off the project has no record, and neither validate nor the digest opens or lists a path
    under hw/."""
    legacy_project = _frozen_hw_only(lamp_arm, tmp_path / "legacy")
    read = read_record(legacy_project, from_legacy=True)
    record = read.record()
    hw_opens.clear()
    assert [(f.code, f.path) for f in validate(legacy_project)] == [("record.missing", documents.DESIGN)]
    with pytest.raises(BuiltVersionError):
        version_digest(legacy_project, record, "v1", from_legacy=True)
    under_hw = (str((legacy_project / "hw").resolve()), str(legacy_project / "hw"))
    assert [path for path in hw_opens if path.startswith(under_hw) or path in ("hw", "checks")] == []
