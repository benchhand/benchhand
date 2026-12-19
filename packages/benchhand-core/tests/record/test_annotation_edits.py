# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""design/annotations.yaml, the optional annotation edits (spec 005, B10; FR-034, FR-041, FR-042, FR-084): the
reader takes it through record/annotations, and validate() refuses an edit id that its set repeats. The fixture is
the lamp-arm record's edits, SC-008's fixture assembly."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_core.record import documents
from benchhand_core.record.finding import Finding
from benchhand_core.record.store import read_record
from benchhand_core.record.validate import validate

from record.annotation_support import sourced

FIXTURE = Path(__file__).parent / "annotation_fixtures" / "annotations.yaml"
ANNOTATIONS = "design/annotations.yaml"
ENTRY_KINDS = {"groups", "callouts", "materials", "finishes", "notes", "welds", "assembly_steps"}


@pytest.fixture
def lamp_arm(lamp_arm: Path) -> Path:
    """The lamp arm with spec 006's sourcing the fixture names: purchased-part classes and existing equipment."""
    return sourced(lamp_arm)


def _write(root: Path, document: Any) -> None:
    (root / ANNOTATIONS).write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")


def _fixture() -> dict[str, Any]:
    return yaml.safe_load(FIXTURE.read_text(encoding="utf-8"))


def _at_annotations(findings: list[Finding]) -> list[tuple[str, str, str | None, str | None]]:
    return [(f.code, f.severity.value, f.subject, f.pointer) for f in findings if f.path == ANNOTATIONS]


def test_the_document_is_design_annotations_yaml_and_a_parsed_record_yaml() -> None:
    assert (documents.ANNOTATIONS.path, documents.ANNOTATIONS.contract) == (ANNOTATIONS, "annotations")
    assert documents.is_parsed_yaml(ANNOTATIONS)
    assert documents.is_parsed_yaml(documents.legacy(ANNOTATIONS))


def test_the_fixture_holds_every_entry_kind_and_every_op() -> None:
    edits = [edit for edit_set in _fixture()["sets"].values() for kind in edit_set for edit in edit_set[kind]]
    kinds = {kind for edit_set in _fixture()["sets"].values() for kind in edit_set}
    assert kinds == ENTRY_KINDS
    assert {edit["op"] for edit in edits} == {"add", "replace", "remove"}


def test_the_fixture_assembly_annotations_validate_with_no_finding(lamp_arm: Path) -> None:
    without = validate(lamp_arm)
    shutil.copyfile(FIXTURE, lamp_arm / ANNOTATIONS)
    read = read_record(lamp_arm)
    assert read.annotations is not None
    assert sorted(read.annotations.sets) == ["LMP-0001", "arm_sub", "base_sub"]
    assert validate(lamp_arm) == without


def test_a_record_without_annotations_yaml_validates_with_no_annotation_finding(lamp_arm: Path) -> None:
    assert read_record(lamp_arm).annotations is None
    assert _at_annotations(validate(lamp_arm)) == []


def test_two_edits_with_one_id_in_a_set_are_refused_at_the_repeat(lamp_arm: Path) -> None:
    document = _fixture()
    document["sets"]["LMP-0001"]["welds"][1]["id"] = "base_material"
    _write(lamp_arm, document)
    assert _at_annotations(validate(lamp_arm)) == [
        ("annotations.duplicate_id", "error", "base_material", "/sets/LMP-0001/welds/1/id")
    ]


def test_one_edit_id_in_two_sets_is_not_a_repeat(lamp_arm: Path) -> None:
    document = _fixture()
    document["sets"]["LMP-0001"]["welds"][0]["id"] = "buy_pins"
    _write(lamp_arm, document)
    assert _at_annotations(validate(lamp_arm)) == []


@pytest.mark.parametrize(
    ("change", "pointer"),
    [
        pytest.param(
            lambda d: d["sets"]["arm_sub"]["groups"][0].pop("id"), "/sets/arm_sub/groups/0", id="no-id"
        ),
        pytest.param(
            lambda d: d["sets"]["arm_sub"]["groups"][1].pop("key"),
            "/sets/arm_sub/groups/1",
            id="replace-no-key",
        ),
        pytest.param(
            lambda d: d["sets"]["arm_sub"]["notes"][0].update(op="replace"),
            "/sets/arm_sub/notes/0/op",
            id="note-replace",
        ),
    ],
)
def test_a_malformed_edit_is_a_contract_finding_at_its_pointer(
    lamp_arm: Path, change: Any, pointer: str
) -> None:
    document = _fixture()
    change(document)
    _write(lamp_arm, document)
    assert _at_annotations(validate(lamp_arm)) == [("record.schema", "error", None, pointer)]
