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

import json
from datetime import date
from pathlib import Path
from typing import Any

from benchhand_core.record.evidence.assess import assess
from benchhand_core.record.evidence.built import BuiltVersion, DigestRefusal
from benchhand_core.record.evidence.reader import (
    read_built_version,
    version_digest,
)
from benchhand_core.record.model import Record
from benchhand_core.record.store import load_record

from .conftest import build, sha256
from .digest_case import SEALED

TODAY = date(2026, 6, 1)
SEALED_VERSION = f"{SEALED}/versions/v1"


def read(root: Path) -> tuple[Record, BuiltVersion]:
    record = load_record(root)
    return record, read_built_version(root, record, "v1", shipped_guidelines=None, legacy_record=True)


def dumped(root: Path) -> dict[str, Any]:
    record, built = read(root)
    return assess(record, built, TODAY).model_dump(mode="json", by_alias=True, exclude_none=True)


def codes(result: dict[str, Any]) -> set[str]:
    return {finding["code"] for finding in result["findings"]}


# --- A prototype version is refused, never upgraded (owner, 2026-12-21) -----------------------------------------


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


# --- The kept upgrade module (`migrate.sealed`), unreferenced from the shipped path ------------------------------
