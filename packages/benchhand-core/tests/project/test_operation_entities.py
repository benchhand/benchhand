# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Assembly operations in the record (design-v8.7 §§2, 4, 14; M4.8): the ``[[operation]]`` tables of the assembly
files merge into one sequence, each ``assembly/<sub>.toml`` in name order and then ``assembly.toml``, each is the
entity ``operation/<id>`` with its place in it, an id given twice is refused, and a step added to a saved
``lamp-fdm-steps`` suggests a patch. A named save of ``lamp-fdm-steps`` with a representable schema failure still
publishes its version, and records ``assembly_operations`` whatever an older ``[save]`` list says."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pygit2
from benchhand_contracts import violations
from benchhand_contracts.models.store.manifest_schema import (
    LineEdge,
    ManifestAuthor,
    ManifestBump,
    ManifestBumpLevel,
)
from benchhand_core.project.assembly import load_assembly
from benchhand_core.project.checks.run import check_project
from benchhand_core.project.entities import Entities, Unrepresentable, derive_entities
from benchhand_core.project.manifest import (
    DerivedVersion,
    PreviousVersion,
    SaveFacts,
    derive_version,
    version_manifest,
)
from benchhand_core.project.suggest import ENTITIES_SCHEMA, Baseline, Suggestion, suggest
from repo_support import CHECKOUT

from .checks.support import edit
from .save_support import World, saved, stopped, tags, world

STEPS = CHECKOUT / "tests" / "fixtures" / "lamp-fdm-steps"
HELD = (
    'retained_by = { status = "unknown", reason = "the head pin and rings that hold the head on the upper link '
    "aren't in lamp-fdm\" }\n"
)
"""lamp-fdm-steps' retained_by of place_head, an open fact."""
SEQUENCE = ["heat_set_base_bushing", "place_head", "heat_set_head_bushing", "heat_set_socket_insert"]
SPLIT_STEP = """[[operation]]
id = "inspect_head"
kind = "inspect"
part = "LMP-0004"
acceptance = { kind = "inspected", features = ["knuckle_seating_face"] }
"""


def capture(**extra: str) -> dict[str, bytes]:
    """The project files of lamp-fdm-steps, by path, with ``extra`` files (``assembly/arm.toml`` as ``arm``)."""
    files = {
        path.relative_to(STEPS).as_posix(): path.read_bytes()
        for path in STEPS.rglob("*")
        if path.is_file() and path.suffix in (".toml", ".py", ".ttf")
    }
    files.update({f"assembly/{name}.toml": text.encode() for name, text in extra.items()})
    return files


def entities(files: dict[str, bytes]) -> Entities:
    derived = derive_entities(files)
    assert isinstance(derived, Entities), derived
    return derived


def test_each_step_is_an_operation_entity_with_its_place_in_the_sequence() -> None:
    operations = entities(capture()).of_kind("operation")

    assert {key: document["order"] for key, document in operations.items()} == {
        step: place for place, step in enumerate(SEQUENCE, start=1)
    }
    assert operations["place_head"] == {
        "schema": "benchhand.operation/1",
        "key": "place_head",
        "order": 2,
        "id": "place_head",
        "kind": "place",
        "part": "LMP-0004",
        "into": "LMP-0003",
        "interface": "IF-006",
        "direction": [0, 0, -1],
        "acceptance": {"kind": "engaged", "features": ["knuckle_seating_face"]},
        "retained_by": {
            "status": "unknown",
            "reason": "the head pin and rings that hold the head on the upper link aren't in lamp-fdm",
        },
        "instructions": ["Set the head's knuckle into the upper link's clevis and hold it there"],
    }
    assert all(violations(ENTITIES_SCHEMA, document) == [] for document in operations.values())


def written(tmp_path: Path, files: dict[str, bytes]) -> Path:
    for path, data in files.items():
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_bytes(data)
    return tmp_path


def test_a_subassembly_file_s_steps_precede_assembly_toml_s_in_the_sequence(tmp_path: Path) -> None:
    """A unit is built before the top installs it, so the sequence takes each assembly/<sub>.toml in name order,
    then assembly.toml."""
    files = capture(arm=SPLIT_STEP)

    loaded = load_assembly(written(tmp_path, files))
    assert loaded.findings == ()
    assert loaded.model is not None and [each.id for each in loaded.model.operation or ()] == [
        "inspect_head",
        *SEQUENCE,
    ]
    assert {key: document["order"] for key, document in entities(files).of_kind("operation").items()} == {
        step: place for place, step in enumerate(["inspect_head", *SEQUENCE], start=1)
    }


def test_split_operation_order_counts_representable_rows_without_ids() -> None:
    """A file whose [[operation]] array has a step without an id stays whole as the assembly entity operation, and
    its steps still take their places in the sequence: the step of the next file is third, as the check counts it."""
    unkeyed = SPLIT_STEP + '\n[[operation]]\nkind = "inspect"\npart = "LMP-0004"\n'
    files = capture(a=unkeyed, b=SPLIT_STEP.replace("inspect_head", "inspect_again"))
    derived = entities(files)

    assert derived.of_kind("assembly")["operation"]["raw"] == [
        {
            "id": "inspect_head",
            "kind": "inspect",
            "part": "LMP-0004",
            "acceptance": {"kind": "inspected", "features": ["knuckle_seating_face"]},
        },
        {"kind": "inspect", "part": "LMP-0004"},
    ]
    assert {key: document["order"] for key, document in derived.of_kind("operation").items()} == {
        "inspect_again": 3,
        **{step: place for place, step in enumerate(SEQUENCE, start=4)},
    }


