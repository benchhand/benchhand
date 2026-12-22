# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""validate's acceptance-anchor rule (spec 007 FR-046), ported from the prototype's validate.py
`check_acceptance_anchor` (412b5d9, :871-898) and its oracle test, test_release.py:1368
`test_evidence_accepted_after_the_freeze_needs_a_new_anchor`, on the migrated lamp-arm record."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_core.record.evidence.assess import assess
from benchhand_core.record.evidence.digest import acceptance_digest, inventory_paths
from benchhand_core.record.evidence.path_judge import GitView, PathJudge
from benchhand_core.record.evidence.paths import LEGACY_ROOT, PathQuery, Verdict
from benchhand_core.record.evidence.reader import BuiltVersionChangedError, read_built_version
from benchhand_core.record.evidence.source import WorkingTree
from benchhand_core.record.evidence.view import view
from benchhand_core.record.finding import Finding
from benchhand_core.record.formats import MAX_TEXT_BYTES
from benchhand_core.record.rules.assembly import MAX_STEPS
from benchhand_core.record.rules.evidence_anchor import EVIDENCE_ANCHOR, EVIDENCE_ANCHOR_UNASSESSED
from benchhand_core.record.store import load_record
from benchhand_core.record.validate import validate

from ..test_assembly_budget import edit_assembly, nest_a_deep_chain
from .conftest import seal_check, sha256, write_yaml
from .digest_case import SEALED, write_case

ANCHOR_CODES = (EVIDENCE_ANCHOR, EVIDENCE_ANCHOR_UNASSESSED)
LATE_PLAN = {
    "id": "EV-099",
    "requirement": "REQ-001",
    "subject": {"product": True},
    "level": "cad_valid",
    "result": "planned",
    "method": "TST late plan",
}


def _edit_yaml(path: Path, change: Callable[[Any], object]) -> None:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    change(data)
    write_yaml(path, data)


def _acceptance(root: Path) -> dict[str, Any]:
    """The acceptance the evidence assessment forms, or refuses, for v1."""
    record = load_record(root)
    built = read_built_version(root, record, "v1", shipped_guidelines=None, legacy_record=True)
    return assess(record, built, date(2026, 6, 1)).model_dump(mode="json")["acceptance"]


def _assessed_anchor(root: Path) -> str:
    """The evidence_sha256 the evidence assessment forms for v1: the digest a freeze anchors."""
    acceptance = _acceptance(root)
    assert acceptance["status"] == "formed", acceptance
    return acceptance["evidence_sha256"]


def _freeze(root: Path, anchor: str, version: str = "v1") -> None:
    frozen = {
        "version": version,
        "manifest_sha256": sha256(root / SEALED / "versions" / "v1" / "manifest.json"),
        "decision": "DR-001",
        "evidence_sha256": anchor,
    }
    _edit_yaml(root / "design" / "product.yaml", lambda product: product["flow"].update(frozen=frozen))


@pytest.fixture(scope="module")
def frozen_template(tmp_path_factory: pytest.TempPathFactory, migrated_trees: dict[str, Path]) -> Path:
    """The lamp-arm project with a ledger, sources, a sealed v1 and a packet bound to it, frozen at v1 with the
    assessment's anchor: built once for the module; `frozen` copies it."""
    root = tmp_path_factory.mktemp("frozen") / "lamp-arm"
    shutil.copytree(migrated_trees["lamp-arm"], root / "design")
    write_case(root, built_as=3)
    _freeze(root, _assessed_anchor(root))
    return root


@pytest.fixture
def frozen(lamp_arm: Path, frozen_template: Path) -> Path:
    """The `lamp_arm` project root, as the frozen template holds it."""
    shutil.copytree(frozen_template, lamp_arm, dirs_exist_ok=True)
    return lamp_arm


def _anchor_findings(root: Path) -> list[Finding]:
    return [finding for finding in validate(root, legacy_record=True) if finding.code in ANCHOR_CODES]


def _append_late_plan(root: Path) -> None:
    _edit_yaml(
        root / "design" / "manufacturing" / "evidence.yaml", lambda data: data["entries"].append(LATE_PLAN)
    )


def test_an_unchanged_freeze_gives_no_anchor_finding(frozen: Path) -> None:
    assert _anchor_findings(frozen) == []


