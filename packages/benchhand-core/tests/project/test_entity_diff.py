# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The entity diff over two versions' entity documents, each change with its old and new values and the bump
reason of M2.6's table (design-v8.7 §4; design-v4 §8, the ``entity`` level; bead bhn-gp6tx.17, M2.11a).

Each side is a capture of ``lamp-fdm`` derived as a save derives it. A cable clip that no interface names, LMP-0011,
is added, so a parameter change has no interface to touch; LMP-0004, the head that the fit interfaces IF-003, IF-005
and IF-006 name, gives ``semver.interface_part_touched`` and ``semver.fit_material_changed``. A side whose entity
document isn't what a save writes is ``version.entities_damaged``."""

from __future__ import annotations

import dataclasses
import json
from collections.abc import Mapping
from pathlib import Path

from benchhand_contracts import Finding
from benchhand_contracts.models.store.manifest_schema import ManifestBumpLevel, ManifestBumpReason
from benchhand_core.middleware.digest import canonical_json
from benchhand_core.project.manifest import DerivedVersion, derive_version
from benchhand_core.project.suggest import EntityChange, EntityDiff, diff_entities, suggest

from .test_suggest import BASELINE, BUSHING, FRAMED, MACHINES, replace
from .test_suggest import LAMP as SUGGEST_LAMP

LAMP_FDM = Path(__file__).resolve().parents[4] / "tests" / "fixtures" / "lamp-fdm"
ENTITIES = ".benchhand/version/entities/"
CLIP = 'title = "Cable clip"\nsupply = "make"\nmaterial = "petg"\nprocess = "fdm"\nmodel = "model.py"\n\n[parameters]\nwidth = 6.0\n'
PATCH, MINOR = ManifestBumpLevel.patch, ManifestBumpLevel.minor


def _lamp() -> dict[str, bytes]:
    files = {
        path.relative_to(LAMP_FDM).as_posix(): path.read_bytes()
        for path in LAMP_FDM.rglob("*")
        if path.is_file()
    }
    files["parts/LMP-0011/part.toml"] = CLIP.encode()
    files["parts/LMP-0011/model.py"] = b"WIDTH = 6.0\n"
    return files


LAMP = _lamp()


def _documents(capture: Mapping[str, bytes]) -> dict[str, bytes]:
    derived = derive_version(capture)
    assert isinstance(derived, DerivedVersion), derived
    return derived.documents


BEFORE = _documents(LAMP)


def _edited(path: str, old: str, new: str) -> dict[str, bytes]:
    files = dict(LAMP)
    text = files[path].decode()
    assert old in text
    files[path] = text.replace(old, new, 1).encode()
    return _documents(files)


def _diff(after: Mapping[str, bytes], before: Mapping[str, bytes] = BEFORE) -> EntityDiff:
    result = diff_entities(before, after)
    assert isinstance(result, EntityDiff), result
    return result


def _reason(
    code: str, bump: ManifestBumpLevel, subject: str, *, ambiguous: bool = False
) -> ManifestBumpReason:
    return ManifestBumpReason(code=code, bump=bump, subject=subject, ambiguous=True if ambiguous else None)


def test_a_changed_parameter_shows_its_old_and_new_value_with_its_bump_reason() -> None:
    diff = _diff(_edited("parts/LMP-0011/part.toml", "width = 6.0", "width = 6.5"))
    reason = _reason("semver.parameter_changed", PATCH, "LMP-0011/width")
    assert diff.changes == (
        EntityChange("parameter", "LMP-0011/width", "value", "changed", 6, 6.5, (reason,)),
    )
    assert (diff.reasons, diff.bump) == ((reason,), PATCH)


def test_a_parameter_of_a_part_an_interface_names_also_gives_interface_part_touched() -> None:
    diff = _diff(_edited("parts/LMP-0004/part.toml", "knuckle_r = 9.0", "knuckle_r = 9.5"))
    changed = _reason("semver.parameter_changed", PATCH, "LMP-0004/knuckle_r")
    touched = _reason("semver.interface_part_touched", PATCH, "LMP-0004/knuckle_r", ambiguous=True)
    [change] = diff.changes
    assert (change.field, change.before, change.after, change.reasons) == (
        "value",
        9,
        9.5,
        (touched, changed),
    )
    # The diff's own reasons name the part, as the suggestion does.
    assert diff.reasons == (
        _reason("semver.interface_part_touched", PATCH, "LMP-0004", ambiguous=True),
        changed,
    )


