# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A version's derived documents: the entity documents, the manifest and the part revisions (design-v8.7 §§2, 3;
design-v4 §§2, 3; bead bhn-gp6tx.5, M2.4).

``lamp-fdm`` derives to the committed goldens, byte for byte: one file per entity, which ``goldens/make_lamp_fdm.py``
wrote from the fixture without the code under test (``goldens/README.md``). The manifest names the TOML parser and
the sha256 of the font input, and LMP-0001's source hash covers it. A part starts at revision A, keeps its letter
while its source hash matches previous's, and advances when it changes. Derivation reads only the capture. A value
RFC 8785 can't hold, such as a parameter of 2^60, is ``save.invalid`` naming it, and nothing is hashed [C-58]."""

from __future__ import annotations

import hashlib
import json
import platform
import shutil
import tempfile
import unicodedata
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import violations
from benchhand_contracts.models.store.manifest_schema import (
    LineEdge,
    ManifestAuthor,
    ManifestBump,
    PartRevision,
)
from benchhand_core.project.entities import Entities, Unrepresentable, derive_entities
from benchhand_core.project.manifest import (
    ENTITIES_DIR,
    DerivedVersion,
    PreviousVersion,
    SaveFacts,
    derive_version,
    manifest_bytes,
    next_rev,
    version_manifest,
)
from benchhand_core.project.read import TOML_CAP_BYTES
from repo_support import CHECKOUT

LAMP_FDM = CHECKOUT / "tests" / "fixtures" / "lamp-fdm"
GOLDENS = Path(__file__).resolve().parent / "goldens" / "lamp-fdm"
FONT = "assets/fonts/base-engraving.ttf"
FONT_SHA256 = "2f529a3e60c007979d95d29794c3660694217fb882429fb33919d2245fe969e9"
MANIFEST_SCHEMA = "https://benchhand.dev/contracts/store/manifest.schema.json"
ENTITIES_SCHEMA = "https://benchhand.dev/contracts/store/entities.schema.json"
FIRST_SAVE = SaveFacts(
    project_id="01JH0000000000000000000000",
    project=".",
    version="0.1.0",
    line="main",
    message="First version",
    author=ManifestAuthor.user,
    created_at="2026-12-22T20:40:00Z",
)
COMMIT = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"


def capture_of(root: Path) -> dict[str, bytes]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes() for path in root.rglob("*") if path.is_file()
    }


def derived(capture: dict[str, bytes]) -> DerivedVersion:
    result = derive_version(capture)
    assert isinstance(result, DerivedVersion), result
    return result


def entities_of(files: dict[str, str]) -> Entities:
    result = derive_entities({path: text.encode() for path, text in files.items()})
    assert isinstance(result, Entities), result
    return result


def document(result: Entities, path: str) -> dict[str, Any]:
    return result.entities[path].document


def manifest_of(version: DerivedVersion, save: SaveFacts = FIRST_SAVE) -> dict[str, Any]:
    return json.loads(manifest_bytes(version_manifest(version, save)))


def next_save(previous: dict[str, Any]) -> SaveFacts:
    parts = {pn: PartRevision.model_validate(each) for pn, each in previous["parts"].items()}
    return SaveFacts(
        project_id=FIRST_SAVE.project_id,
        project=".",
        version="0.2.0",
        line="main",
        message="Second version",
        author=ManifestAuthor.agent,
        created_at="2026-12-22T20:50:00Z",
        previous=PreviousVersion(LineEdge(version=previous["version"], version_commit=COMMIT), parts),
        bump=ManifestBump.model_validate({"suggested": "minor", "chosen": "minor", "reasons": []}),
    )


@pytest.fixture
def lamp() -> dict[str, bytes]:
    return capture_of(LAMP_FDM)


@pytest.fixture(scope="module")
def lamp_version() -> DerivedVersion:
    return derived(capture_of(LAMP_FDM))


