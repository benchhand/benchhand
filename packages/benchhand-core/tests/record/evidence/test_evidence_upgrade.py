# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The evidence reader no longer upgrades a prototype (record_version 2) packet or snapshot in memory (owner,
2026-12-21), and the upgrade module that did stays importable and runs.

A converted project has its authored record under design/ and its prototype history under hw/, where it lies
(FR-005). A version sealed at record_version 2, whether under hw/ or under .benchhand/sealed/, is refused with a
registered code, and nothing is written back. A packet at record_version 2 that a seal carries is refused as
`packet.unupgradable`; no seal carried the prototype's packets under hw/, so the reader never credits one (audit G2,
bhn-nshgn). The last tests run `migrate.sealed`, the kept upgrade module, directly.
"""

from __future__ import annotations

import builtins
import json
import shutil
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from benchhand_core.record.errors import RecordTooLargeError
from benchhand_core.record.evidence.assess import assess
from benchhand_core.record.evidence.built import BuiltVersion, DigestRefusal, NotComputed
from benchhand_core.record.evidence.reader import (
    SnapshotUpgradeError,
    read_built_version,
    read_snapshot,
    version_digest,
)
from benchhand_core.record.evidence.source import WorkingTree
from benchhand_core.record.formats import parse_yaml
from benchhand_core.record.migrate.sealed import (
    UpgradeError,
    snapshot_is_source_form,
    upgrade_packet,
    upgrade_snapshot_document,
)
from benchhand_core.record.model import Record
from benchhand_core.record.store import load_record
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.legacy import legacy_tree
from record_support import convert
from repo_support import CHECKOUT

from ..conftest import LAMP_ARM_HW
from .conftest import build, seal, seal_check, sha256
from .digest_case import SEALED, build_version, write_case

TODAY = date(2026, 6, 1)
REPLAY_HW = CHECKOUT / "tests/fixtures/replay/hw"
FIT_LIMITS_HW = Path(__file__).resolve().parents[1] / "migrate_fixtures/fit-limits-mm/before/hw"
PACKET = "hw/checks/v1/cad"
VERSION = "hw/versions/v1"
SEALED_PACKET = f"{SEALED}/checks/v1/cad"
SEALED_VERSION = f"{SEALED}/versions/v1"


def hashes(directory: Path) -> dict[str, str]:
    """Every file below `directory` with its sha256."""
    return {
        path.relative_to(directory).as_posix(): sha256(path)
        for path in sorted(directory.rglob("*"))
        if path.is_file()
    }


def _version_sha(root: Path) -> str:
    return sha256(root / SEALED_VERSION / "manifest.json")


@pytest.fixture
def migrated_v2(tmp_path: Path) -> Path:
    """A prototype lamp-arm project with v1 built at record_version 2 (a v2 snapshot, a v2 packet, both
    sealed), converted: its live record is v3 under design/, its sealed history is under hw/ as the prototype
    wrote it."""
    source = tmp_path / "source"
    shutil.copytree(LAMP_ARM_HW, source / "hw")
    write_case(source, "hw", built_as=2)
    root = tmp_path / "migrated"
    shutil.copytree(source / "hw", root / "hw")
    convert(root / "hw", root)
    ledger = root / "design" / "manufacturing" / "evidence.yaml"  # its artifact cited where it now lies
    ledger.write_text(
        ledger.read_text(encoding="utf-8").replace("hw/docs/", "design/docs/"), encoding="utf-8"
    )
    assert hashes(root / "hw") == hashes(source / "hw"), "the conversion changed hw/"
    return root


def read(root: Path) -> tuple[Record, BuiltVersion]:
    record = load_record(root)
    return record, read_built_version(root, record, "v1", shipped_guidelines=None, legacy_record=True)


def dumped(root: Path) -> dict[str, Any]:
    record, built = read(root)
    return assess(record, built, TODAY).model_dump(mode="json", by_alias=True, exclude_none=True)


def codes(result: dict[str, Any]) -> set[str]:
    return {finding["code"] for finding in result["findings"]}


def test_a_v2_packet_under_hw_is_refused_as_no_seal_carried_it(migrated_v2: Path) -> None:
    on_disk = (migrated_v2 / PACKET / "result.json").read_bytes()
    _, built = read(migrated_v2)
    assert built.packets == ()
    assert [(finding.code, finding.path, finding.message) for finding in built.packet_findings] == [
        (
            "packet.invalid",
            f"{PACKET}/result.json",
            f"{PACKET}: the version's manifest doesn't list it as carried, so no seal carried it",
        )
    ]
    assert (migrated_v2 / PACKET / "result.json").read_bytes() == on_disk  # nothing is written back


def test_a_v3_packet_is_unchanged(migrated_v2: Path, tmp_path: Path) -> None:
    twin = rebuilt(migrated_v2, tmp_path)
    on_disk = json.loads((twin / SEALED_PACKET / "result.json").read_text(encoding="utf-8"))
    assert on_disk["record_version"] == 3
    _, built = read(twin)
    [packet] = built.packets
    assert dict(packet.data) == on_disk
    assert built.packet_findings == ()


def test_a_v3_packet_that_breaks_its_contract_stays_packet_invalid(migrated_v2: Path, tmp_path: Path) -> None:
    twin = rebuilt(migrated_v2, tmp_path)
    result_json = twin / SEALED_PACKET / "result.json"
    data = json.loads(result_json.read_text(encoding="utf-8"))
    data["producer"] = 7
    result_json.write_text(json.dumps(data, indent=1, sort_keys=True), encoding="utf-8")
    seal_check(twin / SEALED_PACKET, version_manifest_sha256=_version_sha(twin))
    _, built = read(twin)
    assert [finding.code for finding in built.packet_findings] == ["packet.invalid"]


def _snapshot(root: Path, record: Record, version: str = VERSION) -> Record:
    """The record snapshot of a version (default v1), read through the legacy tree as the reader reads it."""
    with legacy_tree(ProjectLayout(root, legacy_record=True)) as tree:
        assert tree is not None
        return read_snapshot(tree, f"{version}/record", record)


def test_a_snapshot_document_past_the_record_yaml_limit_is_refused_naming_it(
    migrated_v2: Path, tmp_path: Path
) -> None:
    """A snapshot's YAML is read bounded by `record.yaml_max_bytes`, as the record store reads (bead bhn-kbhak)."""
    twin = rebuilt(migrated_v2, tmp_path)
    interfaces = twin / SEALED_VERSION / "record/interfaces.yaml"
    text = interfaces.read_bytes()
    interfaces.write_bytes(text + b"#" + b"x" * (1_048_576 - len(text) - 1) + b"\n")
    assert interfaces.stat().st_size == 1_048_577

    with pytest.raises(RecordTooLargeError) as caught:
        read_snapshot(WorkingTree(twin), f"{SEALED_VERSION}/record", load_record(twin))

    assert caught.value.path == "interfaces.yaml"
    assert (caught.value.limit.name, caught.value.limit.value) == ("record.yaml_max_bytes", 1_048_576)