def test_a_fitted_parts_material_change_carries_both_rows_of_the_table() -> None:
    diff = _diff(_edited("parts/LMP-0004/part.toml", 'material = "petg"', 'material = "pla"'))
    [change] = diff.changes
    assert (change.kind, change.key, change.field, change.op) == ("part", "LMP-0004", "material", "changed")
    assert (change.before, change.after) == ("petg", "pla")
    assert change.reasons == (
        _reason("semver.fit_material_changed", MINOR, "LMP-0004", ambiguous=True),
        _reason("semver.part_changed", MINOR, "LMP-0004"),
    )


def test_a_field_added_to_an_entity_reads_added_with_no_old_value() -> None:
    diff = _diff(
        _edited("parts/LMP-0011/part.toml", 'process = "fdm"\n', 'process = "fdm"\nfinish = "Matte"\n')
    )
    reason = _reason("semver.part_changed", PATCH, "LMP-0011")
    assert diff.changes == (EntityChange("part", "LMP-0011", "finish", "added", None, "Matte", (reason,)),)


def test_an_entity_added_or_removed_is_one_change_of_the_whole_document() -> None:
    files = dict(LAMP)
    del files["parts/LMP-0011/part.toml"], files["parts/LMP-0011/model.py"]
    without = _documents(files)
    added = _diff(BEFORE, before=without)
    removed = _diff(without)
    part = [each for each in added.changes if each.kind == "part"]
    assert [(each.key, each.field, each.op, each.before) for each in part] == [
        ("LMP-0011", None, "added", None)
    ]
    assert part[0].after["title"] == "Cable clip"
    assert part[0].reasons == (_reason("semver.part_added", MINOR, "LMP-0011"),)
    gone = [(each.kind, each.key, each.op, each.after) for each in removed.changes]
    assert gone == [("parameter", "LMP-0011/width", "removed", None), ("part", "LMP-0011", "removed", None)]
    assert removed.bump is MINOR


def test_equal_versions_have_no_change_and_no_bump() -> None:
    assert _diff(dict(BEFORE)) == EntityDiff((), (), None)


def test_a_damaged_side_is_refused_and_nothing_is_compared() -> None:
    path = f"{ENTITIES}parameter/LMP-0011/width.json"
    damaged = dict(BEFORE) | {path: b'{"key": "LMP-0011/width"}'}
    for before, after, side in ((damaged, BEFORE, "first"), (BEFORE, damaged, "second")):
        result = diff_entities(before, after)
        assert isinstance(result, Finding), result
        assert (result.code, result.severity.value, result.subject) == (
            "version.entities_damaged",
            "error",
            path,
        )
        assert f"of the {side} version" in result.message


# The P1 regressions of review round 1 of the entity diff (#1042).


def _regrouped(old: str, new: str) -> EntityDiff:
    """The diff from ``FRAMED``, the suggester's capture with frames no occurrence sits in, to that capture with
    ``old`` in ``assembly.toml`` replaced by ``new``."""
    capture = dict(FRAMED)
    replace("assembly.toml", old, new)(capture)
    return _diff(_documents(capture), _documents(FRAMED))


def _change_of(diff: EntityDiff, kind: str, key: str, name: str | None) -> EntityChange:
    [change] = [each for each in diff.changes if (each.kind, each.key, each.field) == (kind, key, name)]
    return change


def test_a_regroup_into_a_context_subassembly_carries_its_minor_role_change_on_the_parent_change() -> None:
    diff = _regrouped(BUSHING, BUSHING.replace("base_sub", "context_sub"))

    change = _change_of(diff, "occurrence", "base-bushing", "parent")
    assert (change.before, change.after) == ("base_sub", "context_sub")
    assert change.reasons == (_reason("semver.occurrence_changed", MINOR, "base-bushing"),)
    assert diff.bump is MINOR


def test_a_regroup_that_moves_one_end_of_a_fit_carries_the_fit_on_the_parent_change() -> None:
    diff = _regrouped(BUSHING, BUSHING.replace("base_sub", "shift_sub"))

    change = _change_of(diff, "occurrence", "base-bushing", "parent")
    assert change.reasons == (
        _reason("semver.interface_fit_moved", PATCH, "IF-001", ambiguous=True),
        _reason("semver.occurrence_changed", PATCH, "base-bushing"),
    )


def test_a_regroup_to_the_same_world_pose_and_role_stays_a_plain_patch() -> None:
    diff = _regrouped(BUSHING, BUSHING.replace("base_sub", "shift_sub") + "at = [-10, 0, 0]\n")

    patch = _reason("semver.occurrence_changed", PATCH, "base-bushing")
    assert [(each.field, each.op, each.reasons) for each in diff.changes] == [
        ("at", "added", (patch,)),
        ("parent", "changed", (patch,)),
    ]
    assert (diff.reasons, diff.bump) == ((patch,), PATCH)


