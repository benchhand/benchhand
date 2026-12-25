# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The prototype's sealed history under hw/, read where it lies only with legacy_record (spec 003, FR-002,
FR-005, FR-013, research R13; US1 scenario 3; quickstart.md scenario 2).

The edge decides the record-migration flag and passes it as legacy_record. With it on, a prototype tree's sealed
versions verify where they lie and no byte under hw/versions/, hw/checks/ or hw/releases/ changes. With it off,
nothing under hw/ is opened. Every read under hw/ is resolved inside hw/, so a link planted in the prototype tree
whose target leaves hw/ is refused with storage.path_refused, and one whose target stays inside is read there.
"""

from __future__ import annotations

import csv
import os
import shutil
from datetime import date
from pathlib import Path

import pytest
import yaml
from benchhand_core.record.evidence.assess import assess
from benchhand_core.record.evidence.built import ChangedSinceBuild
from benchhand_core.record.evidence.reader import (
    BuiltVersionChangedError,
    BuiltVersionError,
    read_built_version,
    version_digest,
)
from benchhand_core.record.rules.evidence_anchor import EVIDENCE_ANCHOR, UNBUILT
from benchhand_core.record.store import load_record
from benchhand_core.record.validate import validate
from benchhand_core.storage.legacy import PATH_REFUSED
from repo_support import PACKAGES

from .conftest import sha256, write_yaml
from .digest_case import write_case

TODAY = date(2026, 6, 1)
SEALED_HISTORY = ("hw/versions", "hw/checks", "hw/releases")
CORE_SOURCE = PACKAGES / "benchhand-core" / "src" / "benchhand_core"


# The anchor `_frozen` records: the assessment forms none, since no seal carried the prototype's packet.
ANCHOR = "f" * 64
NOT_CARRIED = "hw/checks/v1/cad: the version's manifest doesn't list it as carried, so no seal carried it"


def _frozen(root: Path) -> Path:
    """The lamp-arm project with a prototype tree under hw/: a sealed v1 with its record snapshot, a check packet
    bound to it, a capture bundle and a release, frozen at v1. No seal carried the packet, so the assessment forms
    no anchor (audit G2, bhn-nshgn) and the freeze records `ANCHOR`."""
    write_case(root, built_as=3, legacy=True)
    (root / "hw/releases/A").mkdir(parents=True)
    (root / "hw/releases/A/manifest.json").write_text('{"version": "v1"}\n', encoding="utf-8")
    frozen = {
        "version": "v1",
        "manifest_sha256": sha256(root / "hw/versions/v1/manifest.json"),
        "decision": "DR-001",
        "evidence_sha256": ANCHOR,
    }
    product = root / "design/product.yaml"
    data = yaml.safe_load(product.read_text(encoding="utf-8"))
    data["flow"]["frozen"] = frozen
    write_yaml(product, data)
    return root


def _cite(root: Path, *evidence: str) -> None:
    """The first rows of design/verification.csv with their evidence cells naming `evidence`, one each."""
    matrix = root / "design/verification.csv"
    with matrix.open(encoding="utf-8", newline="") as stream:
        rows = list(csv.reader(stream))
    for row, path in zip(rows[1:], evidence, strict=False):
        row[rows[0].index("evidence")] = path
    with matrix.open("w", encoding="utf-8", newline="") as stream:
        csv.writer(stream, lineterminator="\n").writerows(rows)


def _sealed_hashes(root: Path) -> dict[str, str]:
    """The sha256 of every file under hw/versions/, hw/checks/ and hw/releases/."""
    found = {}
    for top in SEALED_HISTORY:
        for path in sorted((root / top).rglob("*")):
            if path.is_file():
                found[path.relative_to(root).as_posix()] = sha256(path)
    return found


def test_legacy_record_on_verifies_the_prototype_history_where_it_lies_and_changes_no_byte(
    lamp_arm: Path,
) -> None:
    """US1 scenario 3: the sealed v1 verifies where it lies, its staleness is computed, and every file under
    hw/versions/, hw/checks/ and hw/releases/ keeps its sha256. Its packet is one no seal carried, so it is refused
    and no digest forms: the freeze's anchor fails closed (audit G2, bhn-nshgn; no legacy concession)."""
    root = _frozen(lamp_arm)
    before = _sealed_hashes(root)
    record = load_record(root)
    built = read_built_version(root, record, "v1", shipped_guidelines=None, legacy_record=True)
    assert isinstance(built.staleness, ChangedSinceBuild), built.staleness
    assert built.packets == ()
    assert [(f.code, f.message) for f in built.packet_findings] == [("packet.invalid", NOT_CARRIED)]
    assert "hw/checks/v1/cad/manifest.json" not in built.files  # an uncredited packet is no input
    assert version_digest(root, record, "v1", legacy_record=True).digest is None
    [anchor] = [f for f in validate(root, legacy_record=True) if f.code == EVIDENCE_ANCHOR]
    assert anchor.severity.value == "error"
    assert _sealed_hashes(root) == before
    assert "hw/releases/A/manifest.json" in before


