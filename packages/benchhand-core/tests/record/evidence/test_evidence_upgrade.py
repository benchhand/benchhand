# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The evidence reader upgrades a prototype (record_version 2) packet and snapshot of a built version in memory.

A converted project has its authored record under design/ and its prototype history under hw/, where it lies
(FR-005): a future migrate apply copies the authored files and leaves hw/ untouched
(docs/contract/record-migration.md), so the project keeps its built versions at record_version 2. The reader
checks the seal on the bytes on disk, then upgrades what it reads with migrate's own rules, never writes, and
the digests keep covering the bytes on disk. No seal carried the prototype's packets under hw/, so the reader never
credits one (audit G2, bhn-nshgn): a packet's upgrade is read off a version sealed under .benchhand/sealed/ that
carries a record_version 2 packet.
"""

from __future__ import annotations

import builtins
import hashlib
import json
import re
import shutil
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from benchhand_core.record.errors import RecordTooLargeError
from benchhand_core.record.evidence import fingerprints as fp
from benchhand_core.record.evidence.assess import assess
from benchhand_core.record.evidence.built import BuiltVersion, ChangedSinceBuild, NotComputed
from benchhand_core.record.evidence.reader import read_built_version, read_snapshot
from benchhand_core.record.evidence.source import WorkingTree
from benchhand_core.record.evidence.view import view
from benchhand_core.record.formats import parse_yaml
from benchhand_core.record.migrate.sealed import UpgradeError, upgrade_snapshot_document
from benchhand_core.record.model import Record
from benchhand_core.record.rules.assembly import inventory
from benchhand_core.record.store import load_record
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.legacy import legacy_tree
from record_support import convert

from ..conftest import LAMP_ARM_HW
from .conftest import seal, seal_check, sha256
from .digest_case import SEALED, build_version, write_case

TODAY = date(2026, 6, 1)
REPLAY_HW = Path(__file__).resolve().parents[5] / "tests/fixtures/replay/hw"
FIT_LIMITS_HW = Path(__file__).resolve().parents[1] / "migrate_fixtures/fit-limits-mm/before/hw"
PACKET = "hw/checks/v1/cad"
VERSION = "hw/versions/v1"
SEALED_PACKET = f"{SEALED}/checks/v1/cad"
SEALED_VERSION = f"{SEALED}/versions/v1"

# The acceptance inventory of `migrated_v2` rebuilt with its record_version 2 packet carried (`rebuilt` at 2),
# listed by hand without the production helpers: by the inventory's definition (digest.py, evidence.py:1283-1317)
# read off the fixture, the ledger files that exist, the ledger entry's artifact, bundle manifest and source and
# criterion-source artifacts, the version's carried packet manifest, every file under design/manufacturing/sources/
# and each part's specification artifact. Authored files are under design/, the bench capture under hw/ and the
# carried packet under .benchhand/sealed/ (bhn-nshgn, review r1 P2). The prototype's hw/ packet manifest is no
# entry: no seal carried it.
V2_CARRIED_INVENTORY = [
    ".benchhand/sealed/checks/v1/cad/manifest.json",
    "design/docs/readback.txt",
    "design/manufacturing/evidence.yaml",
    "design/manufacturing/sources/curves/creep.csv",
    "design/manufacturing/sources/datasheet.txt",
    "design/parts/LMP-0001/sources/coupon.txt",
    "design/parts/LMP-0010/sources/lampholder-insert-requirement.md",
    "design/verification.csv",
    "hw/captures/v1/bench/manifest.json",
]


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


def test_a_v2_packet_upgrades_in_memory_and_counts(migrated_v2: Path, tmp_path: Path) -> None:
    root = rebuilt(migrated_v2, tmp_path, 2)
    on_disk = (root / SEALED_PACKET / "result.json").read_bytes()
    assert json.loads(on_disk)["record_version"] == 2
    _, built = read(root)
    assert built.packet_findings == ()
    [packet] = built.packets
    assert packet.data["record_version"] == 3
    assert packet.bundle == SEALED_PACKET
    assert (root / SEALED_PACKET / "result.json").read_bytes() == on_disk  # nothing is written back


def test_a_v2_snapshot_upgrades_in_memory_and_staleness_is_computed(migrated_v2: Path) -> None:
    on_disk = hashes(migrated_v2 / VERSION)
    _, built = read(migrated_v2)
    assert built.staleness == ChangedSinceBuild({})
    assert "record_version: 2" in (migrated_v2 / VERSION / "record/product.yaml").read_text(encoding="utf-8")
    assert hashes(migrated_v2 / VERSION) == on_disk


def test_a_v2_snapshot_that_cannot_be_upgraded_leaves_staleness_not_computed(migrated_v2: Path) -> None:
    """hole_d beside hole_diameter_mm is a conflict the heat-set-keys rule refuses (migrate.key_conflict)."""
    interfaces = migrated_v2 / VERSION / "record/interfaces.yaml"
    text = interfaces.read_text(encoding="utf-8")
    assert "hole_d:" in text
    interfaces.write_text(text.replace("hole_d:", "hole_diameter_mm: 1\n      hole_d:", 1), encoding="utf-8")
    seal(migrated_v2 / VERSION, version="v1")
    _, built = read(migrated_v2)
    assert isinstance(built.staleness, NotComputed)
    assert "interfaces.yaml" in built.staleness.reason


def test_a_v2_snapshot_with_a_bare_carriage_return_after_record_version_leaves_staleness_not_computed(
    migrated_v2: Path,
) -> None:
    """The record-version rule has an edit to make, and an edit of a text with a bare \\r line break is refused
    (fail-closed): the sealed bytes are not changed, and staleness is not computed."""
    product = migrated_v2 / VERSION / "record/product.yaml"
    text = product.read_bytes()
    assert b"record_version: 2\n" in text
    product.write_bytes(text.replace(b"record_version: 2\n", b"record_version: 2\r", 1))
    seal(migrated_v2 / VERSION, version="v1")
    _, built = read(migrated_v2)
    assert isinstance(built.staleness, NotComputed)
    assert "product.yaml" in built.staleness.reason
    assert "bare carriage return" in built.staleness.reason


def test_a_v2_packet_that_cannot_be_upgraded_is_a_finding_and_counts_as_nothing(
    migrated_v2: Path, tmp_path: Path
) -> None:
    root = rebuilt(migrated_v2, tmp_path, 2)
    result_json = root / SEALED_PACKET / "result.json"
    data = json.loads(result_json.read_text(encoding="utf-8"))
    data["producer"] = 7  # a v2 form that breaks the v3 contract, which upgrading cannot repair
    result_json.write_text(json.dumps(data, indent=1, sort_keys=True), encoding="utf-8")
    seal_check(root / SEALED_PACKET, version_manifest_sha256=_version_sha(root))
    _, built = read(root)
    assert built.packets == ()
    [finding] = built.packet_findings
    assert finding.code == "packet.unupgradable"
    assert finding.path == f"{SEALED_PACKET}/result.json"
    assert "record_version 2" in finding.message
    assert "/producer" in finding.message
    assert SEALED_PACKET in built.bound_bundles  # sealed and bound, so the inventory holds it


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


def test_a_snapshot_document_past_the_record_yaml_limit_is_refused_naming_it(migrated_v2: Path) -> None:
    """A snapshot's YAML is read bounded by `record.yaml_max_bytes`, as the record store reads (bead bhn-kbhak)."""
    interfaces = migrated_v2 / VERSION / "record/interfaces.yaml"
    text = interfaces.read_bytes()
    interfaces.write_bytes(text + b"#" + b"x" * (1_048_576 - len(text) - 1) + b"\n")
    assert interfaces.stat().st_size == 1_048_577

    with pytest.raises(RecordTooLargeError) as caught:
        _snapshot(migrated_v2, load_record(migrated_v2))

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


