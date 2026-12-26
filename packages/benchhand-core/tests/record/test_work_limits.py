# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The work limits of the profile check and the annotation rules (spec 005, B9 and B10; security S6; FR-083;
task review T10), on synthetic files.

Each bound gives one `record.work_limit` (error) that names the document and the bound, and no other finding from
that document. Within the bounds, the count of findings is the derived one: one `annotations.dangling_reference` per
edit that names a missing part, and one `profile.conflict` per part that plans supports under support-free printing.
An annotations document's work is counted from its shape before any lookup: one per set's subject, and per edit the
ids it names, or one for an edit that names none, so no code gives more findings than the bound. The part files are
counted from one snapshot of the folders that hold a part.yaml, and only those are read, so a part added or saved
between the count and the reads isn't read.
The byte, depth and alias bounds are the record reader's (`store.byte_limit`, `MAX_DOCUMENT_DEPTH`, `YAML_ALIASES`);
the reference and part-file counts are `store.ANNOTATION_REFERENCES` and `store.PROFILE_PART_FILES`.
The bound tests patch the two counts small where their rules consume them, as the part-listing tests below do, so no
test builds a full-size record; `test_the_shipped_work_bounds_are_the_specified_values` pins the shipped values.

The annotation rules are read through `validate`, the one entry that reads `design/annotations.yaml`; the profile
check through `check_profile`. A record with 2,000 parts is the lamp arm's first part copied under new numbers."""

from __future__ import annotations

import shutil
from collections import Counter
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_core.record import documents, store
from benchhand_core.record.errors import WorkLimit
from benchhand_core.record.finding import Finding
from benchhand_core.record.profile import check
from benchhand_core.record.profile.check import check_profile
from benchhand_core.record.rules import annotation_index, annotations
from benchhand_core.record.rules.assembly import Inventory
from benchhand_core.record.store import MAX_DOCUMENT_DEPTH, YAML_ALIASES, byte_limit
from benchhand_core.record.validate import validate
from store_support import patch_store

from record.annotation_support import sourced
from record.profile.conftest import _recorded, approve_answers

ANNOTATIONS = documents.ANNOTATIONS.path
PRODUCT = documents.PRODUCT.path
PARTS = documents.PARTS_DIR
WORK_LIMIT = "record.work_limit"
DANGLING = "annotations.dangling_reference"
FIXTURE = Path(__file__).parent / "annotation_fixtures" / "annotations.yaml"
BYTES = byte_limit(ANNOTATIONS)
REFERENCES = WorkLimit(store.ANNOTATION_REFERENCES.name, 20, store.ANNOTATION_REFERENCES.counted)
PART_FILES = WorkLimit(store.PROFILE_PART_FILES.name, 5, store.PROFILE_PART_FILES.counted)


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


def _notes(count: int) -> dict[str, Any]:
    """An annotations document with `count` notes under one id, in one set: each names no record id."""
    notes = [
        {"id": "press_support", "op": "add", "entry": {"scope": "set", "text": "Support the hub."}}
        for _ in range(count)
    ]
    return {"record_version": 3, "sets": {"arm_sub": {"notes": notes}}}


def _write(root: Path, document: dict[str, Any]) -> None:
    (root / ANNOTATIONS).write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")


def _printing_parts(root: Path, count: int) -> None:
    """`root` with exactly `count` part records, each a copy of LMP-0001 under its own number whose FDM operation
    plans supports, and a profile that asks for support-free printing under a decision that approves those answers
    (record/decision 2.4.0 `subject_digest`; an unapproved edit is one `profile.decision_stale`, covered in
    test_check)."""
    parts = root / PARTS
    source = yaml.safe_load((parts / "LMP-0001" / "part.yaml").read_text(encoding="utf-8"))
    source["intent"]["route"][0]["supports"] = {
        "strategy": "reachable_noncritical",
        "contact_regions": [{"feature": "underside"}],
        "removal": {"tools": ["flush cutter"], "access": "from below"},
    }
    product = yaml.safe_load((root / PRODUCT).read_text(encoding="utf-8"))
    profile = product["flow"]["profile"]
    profile["processes"]["fdm"]["supports"] = "free"
    profile["asked"]["processes/fdm/supports"] = "user"
    (root / PRODUCT).write_text(yaml.safe_dump(product, sort_keys=False), encoding="utf-8")
    # The edit answers the profile afresh: its decision approves it, so only conflicts remain.
    approve_answers(root)
    shutil.rmtree(parts)
    for index in range(count):
        number = f"LMP-{index + 1:04d}"
        folder = parts / number
        folder.mkdir(parents=True)
        (folder / "part.yaml").write_text(
            yaml.safe_dump({**source, "PN": number}, sort_keys=False), encoding="utf-8"
        )


