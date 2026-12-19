# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The work limits of the profile check and the annotation rules (spec 005, B9 and B10; security S6; FR-083;
task review T10), on synthetic files.

Each bound gives one `record.work_limit` (error) that names the document and the bound, and no other finding from
that document. Within the bounds, the count of findings is the derived one: one `annotations.dangling_reference` per
edit that names a missing part, and one `profile.conflict` per part that plans supports under support-free printing.
The byte, depth and alias bounds are the record reader's (`store.byte_limit`, `MAX_DOCUMENT_DEPTH`, `YAML_ALIASES`);
the reference and part-file counts are `store.ANNOTATION_REFERENCES` and `store.PROFILE_PART_FILES`.

The annotation rules are read through `validate`, the one entry that reads `design/annotations.yaml`; the profile
check through `check_profile`. A record with 2,000 parts is the lamp arm's first part copied under new numbers."""

from __future__ import annotations

import shutil
from collections import Counter
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_core.record import documents
from benchhand_core.record.finding import Finding
from benchhand_core.record.profile.check import check_profile
from benchhand_core.record.store import (
    ANNOTATION_REFERENCES,
    MAX_DOCUMENT_DEPTH,
    PROFILE_PART_FILES,
    YAML_ALIASES,
    byte_limit,
)
from benchhand_core.record.validate import validate

from record.annotation_support import sourced
from record.profile.conftest import _recorded

ANNOTATIONS = documents.ANNOTATIONS.path
PRODUCT = documents.PRODUCT.path
PARTS = documents.PARTS_DIR
WORK_LIMIT = "record.work_limit"
DANGLING = "annotations.dangling_reference"
FIXTURE = Path(__file__).parent / "annotation_fixtures" / "annotations.yaml"
BYTES = byte_limit(ANNOTATIONS)


def _at(findings: list[Finding], path: str) -> list[tuple[str, str, str | None]]:
    """Each finding at `path`: its code, severity and subject."""
    return [(item.code, item.severity.value, item.subject) for item in findings if item.path == path]


def _padded(path: Path, size: int) -> None:
    """`path` as a YAML document of exactly `size` bytes: a comment line of padding after its first line."""
    head = path.read_text(encoding="utf-8") if path.exists() else "record_version: 3\nsets: {}\n"
    padding = size - len(head.encode("utf-8"))
    assert padding >= 2
    path.write_text(head + "#" + "x" * (padding - 2) + "\n", encoding="utf-8")
    assert path.stat().st_size == size


def _removals(count: int) -> dict[str, Any]:
    """An annotations document with `count` edits that each remove the material of a part the record lacks: each
    names one id, in its key."""
    edits = [
        {"id": f"drop_{index}", "op": "remove", "key": {"PN": f"LMP-{9000 + index % 999:04d}"}}
        for index in range(count)
    ]
    return {"record_version": 3, "sets": {"arm_sub": {"materials": edits}}}


def _write(root: Path, document: dict[str, Any]) -> None:
    (root / ANNOTATIONS).write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")


def _printing_parts(root: Path, count: int) -> None:
    """`root` with exactly `count` part records, each a copy of LMP-0001 under its own number whose FDM operation
    plans supports, and a profile that asks for support-free printing."""
    parts = root / PARTS
    source = yaml.safe_load((parts / "LMP-0001" / "part.yaml").read_text(encoding="utf-8"))
    source["intent"]["route"][0]["supports"] = {
        "strategy": "reachable_noncritical",
        "contact_regions": [{"feature": "underside"}],
        "removal": {"tools": ["flush cutter"], "access": "from below"},
    }
    shutil.rmtree(parts)
    for index in range(count):
        number = f"LMP-{index + 1:04d}"
        folder = parts / number
        folder.mkdir(parents=True)
        (folder / "part.yaml").write_text(
            yaml.safe_dump({**source, "PN": number}, sort_keys=False), encoding="utf-8"
        )
    product = yaml.safe_load((root / PRODUCT).read_text(encoding="utf-8"))
    profile = product["flow"]["profile"]
    profile["processes"]["fdm"]["supports"] = "free"
    profile["asked"]["processes/fdm/supports"] = "user"
    (root / PRODUCT).write_text(yaml.safe_dump(product, sort_keys=False), encoding="utf-8")


@pytest.fixture
def lamp_arm(lamp_arm: Path) -> Path:
    return sourced(lamp_arm)


@pytest.fixture
def printing(tmp_path: Path, migrated_trees: dict[str, Path]) -> Path:
    """The lamp-arm record, whose parts plan FDM, with its profile recorded at every default."""
    root = tmp_path / "printing"
    shutil.copytree(migrated_trees["lamp-arm"], root / "design")
    return _recorded(root)


# --- the byte, depth and alias bounds of the reader ------------------------------------------------------


def test_an_annotations_file_over_the_byte_bound_gives_one_work_limit_and_no_other_finding(
    lamp_arm: Path,
) -> None:
    _padded(lamp_arm / ANNOTATIONS, BYTES.value + 1)
    assert _at(validate(lamp_arm), ANNOTATIONS) == [(WORK_LIMIT, "error", "record.yaml_max_bytes")]


