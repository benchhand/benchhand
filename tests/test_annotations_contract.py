# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""record/annotations.schema.json (spec 005, B10; FR-034 to FR-039, FR-041, FR-084): the edits document's edit
identity (id, op and a key per entry kind, a note added only), each entry kind's shape, and the derived
AnnotationSet's origin. That an edit id appears once in its set is validate()'s rule
(benchhand_core/record/rules/annotations.py), since the schema can't state it."""

from __future__ import annotations

import json
import shutil
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
from ajv_support import ajv_verdicts
from benchhand_contracts import violations

ANNOTATIONS_ID = "https://benchhand.github.io/benchhand/contracts/record/annotations.schema.json"
SET_ID = f"{ANNOTATIONS_ID}#/$defs/AnnotationSet"
VALIDATOR = Path(__file__).resolve().parents[1] / "ui/shared/contracts/record/annotations.validate.js"
LABEL = {"PN": "LMP-0002", "name": "Lower link", "material": "Aluminum 6061-T6", "finish": "As machined"}
STEP = {"number": 1, "step": "press_base_pin", "adds": ["LMP-0005"], "fasteners": []}


def _edits(kind: str, *edits: dict[str, Any]) -> dict[str, Any]:
    return {"record_version": 3, "sets": {"arm_sub": {kind: list(edits)}}}


def _found(schema_id: str, document: dict[str, Any]) -> list[tuple[str, str]]:
    return [(v.pointer, v.schema_path.rsplit("/", 1)[-1]) for v in violations(schema_id, document)]


def _examples(schema_id: str) -> list[dict[str, Any]]:
    fixture = json.loads(
        files("benchhand_contracts").joinpath("examples/record/annotations.examples.json").read_text()
    )
    [case] = [case for case in fixture["cases"] if case["schema_id"] == schema_id]
    return case["valid"]


ENTRIES: dict[str, tuple[dict[str, Any], Any]] = {
    "groups": (
        {"id": "buy", "kind": "sourcing", "sourcing": {"make_buy": "buy"}, "members": ["LMP-0005"]},
        "buy",
    ),
    "callouts": ({"target": {"PN": "LMP-0002"}, "label": LABEL}, {"PN": "LMP-0002"}),
    "materials": ({"body": {"PN": "LMP-0002"}, "material": "Aluminum 6061-T6"}, {"PN": "LMP-0002"}),
    "finishes": ({"target": {"PN": "LMP-0005"}, "process": "Passivated"}, {"PN": "LMP-0005"}),
    "welds": ({"joint": "J-001", "callout": "Fillet weld 3 mm all round"}, "J-001"),
    "assembly_steps": (STEP, "press_base_pin"),
}


@pytest.mark.parametrize("kind", sorted(ENTRIES))
def test_each_keyed_kind_takes_add_replace_and_remove(kind: str) -> None:
    entry, key = ENTRIES[kind]
    document = _edits(
        kind,
        {"id": "added", "op": "add", "entry": entry},
        {"id": "replaced", "op": "replace", "key": key, "entry": entry},
        {"id": "removed", "op": "remove", "key": key},
    )
    assert _found(ANNOTATIONS_ID, document) == []


@pytest.mark.parametrize("kind", sorted(ENTRIES))
def test_a_replace_without_its_key_is_refused_at_the_edit(kind: str) -> None:
    entry, _ = ENTRIES[kind]
    document = _edits(kind, {"id": "replaced", "op": "replace", "entry": entry})
    assert _found(ANNOTATIONS_ID, document) == [(f"/sets/arm_sub/{kind}/0", "required")]


@pytest.mark.parametrize("kind", sorted(ENTRIES))
def test_an_edit_without_its_id_is_refused_at_the_edit(kind: str) -> None:
    entry, _ = ENTRIES[kind]
    document = _edits(kind, {"op": "add", "entry": entry})
    assert _found(ANNOTATIONS_ID, document) == [(f"/sets/arm_sub/{kind}/0", "required")]


def test_an_add_with_a_key_and_a_remove_with_an_entry_are_refused() -> None:
    entry, key = ENTRIES["groups"]
    document = _edits(
        "groups",
        {"id": "added", "op": "add", "key": key, "entry": entry},
        {"id": "removed", "op": "remove", "key": key, "entry": entry},
    )
    assert sorted(_found(ANNOTATIONS_ID, document)) == [
        ("/sets/arm_sub/groups/0", "not"),
        ("/sets/arm_sub/groups/1", "not"),
    ]


@pytest.mark.parametrize("op", ["replace", "remove"])
def test_a_note_is_added_only(op: str) -> None:
    note = {"scope": "set", "text": "Support the hub on the press bed."}
    assert _found(ANNOTATIONS_ID, _edits("notes", {"id": "note", "op": "add", "entry": note})) == []
    document = _edits("notes", {"id": "note", "op": op, "entry": note})
    assert _found(ANNOTATIONS_ID, document) == [("/sets/arm_sub/notes/0/op", "const")]


@pytest.mark.parametrize("missing", sorted(LABEL))
def test_a_callout_label_holds_the_part_number_name_material_and_finish(missing: str) -> None:
    label = {name: value for name, value in LABEL.items() if name != missing}
    entry = {"target": {"PN": "LMP-0002"}, "label": label}
    document = _edits("callouts", {"id": "callout", "op": "add", "entry": entry})
    assert _found(ANNOTATIONS_ID, document) == [("/sets/arm_sub/callouts/0/entry/label", "required")]