@pytest.fixture
def lamp_arm(lamp_arm: Path) -> Path:
    return sourced(lamp_arm)


@pytest.fixture
def small_references(monkeypatch: pytest.MonkeyPatch) -> WorkLimit:
    """The annotation rules with their reference bound patched to `REFERENCES`, where they consume it."""
    monkeypatch.setattr(annotations, "ANNOTATION_REFERENCES", REFERENCES)
    return REFERENCES


@pytest.fixture
def small_part_files(monkeypatch: pytest.MonkeyPatch) -> WorkLimit:
    """The profile check with its part-file bound patched to `PART_FILES`, where it consumes it."""
    monkeypatch.setattr(check, "PROFILE_PART_FILES", PART_FILES)
    return PART_FILES


@pytest.fixture
def printing(tmp_path: Path, migrated_trees: dict[str, Path]) -> Path:
    """The lamp-arm record, whose parts plan FDM, with its profile recorded at every default."""
    root = tmp_path / "printing"
    shutil.copytree(migrated_trees["lamp-arm"], root / "design")
    return _recorded(root)


def test_the_shipped_work_bounds_are_the_specified_values() -> None:
    """The patched tests below prove the bound logic at a small value; this pins the values spec 005 FR-083
    names, and that each rule reads the shipped object rather than a value of its own."""
    assert (store.PROFILE_PART_FILES.name, store.PROFILE_PART_FILES.value) == (
        "record.max_profile_part_files",
        2_000,
    )
    assert (store.ANNOTATION_REFERENCES.name, store.ANNOTATION_REFERENCES.value) == (
        "record.max_annotation_references",
        10_000,
    )
    assert check.PROFILE_PART_FILES is store.PROFILE_PART_FILES
    assert annotations.ANNOTATION_REFERENCES is store.ANNOTATION_REFERENCES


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


@pytest.mark.usefixtures("small_references")
def test_an_annotations_file_with_one_reference_past_the_bound_gives_one_work_limit_and_no_other_finding(
    lamp_arm: Path,
) -> None:
    _write(lamp_arm, _removals(REFERENCES.value + 1))
    assert (lamp_arm / ANNOTATIONS).stat().st_size < BYTES.value
    assert _at(validate(lamp_arm), ANNOTATIONS) == [(WORK_LIMIT, "error", "record.max_annotation_references")]


@pytest.mark.usefixtures("small_references")
def test_an_annotations_file_at_the_reference_bound_gives_one_dangling_reference_per_edit(
    lamp_arm: Path,
) -> None:
    _write(lamp_arm, _removals(REFERENCES.value - 1))  # and its set's subject
    findings = [item for item in validate(lamp_arm) if item.path == ANNOTATIONS]
    assert Counter(item.code for item in findings) == {DANGLING: REFERENCES.value - 1}
    assert len({(item.code, item.pointer) for item in findings}) == REFERENCES.value - 1
    assert {item.severity.value for item in findings} == {"error"}


@pytest.mark.usefixtures("small_references")
def test_a_set_subject_counts_against_the_reference_bound(lamp_arm: Path) -> None:
    _write(lamp_arm, _removals(REFERENCES.value))
    assert _at(validate(lamp_arm), ANNOTATIONS) == [(WORK_LIMIT, "error", "record.max_annotation_references")]