def test_evidence_accepted_after_the_freeze_needs_a_new_anchor(frozen: Path) -> None:
    root = frozen
    anchor = yaml.safe_load((root / "design" / "product.yaml").read_text())["flow"]["frozen"][
        "evidence_sha256"
    ]
    _append_late_plan(root)
    load_record(root)  # the ledger still reads: the finding is the changed digest, not an unread document
    [finding] = _anchor_findings(root)
    assert (finding.code, finding.severity.value, finding.path, finding.pointer) == (
        EVIDENCE_ANCHOR,
        "error",
        "design/product.yaml",
        "/flow/frozen/evidence_sha256",
    )
    assert "changed after the freeze" in finding.message
    current = _assessed_anchor(root)
    assert anchor not in finding.message and current not in finding.message  # FR-040: no digest is quoted
    _freeze(root, current)  # re-anchored, as a decision the user approves records it
    assert _anchor_findings(root) == []


def test_a_source_added_after_the_freeze_needs_a_new_anchor(frozen: Path) -> None:
    root = frozen
    (root / "design" / "manufacturing" / "sources" / "late.txt").write_text("late\n", encoding="utf-8")
    assert [f.code for f in _anchor_findings(root)] == [EVIDENCE_ANCHOR]


def test_a_missing_cited_file_on_a_frozen_record_is_named(frozen: Path) -> None:
    """FR-046: the inventory cannot form without a cited file; the finding gives that file's project path."""
    root = frozen
    os.remove(root / "design" / "docs" / "readback.txt")  # an artifact the ledger entry cites
    [finding] = _anchor_findings(root)
    assert (finding.code, finding.severity.value) == (EVIDENCE_ANCHOR, "error")
    assert "cannot be formed" in finding.message
    assert finding.message.endswith("missing: design/docs/readback.txt")


def test_an_unfrozen_record_is_skipped_with_no_anchor_finding(lamp_arm: Path) -> None:
    """FR-046: no `flow.frozen.evidence_sha256`, no anchor check: nothing is read, whatever the evidence holds."""
    write_case(lamp_arm, built_as=3)
    os.remove(lamp_arm / "design" / "docs" / "readback.txt")  # the freeze it would anchor does not exist
    assert _anchor_findings(lamp_arm) == []


def test_a_linked_source_is_an_anchor_finding_that_names_no_path(frozen: Path, tmp_path: Path) -> None:
    root = frozen
    outside = tmp_path / "outside.txt"
    outside.write_text("outside\n", encoding="utf-8")
    (root / "design" / "manufacturing" / "sources" / "linked.txt").symlink_to(outside)
    [finding] = _anchor_findings(root)
    assert finding.code == EVIDENCE_ANCHOR
    assert str(tmp_path) not in finding.message and "linked" not in finding.message


def test_a_frozen_version_that_is_not_built_is_an_anchor_finding(frozen: Path) -> None:
    root = frozen
    _freeze(root, _assessed_anchor(root), version="v2")
    [finding] = _anchor_findings(root)
    assert (finding.code, finding.severity.value) == (EVIDENCE_ANCHOR, "error")
    assert "not built" in finding.message


@pytest.mark.parametrize(
    "manifest",
    ["versions/v1/manifest.json", "checks/v1/cad/manifest.json"],
    ids=["version", "packet"],
)
def test_a_manifest_nested_too_deep_is_an_anchor_finding_and_no_exception(
    frozen: Path, manifest: str
) -> None:
    """FR-026: input past the parser's depth bound gives a named finding and no partial digest. The C JSON
    decoder's bound does not follow sys.setrecursionlimit, so the input is a real 40 KB manifest nested
    20,000 deep, past CPython 3.12's bound."""
    root = frozen
    depth = 20_000
    (root / SEALED / manifest).write_text("[" * depth + "]" * depth, encoding="utf-8")
    [finding] = _anchor_findings(root)
    assert (finding.code, finding.severity.value) == (EVIDENCE_ANCHOR, "error")
    assert "nested too deep" in finding.message


BROKEN_PACKET = json.dumps({"expected": [], "outcomes": []})  # a packet's keys, but not its contract
UNSEALED = "check bundle of the frozen version"
MALFORMED = "does not parse"


