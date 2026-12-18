# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The two sides of a change-impact comparison (spec 013 FR-019, FR-030, FR-031, FR-064; research R6).

Each test builds v1 of the lamp-arm record the way the prototype seals one, at hw/versions/v1/, edits the record
or the version on disk, and reads the sides back. Every case checks that the project tree is byte-identical after
the read (FR-030).

Ported from the prototype's `test_impact.py` (reference_commit 412b5d9):
- `a_material_change_since_a_built_version_is_reported_and_nothing_is_written`, through to the sides' changed
  domains and selection inputs. The stale obligations and the payload's `status` are the comparison's (bhn-wn9bm);
- class `PurchaseMountingStaleness`, its broken-inventory cases
  `a_part_without_a_valid_inventory_reports_the_problem_and_never_an_empty_result`,
  `a_broken_inventory_never_fingerprints_like_a_valid_one` and
  `a_wrong_container_shape_is_a_named_inventory_problem`. The loader now refuses a wrong container shape against
  the assembly contract, so that case reads a sealed snapshot that holds one.
"""

from __future__ import annotations

import json
import os
import shutil
from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_core.record.evidence import fingerprints as fp
from benchhand_core.record.evidence.reader import current_geometry
from benchhand_core.record.impact.sides import (
    VERSION_UNKNOWN,
    NoSide,
    Side,
    Since,
    current_side,
    record_side,
    version_side,
)
from benchhand_core.record.model import Record
from benchhand_core.record.selection.digest import input_digest
from benchhand_core.record.store import load_record

from ..evidence.conftest import build_legacy as build
from ..evidence.conftest import seal

RING = (
    "LMP-0011"  # the DIN 471 ring, part_local, placed three times as @ring-base, @ring-elbow and @ring-head
)
SEALED = "hw/versions/v1"
SNAPSHOT = f"{SEALED}/record"

SideReader = Callable[[Path, Record], Side | NoSide]


def edit_yaml(path: Path, change: Callable[[Any], None]) -> None:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    change(data)
    path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")


def tree(root: Path) -> dict[str, bytes | None]:
    """Every file and folder below `root`, by path, with each file's bytes."""
    return {
        path.relative_to(root).as_posix(): path.read_bytes() if path.is_file() else None
        for path in sorted(root.rglob("*"))
    }


def read_only(read: SideReader, root: Path, current: Record) -> Side | NoSide:
    """`read` of a side of the project at `root`, asserting that it left the tree byte-identical (FR-030)."""
    before = tree(root)
    found = read(root, current)
    assert tree(root) == before, "reading a side wrote to the project"
    return found


def side(found: Side | NoSide) -> Side:
    assert isinstance(found, Side), found
    return found


def no_side(found: Side | NoSide) -> NoSide:
    assert isinstance(found, NoSide), found
    return found


def codes(found: NoSide) -> list[tuple[str, str | None]]:
    return [(finding.code, finding.path) for finding in found.findings]


def sealed_v1(root: Path, current: Record) -> Side | NoSide:
    return read_only(partial(version_side, version="v1", legacy_record=True), root, current)


def current_record(root: Path, record: Record) -> Side | NoSide:
    return read_only(current_side, root, record)


def in_process(root: Path, record: Record) -> Side | NoSide:
    return read_only(lambda folder, found: record_side(found, current_geometry(folder)), root, record)


def test_a_material_change_since_a_built_version_is_reported_and_nothing_is_written(lamp_arm: Path) -> None:
    build(lamp_arm)
    record = load_record(lamp_arm)
    before, now = side(sealed_v1(lamp_arm, record)), side(current_record(lamp_arm, record))
    assert fp.changed_domains(before.fingerprints(), now.fingerprints()) == {}
    assert input_digest(before.record) == input_digest(now.record)

    edit_yaml(
        lamp_arm / "design/manufacturing/materials.yaml", lambda data: data["profiles"][0].update(revision=2)
    )
    record = load_record(lamp_arm)
    before, now = side(sealed_v1(lamp_arm, record)), side(current_record(lamp_arm, record))
    changed = fp.changed_domains(before.fingerprints(), now.fingerprints())
    assert "material" in changed["LMP-0001"], "LMP-0001 is PETG, the profile whose revision changed"
    assert input_digest(before.record) != input_digest(now.record), "materials.yaml is a selection input"