def test_a_v2_built_version_and_its_v3_twin_agree(migrated_v2: Path, tmp_path: Path) -> None:
    """Everything the upgrade feeds agrees with a version built in v3 forms from the same record: the built
    snapshot's fingerprints, staleness and the expected digest, and, for a carried packet at record_version 2 and
    its v3 twin, the packet's data, the statuses and the findings. The inventory agrees on every key but the
    packet's manifest, which states the sealed bytes and so differs."""
    twin = rebuilt(migrated_v2, tmp_path)
    v2_packet = rebuilt(migrated_v2, tmp_path, 2)
    record, built = read(migrated_v2)
    twin_record, twin_built = read(twin)
    assert [dict(p.data) for p in read(v2_packet)[1].packets] == [dict(p.data) for p in twin_built.packets]
    assert built.staleness == twin_built.staleness == ChangedSinceBuild({})
    snapshot = _snapshot(migrated_v2, record)
    twin_snapshot = read_snapshot(WorkingTree(twin), f"{SEALED_VERSION}/record", twin_record)
    placed = inventory(snapshot.assembly, snapshot.parts)[0]
    twin_placed = inventory(twin_snapshot.assembly, twin_snapshot.parts)[0]
    assert fp.subject_fingerprints(view(snapshot), placed, built.current_geometry) == fp.subject_fingerprints(
        view(twin_snapshot), twin_placed, twin_built.current_geometry
    )
    result, twin_result = dumped(v2_packet), dumped(twin)
    assert dumped(migrated_v2)["expected_sha256"] == twin_result["expected_sha256"]
    assert result["expected_sha256"] == twin_result["expected_sha256"]
    manifest = f"{SEALED_PACKET}/manifest.json"
    ours, theirs = result["acceptance"]["inventory"], twin_result["acceptance"]["inventory"]
    assert ours[manifest] != theirs[manifest]
    assert {k: v for k, v in ours.items() if k != manifest} == {
        k: v for k, v in theirs.items() if k != manifest
    }
    assert result["statuses"] == twin_result["statuses"]
    assert codes(result) == codes(twin_result)