def test_lamp_fdm_derives_the_golden_bytes_one_file_per_entity(lamp_version: DerivedVersion) -> None:
    goldens = {
        f"{ENTITIES_DIR}/{path.relative_to(GOLDENS / 'entities').as_posix()}": path.read_bytes()
        for path in (GOLDENS / "entities").rglob("*.json")
    }
    assert sorted(lamp_version.documents) == sorted(goldens)
    assert lamp_version.documents == goldens
    assert lamp_version.findings == ()


def test_every_committed_golden_entity_meets_the_entities_contract() -> None:
    goldens = sorted((GOLDENS / "entities").rglob("*.json"))
    broken = {path: violations(ENTITIES_SCHEMA, json.loads(path.read_bytes())) for path in goldens}

    assert GOLDENS / "entities" / "input" / "LMP-0001" / "font_path.json" in goldens
    assert {path: found for path, found in broken.items() if found} == {}


def test_the_manifest_records_the_parser_and_the_source_side_digests(lamp_version: DerivedVersion) -> None:
    golden = json.loads((GOLDENS / "derived.json").read_text(encoding="utf-8"))

    manifest = manifest_of(lamp_version)

    assert list(violations(MANIFEST_SCHEMA, manifest)) == []
    assert manifest["format"] == "benchhand.version/2"
    assert manifest["parser"] == {"name": "tomllib", "version": platform.python_version()}
    assert manifest["inputs"] == {"font": {"path": FONT, "sha256": FONT_SHA256}} == golden["inputs"]
    assert manifest["source"] == golden["source"]
    assert manifest["entities_sha256"] == golden["entities_sha256"]
    assert {pn: part["source_sha256"] for pn, part in manifest["parts"].items()} == golden["part_sources"]
    assert {part["rev"] for part in manifest["parts"].values()} == {"A"}


def test_a_later_version_holds_its_line_edge_bump_and_machines(lamp_version: DerivedVersion) -> None:
    first = manifest_of(lamp_version)
    save = next_save(first)
    machines = {"fdm": "7c9e1b3d5f7a9c1e3b5d7f9a1c3e5b7d9f1a3c5e7b9d1f3a5c7e9b1d3f5a7c9e"}

    manifest = manifest_of(lamp_version, SaveFacts(**{**vars(save), "machines": machines}))

    assert list(violations(MANIFEST_SCHEMA, manifest)) == []
    assert manifest["previous"] == {"version": "0.1.0", "version_commit": COMMIT}
    assert manifest["bump"] == {"suggested": "minor", "chosen": "minor", "reasons": []}
    assert manifest["machines"] == machines


def test_an_unchanged_part_keeps_its_letter(lamp_version: DerivedVersion) -> None:
    first = manifest_of(lamp_version)
    first["parts"]["LMP-0004"]["rev"] = "C"

    second = manifest_of(lamp_version, next_save(first))

    assert {pn: part["rev"] for pn, part in second["parts"].items()} == {
        pn: ("C" if pn == "LMP-0004" else "A") for pn in first["parts"]
    }


def test_new_font_bytes_advance_only_the_part_that_binds_the_font(
    lamp_version: DerivedVersion, lamp: dict[str, bytes]
) -> None:
    first = manifest_of(lamp_version)
    lamp[FONT] = b"another font"

    second = manifest_of(derived(lamp), next_save(first))

    assert second["inputs"]["font"]["sha256"] == hashlib.sha256(b"another font").hexdigest()
    assert {pn: part["rev"] for pn, part in second["parts"].items() if part["rev"] != "A"} == {
        "LMP-0001": "B"
    }


def test_a_changed_part_at_z_advances_to_aa(lamp_version: DerivedVersion) -> None:
    first = manifest_of(lamp_version)
    first["parts"]["LMP-0004"] |= {"rev": "Z", "source_sha256": "0" * 64}

    second = manifest_of(lamp_version, next_save(first))

    assert second["parts"]["LMP-0004"]["rev"] == "AA"