@pytest.mark.parametrize(
    ("files", "bound", "shown"),
    [
        ({"result.json": "{not json"}, True, MALFORMED),
        ({"result.json": "{}"}, True, UNSEALED),
        ({"result.json": BROKEN_PACKET}, True, UNSEALED),
        ({"result.json": BROKEN_PACKET}, False, UNSEALED),
        ({"note.txt": "no result\n"}, True, UNSEALED),
    ],
    ids=["invalid-json", "no-packet", "breaks-contract", "another-build", "no-result"],
)
def test_a_check_bundle_that_collection_refuses_is_an_anchor_finding(
    frozen: Path, files: dict[str, str], bound: bool, shown: str
) -> None:
    """A sealed check bundle added after the freeze that packet collection refuses never enters the inventory,
    so the digest alone would not show it: the refusal itself is the finding, with no digest (FR-046). No seal
    carried it, so one whose result.json parses is refused as unsealed, whatever it holds (audit G2)."""
    root = frozen
    bundle = root / SEALED / "checks" / "v1" / "late"
    bundle.mkdir()
    for name, text in files.items():
        (bundle / name).write_text(text, encoding="utf-8")
    version_sha = sha256(root / SEALED / "versions" / "v1" / "manifest.json")
    seal_check(bundle, version_manifest_sha256=version_sha if bound else "f" * 64)
    [finding] = _anchor_findings(root)
    assert (finding.code, finding.severity.value) == (EVIDENCE_ANCHOR, "error")
    assert shown in finding.message and "late" not in finding.message


def _inventory_digest(root: Path) -> str:
    """The digest over the files of v1's acceptance inventory as read, with no citation compared: the anchor a
    frozen-anchor check that skipped the citation rule would accept."""
    record = load_record(root)
    built = read_built_version(root, record, "v1", shipped_guidelines=None, legacy_record=True)
    paths = inventory_paths(view(record), built.bound_bundles, built.files)
    return acceptance_digest({path: str(built.files[path].sha256) for path in paths})


def test_a_bundle_citation_that_does_not_match_is_refused_by_assess_and_the_anchor(lamp_arm: Path) -> None:
    """FR-039, FR-046: assess and the frozen-anchor check apply one citation rule. A ledger entry citing its
    bundle manifest by another sha256 is a hash mismatch to assess, and the anchor refuses a freeze anchored on
    the digest of that inventory rather than accepting it as unchanged."""
    write_case(lamp_arm, built_as=3)
    ledger = lamp_arm / "design" / "manufacturing" / "evidence.yaml"
    _edit_yaml(ledger, lambda data: data["entries"][0]["bundle"].update(manifest_sha256="0" * 64))
    _freeze(lamp_arm, _inventory_digest(lamp_arm))
    record = load_record(lamp_arm)
    built = read_built_version(lamp_arm, record, "v1", shipped_guidelines=None, legacy_record=True)
    assessed = assess(record, built, date(2026, 6, 1))
    assert "evidence.hash_mismatch" in {finding.code for finding in assessed.findings}
    assert _acceptance(lamp_arm)["status"] == "refused"
    [finding] = _anchor_findings(lamp_arm)
    assert (finding.code, finding.severity.value) == (EVIDENCE_ANCHOR, "error")
    assert "does not read as" in finding.message and "bench" not in finding.message


def test_a_checks_folder_that_is_no_directory_is_an_anchor_finding(frozen: Path) -> None:
    root = frozen
    checks = root / SEALED / "checks" / "v1"
    shutil.rmtree(checks)
    checks.write_text("not a folder\n", encoding="utf-8")
    [finding] = _anchor_findings(root)
    assert finding.code == EVIDENCE_ANCHOR and UNSEALED in finding.message
    record = load_record(root)
    built = read_built_version(root, record, "v1", shipped_guidelines=None, legacy_record=True)
    [packet] = built.packet_findings
    assert packet.message == f"{SEALED}/checks/v1: is not a folder; no packet is read from it"
    assert _acceptance(root)["status"] == "refused"