def test_a_v2_built_version_with_a_packet_under_hw_forms_no_evidence_digest(migrated_v2: Path) -> None:
    """The prototype's v2 built version holds a packet under hw/ that no seal carried, so its acceptance is refused
    and no evidence digest forms: a digest recorded for one by the prototype is not formed again (audit G2,
    bhn-nshgn; owner decision of 2026-12-16, no legacy concession)."""
    acceptance = dumped(migrated_v2)["acceptance"]
    assert acceptance == {
        "status": "refused",
        "reason": (
            f"{PACKET}/result.json: {PACKET}: the version's manifest doesn't list it as carried, so no seal "
            "carried it"
        ),
    }
    assert (
        json.loads((migrated_v2 / PACKET / "result.json").read_text(encoding="utf-8"))["record_version"] == 2
    )


def test_a_carried_v2_packets_evidence_digest_is_the_one_of_its_bytes(
    migrated_v2: Path, tmp_path: Path
) -> None:
    """The inventory and digest of a version carrying a record_version 2 packet, against an oracle the production
    code doesn't form: the hand-listed inventory, each file hashed with hashlib, and the digest computed here as the
    sha256 of the canonical JSON {"schema": "cad-acceptance-inventory/1", "files": sorted [path, sha256] pairs}
    (evidence.py:1320). A dropped or added entry, or a digest of upgraded forms instead of the bytes on disk,
    fails."""
    root = rebuilt(migrated_v2, tmp_path, 2)
    assert (
        json.loads((root / SEALED_PACKET / "result.json").read_text(encoding="utf-8"))["record_version"] == 2
    )
    files = {path: hashlib.sha256((root / path).read_bytes()).hexdigest() for path in V2_CARRIED_INVENTORY}
    framed = {
        "schema": "cad-acceptance-inventory/1",
        "files": sorted([path, sha] for path, sha in files.items()),
    }
    canonical = json.dumps(framed, sort_keys=True, separators=(",", ":"), ensure_ascii=False)

    acceptance = dumped(root)["acceptance"]

    assert acceptance["inventory"] == files
    assert acceptance["evidence_sha256"] == hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@pytest.mark.parametrize("form", [2, 3])
