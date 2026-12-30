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
from pathlib import Path

from benchhand_core.record import documents
from benchhand_core.record.finding import Finding
from benchhand_core.record.validate import validate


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


def test_validate_names_a_missing_document_not_assessed_never_missing(lamp_arm: Path, tmp_path: Path) -> None:
    """No flow is read since M5.7 slice (e), so no stage says whether a missing document is due: a missing
    interfaces.yaml and BOM are one record.check_skipped naming both, never record.missing, on design/ and, with the
    flag on, under hw/; a missing product.yaml, which every stage needs, stays record.missing."""
    for name in ("interfaces.yaml", "bom.csv"):
        (lamp_arm / "design" / name).unlink()
    legacy_project = _legacy_only(lamp_arm, tmp_path / "legacy")
    for found, prefix in (
        (validate(lamp_arm), "design"),
        (validate(legacy_project, legacy_record=True), "hw"),
    ):
        assert "record.missing" not in {finding.code for finding in found}, found
        skipped = [
            finding
            for finding in found
            if finding.code == "record.check_skipped" and finding.message.startswith("stage-document check")
        ]
        assert [finding.path for finding in skipped] == [f"{prefix}/interfaces.yaml"], skipped
        assert "bom.csv" in skipped[0].message and "not assessed" in skipped[0].message
    (lamp_arm / "design" / "product.yaml").unlink()
    assert ("record.missing", documents.PRODUCT.path) in {(f.code, f.path) for f in validate(lamp_arm)}


def test_validate_reports_no_skip_for_a_complete_record(lamp_arm: Path) -> None:
    assert not [
        finding for finding in validate(lamp_arm) if finding.message.startswith("stage-document check")
    ]