def test_one_coordinate_of_a_vector_is_one_change_with_its_index() -> None:
    shift = '[occurrence.shift]\nsub = "shift_sub"\nparent = "base_sub"\nat = [10, 0, 0]\n'
    diff = _regrouped(shift, shift.replace("at = [10, 0, 0]", "at = [10, 5, 0]"))

    [change] = [each for each in diff.changes if each.field == "at"]
    assert (change.key, change.index, change.op, change.before, change.after) == ("shift", 1, "changed", 0, 5)


def test_a_fitted_part_kept_raw_is_one_whole_change_and_its_unchanged_material_no_reason() -> None:
    """A reserved name at the top of ``part.toml`` keeps the part whole under ``raw``: its material is the same
    there, so the change is the document's alone."""
    diff = _diff(
        _edited("parts/LMP-0004/part.toml", 'material = "petg"\n', 'material = "petg"\nkey = "typo"\n')
    )

    [change] = diff.changes
    assert (change.kind, change.key, change.field, change.op) == ("part", "LMP-0004", None, "changed")
    assert change.reasons == (_reason("semver.part_changed", MINOR, "LMP-0004"),)
    assert "semver.fit_material_changed" not in [reason.code for reason in diff.reasons]


def _without_input(documents: Mapping[str, bytes]) -> tuple[str, dict[str, bytes]]:
    """``documents`` with one real input binding's ``input`` removed, re-encoded as a save encodes it."""
    [path] = [each for each in documents if each.startswith(f"{ENTITIES}input/")]
    document = json.loads(documents[path])
    del document["input"]
    return path, dict(documents) | {path: canonical_json(document)}


def test_a_binding_without_its_input_is_a_damaged_side_not_a_removed_field() -> None:
    path, damaged = _without_input(BEFORE)

    for before, after in ((damaged, BEFORE), (BEFORE, damaged)):
        result = diff_entities(before, after)
        assert isinstance(result, Finding), result
        assert (result.code, result.subject) == ("version.entities_damaged", path)


def test_a_baseline_with_a_binding_without_its_input_is_previous_damaged() -> None:
    path, damaged = _without_input(BASELINE.documents)
    derived = derive_version(SUGGEST_LAMP)
    assert isinstance(derived, DerivedVersion), derived

    result = suggest(derived, MACHINES, dataclasses.replace(BASELINE, documents=damaged))

    assert isinstance(result, Finding), result
    assert (result.code, result.subject) == ("save.previous_damaged", path)


# The regressions of the review of the first fixes (#1055).


def _schema(documents: Mapping[str, bytes], path: str, schema: str, **fields: object) -> dict[str, bytes]:
    """``documents`` with the document at ``path`` given ``schema`` and ``fields``, re-encoded as a save encodes it."""
    document = json.loads(documents[path]) | {"schema": schema} | fields
    return dict(documents) | {path: canonical_json(document)}


def test_an_entity_of_a_schema_this_benchhand_doesnt_read_is_one_whole_change_on_both_sides() -> None:
    """Both sides hold ``benchhand.occurrence/2``, a later version: its fields aren't this benchhand's to compare,
    so the change is the whole document's, with its kind's reason and none of a field or a placement."""
    path = f"{ENTITIES}occurrence/base-bushing.json"
    before = _schema(BEFORE, path, "benchhand.occurrence/2")
    after = _schema(BEFORE, path, "benchhand.occurrence/2", at=[0, 0, 5])

    diff = _diff(after, before)

    [change] = diff.changes
    assert (change.kind, change.key, change.field, change.op) == (
        "occurrence",
        "base-bushing",
        None,
        "changed",
    )
    assert change.reasons == (_reason("semver.occurrence_changed", MINOR, "base-bushing"),)
    assert (diff.reasons, diff.bump) == (change.reasons, MINOR)


def test_a_fit_a_regroup_moves_is_credited_to_the_regroup_not_to_an_independent_move() -> None:
    """The bushing's regroup into the shifted frame moves IF-001; ``pair-r`` moves too, but it places an empty
    frame no end of IF-001 sits in, so its change carries only its own reason."""
    capture = dict(FRAMED)
    replace("assembly.toml", BUSHING, BUSHING.replace("base_sub", "shift_sub"))(capture)
    replace("assembly.toml", "at = [0, 100, 0]", "at = [0, 120, 0]")(capture)

    diff = _diff(_documents(capture), _documents(FRAMED))

    fit = _reason("semver.interface_fit_moved", PATCH, "IF-001", ambiguous=True)
    assert fit in _change_of(diff, "occurrence", "base-bushing", "parent").reasons
    [moved] = [each for each in diff.changes if each.key == "pair-r"]
    assert (moved.field, moved.index) == ("at", 1)
    assert moved.reasons == (_reason("semver.occurrence_changed", PATCH, "pair-r"),)