def test_a_consistent_packet_earns_its_obligation_status_in_both_forms(
    form: int, migrated_v2: Path, tmp_path: Path
) -> None:
    """The pinned fixture's packet contradicts itself (a fail outcome under a pass result), so assessment
    refuses it in both forms. With the outcome and the aggregate agreeing, the carried v2 packet, upgraded in
    memory, and its v3 twin each supply the obligation's status."""
    root = rebuilt(migrated_v2, tmp_path, form)
    result_json = root / SEALED_PACKET / "result.json"
    data = json.loads(result_json.read_text(encoding="utf-8"))
    assert data["record_version"] == form
    data["outcomes"][0]["outcome"] = "pass"
    result_json.write_text(json.dumps(data, indent=1, sort_keys=True), encoding="utf-8")
    seal_check(root / SEALED_PACKET, version_manifest_sha256=_version_sha(root))
    result = dumped(root)
    assert "packet.invalid" not in codes(result)
    assert "packet.unupgradable" not in codes(result)
    [status] = [s for s in result["statuses"] if s["obligation"]["id"] == "cad.readback@LMP-0001"]
    assert status["result"] == "pass"
    assert status["sources"] == [SEALED_PACKET]


# --- Sealed history reads unchanged after the 006 contract bumps (006 FR-033, FR-019) -------------------------

REPLAY_VERSIONS = ("v1", "v2")
# sha256 of every file of each replay snapshot's record/, read off the fixture with `shasum -a 256` (literals,
# not computed by the code under test): no read may change one.
REPLAY_SHA256 = {
    "v1": {
        "assembly.yaml": "9b87bd59aa391ba64550bac9afcee77c58d3daa7f10f887cfd5fbf728dfadb8e",
        "interfaces.yaml": "cca7d81a16af2db16193b0480cbd7b11431416b9367ff92c0c2aee2e9dd9d2ee",
        "manufacturing/selection.yaml": "c5108e0278bac4ffacbda6d49b2c299a06f087b98c6514abd88da6582149f3d4",
        "product.yaml": "cf20e1943c5b2210c0ea7b143e258ec16898f2ff2764dcf7777cf51396722435",
        "requirements.yaml": "735d565f259b3a2b39e63b180112132b44672b986968af9f9272bde0b2e374c8",
    },
    "v2": {
        "assembly.yaml": "9b87bd59aa391ba64550bac9afcee77c58d3daa7f10f887cfd5fbf728dfadb8e",
        "interfaces.yaml": "cca7d81a16af2db16193b0480cbd7b11431416b9367ff92c0c2aee2e9dd9d2ee",
        "manufacturing/selection.yaml": "c5108e0278bac4ffacbda6d49b2c299a06f087b98c6514abd88da6582149f3d4",
        "product.yaml": "29334450cb637cc9d65949e16f8cf9440ceaafc1e2a3c329a10604c5b6b69488",
        "requirements.yaml": "735d565f259b3a2b39e63b180112132b44672b986968af9f9272bde0b2e374c8",
    },
}
REPLAY_STAGE = {"v1": "layout", "v2": "reconcile"}
# What spec 001's synthetic hybrid-replay snapshot lacks of a complete record (the contracts require it), added
# to a temporary copy. Its assembly keeps every key it has, and gains only the keys the contract requires.
REPLAY_ASSEMBLY_ADDED = (
    "    direction: [0, 0, -1]\n"
    "    acceptance: {kind: seated, features: [underside, floor]}\n"
    "subassemblies:\n"
    "  - id: main\n"
    "    title: Main\n"
    "    occurrences: ['@body', '@base']\n"
    "joints: []\n"
)
V1_PARTS = [f"LMP-{number:04d}" for number in range(1, 12)]