@pytest.mark.parametrize(("rev", "after"), [("A", "B"), ("Y", "Z"), ("Z", "AA"), ("AZ", "BA"), ("ZZ", "AAA")])
def test_the_revision_letters_run_like_spreadsheet_columns(rev: str, after: str) -> None:
    assert next_rev(rev) == after


def test_a_split_assembly_file_on_disk_but_not_captured_is_not_read(tmp_path: Path) -> None:
    root = tmp_path / "lamp-fdm"
    shutil.copytree(LAMP_FDM, root)
    captured = capture_of(root)
    (root / "assembly").mkdir()
    (root / "assembly" / "extra.toml").write_text('[occurrence.extra]\npn = "LMP-0010"\nparent = "arm_sub"\n')

    assert "occurrence/extra.json" not in derived(captured).entities.entities
    assert "occurrence/extra.json" in derived(capture_of(root)).entities.entities


def test_an_input_the_capture_lacks_is_refused_and_not_hashed(lamp: dict[str, bytes]) -> None:
    del lamp[FONT]

    result = derive_version(lamp)

    assert isinstance(result, Unrepresentable)
    assert [(each.code, each.path, each.subject) for each in result.findings] == [
        ("record.missing", "benchhand.toml", "font")
    ]


@pytest.mark.parametrize("path", ["../fonts/base.ttf", "/usr/share/fonts/base.ttf", "assets/../../base.ttf"])
def test_an_input_out_of_the_project_is_save_input_outside(lamp: dict[str, bytes], path: str) -> None:
    lamp["benchhand.toml"] = lamp["benchhand.toml"].replace(FONT.encode(), path.encode())

    result = derive_version(lamp)

    assert isinstance(result, Unrepresentable)
    assert [(each.code, each.subject) for each in result.findings] == [("save.input_outside", "font")]


@pytest.mark.parametrize(
    ("path", "edit", "finding"),
    [
        (
            "parts/LMP-0001/part.toml",
            ("radius = 80.0", "radius = 1152921504606846976"),
            ("save.invalid", "parts/LMP-0001/part.toml", "LMP-0001/radius", 11),
        ),
        (
            "benchhand.toml",
            ('units = "mm"', 'units = "mm"\nscale = 1152921504606846976'),
            ("save.invalid", "benchhand.toml", None, 4),
        ),
        ("benchhand.toml", ('units = "mm"', "units = "), ("save.invalid", "benchhand.toml", None, 3)),
    ],
)
def test_unrepresentable_input_is_save_invalid_before_anything_is_hashed(
    lamp: dict[str, bytes], monkeypatch: pytest.MonkeyPatch, path: str, edit: tuple[str, str], finding: tuple
) -> None:
    lamp[path] = lamp[path].decode().replace(*edit).encode()

    def no_hashing(*_: object, **__: object) -> None:
        raise AssertionError("something was hashed")

    monkeypatch.setattr(hashlib, "sha256", no_hashing)
    monkeypatch.setattr(hashlib, "file_digest", no_hashing)

    result = derive_version(lamp)

    assert isinstance(result, Unrepresentable)
    assert [(each.code, each.path, each.subject, each.line) for each in result.findings] == [finding]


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
def test_only_a_value_rfc_8785_holds_exactly_derives(value: str, refused: bool) -> None:
    capture = {
        "parts/P-0001/part.toml": f'title = "x"\nsupply = "buy"\n\n[parameters]\nk = {value}\n'.encode()
    }

    result = derive_entities(capture)

    codes = [each.code for each in result.findings] if isinstance(result, Unrepresentable) else []
    assert codes == (["save.invalid"] if refused else [])