def rebuilt(migrated_v2: Path, tmp_path: Path, packet_version: int = 3) -> Path:
    """The twin: the migrated project with v1 built again under .benchhand/sealed/ from its migrated documents, its
    packet at `packet_version` and carried, so the reader credits it."""
    twin = tmp_path / f"twin-{packet_version}"
    shutil.copytree(migrated_v2, twin)
    shutil.rmtree(twin / "hw/versions")
    shutil.rmtree(twin / "hw/checks")
    build_version(twin, "design", packet_version)
    return twin


def test_a_v2_built_version_with_a_packet_under_hw_forms_no_evidence_digest(migrated_v2: Path) -> None:
    """The prototype's v2 built version holds a packet under hw/ that no seal carried, so its acceptance is refused
    and no evidence digest forms: a digest recorded for one by the prototype is not formed again (audit G2,
    bhn-nshgn; owner decision of 2026-12-16, no legacy concession)."""
    acceptance = dumped(migrated_v2)["acceptance"]
    assert acceptance == {
        "status": "refused",
        "reason": (
            f"{PACKET}/result.json: {PACKET}: the version's manifest doesn't list it as carried, so no seal "
            f"carried it; {VERSION}/record/product.yaml: {PROTOTYPE_FINDING[3]}"
        ),
    }
    assert (
        json.loads((migrated_v2 / PACKET / "result.json").read_text(encoding="utf-8"))["record_version"] == 2
    )


