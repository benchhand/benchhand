# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The acceptance digest pinned to the prototype's (evidence.py:1320 acceptance_digest and :306
expected_digest at release.toml reference_commit 412b5d9). The golden values are the prototype functions'
output on these inputs."""

from __future__ import annotations

import hashlib
import json
from datetime import date
from pathlib import Path

import pytest
import yaml
from benchhand_core.record.evidence.assess import assess
from benchhand_core.record.evidence.built import DigestRefusal, VersionDigest
from benchhand_core.record.evidence.digest import acceptance_digest, acceptance_inventory, expected_digest
from benchhand_core.record.evidence.fingerprints import digest, with_cited_files
from benchhand_core.record.evidence.guidelines import with_guideline_digests
from benchhand_core.record.evidence.paths import BUNDLE_KINDS
from benchhand_core.record.evidence.reader import (
    read_built_version,
    read_legacy_built_version,
    version_digest,
)
from benchhand_core.record.evidence.view import view
from benchhand_core.record.store import load_record, read_record

from ..conftest import LAMP_ARM_HW, migrated
from .conftest import sha256, write_yaml
from .digest_case import SEALED, write_case

# Files the v3 inventory holds beyond the prototype's, each with its reason.
LEDGER = "design/manufacturing/evidence.yaml"
EXTRAS = {
    # part.yaml procurement.specification.artifact: the prototype reads the specification as a fact and
    # never collects its artifact (manufacturing_intent.py:1839), so its bytes fall outside its digest
    "design/parts/LMP-0010/sources/lampholder-insert-requirement.md": (
        "c113b676a25cda537635651373807ca2bc142acc76625e07945a4c08183e008d"
    ),
}


def placed(inventory: dict[str, str]) -> dict[str, str]:
    """The prototype's inventory with each key where v3 finds the file: an authored file under design/, and
    sealed history under hw/, where it lies. The bytes, and so the hashes, are the same."""
    return {
        key if key.split("/")[1] in BUNDLE_KINDS else f"design/{key.removeprefix('hw/')}": sha
        for key, sha in inventory.items()
    }


INVENTORY = {
    "hw/verification.csv": "a" * 64,
    "hw/manufacturing/evidence.yaml": "b" * 64,
    "hw/manufacturing/sources/datasheet \u00e9.pdf": "c" * 64,
    "hw/checks/v1/cad/manifest.json": "d" * 64,
}


def test_acceptance_digest_matches_the_prototype() -> None:
    assert acceptance_digest(INVENTORY) == "4303385450ac7a64c6e8ebb3201881e3ee2ba7d1d873cb401a7d66313d472e9c"


def test_acceptance_digest_ignores_inventory_order() -> None:
    assert acceptance_digest(dict(reversed(INVENTORY.items()))) == acceptance_digest(INVENTORY)


def test_expected_digest_of_no_obligations_matches_the_prototype() -> None:
    assert expected_digest([]) == "4f53cda18c2baa0c0354bb5f9a3ecbe5ed12ab4d8e11ba873c2f11161202b945"


def test_the_one_canonical_json_pins_a_nested_non_ascii_value_by_hex() -> None:
    """sorted keys, no whitespace, raw UTF-8 (never \\u escapes), floats as Python writes them. The hex is the
    sha256 of `canonical_sha`'s output before it merged into `digest` (bhn-aebo), so no stored digest moved."""
    value = {
        "b": [1, 2.5, {"\u00e9": "na\u00efve \u2013 \u65e5\u672c", "z": None}],
        "a": True,
        "k": {"y": 1e-07, "x": 1.0},
        "s": 'tab\t"q"',
    }
    assert digest(value) == "3fa0fc02bdec158a1dc9ed1b2ec0c4b2e57614098c95d20698246b156ec0a466"


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), {"a": [float("-inf")]}])
def test_the_canonical_json_refuses_nan_and_infinity(bad: object) -> None:
    with pytest.raises(ValueError, match="not JSON compliant"):
        digest(bad)


