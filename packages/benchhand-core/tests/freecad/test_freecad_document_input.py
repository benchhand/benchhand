# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The scene of a built version, as ``cad-app/document-export`` takes it (design-v8.7 §22, O26, C-45; M4.18)."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from benchhand_contracts import Finding
from benchhand_contracts.models.config.benchhand_schema import BenchhandConfig
from benchhand_contracts.models.provider.protocol_schema import CadAppDocumentExportInput
from benchhand_core.freecad.document_input import (
    DOCUMENT_NAME_CHARS,
    document_input,
    document_name,
    document_name_refusal,
    document_role,
    project_name,
)
from benchhand_core.project.checks.loaded import load_project
from repo_support import CHECKOUT

LAMP_FDM = CHECKOUT / "tests" / "fixtures" / "lamp-fdm"
COMMIT = "3f2a9c1e7b5d4086a1c2e3f4051627384950a1b2"
PARTS = ["LMP-0001", "LMP-0003", "LMP-0004", "LMP-0008", "LMP-0009", "LMP-0010"]
STEPS = {pn: Path(f"/job/step/{pn}.step") for pn in PARTS}


def lamp_scene(
    source: Path = LAMP_FDM, steps: dict[str, Path] = STEPS
) -> CadAppDocumentExportInput | Finding:
    return document_input(load_project(source), "lamp-fdm", ("0.1.0", COMMIT), steps)


def copied(tmp_path: Path) -> Path:
    return Path(shutil.copytree(LAMP_FDM, tmp_path / "lamp-fdm"))


@pytest.mark.parametrize(
    ("path", "name"),
    [
        ("lamp-fdm", "lamp-fdm"),
        ("hw/lamp-fdm", "lamp-fdm"),
        ("hw/lamp:rev-b", "lamp:rev-b"),
        ("hw/a b", "a b"),
    ],
)
def test_the_project_is_named_by_the_last_segment_of_its_saved_path_verbatim(path: str, name: str) -> None:
    assert project_name(path) == name
    assert document_role(name) == f"cad/{name}.FCStd"


@pytest.mark.parametrize("path", [".", "hw/..", "hw/a\\b", "hw/a\tb"])
def test_a_project_at_the_root_or_of_no_plain_name_has_no_name(path: str) -> None:
    assert project_name(path) is None


def test_the_lamp_scene_holds_its_version_its_parts_with_titles_materials_and_steps() -> None:
    scene = lamp_scene()

    assert isinstance(scene, CadAppDocumentExportInput), scene
    assert (scene.project, scene.version.name, scene.version.commit) == ("lamp-fdm", "0.1.0", COMMIT)
    parts = {part.pn: part.model_dump(mode="json", exclude_none=True) for part in scene.parts}
    assert list(parts) == PARTS
    assert parts["LMP-0001"] == {
        "pn": "LMP-0001",
        "title": "Base plate and pivot boss",
        "supply": "make",
        "material": {"name": "PETG", "density_g_cm3": 1.27},
        "step": "/job/step/LMP-0001.step",
    }
    assert parts["LMP-0010"]["material"] == {"name": "Brass", "density_g_cm3": 8.5}


def test_the_lamp_scene_holds_each_subassembly_occurrence_and_joint() -> None:
    scene = lamp_scene()

    assert isinstance(scene, CadAppDocumentExportInput), scene
    assert [(sub.id, sub.title[:15], sub.parent) for sub in scene.subassemblies] == [
        ("arm_sub", "Arm subassembly", None),
        ("base_sub", "Base subassembl", None),
    ]
    occurrences = {each.id: each.model_dump(mode="json", exclude_none=True) for each in scene.occurrences}
    assert occurrences["base"] == {
        "id": "base",
        "pn": "LMP-0001",
        "parent": "base_sub",
        "at": [0.0, 0.0, 0.0],
        "rot": {"axis": [0.0, 0.0, 1.0], "deg": 0.0},
        "role": "product",
    }
    assert occurrences["upper-link"]["role"] == "context"  # LMP-0003 is an existing part
    assert [joint.id for joint in scene.joints] == ["j-003", "j-007", "j-008", "j-009"]
    assert scene.joints[0].model_dump(mode="json") == {
        "id": "j-003",
        "type": "revolute",
        "parent": "upper-link",
        "child": "head",
        "axis": [0.0, 1.0, 0.0],
        "origin": [360.0, 0.0, 40.0],
        "nominal": 0.0,
        "range": [-45.0, 45.0],
    }