def test_a_sealed_version_and_the_record_it_was_built_from_fingerprint_alike(lamp_arm: Path) -> None:
    manifest_sha256 = build(lamp_arm)
    record = load_record(lamp_arm)
    sealed, now = side(sealed_v1(lamp_arm, record)), side(current_record(lamp_arm, record))
    assert sealed.since == Since("v1", manifest_sha256)
    assert now.since is None
    assert sealed.geometry == now.geometry
    assert set(now.geometry) >= {"LMP-0001", RING}
    assert sealed.fingerprints() == now.fingerprints()
    assert side(in_process(lamp_arm, record)).fingerprints() == now.fingerprints()


def unplace(root: Path, folder: str) -> None:
    """Drop the ring's part_local model frame from the part.yaml under `folder`: a part modelled in
    assembly_zero placed three times is a broken inventory (prototype fixture `documents(frame=None)`)."""
    edit_yaml(root / folder / f"parts/{RING}/part.yaml", lambda data: data.pop("model_frame"))


@pytest.mark.parametrize("read", [current_record, in_process], ids=["current", "in process"])
def test_a_part_without_a_valid_inventory_reports_the_problem_and_never_an_empty_result(
    lamp_arm: Path, read: SideReader
) -> None:
    unplace(lamp_arm, "design")
    found = no_side(read(lamp_arm, load_record(lamp_arm)))
    assert not found.refused
    assert codes(found) == [("assembly.model_frame", f"design/parts/{RING}/part.yaml")]
    assert f"{RING} is placed 3 times" in found.findings[0].message


def test_a_sealed_version_with_a_broken_inventory_is_no_side(lamp_arm: Path) -> None:
    unplace(lamp_arm, "design")
    build(lamp_arm)
    edit_yaml(lamp_arm / f"design/parts/{RING}/part.yaml", lambda data: data.update(model_frame="part_local"))
    record = load_record(lamp_arm)
    side(current_record(lamp_arm, record))
    found = no_side(sealed_v1(lamp_arm, record))
    assert not found.refused
    assert codes(found) == [("assembly.model_frame", f"{SNAPSHOT}/parts/{RING}/part.yaml")]
    assert f"{RING} is placed 3 times" in found.findings[0].message


def test_a_broken_inventory_never_fingerprints_like_a_valid_one(lamp_arm: Path) -> None:
    valid = side(current_record(lamp_arm, load_record(lamp_arm)))
    assert "occurrences" in valid.fingerprints()[RING]
    unplace(lamp_arm, "design")
    broken = no_side(current_record(lamp_arm, load_record(lamp_arm)))
    assert not hasattr(broken, "fingerprints"), "no side means no fingerprint, never an empty or a valid one"


def test_a_cycle_of_subassembly_parents_is_named_and_gives_no_side(lamp_arm: Path) -> None:
    def cycle(data: dict[str, Any]) -> None:
        base, arm = data["subassemblies"]
        base["parent"], arm["parent"] = arm["id"], base["id"]

    edit_yaml(lamp_arm / "design/assembly.yaml", cycle)
    found = no_side(current_record(lamp_arm, load_record(lamp_arm)))
    assert "assembly.subassembly_cycle" in [finding.code for finding in found.findings]


def test_an_unknown_subassembly_parent_is_named_and_gives_no_side(lamp_arm: Path) -> None:
    edit_yaml(
        lamp_arm / "design/assembly.yaml",
        lambda data: data["subassemblies"][1].update(parent="no-such-subassembly"),
    )
    found = no_side(current_record(lamp_arm, load_record(lamp_arm)))
    assert not found.refused
    assert codes(found) == [("assembly.subassembly_parent_unknown", "design/assembly.yaml")]


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads a file whatever its mode")
def test_a_current_model_source_that_does_not_read_is_named_never_absent(lamp_arm: Path) -> None:
    record = load_record(lamp_arm)
    model = lamp_arm / "design/parts/LMP-0001/model.py"
    model.chmod(0)
    try:
        found = no_side(current_side(lamp_arm, record))
    finally:
        model.chmod(0o644)
    assert not found.refused
    assert codes(found) == [("record.unreadable", "design/parts/LMP-0001/model.py")]