def _lamp_arm_product_additions() -> str:
    """What the reference lamp-arm product.yaml has that the replay product.yaml lacks: units, regime, general
    tolerance and the whole use case (a block that runs to the end of that file)."""
    lines = (LAMP_ARM_HW / "product.yaml").read_text(encoding="utf-8").splitlines(keepends=True)
    assert lines[1].startswith("units:")
    assert lines[3].startswith("general_tolerance:")
    return "".join(lines[1:4]) + "".join(lines[lines.index("use_case:\n") :])


def _replay_project(tmp_path: Path, version: str) -> Path:
    """A project root whose hw/versions/<version>/record/ is a copy of the replay snapshot with the documents a
    complete record needs and the fixture lacks added: product.yaml's units, regime, tolerance and use case, the
    requirements' rationale and source, the interfaces' contract form, the assembly's place step direction and
    acceptance with its subassemblies and joints, and a manufacturing selection that is not assessed."""
    root = tmp_path / f"replay-{version}"
    record = root / f"hw/versions/{version}/record"
    shutil.copytree(REPLAY_HW / "versions" / version / "record", record)
    product = record / "product.yaml"
    product.write_text(product.read_text(encoding="utf-8") + _lamp_arm_product_additions(), encoding="utf-8")
    requirements = record / "requirements.yaml"
    requirements.write_text(
        requirements.read_text(encoding="utf-8").replace(
            "    priority: must\n",
            "    priority: must\n    rationale: Replay rationale.\n    source: replay\n",
        ),
        encoding="utf-8",
    )
    interfaces = record / "interfaces.yaml"
    interfaces.write_text(
        re.sub(r"    functional: .*\n", "", interfaces.read_text(encoding="utf-8")).replace(
            "type: mechanical", "type: mounting"
        ),
        encoding="utf-8",
    )
    assembly = record / "assembly.yaml"
    assembly.write_bytes(assembly.read_bytes() + REPLAY_ASSEMBLY_ADDED.encode("utf-8"))
    (record / "manufacturing/selection.yaml").write_text(
        "status: not_assessed\ncandidates: []\n", encoding="utf-8"
    )
    return root


def _dump(document: Any) -> dict[str, Any]:
    result: dict[str, Any] = document.model_dump(mode="json", exclude_none=True)
    return result


def _with_sealed_edit(root: Path, document: str, old: str, new: str) -> None:
    """Edit one document of v1's sealed snapshot and seal the version again, as a build of that record would."""
    path = root / VERSION / "record" / document
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new, 1) if old else text + new, encoding="utf-8")
    seal(root / VERSION, version="v1")


def test_the_complete_sealed_snapshot_reads_as_sealed_not_as_the_live_record(migrated_v2: Path) -> None:
    """A complete sealed snapshot (the migrated v2 build) reads document by document, upgraded, after the
    record/part, record/assembly and record/common contract bumps (FR-033), as it was sealed and not as the
    live record is: a sealed tolerance the live record no longer has comes back, so reading the live record
    instead would fail, and the read leaves every byte of the snapshot as it was."""
    _with_sealed_edit(
        migrated_v2, "product.yaml", 'general_tolerance: "ISO 2768-m"', 'general_tolerance: "ISO 2768-f"'
    )
    on_disk = (migrated_v2 / VERSION / "record/product.yaml").read_text(encoding="utf-8")
    assert "record_version: 2" in on_disk
    live = load_record(migrated_v2)
    before = hashes(migrated_v2 / VERSION)
    snapshot = _snapshot(migrated_v2, live)
    assert hashes(migrated_v2 / VERSION) == before
    assert live.product.general_tolerance == "ISO 2768-m"
    assert snapshot.product.general_tolerance == "ISO 2768-f"
    assert snapshot.product.record_version == 3  # upgraded in memory, still 2 on disk
    assert sorted(snapshot.parts) == V1_PARTS
    assert _dump(snapshot.assembly)["operations"][0]["id"] == "heat_set_base_bushing"
    first_heat_set = _dump(snapshot.interfaces)["interfaces"][0]["limits"]["heat_set"][0]
    assert first_heat_set["hole_diameter_mm"] == 7.77  # `hole_d` in the sealed bytes (heat-set keys rule)
    assert "hole_d" not in first_heat_set