def test_a_part_that_breaks_its_contract_derives_as_its_file_holds_it(lamp: dict[str, bytes]) -> None:
    part = "parts/LMP-0003/part.toml"
    lamp[part] = lamp[part].replace(b'supply = "existing"', b'supply = "borrowed"')

    result = derived(lamp)

    saved = json.loads(result.documents[f"{ENTITIES_DIR}/part/LMP-0003.json"])
    assert (saved["schema"], saved["key"], saved["supply"]) == ("benchhand.part/1", "LMP-0003", "borrowed")
    assert {(each.code, each.path) for each in result.findings} == {("record.schema", part)}


def test_a_value_the_fields_cant_carry_keeps_its_envelope_under_raw() -> None:
    files = {
        "requirements.toml": 'REQ-001 = "not a table"\n\n[REQ-002]\nkey = "x"\ntext = "y"\n',
        "flow.toml": '[[stages]]\nid = "concept"\norder = 9\n\n[[stages]]\nid = "detail"\n',
        "decisions/DR-001.md": '+++\nid = "DR-001"\nbody = "front"\n+++\nBelow\n',
        "materials.toml": '[petg]\nname = "PETG"\n\n[petg.fdm]\nschema = "mine"\n\n[petg.cnc]\nfeed = 2\n',
        "parts/P-0001/part.toml": 'title = "x"\n\n[parameters]\nwall = { value = 2, raw = 1 }\n',
    }

    result = entities_of(files)

    assert document(result, "requirement/REQ-001.json") == {
        "schema": "benchhand.requirement/1",
        "key": "REQ-001",
        "raw": "not a table",
    }
    assert document(result, "requirement/REQ-002.json")["raw"] == {"key": "x", "text": "y"}
    assert document(result, "stage/concept.json") == {
        "schema": "benchhand.stage/1",
        "key": "concept",
        "order": 1,
        "raw": {"id": "concept", "order": 9},
    }
    assert document(result, "stage/detail.json") == {
        "schema": "benchhand.stage/1",
        "key": "detail",
        "order": 2,
        "id": "detail",
    }
    assert document(result, "decision/DR-001.json") == {
        "schema": "benchhand.decision/1",
        "key": "DR-001",
        "body": "Below\n",
        "raw": {"id": "DR-001", "body": "front"},
    }
    assert document(result, "material/petg.json") == {
        "schema": "benchhand.material/1",
        "key": "petg",
        "name": "PETG",
        "fdm": {"schema": "benchhand.material.fdm/1", "raw": {"schema": "mine"}},
        "cnc": {"schema": "benchhand.material.cnc/1", "feed": 2},
    }
    assert document(result, "parameter/P-0001/wall.json")["raw"] == {"value": 2, "raw": 1}
    assert {path: violations(ENTITIES_SCHEMA, each.document) for path, each in result.entities.items()} == {
        path: [] for path in result.entities
    }


def test_a_key_with_a_slash_becomes_a_path() -> None:
    result = entities_of({"parts/P-0001/part.toml": 'title = "x"\n\n[parameters]\n"a/b" = 1\n'})

    assert document(result, "parameter/P-0001/a/b.json") == {
        "schema": "benchhand.parameter/1",
        "key": "P-0001/a/b",
        "value": 1,
    }


@pytest.mark.parametrize(
    "requirements",
    [
        '[".."]\ntext = "x"\n',
        '["a/../b"]\ntext = "x"\n',
        '[".git/b"]\ntext = "x"\n',
        '["a"]\ntext = "x"\n\n["a.json/b"]\ntext = "y"\n',
    ],
)
def test_a_key_that_cant_be_a_path_is_save_invalid(requirements: str) -> None:
    result = derive_entities({"requirements.toml": requirements.encode()})

    assert isinstance(result, Unrepresentable)
    assert [(each.code, each.path) for each in result.findings] == [("save.invalid", "requirements.toml")]


def test_two_decisions_with_one_id_are_save_invalid() -> None:
    front = '+++\nid = "DR-001"\ntitle = "Use PETG"\nstatus = "proposed"\ndate = "2026-12-22"\n+++\nBody\n'

    result = derive_entities(
        {"decisions/DR-001-a.md": front.encode(), "decisions/DR-001-b.md": front.encode()}
    )

    assert isinstance(result, Unrepresentable)
    assert [(each.code, each.path, each.subject, each.line) for each in result.findings] == [
        ("save.invalid", "decisions/DR-001-b.md", "DR-001", 2)
    ]