def test_an_operation_id_given_in_two_files_is_refused(tmp_path: Path) -> None:
    files = capture(arm=SPLIT_STEP.replace("inspect_head", "place_head"))

    loaded = load_assembly(written(tmp_path, files))
    assert (loaded.document, [(each.code, each.path, each.subject) for each in loaded.findings]) == (
        None,
        [
            ("save.invalid", "assembly.toml", "place_head"),
            ("save.invalid", "assembly/arm.toml", "place_head"),
        ],
    )
    refused = derive_entities(files)
    assert isinstance(refused, Unrepresentable)
    assert [(each.code, each.subject) for each in refused.findings] == [("save.invalid", "place_head")] * 2


def _baseline(files: dict[str, bytes]) -> Baseline:
    derived = derive_version(files)
    assert isinstance(derived, DerivedVersion), derived
    facts = SaveFacts(
        project_id="01JH0000000000000000000000",
        project=".",
        version="0.4.0",
        line="main",
        message="Saved",
        author=ManifestAuthor.agent,
        created_at="2026-12-23T10:00:00Z",
        machines={},
        previous=PreviousVersion(
            LineEdge(version="0.3.0", version_commit="4b825dc642cb6eb9a060e54bf8d69288fbee4904"), {}
        ),
        bump=ManifestBump(suggested=ManifestBumpLevel.minor, chosen=ManifestBumpLevel.minor, reasons=[]),
    )
    return Baseline.of(version_manifest(derived, facts), derived.documents)


def _reasons(suggestion: Suggestion) -> list[dict[str, Any]]:
    return [reason.model_dump(mode="json", exclude_none=True) for reason in suggestion.reasons]


def test_adding_a_step_to_a_saved_lamp_fdm_steps_gives_a_patch() -> None:
    saved = capture()
    edited = dict(saved)
    edited["assembly.toml"] += b"\n" + SPLIT_STEP.encode()
    derived = derive_version(edited)
    assert isinstance(derived, DerivedVersion), derived

    suggestion = suggest(derived, {}, _baseline(saved))
    assert isinstance(suggestion, Suggestion), suggestion
    assert (suggestion.suggested, suggestion.bump, _reasons(suggestion)) == (
        "0.4.1",
        ManifestBumpLevel.patch,
        [{"code": "semver.operation_changed", "bump": "patch", "subject": "inspect_head"}],
    )


def _stored_checks(lamp: World, version_commit: str) -> dict[str, dict[str, Any]]:
    """The check results the version commit stores, by check."""
    repo = pygit2.Repository(str(lamp.root))
    tree = repo[version_commit].peel(pygit2.Tree)
    stored = repo[tree[".benchhand/version/checks.json"].id].peel(pygit2.Blob)
    return {each["check"]: each for each in json.loads(stored.data)}


def test_named_save_refuses_the_schema_failure_of_a_place_with_an_invalid_parent(tmp_path: Path) -> None:
    """ADR-0032 §9 as bead bhn-v9chz amends it: a representable schema failure refuses the save. The head's parent
    is a list, which no lookup may take as a key, so how often the head is placed isn't known, and place_head names
    no retainer, so its role isn't known either: the checks give ``schema: fail`` and ``assembly_operations``
    unknown, never a pass, and no version is made."""
    lamp = world(tmp_path, source=STEPS)
    edit(lamp.folder, "assembly.toml", HELD, "")
    edit(
        lamp.folder,
        "assembly.toml",
        'pn = "LMP-0004"\nparent = "arm_sub"\n',
        'pn = "LMP-0004"\nparent = ["arm_sub"]\n',
    )

    refused = stopped(lamp.save())
    assert (refused.finding.code, tags(lamp.root)) == ("save.checks_failed", [])
    stored = {each.check: each for each in check_project(lamp.folder)}
    assert stored["schema"].status.value == "fail"
    assert (stored["assembly_operations"].status.value, stored["assembly_operations"].reason) == (
        "unknown",
        "operation.placements_unknown",
    )


def test_named_save_records_excluded_assembly_operations_with_operation_tables(tmp_path: Path) -> None:
    """design-v8.7 §2 [C-01]: a [save] list from before the check drops nothing. The assembly holds operations, so
    the saved checks hold assembly_operations, unknown with check.excluded, not absent."""
    lamp = world(tmp_path, source=STEPS)
    edit(lamp.folder, "flow.toml", ', "assembly_operations"]', "]")

    version = saved(lamp.save())
    stored = _stored_checks(lamp, str(version.version_commit))
    assert (stored["assembly_operations"]["status"], stored["assembly_operations"]["reason"]) == (
        "unknown",
        "check.excluded",
    )