def test_an_annotations_file_at_the_byte_bound_is_read(lamp_arm: Path) -> None:
    shutil.copyfile(FIXTURE, lamp_arm / ANNOTATIONS)
    _padded(lamp_arm / ANNOTATIONS, BYTES.value)
    assert _at(validate(lamp_arm), ANNOTATIONS) == []


def test_a_product_file_over_the_byte_bound_gives_one_work_limit_from_the_profile_check(
    printing: Path,
) -> None:
    _padded(printing / PRODUCT, BYTES.value + 1)
    findings = check_profile(printing)
    assert [(item.code, item.severity.value, item.path, item.subject) for item in findings] == [
        (WORK_LIMIT, "error", PRODUCT, "record.yaml_max_bytes")
    ]


def test_an_annotations_file_nested_past_the_depth_bound_gives_one_work_limit(lamp_arm: Path) -> None:
    depth = MAX_DOCUMENT_DEPTH.value + 1
    (lamp_arm / ANNOTATIONS).write_text("deep: " + "[" * depth + "]" * depth + "\n", encoding="utf-8")
    assert _at(validate(lamp_arm), ANNOTATIONS) == [(WORK_LIMIT, "error", "record.yaml_depth")]


def test_a_product_file_nested_past_the_depth_bound_gives_one_work_limit_from_the_profile_check(
    printing: Path,
) -> None:
    depth = MAX_DOCUMENT_DEPTH.value + 1
    with (printing / PRODUCT).open("a", encoding="utf-8") as file:
        file.write("deep: " + "[" * depth + "]" * depth + "\n")
    assert [(item.code, item.path, item.subject) for item in check_profile(printing)] == [
        (WORK_LIMIT, PRODUCT, "record.yaml_depth")
    ]


def _aliased(uses: int) -> str:
    return "base: &base [x]\nuses: [" + ", ".join(["*base"] * uses) + "]\n"


def test_an_annotations_file_with_an_alias_chain_past_the_bound_gives_one_work_limit(lamp_arm: Path) -> None:
    (lamp_arm / ANNOTATIONS).write_text(_aliased(YAML_ALIASES.value + 1), encoding="utf-8")
    assert _at(validate(lamp_arm), ANNOTATIONS) == [(WORK_LIMIT, "error", "record.yaml_aliases")]


def test_a_product_file_with_an_alias_chain_past_the_bound_gives_one_work_limit_from_the_profile_check(
    printing: Path,
) -> None:
    with (printing / PRODUCT).open("a", encoding="utf-8") as file:
        file.write(_aliased(YAML_ALIASES.value + 1))
    assert [(item.code, item.path, item.subject) for item in check_profile(printing)] == [
        (WORK_LIMIT, PRODUCT, "record.yaml_aliases")
    ]


# --- the reference bound of the annotation rules ---------------------------------------------------------


def test_an_annotations_file_with_one_reference_past_the_bound_gives_one_work_limit_and_no_other_finding(
    lamp_arm: Path,
) -> None:
    _write(lamp_arm, _removals(ANNOTATION_REFERENCES.value + 1))
    assert (lamp_arm / ANNOTATIONS).stat().st_size < BYTES.value
    assert _at(validate(lamp_arm), ANNOTATIONS) == [(WORK_LIMIT, "error", "record.max_annotation_references")]


def test_an_annotations_file_at_the_reference_bound_gives_one_dangling_reference_per_edit(
    lamp_arm: Path,
) -> None:
    _write(lamp_arm, _removals(ANNOTATION_REFERENCES.value))
    findings = [item for item in validate(lamp_arm) if item.path == ANNOTATIONS]
    assert Counter(item.code for item in findings) == {DANGLING: 10_000}
    assert len({(item.code, item.pointer) for item in findings}) == 10_000
    assert {item.severity.value for item in findings} == {"error"}


# --- the part-file bound of the profile check ------------------------------------------------------------


def test_a_record_past_the_part_file_bound_gives_one_work_limit_and_nothing_else(printing: Path) -> None:
    _printing_parts(printing, PROFILE_PART_FILES.value + 1)
    assert [
        (item.code, item.severity.value, item.path, item.subject) for item in check_profile(printing)
    ] == [(WORK_LIMIT, "error", PARTS, "record.max_profile_part_files")]


def test_a_record_at_the_part_file_bound_gives_one_conflict_per_part(printing: Path) -> None:
    _printing_parts(printing, PROFILE_PART_FILES.value)
    findings = check_profile(printing)
    assert Counter(item.code for item in findings) == {"profile.conflict": 2_000}
    assert len({(item.path, item.pointer) for item in findings}) == 2_000


# --- the lamp arm stays under every bound ----------------------------------------------------------------


def test_the_lamp_arm_with_its_annotations_stays_under_every_bound(printing: Path) -> None:
    shutil.copyfile(FIXTURE, sourced(printing) / ANNOTATIONS)
    assert check_profile(printing) == []
    assert WORK_LIMIT not in {item.code for item in validate(printing)}
    assert _at(validate(printing), ANNOTATIONS) == []