def test_a_consistent_packet_earns_its_obligation_status(migrated_v2: Path, tmp_path: Path) -> None:
    """The built fixture's packet is a consistent fail. With the outcome and the aggregate agreeing on a pass, the
    carried v3 packet supplies the obligation's status."""
    root = rebuilt(migrated_v2, tmp_path)
    result_json = root / SEALED_PACKET / "result.json"
    data = json.loads(result_json.read_text(encoding="utf-8"))
    assert data["record_version"] == 3
    data["outcomes"][0]["outcome"] = "pass"
    data["result"] = "pass"
    result_json.write_text(json.dumps(data, indent=1, sort_keys=True), encoding="utf-8")
    seal_check(root / SEALED_PACKET, version_manifest_sha256=_version_sha(root))
    result = dumped(root)
    assert "packet.invalid" not in codes(result)
    assert "packet.unupgradable" not in codes(result)
    [status] = [s for s in result["statuses"] if s["obligation"]["id"] == "cad.readback@LMP-0001"]
    assert status["result"] == "pass"
    assert status["sources"] == [SEALED_PACKET]


# --- A prototype version is refused, never upgraded (owner, 2026-12-21) -----------------------------------------

REPLAY_VERSIONS = ("v1", "v2")
PROTOTYPE_FINDING = (
    "evidence.prototype_sealed",
    "product.yaml",
    "/record_version",
    "the version was sealed at the prototype's record_version, and the prototype's sealed history is no longer "
    "read: record_version 2",
)


def _with_sealed_edit(root: Path, document: str, old: str, new: str) -> None:
    """Edit one document of the twin's sealed snapshot of v1 and seal the version again, as a build of that record
    would."""
    path = root / SEALED_VERSION / "record" / document
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new, 1) if old else text + new, encoding="utf-8")
    seal(root / SEALED_VERSION, version="v1")


def _twin_snapshot(twin: Path) -> Record:
    return read_snapshot(WorkingTree(twin), f"{SEALED_VERSION}/record", load_record(twin))


def _refusal(root: Path, live: Record, version: str = VERSION) -> SnapshotUpgradeError:
    with pytest.raises(SnapshotUpgradeError) as caught:
        _snapshot(root, live, version)
    return caught.value


def test_a_v2_snapshot_is_refused_as_prototype_sealed_and_its_bytes_are_untouched(migrated_v2: Path) -> None:
    on_disk = hashes(migrated_v2 / VERSION)
    assert "record_version: 2" in (migrated_v2 / VERSION / "record/product.yaml").read_text(encoding="utf-8")

    refused = _refusal(migrated_v2, load_record(migrated_v2))

    assert [(f.code, f.path, f.pointer, f.message) for f in refused.upgrade_gaps] == [PROTOTYPE_FINDING]
    assert hashes(migrated_v2 / VERSION) == on_disk


def test_a_v2_snapshot_leaves_staleness_not_computed_naming_it(migrated_v2: Path) -> None:
    _, built = read(migrated_v2)

    assert isinstance(built.staleness, NotComputed)
    assert "product.yaml" in built.staleness.reason
    assert "prototype's sealed history is no longer read" in built.staleness.reason