def test_a_checks_folder_that_fails_to_list_is_refused_and_assess_does_not_crash(
    frozen: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A concurrent rename between opening the checks folder and listing it: a refusal, never an exception."""
    root = frozen
    listing = WorkingTree.names

    def gone(self: WorkingTree, rel: str) -> list[str]:
        if rel == f"{SEALED}/checks/v1":
            raise PermissionError(13, "listing failed")
        return listing(self, rel)

    monkeypatch.setattr(WorkingTree, "names", gone)
    record = load_record(root)
    built = read_built_version(root, record, "v1", shipped_guidelines=None, legacy_record=True)
    [packet] = built.packet_findings
    assert packet.path == f"{SEALED}/checks/v1" and "cannot be listed" in packet.message
    assert _acceptance(root)["status"] == "refused"


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads a folder whatever its mode")
def test_a_sources_folder_that_does_not_read_is_an_anchor_finding(frozen: Path) -> None:
    """The assessment's walk skips a folder that does not read; the anchor's fails closed instead."""
    root = frozen
    curves = root / "design" / "manufacturing" / "sources" / "curves"
    curves.chmod(0)
    try:
        [finding] = _anchor_findings(root)
    finally:
        curves.chmod(0o755)
    assert finding.code == EVIDENCE_ANCHOR and "cannot be formed" in finding.message


def test_a_checks_parent_that_is_no_directory_is_an_anchor_finding(lamp_arm: Path) -> None:
    """A freeze with no packets: <sealed root>/checks as a file would read as holding none. v1 is sealed again with
    no carried check, as a seal that carried none lists none; a carried check that is gone is stale instead."""
    sealed = lamp_arm / SEALED
    write_case(lamp_arm, built_as=3)
    shutil.rmtree(sealed / "checks")
    version = sealed / "versions/v1/manifest.json"
    manifest = json.loads(version.read_text(encoding="utf-8"))
    version.write_text(json.dumps({**manifest, "carried": []}, indent=1, sort_keys=True), encoding="utf-8")
    _freeze(lamp_arm, _assessed_anchor(lamp_arm))
    assert _anchor_findings(lamp_arm) == []
    (sealed / "checks").write_text("not a folder\n", encoding="utf-8")
    [finding] = _anchor_findings(lamp_arm)
    assert finding.code == EVIDENCE_ANCHOR and UNSEALED in finding.message


def test_a_refused_check_file_and_a_missing_cited_file_are_both_named(lamp_arm: Path) -> None:
    """FR-046: a check file that is gone refuses the bundle the ledger cites, and the other citations are still
    read: the finding names the refusal and each missing cited file. The ledger cites the carried check by its
    bundle, since an artifact path names design/ or hw/ only, so its result.json is no cited file."""
    write_case(lamp_arm, built_as=3)
    bundle = f"{SEALED}/checks/v1/cad"
    cited = {"path": bundle, "manifest_sha256": sha256(lamp_arm / bundle / "manifest.json")}
    ledger = lamp_arm / "design" / "manufacturing" / "evidence.yaml"
    _edit_yaml(ledger, lambda data: data["entries"][0].update(bundle=cited))
    _freeze(lamp_arm, _assessed_anchor(lamp_arm))
    assert _anchor_findings(lamp_arm) == []
    os.remove(lamp_arm / bundle / "result.json")
    os.remove(lamp_arm / "design" / "docs" / "readback.txt")
    [finding] = _anchor_findings(lamp_arm)
    assert UNSEALED in finding.message
    assert finding.message.endswith("missing: design/docs/readback.txt")


def test_a_packet_manifest_that_vanishes_after_the_probe_is_named_as_missing(
    lamp_arm: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-046: a check bundle's manifest.json that is there at collection's kind probe and gone at its read is
    missing, as it is when the probe already finds it gone, so the finding names its path."""
    write_case(lamp_arm, built_as=3)
    gone = f"{SEALED}/checks/v1/cad/manifest.json"
    ledger = lamp_arm / "design" / "manufacturing" / "evidence.yaml"
    cited = {"path": f"{SEALED}/checks/v1/cad", "manifest_sha256": sha256(lamp_arm / gone)}
    _edit_yaml(ledger, lambda data: data["entries"][0]["bundle"].update(cited))
    _freeze(lamp_arm, "0" * 64)
    root = lamp_arm
    read = WorkingTree.read

    def read_after_removal(self: WorkingTree, path: str, cap: int) -> bytes:
        if path == gone:
            raise FileNotFoundError(path)
        return read(self, path, cap)

    monkeypatch.setattr(WorkingTree, "read", read_after_removal)
    [finding] = _anchor_findings(root)
    assert finding.code == EVIDENCE_ANCHOR
    assert finding.message.endswith(f"missing: {gone}")


@pytest.mark.parametrize(
    "file",
    ["checks/v1/cad/result.json", "checks/v1/cad/manifest.json", "captures/v1/bench/manifest.json"],
    ids=["packet-result", "packet-manifest", "cited-manifest"],
)
def test_a_file_past_the_text_cap_is_refused_by_assess_and_validate_with_no_digest(
    frozen: Path, file: str
) -> None:
    """Every manifest and result.json is read through the one text cap, a ledger-cited one included: past it, the
    assessment forms no acceptance digest and the anchor finding is the refusal."""
    root = frozen
    path = root / (LEGACY_ROOT if file.startswith("captures/") else SEALED) / file
    text = path.read_text(encoding="utf-8")
    path.write_text(text + " " * (MAX_TEXT_BYTES + 1 - len(text.encode())), encoding="utf-8")
    acceptance = _acceptance(root)
    assert acceptance["status"] == "refused" and "evidence_sha256" not in acceptance, acceptance
    [finding] = _anchor_findings(root)
    assert (finding.code, finding.severity.value) == (EVIDENCE_ANCHOR, "error")
    assert "cannot be checked" in finding.message


def test_a_snapshot_that_links_out_of_the_project_is_not_read(lamp_arm: Path, tmp_path: Path) -> None:
    """A version's record/ is a link out of the project: the seal check refuses the link before it follows it, and
    nothing below it is read (ADR-0026, amendment of 2026-12-16)."""
    write_case(lamp_arm, built_as=3)
    snapshot = lamp_arm / SEALED / "versions" / "v1" / "record"
    outside = tmp_path / "outside-record"
    shutil.move(snapshot, outside)
    snapshot.symlink_to(outside, target_is_directory=True)
    record = load_record(lamp_arm)
    with pytest.raises(BuiltVersionChangedError) as refused:
        read_built_version(lamp_arm, record, "v1", shipped_guidelines=None, legacy_record=True)
    assert (refused.value.code, refused.value.path) == (
        "version.file_changed",
        f"{SEALED}/versions/v1/record",
    )
    assert (
        refused.value.message
        == f"{SEALED}/versions/v1/record is a symbolic link, which a sealed version never holds"
    )


def test_a_checks_folder_that_links_out_of_the_project_is_refused_and_not_listed(
    frozen: Path, tmp_path: Path
) -> None:
    root = frozen
    checks = root / SEALED / "checks" / "v1"
    outside = tmp_path / "outside-checks"
    shutil.move(checks, outside)
    checks.symlink_to(outside, target_is_directory=True)
    record = load_record(root)
    built = read_built_version(root, record, "v1", shipped_guidelines=None, legacy_record=True)
    [finding] = built.packet_findings
    assert (finding.code, finding.path) == ("packet.invalid", f"{SEALED}/checks/v1")
    assert finding.message == (
        f"{SEALED}/checks/v1: cannot be listed: {SEALED}/checks/v1: resolves outside its allowed root; "
        "no packet is read from it"
    )
    assert _acceptance(root)["status"] == "refused"
    [anchor] = _anchor_findings(root)
    assert anchor.code == EVIDENCE_ANCHOR and UNSEALED in anchor.message


@pytest.mark.parametrize(
    "module",
    [
        "benchhand_core.record.validate",
        "benchhand_core.record.evidence.reader",
        "benchhand_core.record.rules.evidence_anchor",
        "benchhand_core.record.migrate",
    ],
)
def test_each_module_imports_first_in_a_fresh_interpreter(module: str) -> None:
    """validate imports the anchor rule, whose reader imports the migrate package, whose service imports validate:
    each must import first without a cycle."""
    done = subprocess.run(
        [sys.executable, "-c", f"import {module}"], capture_output=True, text=True, check=False
    )
    assert done.returncode == 0, done.stderr


def test_a_freeze_whose_record_does_not_read_in_full_is_unassessed_not_stale(frozen: Path) -> None:
    """bhn-5k7 (prototype benchhand-98ve): a missing required input makes the record incomplete, and an
    incomplete record's anchor is unassessed. The evidence changed too, yet no stale finding is given."""
    root = frozen
    _append_late_plan(root)
    (root / "design" / "requirements.yaml").write_text("requirements: [unclosed\n", encoding="utf-8")
    [finding] = _anchor_findings(root)
    assert (finding.code, finding.severity.value, finding.pointer) == (
        EVIDENCE_ANCHOR_UNASSESSED,
        "info",
        "/flow/frozen/evidence_sha256",
    )


def test_a_product_without_its_use_case_is_refused_by_its_contract_and_never_stale(frozen: Path) -> None:
    """bhn-5k7: the prototype read a product.yaml without use_case as complete; record_version 3's contract
    requires the key, so product.yaml does not read and the anchor rule, whose input did not read, is silent."""
    root = frozen
    _append_late_plan(root)
    _edit_yaml(root / "design" / "product.yaml", lambda product: product.pop("use_case"))
    codes = [finding.code for finding in validate(root, legacy_record=True)]
    assert "record.schema" in codes
    assert not set(ANCHOR_CODES) & set(codes)


def test_a_freeze_without_an_anchor_gives_no_anchor_finding(frozen: Path) -> None:
    """The release refuses a freeze with no evidence_sha256; validate reads it (test_release.py:1363)."""
    root = frozen
    _edit_yaml(
        root / "design" / "product.yaml", lambda product: product["flow"]["frozen"].pop("evidence_sha256")
    )
    _append_late_plan(root)
    assert _anchor_findings(root) == []


def test_a_link_loop_the_ledger_cites_cannot_be_resolved_and_assess_does_not_crash(lamp_arm: Path) -> None:
    """Python 3.12 raises RuntimeError resolving a link loop: the path judge refuses the citation as one that
    cannot be resolved, and the assessment forms no digest over it."""
    write_case(lamp_arm, built_as=3)
    docs = lamp_arm / "design" / "docs"
    (docs / "loop-a.txt").symlink_to("loop-b.txt")
    (docs / "loop-b.txt").symlink_to("loop-a.txt")
    cited = "design/docs/loop-a.txt"
    ledger = lamp_arm / "design" / "manufacturing" / "evidence.yaml"
    _edit_yaml(
        ledger, lambda data: data["entries"][0]["artifacts"].append({"path": cited, "sha256": "0" * 64})
    )
    judge = PathJudge(lamp_arm, GitView(not_worktree=True))
    assert judge.judge(PathQuery(cited, True)) == Verdict(cited, "cannot be resolved")
    assert _acceptance(lamp_arm)["status"] == "refused"


def test_a_frozen_version_whose_snapshot_was_edited_is_reported_as_a_changed_seal(frozen: Path) -> None:
    """The seal check refuses the frozen version as changed, naming the file, never as a version that is not
    built (ADR-0026, amendment of 2026-12-16)."""
    root = frozen
    requirements = root / SEALED / "versions/v1/record/requirements.yaml"
    requirements.write_text(requirements.read_text(encoding="utf-8") + "# edited\n", encoding="utf-8")

    found = [
        f for f in validate(root, legacy_record=True) if f.code in {*ANCHOR_CODES, "version.file_changed"}
    ]

    assert [(f.code, f.path, f.severity.value) for f in found] == [
        ("version.file_changed", f"{SEALED}/versions/v1/record/requirements.yaml", "error")
    ]
    assert found[0].message.startswith("flow/frozen/evidence_sha256 cannot be checked: ")


def _manifest_as_folder(root: Path) -> None:
    """v1's manifest.json becomes a folder: the sealed folder doesn't read."""
    manifest = root / SEALED / "versions" / "v1" / "manifest.json"
    manifest.unlink()
    manifest.mkdir()


def test_an_oversized_assembly_is_unassessed_though_the_frozen_folder_does_not_read(frozen: Path) -> None:
    """FR-055: the size bound is checked before the frozen folder is read, so an oversized assembly whose folder
    read also fails (v2 is not built) is unassessed, not the not-built refusal."""
    root = frozen
    _freeze(root, _assessed_anchor(root), version="v2")
    edit_assembly(
        root,
        lambda record: record["operations"].extend(
            {
                "id": f"look{index}",
                "kind": "inspect",
                "part": "LMP-0001",
                "acceptance": {"kind": "inspected", "features": ["face"]},
            }
            for index in range(MAX_STEPS)
        ),
    )
    [finding] = _anchor_findings(root)
    assert (finding.code, finding.severity.value, finding.pointer) == (
        EVIDENCE_ANCHOR_UNASSESSED,
        "info",
        "/flow/frozen/evidence_sha256",
    )


def test_an_over_nested_assembly_is_unassessed_even_when_the_sealed_folder_is_unreadable(
    frozen: Path,
) -> None:
    """bhn-tfwoa: the nesting-depth bound (not the step count) is also checked before the sealed folder is read,
    and a folder that exists but cannot be read (an OSError, not a missing build) does not turn it into an anchor
    error about the folder."""
    root = frozen
    nest_a_deep_chain(root)
    _manifest_as_folder(root)
    [finding] = _anchor_findings(root)
    assert (finding.code, finding.severity.value, finding.pointer) == (
        EVIDENCE_ANCHOR_UNASSESSED,
        "info",
        "/flow/frozen/evidence_sha256",
    )