def test_a_stage_keeps_its_place_in_flow_toml() -> None:
    stages = "".join(
        f'[[stages]]\nid = "{name}"\ntitle = "{name}"\nphase = "design"\nguides = {{}}\noutputs = []\n\n'
        for name in ("concept", "detail")
    )

    result = entities_of({"flow.toml": stages})

    assert {key: value["order"] for key, value in result.of_kind("stage").items()} == {
        "concept": 1,
        "detail": 2,
    }


def test_hints_under_a_process_id_are_an_entity_and_others_stay_in_the_part() -> None:
    part = 'title = "x"\n\n[hints.cnc]\nfixture = "vice"\n\n[hints."Not a process"]\nk = 1\n'

    result = entities_of({"parts/P-0001/part.toml": part})

    assert document(result, "hints/P-0001/cnc.json") == {
        "schema": "benchhand.hints.cnc/1",
        "key": "P-0001/cnc",
        "fixture": "vice",
    }
    assert document(result, "part/P-0001.json")["hints"] == {"Not a process": {"k": 1}}


def no_staging(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail the test when derivation makes its private folder, so a refusal is shown to come before any write."""

    def refuse(*_: object, **__: object) -> None:
        raise AssertionError("a private folder was made")

    monkeypatch.setattr(tempfile, "TemporaryDirectory", refuse)


OCCURRENCE = '[occurrence.{0}]\npn = "P-0001"\n'
NFC_NAME = unicodedata.normalize("NFC", "café")
NFD_NAME = unicodedata.normalize("NFD", "café")


@pytest.mark.parametrize(
    ("first", "second", "named"),
    [
        ("assembly/A.toml", "assembly/a.toml", "assembly/a.toml and assembly/A.toml"),
        ("parts/P-0001/part.toml", "parts/p-0001/part.toml", "parts/p-0001 and parts/P-0001"),
        (
            f"decisions/{NFD_NAME}.md",
            f"decisions/{NFC_NAME}.md",
            f"decisions/{NFC_NAME}.md and decisions/{NFD_NAME}.md",
        ),
    ],
)
def test_two_captured_paths_one_volume_would_merge_are_refused_before_a_write(
    monkeypatch: pytest.MonkeyPatch, first: str, second: str, named: str
) -> None:
    """Two paths a case- or normalisation-insensitive volume holds as one: both blobs can't be staged, so the
    capture is refused, naming the pair, and the second blob never replaces the first."""
    bodies = {
        "assembly": [OCCURRENCE.format("one"), OCCURRENCE.format("two")],
        "parts": ['title = "x"\n', 'title = "y"\n'],
        "decisions": ['+++\nid = "DR-001"\n+++\n', '+++\nid = "DR-002"\n+++\n'],
    }[first.split("/")[0]]
    capture = {first: bodies[0].encode(), second: bodies[1].encode()}
    no_staging(monkeypatch)

    result = derive_entities(capture)

    assert isinstance(result, Unrepresentable)
    assert [(each.code, each.path) for each in result.findings] == [("save.path_alias", second)]
    assert result.findings[0].message.startswith(named)


def test_a_file_past_the_cap_is_record_too_large_before_a_write(monkeypatch: pytest.MonkeyPatch) -> None:
    part = "parts/P-0001/part.toml"
    capture = {part: b"#" * (TOML_CAP_BYTES + 1), "requirements.toml": b'[REQ-001]\ntext = "x"\n'}
    no_staging(monkeypatch)

    result = derive_entities(capture)

    assert isinstance(result, Unrepresentable)
    assert [(each.code, each.path) for each in result.findings] == [("record.too_large", part)]