@pytest.mark.parametrize("missing", sorted(STEP))
def test_an_assembly_step_holds_number_step_adds_and_fasteners(missing: str) -> None:
    entry = {name: value for name, value in STEP.items() if name != missing}
    document = _edits("assembly_steps", {"id": "step", "op": "add", "entry": entry})
    assert _found(ANNOTATIONS_ID, document) == [("/sets/arm_sub/assembly_steps/0/entry", "required")]


def test_a_callout_feature_names_its_kind_from_the_callout_kinds() -> None:
    target = {"PN": "LMP-0002", "feature": {"feature": "elbow_bore"}, "feature_kind": "fit"}
    entry = {"target": target, "label": LABEL}
    assert _found(ANNOTATIONS_ID, _edits("callouts", {"id": "c", "op": "add", "entry": entry})) == []
    unnamed = {"target": {"PN": "LMP-0002", "feature": {"feature": "elbow_bore"}}, "label": LABEL}
    assert _found(ANNOTATIONS_ID, _edits("callouts", {"id": "c", "op": "add", "entry": unnamed})) == [
        ("/sets/arm_sub/callouts/0/entry/target", "dependentRequired")
    ]
    chamfer = {"target": target | {"feature_kind": "chamfer"}, "label": LABEL}
    assert _found(ANNOTATIONS_ID, _edits("callouts", {"id": "c", "op": "add", "entry": chamfer})) == [
        ("/sets/arm_sub/callouts/0/entry/target/feature_kind", "enum")
    ]


def test_a_finish_is_a_roughness_or_a_named_process_and_not_both() -> None:
    target = {"PN": "LMP-0001", "feature": {"feature": "bed_face"}}
    rough = {"target": target, "roughness": {"value": 6.3, "units": "um"}}
    both = rough | {"process": "Deburr"}
    assert _found(ANNOTATIONS_ID, _edits("finishes", {"id": "f", "op": "add", "entry": rough})) == []
    assert _found(ANNOTATIONS_ID, _edits("finishes", {"id": "f", "op": "add", "entry": both})) == [
        ("/sets/arm_sub/finishes/0/entry", "oneOf")
    ]


def test_sourcing_refers_to_record_part_and_only_a_sourcing_group_states_it() -> None:
    def group(**changes: Any) -> dict[str, Any]:
        entry = ENTRIES["groups"][0] | changes
        return _edits("groups", {"id": "group", "op": "add", "entry": entry})

    assert _found(ANNOTATIONS_ID, group(sourcing={"make_buy": "existing"})) == []
    assert _found(ANNOTATIONS_ID, group(sourcing={"make_buy": "buy", "purchased_class": "fasteners"})) == []
    at = "/sets/arm_sub/groups/0/entry"
    assert _found(ANNOTATIONS_ID, group(sourcing={"make_buy": "bought"})) == [
        (f"{at}/sourcing/make_buy", "enum")
    ]
    assert _found(ANNOTATIONS_ID, group(sourcing={"make_buy": "make", "purchased_class": "fasteners"})) == [
        (f"{at}/sourcing/make_buy", "const")
    ]
    assert _found(ANNOTATIONS_ID, group(kind="reference")) == [(at, "not")]


def test_a_subject_is_a_part_number_or_a_subassembly_id() -> None:
    entry, _ = ENTRIES["materials"]
    edit_set = {"materials": [{"id": "m", "op": "add", "entry": entry}]}
    assert (
        _found(ANNOTATIONS_ID, {"record_version": 3, "sets": {"LMP-0002": edit_set, "arm_sub": edit_set}})
        == []
    )
    assert _found(ANNOTATIONS_ID, {"record_version": 3, "sets": {"Arm Sub": edit_set}}) == [
        ("/sets/Arm Sub", "anyOf")
    ]


def test_an_edited_entry_of_the_set_names_its_edit_and_a_derived_one_none() -> None:
    entry, _ = ENTRIES["materials"]
    base = {key: [] for key in ("groups", "callouts", "finishes", "notes", "welds", "assembly_steps")}

    def annotation_set(*materials: dict[str, Any]) -> dict[str, Any]:
        return {"subject": "LMP-0002", **base, "materials": list(materials)}

    valid = annotation_set(
        {"origin": "derived", "entry": entry}, {"origin": "edited", "edit": "m", "entry": entry}
    )
    assert _found(SET_ID, valid) == []
    assert _found(SET_ID, annotation_set({"origin": "edited", "entry": entry})) == [
        ("/materials/0", "required")
    ]
    assert _found(SET_ID, annotation_set({"origin": "derived", "edit": "m", "entry": entry})) == [
        ("/materials/0", "not")
    ]


def test_the_published_examples_validate() -> None:
    edits = _examples(ANNOTATIONS_ID)
    sets = _examples(SET_ID)
    assert [_found(ANNOTATIONS_ID, document) for document in edits] == [[]]
    assert [_found(SET_ID, document) for document in sets] == [[]]
    assert {document["subject"] for document in sets} == {"arm_sub"}


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_the_ajv_annotations_validator_agrees_on_edit_identity() -> None:
    entry, key = ENTRIES["groups"]
    note = {"scope": "set", "text": "A note."}
    instances = [
        _edits("groups", {"id": "g", "op": "replace", "key": key, "entry": entry}),
        _edits("groups", {"op": "add", "entry": entry}),
        _edits("groups", {"id": "g", "op": "replace", "entry": entry}),
        _edits("notes", {"id": "n", "op": "replace", "entry": note}),
    ]
    assert ajv_verdicts(VALIDATOR, instances) == [True, False, False, False]