def test_an_occurrence_keeps_its_at_and_rot_and_a_part_its_own_density(tmp_path: Path) -> None:
    source = copied(tmp_path)
    assembly = source / "assembly.toml"
    assembly.write_text(
        assembly.read_text().replace(
            'pn = "LMP-0004"\nparent = "arm_sub"',
            'pn = "LMP-0004"\nparent = "arm_sub"\nat = [360, 0, 40]\nrot = { axis = [0, 1, 0], deg = 30 }',
        )
    )
    part = source / "parts" / "LMP-0001" / "part.toml"
    part.write_text(part.read_text().replace('material = "petg"', 'material = "petg"\ndensity_g_cm3 = 1.25'))

    scene = lamp_scene(source)

    assert isinstance(scene, CadAppDocumentExportInput), scene
    head = next(each for each in scene.occurrences if each.id == "head")
    assert (head.at, head.rot.axis, head.rot.deg) == ([360.0, 0.0, 40.0], [0.0, 1.0, 0.0], 30.0)
    assert scene.parts[0].material is not None
    assert (scene.parts[0].material.name, scene.parts[0].material.density_g_cm3) == ("PETG", 1.25)


def test_a_part_whose_material_isnt_in_materials_toml_gives_no_scene(tmp_path: Path) -> None:
    source = copied(tmp_path)
    part = source / "parts" / "LMP-0001" / "part.toml"
    part.write_text(part.read_text().replace('material = "petg"', 'material = "pla"'))

    refused = lamp_scene(source)

    assert isinstance(refused, Finding)
    assert (refused.code, refused.path) == ("build.document_refused", "parts/LMP-0001/part.toml")
    assert "pla" in refused.message


def test_a_placed_part_with_no_verified_step_gives_no_scene() -> None:
    refused = lamp_scene(steps={pn: step for pn, step in STEPS.items() if pn != "LMP-0009"})

    assert isinstance(refused, Finding)
    assert (refused.code, refused.path) == ("build.document_refused", "parts/LMP-0009/part.toml")


ID = "01KDQ7Y1Z8M0V2R3S4T5W6X7Y8"


@pytest.mark.parametrize(
    ("path", "project", "expected"),
    [
        ("lamp-fdm", {"id": ID, "title": "Lamp arm"}, "lamp-fdm"),
        (".", {"id": ID, "title": "Lamp arm"}, ID),
        (".", {"title": "  Lamp arm, rev. B!"}, "lamp-arm-rev-b"),
        (".", {"title": "***"}, None),
        (".", {}, None),
    ],
)
def test_a_root_project_names_its_document_after_its_id_else_its_title_and_a_subfolder_by_its_name(
    path: str, project: dict[str, str], expected: str | None
) -> None:
    """Lead ruling D12 (bead bhn-mwgjv): at the repository's root the manifest's project path has no name, so the
    document takes ``[project] id``, else a slug of ``[project] title``; below the root, the path's last segment
    (design-v8.7 \u00a722). The repository folder's name is never one of them."""
    settings = BenchhandConfig.model_validate({"project": project})
    assert document_name(path, settings) == expected
    assert document_name(".", None) is None


@pytest.mark.parametrize("letters", [DOCUMENT_NAME_CHARS, DOCUMENT_NAME_CHARS + 1, 400])
def test_a_title_slug_is_cut_to_the_most_a_document_name_holds_and_never_ends_in_a_dash(letters: int) -> None:
    settings = BenchhandConfig.model_validate({"project": {"title": "a" * letters}})

    name = document_name(".", settings)

    assert name == "a" * DOCUMENT_NAME_CHARS
    assert document_name_refusal(name or "") is None
    dashed = BenchhandConfig.model_validate({"project": {"title": "a" * (DOCUMENT_NAME_CHARS - 1) + " b"}})
    assert document_name(".", dashed) == "a" * (DOCUMENT_NAME_CHARS - 1)


@pytest.mark.parametrize(
    ("name", "refused"),
    [
        ("a" * DOCUMENT_NAME_CHARS, False),
        ("a" * (DOCUMENT_NAME_CHARS + 1), True),
        ("\U0001d538" * 56 + "aaa", False),
        ("\U0001d538" * 56 + "aaaa", True),
    ],
)
def test_a_document_name_is_refused_past_128_characters_or_227_bytes(name: str, refused: bool) -> None:
    assert (document_name_refusal(name) is not None) is refused