@pytest.mark.parametrize("version", REPLAY_VERSIONS)
def test_a_replay_snapshot_is_refused_as_prototype_sealed(
    version: str, migrated_v2: Path, tmp_path: Path
) -> None:
    """Spec 001's synthetic hybrid-replay snapshots are the prototype's (record_version 2): refused, though the
    reader once upgraded them."""
    record = tmp_path / f"hw/versions/{version}/record"
    shutil.copytree(REPLAY_HW / "versions" / version / "record", record)

    refused = _refusal(tmp_path, load_record(migrated_v2), f"hw/versions/{version}")

    assert [(f.code, f.path, f.pointer) for f in refused.upgrade_gaps] == [PROTOTYPE_FINDING[:3]]


def _prototype_snapshot_of(root: Path) -> None:
    """The sealed snapshot of v1 at record_version 2, the manifest listing its new hash and no more: a host-format
    seal with no refused packet beside it."""
    product = root / SEALED_VERSION / "record/product.yaml"
    text = product.read_text(encoding="utf-8")
    assert text.count("record_version: 3") == 1
    product.write_text(text.replace("record_version: 3", "record_version: 2"), encoding="utf-8")
    manifest = root / SEALED_VERSION / "manifest.json"
    fields = json.loads(manifest.read_text(encoding="utf-8"))
    fields["files"]["record/product.yaml"] = sha256(product)
    manifest.write_text(json.dumps(fields, indent=1, sort_keys=True), encoding="utf-8")


def test_a_v2_snapshot_under_the_sealed_root_forms_no_digest_at_either_level(lamp_arm: Path) -> None:
    """Whatever else reads, no acceptance digest forms over a snapshot sealed at the prototype's record version:
    the lower-level digest that record validation uses refuses it, and so does the assessment, which names it."""
    build(lamp_arm)
    assert version_digest(lamp_arm, load_record(lamp_arm), "v1").digest is not None  # at record_version 3
    assert dumped(lamp_arm)["acceptance"]["status"] == "formed"
    _prototype_snapshot_of(lamp_arm)

    refused = version_digest(lamp_arm, load_record(lamp_arm), "v1")

    assert (refused.digest, refused.refusal) == (None, DigestRefusal.PROTOTYPE_SEALED)
    result = dumped(lamp_arm)
    assert result["acceptance"]["status"] == "refused"
    assert "evidence_sha256" not in result["acceptance"]
    [gap] = [f for f in result["findings"] if f["code"] == "evidence.prototype_sealed"]
    assert (gap["path"], gap["pointer"]) == (f"{SEALED_VERSION}/record/product.yaml", "/record_version")
    assert "evidence.staleness_not_computed" in codes(result)


def _product_without_a_version(root: Path) -> None:
    """The sealed product.yaml of v1 without its record_version (valid YAML), the manifest listing its new hash."""
    product = root / SEALED_VERSION / "record/product.yaml"
    text = product.read_text(encoding="utf-8")
    assert text.count("record_version: 3\n") == 1
    product.write_text(text.replace("record_version: 3\n", ""), encoding="utf-8")
    manifest = root / SEALED_VERSION / "manifest.json"
    fields = json.loads(manifest.read_text(encoding="utf-8"))
    fields["files"]["record/product.yaml"] = sha256(product)
    manifest.write_text(json.dumps(fields, indent=1, sort_keys=True), encoding="utf-8")


def test_a_listed_product_with_no_record_version_forms_no_digest_at_either_level(lamp_arm: Path) -> None:
    """A hash-matching product.yaml that parses but names no record_version can't be classified, so it isn't taken
    for a non-prototype snapshot: no digest forms and the assessment names it (`evidence.snapshot_unreadable`)."""
    build(lamp_arm)
    _product_without_a_version(lamp_arm)

    refused = version_digest(lamp_arm, load_record(lamp_arm), "v1")

    assert (refused.digest, refused.refusal) == (None, DigestRefusal.UNFORMED)
    result = dumped(lamp_arm)
    assert result["acceptance"]["status"] == "refused"
    assert "evidence_sha256" not in result["acceptance"]
    [gap] = [f for f in result["findings"] if f["code"] == "evidence.snapshot_unreadable"]
    assert gap["path"] == f"{SEALED_VERSION}/record/product.yaml"