def test_lamp_arm_acceptance_inventory_matches_the_prototype_with_legacy_record(tmp_path: Path) -> None:
    """The exact inventory and evidence_sha256 of a real, non-empty case (evidence.py:1283-1323): the
    lamp-arm record with a ledger entry citing an artifact, a sealed bundle, a source and a criterion-source
    artifact; files under manufacturing/sources/; and a sealed check packet the assessment refuses (its
    outcome contradicts its result) but the inventory holds. The expected digest is pinned too. Where the
    prototype's assessment forms that digest, v3's refuses the acceptance over the refused packet (bhn-f9nh r1,
    P1), so the inventory and its digest are taken from the inventory function over the same read.

    The one difference from the prototype's expected set besides that rename is the row
    cad.product_exports@product (prototype #337 2e840b64, spec 006 FR-049, research R17): the fixtures hold it,
    so expected_sha256 is the digest of the 412b5d9 rows plus that one row, computed rather than recaptured.

    The v3 inventory is the prototype's plus EXTRAS: it covers every artifact the record names, where the
    prototype covers only those its `source()` call sites read (manufacturing_intent.py:1345), so v3 and
    prototype evidence_sha256 differ on such a record. The keys differ by place only: v3 names an authored
    file under design/ (`placed`), and its ledger cites its artifact there. v1 and its packet are sealed under
    .benchhand/sealed/ with the packet listed as carried, since the reader credits only a carried check (audit
    G2, bhn-nshgn): the version manifest holds the host's fields, so the packet's manifest and the ledger bind
    another version digest, and the packet's manifest records its own path, kind and version as a carried check's
    must; they are the prototype's bytes once those fields are dropped and the digest is the prototype's. So its
    evidence_sha256 is the digest of the placed inventory with that ledger and packet manifest. Any other
    difference fails.

    lamp_arm_acceptance.412b5d9.json was captured from the prototype at 412b5d9, against a copy of the
    read-only snapshot. In a `mktemp -d` directory D:

        cp -R <snapshot of benchhand/benchhand-legacy at 412b5d9> D/proto
        find D/proto -exec chmod u+w {} +
        PYTHONPATH=packages/benchhand-core/tests uv run python -m record.evidence.digest_case D/case
        cd D/proto/skills/cad-record/scripts
        uv run --script <this directory>/capture_412b5d9.py D/case > lamp_arm_acceptance.412b5d9.json
    """
    golden = json.loads((Path(__file__).parent / "lamp_arm_acceptance.412b5d9.json").read_text())
    root = tmp_path / "case"
    migrated(LAMP_ARM_HW, root)
    write_case(root)
    record = load_record(root)
    built = read_built_version(root, record, "v1", shipped_guidelines=None, legacy_record=True)
    result = assess(record, built, date(2026, 6, 1))
    dumped = result.model_dump(mode="json", exclude_none=True)
    [refused] = [f for f in dumped["findings"] if f["code"] == "packet.invalid"]
    assert dumped["acceptance"] == {"status": "refused", "reason": f"{refused['path']}: {refused['message']}"}
    record_view = with_cited_files(with_guideline_digests(view(record), built.guidelines), built.files)
    inventory, _ = acceptance_inventory(record_view, built.bound_bundles, built.files, label=built.label)
    assert inventory is not None
    acceptance = {"inventory": inventory, "evidence_sha256": acceptance_digest(inventory)}
    # the case's ledger cites its artifact under design/ where the prototype's cites it under hw/, and both it and
    # the packet's manifest bind v1 by a digest of its manifest with the host's fields, and the packet's manifest
    # records the path, kind and version the host's seal writes for a carried check: those are the only bytes in
    # which the two ledgers and the two packet manifests differ, so the placed inventory takes these digests
    version = root / SEALED / "versions/v1/manifest.json"
    host_fields = ("build_digest", "carried", "kind", "path")
    prototype = {
        key: value for key, value in json.loads(version.read_bytes()).items() if key not in host_fields
    }
    prototype_sha = hashlib.sha256(json.dumps(prototype, indent=1, sort_keys=True).encode()).hexdigest()
    ledger = (root / LEDGER).read_bytes()
    as_prototype = ledger.replace(b"design/docs/readback.txt", b"hw/docs/readback.txt")
    as_prototype = as_prototype.replace(sha256(version).encode(), prototype_sha.encode())
    assert (
        hashlib.sha256(as_prototype).hexdigest()
        == golden["inventory"][f"hw/{LEDGER.removeprefix('design/')}"]
    )
    packet = f"{SEALED}/checks/v1/cad/manifest.json"
    packet_fields = ("kind", "path", "version")  # the host's seal records them for a carried check
    sealed_packet = {
        k: v for k, v in json.loads((root / packet).read_bytes()).items() if k not in packet_fields
    }
    bound = {**sealed_packet, "version_manifest_sha256": prototype_sha}
    prototype_packet = json.dumps(bound, indent=1, sort_keys=True).encode()
    assert (
        hashlib.sha256(prototype_packet).hexdigest() == golden["inventory"]["hw/checks/v1/cad/manifest.json"]
    )
    theirs = {
        key: sha for key, sha in placed(golden["inventory"]).items() if not key.startswith("hw/checks/")
    }
    expected = {**theirs, packet: sha256(root / packet), **EXTRAS, LEDGER: hashlib.sha256(ledger).hexdigest()}
    assert acceptance["inventory"] == expected
    assert acceptance["evidence_sha256"] == acceptance_digest(expected)
    # the expected obligations differ only by v3's heat-set key rename in the basis text (see
    # test_lamp_arm_obligations_match_the_prototype)
    theirs = json.loads((Path(__file__).parent / "lamp_arm_obligations.412b5d9.json").read_text())
    assert expected_digest(theirs["obligations"]) == golden["expected_sha256"]
    renamed = [
        {**o, "basis": o["basis"].replace("declared hole_d ", "declared hole_diameter_mm ")}
        for o in theirs["obligations"]
    ]
    assert dumped["expected_sha256"] == expected_digest(renamed)