@pytest.mark.skipif(os.geteuid() == 0, reason="root lists a folder whatever its mode")
def test_a_part_folder_that_does_not_list_still_names_its_model(lamp_arm: Path) -> None:
    record = load_record(lamp_arm)
    folder = lamp_arm / "design/parts/LMP-0001"
    folder.chmod(0o300)
    try:
        found = current_side(lamp_arm, record)
    finally:
        folder.chmod(0o755)
    assert isinstance(found, Side)
    assert found.geometry["LMP-0001"] is not None


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads a folder whatever its mode")
def test_a_part_folder_that_does_not_open_is_named_never_absent(lamp_arm: Path) -> None:
    record = load_record(lamp_arm)
    folder = lamp_arm / "design/parts/LMP-0001"
    folder.chmod(0)
    try:
        found = no_side(current_side(lamp_arm, record))
    finally:
        folder.chmod(0o755)
    assert not found.refused
    assert codes(found) == [("record.unreadable", "design/parts/LMP-0001/model.py")]


def test_a_model_under_a_name_a_finding_cannot_hold_is_named_on_the_parts_folder(lamp_arm: Path) -> None:
    record = load_record(lamp_arm)
    odd = lamp_arm / "design/parts/odd\\name"
    odd.mkdir()
    (odd / "model.py").write_text("x = 1\n")
    found = no_side(current_side(lamp_arm, record))
    assert not found.refused
    assert codes(found) == [("record.unreadable", "design/parts")]


def wrong_shapes() -> list[tuple[str, Callable[[dict[str, Any]], None]]]:
    """(name, edit of assembly.yaml): the container shapes of the prototype's `wrong_shapes`."""

    def subassembly(key: str, value: Any) -> Callable[[dict[str, Any]], None]:
        return lambda assembly: assembly["subassemblies"][1].__setitem__(key, value)

    def top(key: str, value: Any) -> Callable[[dict[str, Any]], None]:
        return lambda assembly: assembly.__setitem__(key, value)

    def placement(assembly: dict[str, Any]) -> None:
        assembly["occurrences"][2]["placement"] = "left"

    return [
        ("subassembly occurrences is a mapping", subassembly("occurrences", {"@ring-base": 1})),
        ("subassembly occurrences is an integer", subassembly("occurrences", 1)),
        ("subassembly parts is an integer", subassembly("parts", 1)),
        ("subassemblies is an integer", top("subassemblies", 1)),
        ("a subassembly is a string", top("subassemblies", ["main"])),
        ("occurrences is an integer", top("occurrences", 1)),
        ("an occurrence is a string", top("occurrences", ["ring-base"])),
        ("an occurrence is an integer", top("occurrences", [1])),
        ("a placement is a string", placement),
    ]


@pytest.mark.parametrize(("name", "edit"), wrong_shapes(), ids=[name for name, _ in wrong_shapes()])
def test_a_wrong_container_shape_is_a_named_inventory_problem(
    lamp_arm: Path, name: str, edit: Callable[[dict[str, Any]], None]
) -> None:
    build(lamp_arm)
    edit_yaml(lamp_arm / SNAPSHOT / "assembly.yaml", edit)
    seal(lamp_arm / SEALED, version="v1")
    found = no_side(sealed_v1(lamp_arm, load_record(lamp_arm)))
    assert not found.refused
    assert codes(found) == [("record.schema", f"{SNAPSHOT}/assembly.yaml")], name


def test_a_snapshot_document_that_does_not_read_is_named(lamp_arm: Path) -> None:
    build(lamp_arm)
    (lamp_arm / SNAPSHOT / "requirements.yaml").unlink()
    # sealed without it, so the seal re-hash passes and the read names it
    seal(lamp_arm / SEALED, version="v1")
    found = no_side(sealed_v1(lamp_arm, load_record(lamp_arm)))
    assert not found.refused
    assert codes(found) == [("record.missing", f"{SNAPSHOT}/requirements.yaml")]