def test_legacy_record_off_opens_no_hw_file(lamp_arm: Path, hw_opens: list[str]) -> None:
    """With the flag off the frozen version reads as not built, its anchor fails closed, a verification row citing
    a file under hw/, or under a case alias such as HW/, has the finding of a missing file, and no path under hw/ is opened or listed: the reader never
    opens the project anchor, so no relative open from a held folder either."""
    root = _frozen(lamp_arm)
    _cite(root, "hw/checks/v1/cad/result.json", "HW/checks/v1/cad/manifest.json")
    record = load_record(root)
    hw = str(root.resolve() / "hw")
    hw_opens.clear()
    with pytest.raises(BuiltVersionError):
        read_built_version(root, record, "v1", shipped_guidelines=None)
    with pytest.raises(BuiltVersionError):
        version_digest(root, record, "v1")
    findings = validate(root)
    [anchor] = [f for f in findings if f.code == EVIDENCE_ANCHOR]
    assert anchor.message == UNBUILT
    cited = [
        f for f in findings if f.path == "design/verification.csv" and "hw/checks" in f.message.casefold()
    ]
    assert [f.code for f in cited] == ["verification.evidence_missing"] * 2
    # the legacy root is walked as "hw" from the project anchor, and a held folder is listed by its handle; a
    # case alias such as HW/ names the same folder on a case-blind disk
    under_hw = (hw.casefold(), str(root / "hw").casefold())
    opened = [
        path
        for path in hw_opens
        if path.casefold().startswith(under_hw) or path.casefold() in ("hw", "checks")
    ]
    assert opened == []
    assert not any(path.isdigit() for path in hw_opens)
    assert any(path.startswith(str(root)) for path in hw_opens)  # the hook saw the design/ reads


def test_legacy_record_tripwire_an_unreadable_hw_tree_is_never_read_with_the_flag_off(lamp_arm: Path) -> None:
    """A tripwire beside the audit hook: every sealed folder made unreadable. With the flag off the reads give the
    same answer as with no hw/ at all; with it on they refuse."""
    root = _frozen(lamp_arm)
    record = load_record(root)
    off = [f.model_dump() for f in validate(root)]
    folders = [root / top for top in SEALED_HISTORY]
    for folder in folders:
        folder.chmod(0)
    try:
        assert [f.model_dump() for f in validate(root)] == off
        if os.geteuid() != 0:
            with pytest.raises(BuiltVersionError):
                read_built_version(root, record, "v1", shipped_guidelines=None, legacy_record=True)
    finally:
        for folder in folders:
            folder.chmod(0o755)


def test_legacy_record_link_to_the_version_manifest_inside_hw_refuses_the_version_as_changed(
    lamp_arm: Path, hw_opens: list[str]
) -> None:
    """A seal writes regular files only, so a sealed version folder holds no link, even one whose target stays
    inside hw/: the seal check refuses it before the manifest is read, so no digest is known (ADR-0026, amendment of
    2026-12-16)."""
    root = _frozen(lamp_arm)
    manifest = root / "hw/versions/v1/manifest.json"
    copy = root / "hw/manifest-copy.json"
    shutil.copyfile(manifest, copy)
    manifest.unlink()
    manifest.symlink_to(copy)
    record = load_record(root)
    hw_opens.clear()
    with pytest.raises(BuiltVersionChangedError) as refused:
        read_built_version(root, record, "v1", shipped_guidelines=None, legacy_record=True)
    assert (refused.value.path, refused.value.manifest_sha256) == ("hw/versions/v1/manifest.json", None)
    found = [
        f for f in validate(root, legacy_record=True) if f.code in (EVIDENCE_ANCHOR, "version.file_changed")
    ]
    assert [(f.code, f.path) for f in found] == [("version.file_changed", "hw/versions/v1/manifest.json")]
    assert [
        opened for opened in hw_opens if opened.endswith(("manifest-copy.json", "v1/manifest.json"))
    ] == []