def test_a_sealed_assembly_with_a_place_step_and_no_retained_by_reads(migrated_v2: Path) -> None:
    """The schema never requires retained_by, so the place step of a complete sealed snapshot without one reads
    whole, through the snapshot reader, and comes back as the sealed step."""
    place = (
        "  - id: place_cover\n    kind: place\n    part: LMP-0001\n    into: LMP-0002\n"
        "    direction: [0, 0, -1]\n    acceptance: {kind: seated, features: [underside, floor]}\n"
    )
    _with_sealed_edit(migrated_v2, "assembly.yaml", "", place)
    sealed_text = (migrated_v2 / VERSION / "record/assembly.yaml").read_text(encoding="utf-8")
    assert "kind: place" in sealed_text
    assert "retained_by" not in sealed_text
    before = hashes(migrated_v2 / VERSION)
    snapshot = _snapshot(migrated_v2, load_record(migrated_v2))
    assert hashes(migrated_v2 / VERSION) == before
    operations = _dump(snapshot.assembly)["operations"]
    assert operations[-1] == {
        "id": "place_cover",
        "kind": "place",
        "part": "LMP-0001",
        "into": "LMP-0002",
        "direction": [0.0, 0.0, -1.0],
        "acceptance": {"kind": "seated", "features": ["underside", "floor"]},
    }
    assert [step["id"] for step in operations].count("place_cover") == 1


@pytest.mark.parametrize("version", REPLAY_VERSIONS)
def test_a_replay_snapshot_reads_through_the_reader_and_its_bytes_are_untouched(
    version: str, migrated_v2: Path, tmp_path: Path
) -> None:
    """Spec 001's synthetic hybrid-replay snapshots (record_version 2) are not complete records: the product
    lacks units, the requirements a rationale, and so on. With those added to a temporary copy, each reads
    through the snapshot reader, upgraded in memory, and its legacy assembly comes back as the fixture has it.
    Neither the fixture nor the copy changes by a byte."""
    fixture = REPLAY_HW / "versions" / version / "record"
    assert hashes(fixture) == REPLAY_SHA256[version]
    root = _replay_project(tmp_path, version)
    record = root / f"hw/versions/{version}/record"
    assert (record / "assembly.yaml").read_bytes().startswith((fixture / "assembly.yaml").read_bytes())
    assert "record_version: 2" in (record / "product.yaml").read_text(encoding="utf-8")
    copied = hashes(record)
    snapshot = _snapshot(root, load_record(migrated_v2), f"hw/versions/{version}")
    assert hashes(fixture) == REPLAY_SHA256[version]
    assert hashes(record) == copied
    assert snapshot.product.id == "synthetic-replay"
    assert snapshot.product.record_version == 3
    assert snapshot.product.flow.stage == REPLAY_STAGE[version]
    assembly = _dump(snapshot.assembly)
    assert assembly["operations"] == [
        {
            "id": "op-1",
            "kind": "place",
            "part": "@body",
            "into": "@base",
            "direction": [0.0, 0.0, -1.0],
            "acceptance": {"kind": "seated", "features": ["underside", "floor"]},
        }
    ]
    assert [(o["id"], o["pn"]) for o in assembly["occurrences"]] == [
        ("body", "SYN-0001"),
        ("base", "SYN-0002"),
    ]
    assert [r["id"] for r in _dump(snapshot.requirements)["requirements"]] == ["REQ-001", "REQ-002"]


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
