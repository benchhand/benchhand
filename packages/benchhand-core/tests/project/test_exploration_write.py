# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``record.write_exploration`` through the shipped registry, wiring and chain of ``benchhand mcp`` (proposal
"Exploration history on the Design page", 2026-12-24, §1; bead bhn-bn3w.9.28, M6.10b) [C-17].

Each test opens its own v8 project through ``project.open`` and writes explorations as an agent does: ``create``,
``add_round`` and ``update_round``, with sketch imports. What the tool writes is saved with ``version.save``, whose
``checks.json`` the last test reads."""

from __future__ import annotations

import hashlib
import json
import os
import tomllib
from pathlib import Path
from typing import Any

import pygit2
import pytest
from benchhand_core.project.ulid import new_ulid
from git_support import plain_git

from .decision_support import Inputs, Project, codes, files_of, open_project, server
from .plan_support import intent_exists

pytestmark = pytest.mark.usefixtures(plain_git.__name__)

WRITE = "record.write_exploration"
FOLDER = "explorations/EX-001-harness-anchor"
ROUND_1 = f"{FOLDER}/round-01.toml"
ROUND_2 = f"{FOLDER}/round-02.toml"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 24
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 24
TWO_CONCEPTS = {
    "title": "First sketches",
    "stage": "concept",
    "concepts": [
        {"id": "knob", "label": "Knob rocker", "status": "open"},
        {"id": "pawl", "label": "Pawl anchor", "status": "open"},
    ],
}
ONE_CONCEPT = {"title": "Knob only", "concepts": [{"id": "knob", "label": "Knob rocker", "status": "open"}]}


@pytest.fixture(scope="module")
def run() -> tuple[Inputs, Any]:
    return server()


@pytest.fixture
def project(run: tuple[Inputs, Any], tmp_path: Path) -> Project:
    inputs, chain = run
    return open_project(inputs, chain, tmp_path)


def _write(project: Project, op_id: str | None = None, **arguments: Any) -> dict[str, Any]:
    return project.call(WRITE, {"op_id": op_id or new_ulid(), **arguments})


def _ok(result: dict[str, Any]) -> dict[str, Any]:
    assert result["status"] == "ok", result
    return result["payload"]


def _created(project: Project, title: str = "Harness anchor") -> dict[str, Any]:
    return _ok(_write(project, action="create", title=title, question="How the harness anchors to the mount"))


def _round(project: Project, content: dict[str, Any], **arguments: Any) -> dict[str, Any]:
    return _write(project, action="add_round", exploration="EX-001", round=content, **arguments)


def _toml(project: Project, path: str) -> dict[str, Any]:
    return tomllib.loads((project.folder / path).read_text(encoding="utf-8"))


def _sha256(project: Project, path: str) -> str:
    return hashlib.sha256((project.folder / path).read_bytes()).hexdigest()


def _first_round(project: Project) -> dict[str, Any]:
    _created(project)
    return _ok(_round(project, TWO_CONCEPTS))


def _image(project: Project, path: str, data: bytes) -> str:
    (project.folder / path).parent.mkdir(parents=True, exist_ok=True)
    (project.folder / path).write_bytes(data)
    return path


# --- create ----------------------------------------------------------------------------------------------------


def test_create_writes_the_next_numbered_exploration_by_a_one_path_write(project: Project) -> None:
    (project.folder / "explorations" / "EX-007-hand-made").mkdir(parents=True)

    reply = _created(project)

    path = "explorations/EX-008-harness-anchor/exploration.toml"
    assert reply == {
        "exploration": "EX-008",
        "path": path,
        "created": True,
        "written": [path],
        "sha256": _sha256(project, path),
    }
    assert _toml(project, path) == {
        "id": "EX-008",
        "title": "Harness anchor",
        "question": "How the harness anchors to the mount",
    }
    assert list((project.folder / ".benchhand" / "tmp").glob("write-*")) == []


def test_a_second_create_takes_the_next_number(project: Project) -> None:
    _created(project)

    assert _created(project, "Cable exit")["exploration"] == "EX-002"
    assert sorted(os.listdir(project.folder / "explorations")) == [
        "EX-001-harness-anchor",
        "EX-002-cable-exit",
    ]


def test_a_create_past_ex_999_is_refused_and_writes_nothing(project: Project) -> None:
    (project.folder / "explorations" / "EX-999-last").mkdir(parents=True)
    before = files_of(project.folder)

    result = _write(project, action="create", title="One too many")

    assert (result["status"], codes(result)) == ("refused", ["exploration.numbers_exhausted"])
    assert files_of(project.folder) == before


# --- add_round -------------------------------------------------------------------------------------------------


def test_add_round_writes_the_next_round_dated_today(project: Project) -> None:
    reply = _first_round(project)

    assert reply == {
        "exploration": "EX-001",
        "path": ROUND_1,
        "round": 1,
        "created": True,
        "written": [ROUND_1],
        "sha256": _sha256(project, ROUND_1),
    }
    written = _toml(project, ROUND_1)
    assert (written["round"], written["title"], written["stage"]) == (1, "First sketches", "concept")
    assert [concept["status"] for concept in written["concepts"]] == ["open", "open"]
    assert len(written["date"]) == len("2026-12-24")


def test_add_round_sets_the_fates_of_the_previous_round_s_open_concepts_in_one_plan(project: Project) -> None:
    _first_round(project)
    fates = [
        {"id": "knob", "status": "carried"},
        {"id": "pawl", "status": "dropped", "reason": "Frost locks the pawl"},
    ]

    reply = _ok(_round(project, ONE_CONCEPT, fates=fates))

    assert (reply["path"], reply["round"], reply["written"]) == (ROUND_2, 2, [ROUND_1, ROUND_2])
    first = _toml(project, ROUND_1)["concepts"]
    assert [(concept["status"], concept.get("reason")) for concept in first] == [
        ("carried", None),
        ("dropped", "Frost locks the pawl"),
    ]
    assert _toml(project, ROUND_2)["round"] == 2
    assert not intent_exists(project.folder)


@pytest.mark.parametrize(
    ("fates", "code"),
    [
        ([{"id": "knob", "status": "carried"}], "exploration.fate_missing"),
        (
            [
                {"id": "knob", "status": "carried"},
                {"id": "pawl", "status": "dropped", "reason": "Frost"},
                {"id": "lever", "status": "carried"},
            ],
            "exploration.fate_unknown",
        ),
        (
            [
                {"id": "knob", "status": "carried"},
                {"id": "knob", "status": "dropped", "reason": "Frost"},
                {"id": "pawl", "status": "carried"},
            ],
            "exploration.fate_unknown",
        ),
    ],
    ids=["missing", "unknown", "twice"],
)
def test_a_round_whose_fates_leave_a_concept_open_or_name_no_open_one_is_refused(
    project: Project, fates: list[dict[str, Any]], code: str
) -> None:
    _first_round(project)
    before = files_of(project.folder)

    result = _round(project, ONE_CONCEPT, fates=fates)

    assert (result["status"], codes(result)) == ("refused", [code])
    assert files_of(project.folder) == before


def test_a_round_of_an_unknown_exploration_is_refused(project: Project) -> None:
    result = _round(project, ONE_CONCEPT)

    assert (result["status"], codes(result)) == ("refused", ["exploration.reference"])
    assert not (project.folder / "explorations").exists()


# --- update_round ----------------------------------------------------------------------------------------------


def _second_round(project: Project) -> None:
    _first_round(project)
    fates = [{"id": "knob", "status": "carried"}, {"id": "pawl", "status": "dropped", "reason": "Frost"}]
    _ok(_round(project, ONE_CONCEPT, fates=fates))


def test_update_round_replaces_the_latest_round_and_keeps_its_number_and_date(project: Project) -> None:
    _second_round(project)
    date = _toml(project, ROUND_2)["date"]
    content = {
        "title": "Knob, refined",
        "concepts": [{"id": "knob", "label": "Knob rocker", "status": "open"}],
    }

    result = _write(
        project,
        action="update_round",
        exploration="EX-001",
        number=2,
        sha256=_sha256(project, ROUND_2),
        round=content,
    )

    reply = _ok(result)
    assert (reply["path"], reply["created"], reply["written"]) == (ROUND_2, False, [ROUND_2])
    assert reply["sha256"] == _sha256(project, ROUND_2)
    assert (_toml(project, ROUND_2)["title"], _toml(project, ROUND_2)["date"]) == ("Knob, refined", date)


def test_an_update_of_an_earlier_round_is_round_closed_and_writes_nothing(project: Project) -> None:
    _second_round(project)
    before = files_of(project.folder)

    result = _write(
        project,
        action="update_round",
        exploration="EX-001",
        number=1,
        sha256=_sha256(project, ROUND_1),
        round=TWO_CONCEPTS,
    )

    assert (result["status"], codes(result)) == ("refused", ["exploration.round_closed"])
    assert files_of(project.folder) == before


def test_an_update_from_bytes_an_editor_saved_over_is_a_conflict_and_keeps_theirs(project: Project) -> None:
    _first_round(project)
    start = _sha256(project, ROUND_1)
    edited = (
        (project.folder / ROUND_1).read_text(encoding="utf-8").replace("First sketches", "Editor's title")
    )
    (project.folder / ROUND_1).write_text(edited, encoding="utf-8")

    result = _write(
        project, action="update_round", exploration="EX-001", number=1, sha256=start, round=ONE_CONCEPT
    )

    assert (result["status"], codes(result)) == ("refused", ["write.conflict"])
    assert (project.folder / ROUND_1).read_text(encoding="utf-8") == edited


# --- retries ---------------------------------------------------------------------------------------------------


def test_a_retry_of_a_create_returns_its_first_reply_and_writes_nothing(project: Project) -> None:
    op_id = new_ulid()
    first = _ok(_write(project, op_id, action="create", title="Harness anchor"))
    before = files_of(project.folder)

    again = _ok(_write(project, op_id, action="create", title="Harness anchor"))

    assert again == first
    assert files_of(project.folder) == before


def test_a_retry_of_an_added_round_returns_its_first_reply_and_adds_no_round(project: Project) -> None:
    _first_round(project)
    op_id = new_ulid()
    fates = [{"id": "knob", "status": "carried"}, {"id": "pawl", "status": "dropped", "reason": "Frost"}]
    first = _ok(_round(project, ONE_CONCEPT, fates=fates, op_id=op_id))

    again = _ok(_round(project, ONE_CONCEPT, fates=fates, op_id=op_id))

    assert again == first
    assert sorted(name for name in os.listdir(project.folder / FOLDER) if name.startswith("round-")) == [
        "round-01.toml",
        "round-02.toml",
    ]


# --- sketches --------------------------------------------------------------------------------------------------


def test_a_sketch_import_copies_the_image_named_by_its_bytes(project: Project) -> None:
    _created(project)
    source = _image(project, ".benchhand/tmp/render.bin", JPEG)

    reply = _ok(_round(project, TWO_CONCEPTS, sketches=[{"concept": "knob", "from": source}]))

    sketch = f"{FOLDER}/sketches/knob.jpg"
    assert reply["written"] == [ROUND_1, sketch]
    assert (project.folder / sketch).read_bytes() == JPEG
    assert _toml(project, ROUND_1)["concepts"][0]["sketch"] == "sketches/knob.jpg"
    assert (project.folder / source).read_bytes() == JPEG


def test_a_sketch_name_the_folder_holds_takes_the_round_suffix_and_the_file_stays(project: Project) -> None:
    _created(project)
    held = _image(project, f"{FOLDER}/sketches/knob.png", b"\x89PNG\r\n\x1a\nthe user's own")
    source = _image(project, "render.png", PNG)

    reply = _ok(_round(project, TWO_CONCEPTS, sketches=[{"concept": "knob", "from": source}]))

    assert reply["written"] == [ROUND_1, f"{FOLDER}/sketches/knob-r01.png"]
    assert (project.folder / held).read_bytes() == b"\x89PNG\r\n\x1a\nthe user's own"
    assert (project.folder / FOLDER / "sketches" / "knob-r01.png").read_bytes() == PNG


def _svg(project: Project, outside: Path) -> str:
    return _image(project, "render.svg", b"<svg xmlns='http://www.w3.org/2000/svg'/>")


def _large(project: Project, outside: Path) -> str:
    return _image(project, "render.png", PNG + b"\x00" * (2 * 1024 * 1024))


def _linked_file(project: Project, outside: Path) -> str:
    (outside / "render.png").write_bytes(PNG)
    (project.folder / "render.png").symlink_to(outside / "render.png")
    return "render.png"


def _linked_folder(project: Project, outside: Path) -> str:
    (outside / "render.png").write_bytes(PNG)
    (project.folder / "renders").symlink_to(outside)
    return "renders/render.png"


def _absent(project: Project, outside: Path) -> str:
    return "render.png"


@pytest.mark.parametrize(
    ("source", "code"),
    [
        (_svg, "exploration.sketch_type"),
        (_large, "exploration.sketch_too_large"),
        (_linked_file, "exploration.sketch_outside"),
        (_linked_folder, "exploration.sketch_outside"),
        (_absent, "exploration.sketch_missing"),
    ],
    ids=["svg", "too-large", "linked-file", "linked-folder", "absent"],
)
def test_a_sketch_that_isn_t_an_image_inside_the_project_within_2_mib_is_refused(
    project: Project, tmp_path: Path, source: Any, code: str
) -> None:
    _created(project)
    outside = tmp_path / "outside"
    outside.mkdir()
    path = source(project, outside)
    before = files_of(project.folder)

    result = _round(project, TWO_CONCEPTS, sketches=[{"concept": "knob", "from": path}])

    assert (result["status"], codes(result)) == ("refused", [code])
    assert files_of(project.folder) == before


# --- containment -----------------------------------------------------------------------------------------------


def test_a_linked_explorations_folder_is_refused_and_nothing_is_written_through_it(
    project: Project, tmp_path: Path
) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (project.folder / "explorations").symlink_to(outside)

    result = _write(project, action="create", title="Harness anchor")

    assert (result["status"], codes(result)) == ("refused", ["exploration.folder_linked"])
    assert list(outside.iterdir()) == []


def test_a_linked_exploration_folder_is_refused_for_a_round(project: Project, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (project.folder / "explorations").mkdir()
    (project.folder / FOLDER).symlink_to(outside)

    result = _round(project, ONE_CONCEPT)

    assert (result["status"], codes(result)) == ("refused", ["exploration.folder_linked"])
    assert list(outside.iterdir()) == []


# --- the save --------------------------------------------------------------------------------------------------


def test_what_the_tool_writes_is_saved_and_passes_the_save_s_checks(project: Project) -> None:
    _created(project)
    source = _image(project, "render.png", PNG)
    _ok(_round(project, TWO_CONCEPTS, sketches=[{"concept": "knob", "from": source}]))
    fates = [
        {"id": "knob", "status": "carried"},
        {"id": "pawl", "status": "merged", "into": "knob", "reason": "One"},
    ]
    _ok(_round(project, ONE_CONCEPT, fates=fates))

    saved = project.call("version.save", {"op_id": new_ulid(), "message": "The first exploration"})

    assert saved["status"] == "ok", saved
    repo = pygit2.Repository(str(project.folder))
    tree = repo.revparse_single(saved["payload"]["version_commit"]).peel(pygit2.Tree)
    checks = json.loads(tree[".benchhand/version/checks.json"].peel(pygit2.Blob).data)
    statuses = {check["check"]: check["status"] for check in checks}
    assert (statuses["schema"], statuses["references"]) == ("pass", "pass")
    assert tree[f"{FOLDER}/sketches/knob.png"].peel(pygit2.Blob).data == PNG
    assert tree[ROUND_2].peel(pygit2.Blob).data == (project.folder / ROUND_2).read_bytes()