@pytest.mark.usefixtures("small_references")
def test_an_over_bound_annotations_file_is_refused_before_any_reference_is_resolved(
    lamp_arm: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    resolved: list[str] = []

    def spy(name: str, original: Any) -> Any:
        def called(*args: Any, **kwargs: Any) -> Any:
            resolved.append(name)
            return original(*args, **kwargs)

        return called

    monkeypatch.setattr(annotations, "_edit_refs", spy("_edit_refs", annotations._edit_refs))
    monkeypatch.setattr(annotation_index, "index", spy("index", annotation_index.index))
    monkeypatch.setattr(Inventory, "resolve", spy("resolve", Inventory.resolve))
    _write(lamp_arm, _removals(REFERENCES.value + 1))
    assert _at(validate(lamp_arm), ANNOTATIONS) == [(WORK_LIMIT, "error", "record.max_annotation_references")]
    assert "_edit_refs" not in resolved
    assert "index" not in resolved


@pytest.mark.usefixtures("small_references")
def test_notes_that_name_no_reference_count_against_the_bound_so_no_code_passes_it(lamp_arm: Path) -> None:
    _write(lamp_arm, _notes(REFERENCES.value))
    assert _at(validate(lamp_arm), ANNOTATIONS) == [(WORK_LIMIT, "error", "record.max_annotation_references")]
    _write(lamp_arm, _notes(REFERENCES.value + 2))
    assert _at(validate(lamp_arm), ANNOTATIONS) == [(WORK_LIMIT, "error", "record.max_annotation_references")]


@pytest.mark.usefixtures("small_references")
def test_notes_within_the_bound_give_one_duplicate_id_per_repeat(lamp_arm: Path) -> None:
    _write(lamp_arm, _notes(REFERENCES.value - 1))
    findings = [item for item in validate(lamp_arm) if item.path == ANNOTATIONS]
    assert Counter(item.code for item in findings) == {"annotations.duplicate_id": REFERENCES.value - 2}
    assert len({item.pointer for item in findings}) == REFERENCES.value - 2


# --- the part-file bound of the profile check ------------------------------------------------------------


def _opened(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Each part folder whose part.yaml the record reader opens, from now on."""
    opened: list[str] = []
    original = store._Reader._part

    def spy(reader: Any, name: str) -> Any:
        opened.append(name)
        return original(reader, name)

    monkeypatch.setattr(store._Reader, "_part", spy)
    return opened


@pytest.mark.usefixtures("small_part_files")
def test_a_record_past_the_part_file_bound_gives_one_work_limit_and_nothing_else(
    printing: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _printing_parts(printing, PART_FILES.value + 1)
    opened = _opened(monkeypatch)
    assert [
        (item.code, item.severity.value, item.path, item.subject) for item in check_profile(printing)
    ] == [(WORK_LIMIT, "error", PARTS, "record.max_profile_part_files")]
    assert opened == []


def test_a_part_added_after_the_parts_are_counted_is_never_read(
    printing: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A normal edit adds a part past the bound once the parts folder is listed: the check reads no more parts than
    the bound, since it counts and reads them from one listing."""
    bound = WorkLimit(store.PROFILE_PART_FILES.name, 3, store.PROFILE_PART_FILES.counted)
    monkeypatch.setattr(check, "PROFILE_PART_FILES", bound)
    _printing_parts(printing, bound.value)
    source = (printing / PARTS / "LMP-0001" / "part.yaml").read_text(encoding="utf-8")
    listed = store._part_folders

    def list_then_add(*args: Any) -> Any:
        found = listed(*args)
        added = printing / PARTS / "LMP-0004"
        if not added.exists():
            added.mkdir()
            (added / "part.yaml").write_text(source.replace("LMP-0001", "LMP-0004"), encoding="utf-8")
        return found

    patch_store(monkeypatch, "_part_folders", list_then_add)
    opened = _opened(monkeypatch)
    findings = check_profile(printing)
    assert len(opened) <= bound.value
    assert Counter(item.code for item in findings) == {"profile.conflict": len(opened)}


def test_a_part_file_saved_into_a_listed_empty_folder_after_the_count_is_never_opened(
    printing: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """At the bound, an empty part folder is listed with the parts, and an editor saves a part.yaml into it once
    they are counted: the pass reads the part files it counted and no other, so that file is never opened."""
    bound = WorkLimit(store.PROFILE_PART_FILES.name, 3, store.PROFILE_PART_FILES.counted)
    monkeypatch.setattr(check, "PROFILE_PART_FILES", bound)
    _printing_parts(printing, bound.value)
    empty = printing / PARTS / "LMP-0004"
    empty.mkdir()
    source = (printing / PARTS / "LMP-0001" / "part.yaml").read_text(encoding="utf-8")
    original = store._Reader._part
    opened: list[str] = []

    def save_then_read(reader: Any, name: str) -> Any:
        if not (empty / "part.yaml").exists():  # the first read comes after the count
            (empty / "part.yaml").write_text(source.replace("LMP-0001", "LMP-0004"), encoding="utf-8")
        opened.append(name)
        return original(reader, name)

    monkeypatch.setattr(store._Reader, "_part", save_then_read)
    findings = check_profile(printing)
    assert "LMP-0004" not in opened
    assert Counter(item.code for item in findings) == {"profile.conflict": bound.value}


@pytest.mark.usefixtures("small_part_files")
def test_a_record_at_the_part_file_bound_gives_one_conflict_per_part(printing: Path) -> None:
    _printing_parts(printing, PART_FILES.value)
    findings = check_profile(printing)
    assert Counter(item.code for item in findings) == {"profile.conflict": PART_FILES.value}
    assert len({(item.path, item.pointer) for item in findings}) == PART_FILES.value


# --- the lamp arm stays under every bound ----------------------------------------------------------------


def test_the_lamp_arm_with_its_annotations_stays_under_every_bound(printing: Path) -> None:
    shutil.copyfile(FIXTURE, sourced(printing) / ANNOTATIONS)
    assert check_profile(printing) == []
    assert WORK_LIMIT not in {item.code for item in validate(printing)}
    assert _at(validate(printing), ANNOTATIONS) == []