def test_legacy_record_link_to_the_version_manifest_outside_hw_refuses_the_version_as_changed(
    lamp_arm: Path, hw_opens: list[str]
) -> None:
    """A link inside the prototype tree whose target leaves hw/, even for a file in the project, is refused by lstat
    before its target is resolved or read: a sealed version folder holds no link."""
    root = _frozen(lamp_arm)
    manifest = root / "hw/versions/v1/manifest.json"
    copy = root / "manifest-copy.json"
    shutil.copyfile(manifest, copy)
    manifest.unlink()
    manifest.symlink_to(copy)
    record = load_record(root)
    hw_opens.clear()
    with pytest.raises(BuiltVersionChangedError) as refused:
        read_built_version(root, record, "v1", shipped_guidelines=None, legacy_record=True)
    [finding] = refused.value.findings()
    assert (finding.code, finding.path) == ("version.file_changed", "hw/versions/v1/manifest.json")
    [changed] = [f for f in validate(root, legacy_record=True) if f.code == "version.file_changed"]
    assert (changed.path, changed.severity.value) == ("hw/versions/v1/manifest.json", "error")
    assert [
        opened for opened in hw_opens if opened.endswith(("manifest-copy.json", "v1/manifest.json"))
    ] == []


def test_legacy_record_link_to_a_check_result_inside_hw_is_stale(lamp_arm: Path) -> None:
    """Sealing writes only regular files, so a check whose result.json is a link, even one inside hw/, is stale."""
    root = _frozen(lamp_arm)
    result = root / "hw/checks/v1/cad/result.json"
    copy = root / "hw/result-copy.json"
    shutil.copyfile(result, copy)
    result.unlink()
    result.symlink_to(copy)
    record = load_record(root)
    built = read_built_version(root, record, "v1", shipped_guidelines=None, legacy_record=True)
    [finding] = built.packet_findings
    assert finding.code == "packet.invalid"
    assert finding.message == "hw/checks/v1/cad: stale: hw/checks/v1/cad/result.json goes through a link"
    assert (built.packets, [s.path for s in built.stale_bundles]) == ((), ["hw/checks/v1/cad"])


def test_legacy_record_link_to_a_check_result_outside_hw_is_a_refused_packet_and_no_digest(
    lamp_arm: Path,
) -> None:
    root = _frozen(lamp_arm)
    result = root / "hw/checks/v1/cad/result.json"
    copy = root / "result-copy.json"
    shutil.copyfile(result, copy)
    result.unlink()
    result.symlink_to(copy)
    record = load_record(root)
    built = read_built_version(root, record, "v1", shipped_guidelines=None, legacy_record=True)
    [finding] = built.packet_findings
    assert (finding.code, finding.path) == (PATH_REFUSED, "hw/checks/v1/cad/result.json")
    assert built.packets == ()
    acceptance = assess(record, built, TODAY).model_dump(mode="json")["acceptance"]
    assert acceptance["status"] == "refused"
    assert version_digest(root, record, "v1", legacy_record=True).digest is None
    [anchor] = [f for f in validate(root, legacy_record=True) if f.code == EVIDENCE_ANCHOR]
    assert anchor.severity.value == "error"


def test_legacy_record_stray_file_in_the_snapshot_parts_leaves_staleness_computed(lamp_arm: Path) -> None:
    """A file such as .DS_Store beside the part folders of a sealed snapshot is no part: staleness is computed."""
    root = _frozen(lamp_arm)
    (root / "hw/versions/v1/record/parts/.DS_Store").write_bytes(b"\0")
    record = load_record(root)
    built = read_built_version(root, record, "v1", shipped_guidelines=None, legacy_record=True)
    assert isinstance(built.staleness, ChangedSinceBuild), built.staleness


def test_legacy_record_flag_is_read_only_at_the_edge() -> None:
    """The core takes legacy_record as a value: no module of benchhand_core reads a feature flag."""
    readers = [
        path.relative_to(CORE_SOURCE).as_posix()
        for path in sorted(CORE_SOURCE.rglob("*.py"))
        if any(
            needle in path.read_text(encoding="utf-8")
            for needle in ("openfeature", "benchhand.flags", "FlagDecisions")
        )
    ]
    assert readers == []