def test_a_version_with_no_record_snapshot_is_named(lamp_arm: Path) -> None:
    build(lamp_arm)
    shutil.rmtree(lamp_arm / SNAPSHOT)
    # sealed without it, so the seal re-hash passes and the read names it
    seal(lamp_arm / SEALED, version="v1")
    found = no_side(sealed_v1(lamp_arm, load_record(lamp_arm)))
    assert not found.refused
    assert codes(found) == [("record.missing", SNAPSHOT)]


def test_a_manifest_that_does_not_read_is_named(lamp_arm: Path) -> None:
    build(lamp_arm)
    (lamp_arm / SEALED / "manifest.json").write_text("{not json", encoding="utf-8")
    found = no_side(sealed_v1(lamp_arm, load_record(lamp_arm)))
    assert not found.refused
    assert codes(found) == [("evidence.version_unbuilt", f"{SEALED}/manifest.json")]


@pytest.mark.parametrize(
    "rel", [f"parts/{RING}/part.yaml", "manufacturing/selection.yaml"], ids=["a part", "the selection"]
)
def test_a_snapshot_input_its_manifest_lists_that_is_missing_is_named(lamp_arm: Path, rel: str) -> None:
    """The seal re-hash names it before the snapshot is read (ADR-0026, amendment of 2026-12-16)."""
    build(lamp_arm)
    assert (
        f"record/{rel}"
        in json.loads((lamp_arm / SEALED / "manifest.json").read_text(encoding="utf-8"))["files"]
    )
    (lamp_arm / SNAPSHOT / rel).unlink()
    found = no_side(sealed_v1(lamp_arm, load_record(lamp_arm)))
    assert not found.refused
    assert codes(found) == [("version.file_changed", f"{SNAPSHOT}/{rel}")]


def test_a_selection_its_manifest_does_not_list_stays_absent(lamp_arm: Path) -> None:
    build(lamp_arm)
    (lamp_arm / SNAPSHOT / "manufacturing/selection.yaml").unlink()
    seal(lamp_arm / SEALED, version="v1")
    sealed = side(sealed_v1(lamp_arm, load_record(lamp_arm)))
    assert "selection" not in sealed.record.manufacturing


@pytest.mark.skipif(os.geteuid() == 0, reason="root opens a folder whatever its mode")
def test_a_sealed_history_that_cannot_be_opened_is_named_never_unknown(lamp_arm: Path) -> None:
    build(lamp_arm)
    record = load_record(lamp_arm)
    (lamp_arm / "hw").chmod(0)
    try:
        found = no_side(version_side(lamp_arm, record, "v1", legacy_record=True))
    finally:
        (lamp_arm / "hw").chmod(0o755)
    assert not found.refused
    assert codes(found) == [("record.unreadable", "hw")]


@pytest.mark.parametrize("legacy_record", [True, False], ids=["legacy record on", "legacy record off"])
def test_a_since_version_that_is_no_version_label_is_refused_at_a_fixed_path(
    lamp_arm: Path, legacy_record: bool
) -> None:
    build(lamp_arm)
    read = partial(version_side, version="v1\\..", legacy_record=legacy_record)
    found = no_side(read_only(read, lamp_arm, load_record(lamp_arm)))
    assert found.refused
    assert codes(found) == [(VERSION_UNKNOWN, "hw/versions")]


@pytest.mark.parametrize(
    ("built", "version", "legacy_record"),
    [(False, "v1", True), (True, "v2", True), (True, "v1", False)],
    ids=["a project with no version", "another version", "legacy record off"],
)
def test_a_since_version_that_names_no_sealed_version_is_refused(
    lamp_arm: Path, built: bool, version: str, legacy_record: bool
) -> None:
    if built:
        build(lamp_arm)
    read = partial(version_side, version=version, legacy_record=legacy_record)
    found = no_side(read_only(read, lamp_arm, load_record(lamp_arm)))
    assert found.refused
    assert codes(found) == [(VERSION_UNKNOWN, f"hw/versions/{version}/manifest.json")]