def test_lamp_arm_acceptance_of_the_prototype_hw_record_is_refused_since_no_seal_carried_its_packet(
    tmp_path: Path,
) -> None:
    """The legacy evidence reader over the prototype's own layout: the lamp-arm record under hw/ with no design/,
    the case laid out there as the capture read it (digest_case.main). The prototype's check packet under hw/ is
    one no seal carried, so the reader never credits it: the acceptance is refused with no inventory and no
    digest, where the prototype formed the captured one (audit G2, bhn-nshgn; owner decision of 2026-12-16, no
    legacy concession). The part's specification artifact, which only v3's inventory covers (EXTRAS), is a URL
    here."""
    root = tmp_path / "case"
    migrated(LAMP_ARM_HW, root).rename(root / "hw")
    write_case(root, "hw")
    part = root / "hw/parts/LMP-0010/part.yaml"
    data = yaml.safe_load(part.read_text(encoding="utf-8"))
    del data["procurement"]["specification"]["artifact"]
    data["procurement"]["specification"]["url"] = "https://example.com/lmp-0010-insert-requirement.pdf"
    write_yaml(part, data)
    read = read_record(root, from_legacy=True)
    assert read.errors == []
    built = read_legacy_built_version(root, read.record(), "v1", shipped_guidelines=None)
    acceptance = assess(read.record(), built, date(2026, 6, 1)).model_dump(mode="json", exclude_none=True)
    assert acceptance["acceptance"] == {
        "status": "refused",
        "reason": (
            "hw/checks/v1/cad/result.json: hw/checks/v1/cad: the version's manifest doesn't list it as carried, "
            "so no seal carried it"
        ),
    }
    assert version_digest(root, read.record(), "v1", legacy_record=True, from_legacy=True) == VersionDigest(
        refusal=DigestRefusal.UNSEALED
    )