def _padded_product_of(root: Path, *, record_version: int, comment_bytes: int) -> None:
    """The sealed product.yaml of v1 at `record_version`, padded with YAML comments to past `comment_bytes`, the
    manifest listing its new hash."""
    product = root / SEALED_VERSION / "record/product.yaml"
    text = product.read_text(encoding="utf-8").replace(
        "record_version: 3", f"record_version: {record_version}"
    )
    product.write_text(text + "# pad\n" * (comment_bytes // 6 + 1), encoding="utf-8")
    manifest = root / SEALED_VERSION / "manifest.json"
    fields = json.loads(manifest.read_text(encoding="utf-8"))
    fields["files"]["record/product.yaml"] = sha256(product)
    manifest.write_text(json.dumps(fields, indent=1, sort_keys=True), encoding="utf-8")


def test_a_v2_product_past_the_record_limit_is_still_refused_as_prototype_sealed(lamp_arm: Path) -> None:
    """A sealed product.yaml between the 1 MiB record limit and the 4 MiB text cap still names its version, so the
    prototype snapshot blocks both digests."""
    build(lamp_arm)
    _padded_product_of(lamp_arm, record_version=2, comment_bytes=2 * 1024 * 1024)

    refused = version_digest(lamp_arm, load_record(lamp_arm), "v1")

    assert (refused.digest, refused.refusal) == (None, DigestRefusal.PROTOTYPE_SEALED)
    result = dumped(lamp_arm)
    assert result["acceptance"]["status"] == "refused"
    assert "evidence.prototype_sealed" in codes(result)


def test_a_listed_product_past_the_text_cap_forms_no_digest_at_either_level(lamp_arm: Path) -> None:
    """A listed product.yaml past the 4 MiB text cap can't be classified: no acceptance digest forms at either
    level, and the assessment names it (`evidence.snapshot_unreadable`)."""
    build(lamp_arm)
    _padded_product_of(lamp_arm, record_version=2, comment_bytes=5 * 1024 * 1024)

    refused = version_digest(lamp_arm, load_record(lamp_arm), "v1")

    assert (refused.digest, refused.refusal) == (None, DigestRefusal.UNFORMED)
    result = dumped(lamp_arm)
    assert result["acceptance"]["status"] == "refused"
    assert "evidence_sha256" not in result["acceptance"]
    [gap] = [f for f in result["findings"] if f["code"] == "evidence.snapshot_unreadable"]
    assert gap["path"] == f"{SEALED_VERSION}/record/product.yaml"


def test_a_carried_v2_packet_is_refused_as_packet_unupgradable(migrated_v2: Path, tmp_path: Path) -> None:
    root = rebuilt(migrated_v2, tmp_path, 2)
    on_disk = (root / SEALED_PACKET / "result.json").read_bytes()
    assert json.loads(on_disk)["record_version"] == 2

    _, built = read(root)

    assert built.packets == ()
    assert [(f.code, f.path, f.message) for f in built.packet_findings] == [
        (
            "packet.unupgradable",
            f"{SEALED_PACKET}/result.json",
            f"{SEALED_PACKET}: result.json is record_version 2, the prototype's, which is no longer upgraded in memory",
        )
    ]
    assert SEALED_PACKET in built.bound_bundles  # sealed and bound, so the inventory holds it
    assert (root / SEALED_PACKET / "result.json").read_bytes() == on_disk  # nothing is written back


def test_the_complete_sealed_snapshot_reads_as_sealed_not_as_the_live_record(
    migrated_v2: Path, tmp_path: Path
) -> None:
    """A complete sealed snapshot (v1 built again in record version 3) reads document by document as it was
    sealed and not as the live record is: a sealed tolerance the live record no longer has comes back, and the read
    leaves every byte of the snapshot as it was."""
    twin = rebuilt(migrated_v2, tmp_path)
    _with_sealed_edit(
        twin, "product.yaml", 'general_tolerance: "ISO 2768-m"', 'general_tolerance: "ISO 2768-f"'
    )
    live = load_record(twin)
    before = hashes(twin / SEALED_VERSION)
    snapshot = _twin_snapshot(twin)
    assert hashes(twin / SEALED_VERSION) == before
    assert live.product.general_tolerance == "ISO 2768-m"
    assert snapshot.product.general_tolerance == "ISO 2768-f"
    assert snapshot.product.record_version == 3
    assert sorted(snapshot.parts) == V1_PARTS


def test_a_sealed_assembly_with_a_place_step_and_no_retained_by_reads(
    migrated_v2: Path, tmp_path: Path
) -> None:
    """The schema never requires retained_by, so the place step of a complete sealed snapshot without one reads
    whole, through the snapshot reader, and comes back as the sealed step."""
    twin = rebuilt(migrated_v2, tmp_path)
    place = (
        "  - id: place_cover\n    kind: place\n    part: LMP-0001\n    into: LMP-0002\n"
        "    direction: [0, 0, -1]\n    acceptance: {kind: seated, features: [underside, floor]}\n"
    )
    _with_sealed_edit(twin, "assembly.yaml", "", place)
    assert "retained_by" not in (twin / SEALED_VERSION / "record/assembly.yaml").read_text(encoding="utf-8")
    operations = _dump(_twin_snapshot(twin).assembly)["operations"]
    assert operations[-1] == {
        "id": "place_cover",
        "kind": "place",
        "part": "LMP-0001",
        "into": "LMP-0002",
        "direction": [0.0, 0.0, -1.0],
        "acceptance": {"kind": "seated", "features": ["underside", "floor"]},
    }
    assert [step["id"] for step in operations].count("place_cover") == 1


def _dump(document: Any) -> dict[str, Any]:
    result: dict[str, Any] = document.model_dump(mode="json", exclude_none=True)
    return result


V1_PARTS = [f"LMP-{number:04d}" for number in range(1, 12)]


# --- The kept upgrade module (`migrate.sealed`), unreferenced from the shipped path ------------------------------


def test_the_kept_module_still_tells_a_prototype_snapshot_and_packet_and_upgrades_the_packet() -> None:
    product = (REPLAY_HW / "versions/v2/record/product.yaml").read_text(encoding="utf-8")
    assert snapshot_is_source_form(product) is True
    assert snapshot_is_source_form(product.replace("record_version: 2", "record_version: 3")) is False
    assert upgrade_packet({"record_version": 2, "result": "pass"}) == {"record_version": 3, "result": "pass"}
    assert upgrade_packet({"record_version": 3}) == {"record_version": 3}


def test_the_upgrade_opens_no_path_however_the_text_names_one(monkeypatch: pytest.MonkeyPatch) -> None:
    """The upgrade works on text it is given: text naming ../outside.yaml and an absolute path comes back
    upgraded while every way of opening a file raises. Out-of-root and symlink refusal is spec 003's path
    control (bhn-kumu), not this reader's."""
    product = (REPLAY_HW / "versions/v2/record/product.yaml").read_text(encoding="utf-8")
    text = f"{product}x_includes:\n  - ../outside.yaml\n  - /etc/passwd\n"
    assert "../outside.yaml" in text

    def refuse(*args: object, **kwargs: object) -> None:
        raise AssertionError(f"the upgrade opened a path: {args!r}")

    with monkeypatch.context() as patched:
        patched.setattr(builtins, "open", refuse)
        patched.setattr(Path, "open", refuse)
        patched.setattr(Path, "read_text", refuse)
        upgraded = upgrade_snapshot_document("product.yaml", text)
    assert "record_version: 3" in upgraded
    assert "../outside.yaml" in upgraded


def test_a_sealed_fits_limits_mm_is_read_in_its_note_as_the_hand_edit_writes_it() -> None:
    """The test project's fit shape (px53.3 G3): sealed history can't be given the hand edit, so the read makes it."""
    text = (FIT_LIMITS_HW / "interfaces.yaml").read_text(encoding="utf-8")
    interfaces = parse_yaml(upgrade_snapshot_document("interfaces.yaml", text))["interfaces"]

    limits = [entry.get("limits") for entry in interfaces]

    assert limits[0]["running_fit"] == {
        "fit": "pin journal in the bushing bore",
        "hole": {"PN": "LMP-0008", "feature": "bore"},
        "shaft": {"PN": "LMP-0005", "feature": "journal"},
        "note": "limits_mm hole 5.05/5.15, shaft 4.97/4.99 (DR-004)",
    }
    assert limits[1]["locating_fit"] == {
        "fit": "locating",
        "pair": ["LMP-0003", "LMP-0006"],
        "note": "limits_mm hole 5.0/5.012, shaft 4.978/4.99 (DR-003)",
    }
    assert limits[2] is None
    assert interfaces[2]["description"] == "limits_mm stays in this text"
    assert "limits_mm" in text  # the bytes read are left as they are


def test_a_sealed_limits_mm_its_note_cant_carry_stays_an_upgrade_gap() -> None:
    text = (FIT_LIMITS_HW / "interfaces.yaml").read_text(encoding="utf-8")
    text = text.replace("decision: DR-004}", "decision: DR-004, gauge: go-no-go}", 1)

    with pytest.raises(UpgradeError) as refused:
        upgrade_snapshot_document("interfaces.yaml", text)

    assert [(gap.code, gap.path, gap.pointer) for gap in refused.value.gaps] == [
        ("migrate.fit_limits_mm", "hw/interfaces.yaml", "/interfaces/0/limits/running_fit/limits_mm")
    ]


def test_a_sealed_extension_field_that_holds_limits_mm_is_read_as_it_is() -> None:
    """An extension field of limits is no fit (contracts/record/interfaces.tsp): it keeps its limits_mm, and no note
    is made from it."""
    text = (FIT_LIMITS_HW / "interfaces.yaml").read_text(encoding="utf-8")
    fit = "      running_fit:\n"
    text = text.replace(fit, f"      inspection: {{limits_mm: {{hole: [5.05, 5.15]}}}}\n{fit}", 1)

    interfaces = parse_yaml(upgrade_snapshot_document("interfaces.yaml", text))["interfaces"]

    assert interfaces[0]["limits"]["inspection"] == {"limits_mm": {"hole": [5.05, 5.15]}}
    assert (
        interfaces[0]["limits"]["running_fit"]["note"] == "limits_mm hole 5.05/5.15, shaft 4.97/4.99 (DR-004)"
    )


def test_a_sealed_extension_field_that_aliases_a_fit_keeps_what_it_held() -> None:
    """A YAML alias makes the extension field and the fit one mapping: the fit is read with its note, and the
    extension keeps its limits_mm and gets no note it never held."""
    text = (FIT_LIMITS_HW / "interfaces.yaml").read_text(encoding="utf-8")
    fit = "      running_fit:\n"
    assert text.count(fit) == 1
    text = text.replace(fit, "      running_fit: &fit\n", 1)
    text = text.replace("  - id: IF-002\n", "      inspection: *fit\n  - id: IF-002\n", 1)

    limits = parse_yaml(upgrade_snapshot_document("interfaces.yaml", text))["interfaces"][0]["limits"]

    assert limits["inspection"] == {
        "fit": "pin journal in the bushing bore",
        "limits_mm": {"hole": [5.05, 5.15], "shaft": [4.97, 4.99], "decision": "DR-004"},
        "hole": {"PN": "LMP-0008", "feature": "bore"},
        "shaft": {"PN": "LMP-0005", "feature": "journal"},
    }
    assert limits["running_fit"] == {
        "fit": "pin journal in the bushing bore",
        "hole": {"PN": "LMP-0008", "feature": "bore"},
        "shaft": {"PN": "LMP-0005", "feature": "journal"},
        "note": "limits_mm hole 5.05/5.15, shaft 4.97/4.99 (DR-004)",
    }
