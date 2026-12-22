# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A version's derived documents: the entity documents, the manifest and the part revisions (design-v8.7 §§2, 3;
bead bhn-gp6tx.5, M2.4).

``lamp-fdm`` derives to the committed goldens, one per entity kind. The manifest names the TOML parser and the
sha256 of the font input, and LMP-0001's revision holds that hash. A value RFC 8785 can't hold, such as a parameter
of 2^60, is ``save.invalid`` naming it, and nothing is hashed [C-58]."""

from __future__ import annotations

import json
import platform
import shutil
from pathlib import Path

import pytest
from benchhand_contracts import violations
from benchhand_core.middleware.digest import canonical_json
from benchhand_core.project.entities import KINDS, Unrepresentable, derive_entities
from benchhand_core.project.manifest import (
    ENTITIES_DIR,
    DerivedVersion,
    derive_version,
    manifest_bytes,
    version_manifest,
)

LAMP_FDM = Path(__file__).resolve().parents[4] / "tests" / "fixtures" / "lamp-fdm"
GOLDENS = Path(__file__).resolve().parent / "goldens" / "lamp-fdm"
FONT_SHA256 = "2f529a3e60c007979d95d29794c3660694217fb882429fb33919d2245fe969e9"
PROJECT_ID = "01JH0000000000000000000000"
MANIFEST_SCHEMA = "https://benchhand.dev/contracts/store/manifest.schema.json"


def sources(root: Path) -> list[str]:
    return sorted(path.relative_to(root).as_posix() for path in root.rglob("*") if path.is_file())


def derived(root: Path) -> DerivedVersion:
    result = derive_version(root, sources(root))
    assert isinstance(result, DerivedVersion), result
    return result


@pytest.fixture
def lamp(tmp_path: Path) -> Path:
    root = tmp_path / "lamp-fdm"
    shutil.copytree(LAMP_FDM, root)
    return root


@pytest.fixture(scope="module")
def lamp_version() -> DerivedVersion:
    return derived(LAMP_FDM)


@pytest.mark.parametrize("kind", KINDS)
def test_lamp_fdm_entity_documents_equal_the_goldens(lamp_version: DerivedVersion, kind: str) -> None:
    golden = json.loads((GOLDENS / f"{kind}.json").read_text(encoding="utf-8"))
    assert lamp_version.documents[f"{ENTITIES_DIR}/{kind}.json"] == canonical_json(golden)


def test_lamp_fdm_derives_no_other_document_and_no_finding(lamp_version: DerivedVersion) -> None:
    assert sorted(lamp_version.documents) == sorted(f"{ENTITIES_DIR}/{kind}.json" for kind in KINDS)
    assert lamp_version.findings == ()


def test_the_manifest_records_the_toml_parser_and_its_version(lamp_version: DerivedVersion) -> None:
    manifest = json.loads(
        manifest_bytes(version_manifest(lamp_version, project_id=PROJECT_ID, version="0.1.0"))
    )
    assert manifest["parser"] == {"name": "tomllib", "version": platform.python_version()}
    assert manifest["format"] == "benchhand.version/2"
    assert list(violations(MANIFEST_SCHEMA, manifest)) == []


def test_the_font_input_hash_is_in_the_manifest_and_in_lmp_0001_s_revision(
    lamp_version: DerivedVersion,
) -> None:
    manifest = json.loads(
        manifest_bytes(version_manifest(lamp_version, project_id=PROJECT_ID, version="0.1.0"))
    )
    assert manifest["inputs"] == {"font": {"path": "assets/fonts/base-engraving.ttf", "sha256": FONT_SHA256}}
    assert manifest["parts"]["LMP-0001"]["inputs"] == {"font": FONT_SHA256}
    assert manifest["parts"]["LMP-0004"]["inputs"] == {}
    assert sorted(manifest["parts"]["LMP-0001"]["files"]) == [
        "parts/LMP-0001/model.py",
        "parts/LMP-0001/part.toml",
    ]


def test_new_font_bytes_change_only_the_revisions_of_the_parts_that_bind_the_font(lamp: Path) -> None:
    before = derived(lamp)
    (lamp / "assets" / "fonts" / "base-engraving.ttf").write_bytes(b"another font")
    after = derived(lamp)
    changed = sorted(pn for pn in before.parts if before.parts[pn].revision != after.parts[pn].revision)
    assert changed == ["LMP-0001"]


def test_a_parameter_of_2_60_is_save_invalid_naming_it_before_anything_is_hashed(lamp: Path) -> None:
    part = lamp / "parts" / "LMP-0001" / "part.toml"
    part.write_text(part.read_text().replace("radius = 80.0", "radius = 1152921504606846976"))
    # The font is gone, so hashing it would give record.missing: only save.invalid shows nothing was hashed.
    (lamp / "assets" / "fonts" / "base-engraving.ttf").unlink()

    result = derive_version(lamp, sources(lamp))

    assert isinstance(result, Unrepresentable)
    assert [(each.code, each.path, each.subject, each.line) for each in result.findings] == [
        ("save.invalid", "parts/LMP-0001/part.toml", "LMP-0001/radius", 11)
    ]
    assert "parameters.radius" in result.findings[0].message


@pytest.mark.parametrize(
    ("value", "refused"),
    [
        ("9007199254740991", False),
        ("-9007199254740991", False),
        ("9007199254740992", True),
        ("-9007199254740992", True),
        ("nan", True),
        ("-inf", True),
        ("2026-12-22", True),
        ("1.5", False),
    ],
)
def test_only_a_value_rfc_8785_holds_exactly_derives(tmp_path: Path, value: str, refused: bool) -> None:
    (tmp_path / "parts" / "P-0001").mkdir(parents=True)
    (tmp_path / "parts" / "P-0001" / "part.toml").write_text(
        f'title = "x"\nsupply = "buy"\n\n[parameters]\nk = {value}\n'
    )

    result = derive_entities(tmp_path, ["parts/P-0001/part.toml"])

    codes = [each.code for each in result.findings] if isinstance(result, Unrepresentable) else []
    assert codes == (["save.invalid"] if refused else [])


def test_a_part_that_breaks_its_contract_derives_as_its_file_holds_it(lamp: Path) -> None:
    part = lamp / "parts" / "LMP-0003" / "part.toml"
    part.write_text(part.read_text().replace('supply = "existing"', 'supply = "borrowed"'))

    result = derived(lamp)

    assert json.loads(result.documents[f"{ENTITIES_DIR}/parts.json"])["LMP-0003"]["supply"] == "borrowed"
    assert {(each.code, each.path) for each in result.findings} == {
        ("record.schema", "parts/LMP-0003/part.toml")
    }


def test_two_decisions_with_one_id_are_save_invalid(tmp_path: Path) -> None:
    (tmp_path / "decisions").mkdir()
    front = '+++\nid = "DR-001"\ntitle = "Use PETG"\nstatus = "proposed"\ndate = "2026-12-22"\n+++\nBody\n'
    for name in ("DR-001-a.md", "DR-001-b.md"):
        (tmp_path / "decisions" / name).write_text(front)

    result = derive_entities(tmp_path, ["decisions/DR-001-a.md", "decisions/DR-001-b.md"])

    assert isinstance(result, Unrepresentable)
    assert [(each.code, each.path, each.subject, each.line) for each in result.findings] == [
        ("save.invalid", "decisions/DR-001-b.md", "DR-001", 2)
    ]


def test_a_stage_keeps_its_place_in_flow_toml(tmp_path: Path) -> None:
    stages = "".join(
        f'[[stages]]\nid = "{name}"\ntitle = "{name}"\nguides = {{}}\noutputs = []\n\n'
        for name in ("concept", "detail")
    )
    (tmp_path / "flow.toml").write_text(stages)

    result = derive_entities(tmp_path, ["flow.toml"])

    assert not isinstance(result, Unrepresentable)
    assert {key: value["order"] for key, value in result.kinds["stages"].items()} == {
        "concept": 1,
        "detail": 2,
    }
