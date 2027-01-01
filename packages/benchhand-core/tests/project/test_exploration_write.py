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
from benchhand_core.middleware import ServerSession
from benchhand_core.project import decision_write, exploration_write
from benchhand_core.project.ulid import new_ulid
from git_support import plain_git, repository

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


def test_a_create_after_ex_998_takes_ex_999_the_last_number(project: Project) -> None:
    (project.folder / "explorations" / "EX-998-hand-made").mkdir(parents=True)

    assert _created(project)["exploration"] == "EX-999"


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


def _latest_round_numbered(project: Project, number: int) -> None:
    """EX-001 with rounds 1 to ``number``, each a copy of round 1 renumbered, its concepts carried into the next
    round but in the last, as an editor could have written them."""
    _first_round(project)
    text = (project.folder / ROUND_1).read_text(encoding="utf-8")
    for each in range(1, number + 1):
        body = text.replace("round = 1\n", f"round = {each}\n", 1)
        if each < number:
            body = body.replace('status = "open"', 'status = "carried"')
        (project.folder / FOLDER / f"round-{each:02d}.toml").write_text(body, encoding="utf-8")


def test_a_round_after_round_98_is_round_99_the_last_number(project: Project) -> None:
    _latest_round_numbered(project, 98)
    fates = [{"id": "knob", "status": "carried"}, {"id": "pawl", "status": "dropped", "reason": "Frost"}]

    reply = _ok(_round(project, ONE_CONCEPT, fates=fates))

    assert (reply["round"], reply["path"]) == (99, f"{FOLDER}/round-99.toml")


def test_a_round_after_round_99_is_rounds_exhausted_and_writes_nothing(project: Project) -> None:
    _latest_round_numbered(project, 99)
    before = files_of(project.folder)
    fates = [{"id": "knob", "status": "carried"}, {"id": "pawl", "status": "dropped", "reason": "Frost"}]

    result = _round(project, ONE_CONCEPT, fates=fates)

    assert (result["status"], codes(result)) == ("refused", ["exploration.rounds_exhausted"])
    assert files_of(project.folder) == before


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


# --- a folder moved during a write (PR #1243 review r1, P0) ----------------------------------------------------


def _nested(run: tuple[Inputs, Any], root: Path) -> Project:
    """A project at ``hw/bracket`` in a new repository at ``root``, opened through the chain."""
    inputs, chain = run
    folder = repository(root) / "hw" / "bracket"
    folder.mkdir(parents=True)
    inputs.session.current = ServerSession()
    project = Project(chain, inputs.session, folder)
    arguments = {"folder": str(folder), "init": True, "adopt_repository": True}
    assert (opened := project.call("project.open", arguments))["status"] == "ok", opened
    return project


def test_a_project_moved_aside_for_a_link_while_a_create_waits_for_the_lock_gets_nothing_written_outside(
    run: tuple[Inputs, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The call resolves its site, then the project moves aside and a link to an empty folder outside the
    repository takes its path before the lock is taken: the handle is checked again under the lock, so the call
    is refused and nothing goes through the link."""
    project = _nested(run, tmp_path / "repo")
    outside = tmp_path / "outside"
    outside.mkdir()
    real = decision_write.hold_store_lock

    def moved_first(*arguments: Any) -> Any:
        project.folder.rename(project.folder.parent / "bracket-aside")
        project.folder.symlink_to(outside, target_is_directory=True)
        return real(*arguments)

    monkeypatch.setattr(decision_write, "hold_store_lock", moved_first)

    result = _write(project, action="create", title="Harness anchor")

    # the chain's audit refuses the linked project root too, so nothing at all lands outside
    assert (result["status"], codes(result)) == ("refused", ["project.stale_open", "chain.audit.not_written"])
    assert list(outside.rglob("*")) == []
    assert not (project.folder.parent / "bracket-aside" / "explorations").exists()


def test_an_exploration_folder_moved_out_of_the_project_as_a_round_opens_it_gets_no_round(
    project: Project, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first round's install opens the exploration's folder, and an editor moves that folder out of the
    project before the round is published: the folder is checked right before the publication, so the moved
    folder gets no ``round-01.toml``. Fault injection at ``folder.opened``, where no pause point of the tool is."""
    from benchhand_core.project import plan as plans

    _created(project)
    moved = tmp_path / "moved"
    real = plans.pause

    def editor_at(point: str) -> None:
        if point == f"folder.opened({ROUND_1})":
            (project.folder / FOLDER).rename(moved)
        real(point)

    monkeypatch.setattr(plans, "pause", editor_at)

    result = _round(project, TWO_CONCEPTS)

    assert result["status"] != "ok", result
    assert not (moved / "round-01.toml").exists()
    assert sorted(os.listdir(moved)) == ["exploration.toml"]


# --- the save's exploration checks, before anything is written (PR #1243 review r1, P1) --------------------------


def test_a_chosen_fate_for_a_round_with_no_decision_is_refused_and_writes_nothing(project: Project) -> None:
    _first_round(project)
    source = _image(project, "render.png", PNG)
    before = files_of(project.folder)
    fates = [{"id": "knob", "status": "chosen"}, {"id": "pawl", "status": "dropped", "reason": "Frost"}]

    result = _round(project, ONE_CONCEPT, fates=fates, sketches=[{"concept": "knob", "from": source}])

    assert (result["status"], codes(result)) == ("refused", ["exploration.chosen_without_decision"])
    assert files_of(project.folder) == before
    assert not (project.folder / ROUND_2).exists()
    assert not (project.folder / FOLDER / "sketches").exists()


_GRIP = [{"id": "grip", "label": "Grip", "weight": 1}]


@pytest.mark.parametrize(
    ("scale", "content", "code"),
    [
        (
            2,
            {
                "title": "Scored",
                "criteria": _GRIP,
                "concepts": [{"id": "knob", "label": "Knob", "status": "open", "scores": {"grip": 3}}],
            },
            "exploration.score_range",
        ),
        (
            None,
            {
                "title": "Twice",
                "concepts": [
                    {"id": "knob", "label": "Knob", "status": "open"},
                    {"id": "knob", "label": "Knob again", "status": "open"},
                ],
            },
            "exploration.duplicate_id",
        ),
        (
            None,
            {
                "title": "Drawn",
                "concepts": [
                    {"id": "knob", "label": "Knob", "status": "open", "sketch": "sketches/missing.png"}
                ],
            },
            "exploration.sketch_missing",
        ),
    ],
    ids=["score-above-scale", "duplicate-concept", "missing-sketch"],
)
def test_a_round_the_save_s_exploration_checks_fail_is_refused_and_writes_nothing(
    project: Project, scale: int | None, content: dict[str, Any], code: str
) -> None:
    created: dict[str, Any] = {"action": "create", "title": "Harness anchor"}
    if scale is not None:
        created["scale"] = scale
    _ok(_write(project, **created))
    before = files_of(project.folder)

    result = _round(project, content)

    assert (result["status"], codes(result)) == ("refused", [code])
    assert files_of(project.folder) == before


def _references_status(project: Project) -> str:
    saved = project.call("version.save", {"op_id": new_ulid(), "message": "The merge"})
    assert saved["status"] == "ok", saved
    repo = pygit2.Repository(str(project.folder))
    tree = repo.revparse_single(saved["payload"]["version_commit"]).peel(pygit2.Tree)
    checks = json.loads(tree[".benchhand/version/checks.json"].peel(pygit2.Blob).data)
    return next(check["status"] for check in checks if check["check"] == "references")


def test_an_update_that_removes_an_earlier_round_s_merge_target_is_refused_and_keeps_both_rounds(
    project: Project,
) -> None:
    """M6.10a reports a missing merge target on the earlier round, a path the update doesn't write, so the
    write must judge what it introduces, not only failures at its own paths (PR #1243 delta review, P0)."""
    _created(project)
    _ok(
        _round(project, {"title": "One", "concepts": [{"id": "source", "label": "Source", "status": "open"}]})
    )
    fates = [{"id": "source", "status": "merged", "into": "target", "reason": "One part"}]
    target = {"title": "Two", "concepts": [{"id": "target", "label": "Target", "status": "open"}]}
    _ok(_round(project, target, fates=fates))
    assert _references_status(project) == "pass"
    before = {path: (project.folder / path).read_bytes() for path in (ROUND_1, ROUND_2)}

    result = _write(
        project,
        action="update_round",
        exploration="EX-001",
        number=2,
        sha256=_sha256(project, ROUND_2),
        round={"title": "Two", "concepts": [{"id": "other", "label": "Other", "status": "open"}]},
    )

    assert (result["status"], codes(result)) == ("refused", ["exploration.merge_target"])
    assert result["findings"][0]["path"] == ROUND_1
    assert {path: (project.folder / path).read_bytes() for path in before} == before


# --- round history rechecked at the install (PR #1243 review r1, P1) -------------------------------------------

_ROUND_2_BY_HAND = """round = 2
title = "An editor's round"
date = "2026-12-24"

[[concepts]]
id = "knob"
label = "Knob rocker"
status = "open"
"""


def test_a_round_an_editor_adds_while_an_update_of_the_latest_runs_makes_it_round_closed(
    project: Project,
) -> None:
    """The update reads round 1 as the latest; at the one-path write's ``classified`` an editor adds a valid round
    2, so round 1 is history by the install: ``exploration.round_closed``, and round 1 keeps its bytes."""
    from benchhand_core.project.faults import fault_hook

    _first_round(project)
    held = (project.folder / ROUND_1).read_bytes()

    def editor_at(point: str) -> None:
        if point == "classified":
            (project.folder / ROUND_2).write_text(_ROUND_2_BY_HAND, encoding="utf-8")

    with fault_hook(editor_at):
        result = _write(
            project,
            action="update_round",
            exploration="EX-001",
            number=1,
            sha256=_sha256(project, ROUND_1),
            round=ONE_CONCEPT,
        )

    assert (result["status"], codes(result)) == ("refused", ["exploration.round_closed"])
    assert (project.folder / ROUND_1).read_bytes() == held


def test_a_closed_round_an_editor_opens_again_as_a_round_follows_it_is_a_conflict_and_adds_no_round(
    project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Round 1 leaves no concept open, so the next round takes no fate; at ``plan.begin`` an editor opens its
    concept again, so the round the call read is no longer there: ``write.conflict``, and no round 2."""
    from benchhand_core.project import plan as plans

    _created(project)
    dropped = {
        "title": "Dropped",
        "concepts": [{"id": "knob", "label": "Knob", "status": "dropped", "reason": "Big"}],
    }
    _ok(_round(project, dropped))
    reopened = (
        (project.folder / ROUND_1)
        .read_text(encoding="utf-8")
        .replace('status = "dropped"', 'status = "open"')
    )
    real = plans.pause

    def editor_at(point: str) -> None:
        if point == "plan.begin":
            (project.folder / ROUND_1).write_text(reopened, encoding="utf-8")
        real(point)

    monkeypatch.setattr(plans, "pause", editor_at)

    result = _round(project, ONE_CONCEPT)

    assert (result["status"], codes(result)) == ("refused", ["write.conflict"])
    assert not (project.folder / ROUND_2).exists()
    assert (project.folder / ROUND_1).read_text(encoding="utf-8") == reopened


# --- bytes the tool didn't author (PR #1243 review r1, P1) -----------------------------------------------------


def test_a_round_with_bytes_that_aren_t_utf_8_is_refused_and_kept_byte_for_byte(project: Project) -> None:
    _first_round(project)
    with (project.folder / ROUND_1).open("ab") as round_1:
        round_1.write(b"# user note: \xff\n")
    held = (project.folder / ROUND_1).read_bytes()
    fates = [
        {"id": "knob", "status": "dropped", "reason": "Too big"},
        {"id": "pawl", "status": "dropped", "reason": "Frost"},
    ]

    result = _round(project, ONE_CONCEPT, fates=fates)

    assert (result["status"], codes(result)) == ("refused", ["save.invalid"])
    assert (project.folder / ROUND_1).read_bytes() == held
    assert not (project.folder / ROUND_2).exists()


# --- sketch names across the call (PR #1243 review r1, P2) -----------------------------------------------------


def test_two_imports_whose_names_meet_each_get_a_name_of_their_own(project: Project) -> None:
    _created(project)
    _image(project, f"{FOLDER}/sketches/knob.png", PNG)
    first = _image(project, "first.png", PNG + b"first")
    second = _image(project, "second.png", PNG + b"second")
    content = {
        "title": "Both",
        "concepts": [
            {"id": "knob", "label": "Knob", "status": "open"},
            {"id": "knob-r01", "label": "Knob, round one", "status": "open"},
        ],
    }
    imports = [{"concept": "knob", "from": first}, {"concept": "knob-r01", "from": second}]

    reply = _ok(_round(project, content, sketches=imports))

    sketches = project.folder / FOLDER / "sketches"
    assert reply["written"] == [
        ROUND_1,
        f"{FOLDER}/sketches/knob-r01-r01.png",
        f"{FOLDER}/sketches/knob-r01.png",
    ]
    assert (sketches / "knob-r01.png").read_bytes() == PNG + b"first"
    assert (sketches / "knob-r01-r01.png").read_bytes() == PNG + b"second"
    assert [concept["sketch"] for concept in _toml(project, ROUND_1)["concepts"]] == [
        "sketches/knob-r01.png",
        "sketches/knob-r01-r01.png",
    ]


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


# --- the hardening of bead bhn-5trm5 (PR #1243 delta review) ---------------------------------------------------


def _moved_at(monkeypatch: pytest.MonkeyPatch, project: Project, moved: Path, name: str) -> list[str]:
    """Move the exploration's folder to ``moved``, outside the project, right after ``storage.atomic``'s ``name``
    returns from its first call for ``round-01.toml``; the names the folder held then."""
    from benchhand_core.storage import atomic

    real = getattr(atomic, name)
    held: list[str] = []

    def editor_after(*arguments: Any) -> Any:
        returned = real(*arguments)
        if not held and any(str(each).lstrip(".").startswith("round-01.toml") for each in arguments):
            (project.folder / FOLDER).rename(moved)
            held.extend(sorted(os.listdir(moved)))
        return returned

    monkeypatch.setattr(atomic, name, editor_after)
    return held


def test_an_exploration_folder_moved_out_as_the_round_is_staged_gets_neither_the_round_nor_its_staged_file(
    project: Project, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The folder moves out right after the round's staged file is written and synced: the folder is checked again
    right before the publication, so the moved folder gets no ``round-01.toml`` and keeps no staged file."""
    _created(project)
    moved = tmp_path / "moved"
    held = _moved_at(monkeypatch, project, moved, "_synced_temporary_at")

    result = _round(project, TWO_CONCEPTS)

    assert (result["status"], codes(result)) == ("refused", ["write.path_outside"])
    staged = [name for name in held if name.startswith(".round-01.toml.") and name.endswith(".tmp")]
    assert (len(staged), len(held)) == (1, 2)  # the staged file was there as the folder moved
    assert sorted(os.listdir(moved)) == ["exploration.toml"]


def test_an_exploration_folder_moved_out_once_the_round_is_published_keeps_the_round_where_it_is(
    project: Project, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The folder moves out right after the rename that published the round: the call is ``write.path_outside``
    and the round stays in the moved folder, since benchhand never removes a file an editor may have saved over in
    place (bead bhn-5trm5, review r1 P0)."""
    _created(project)
    moved = tmp_path / "moved"
    held = _moved_at(monkeypatch, project, moved, "rename_new_at")

    result = _round(project, TWO_CONCEPTS)

    assert (result["status"], codes(result)) == ("refused", ["write.path_outside"])
    assert held == ["exploration.toml", "round-01.toml"]
    assert sorted(os.listdir(moved)) == ["exploration.toml", "round-01.toml"]


def test_a_scale_an_editor_lowers_as_the_round_plan_begins_is_judged_again_and_refuses_the_round(
    project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The round scores 3 at scale 5, which passes; at ``plan.begin`` an editor sets the scale to 2, which changes
    no file the call writes. The save's exploration checks run again before the intent, so the call is
    ``exploration.score_range`` and no round is written."""
    from benchhand_core.project import plan as plans

    _ok(_write(project, action="create", title="Harness anchor", scale=5))
    exploration = project.folder / FOLDER / "exploration.toml"
    lowered = exploration.read_text(encoding="utf-8").replace("scale = 5", "scale = 2")
    real = plans.pause

    def editor_at(point: str) -> None:
        if point == "plan.begin":
            exploration.write_text(lowered, encoding="utf-8")
        real(point)

    monkeypatch.setattr(plans, "pause", editor_at)
    scored = {
        "title": "Scored",
        "criteria": _GRIP,
        "concepts": [{"id": "knob", "label": "Knob", "status": "open", "scores": {"grip": 3}}],
    }

    result = _round(project, scored)

    assert (result["status"], codes(result)) == ("refused", ["exploration.score_range"])
    assert not (project.folder / ROUND_1).exists()
    assert not intent_exists(project.folder)


LONGEST_CONCEPT = "k" * 64
"""The longest concept id the tool takes (``ProjectEntityId``), so the longest sketch name is this and ``.png``."""


def _staged_size(name: str) -> int:
    """The bytes of the temporary file a sketch called ``name`` stages as, ``.<name>.<16 hex>.tmp``."""
    return len(name.encode()) + len(".x.0123456789abcdef.tmp") - 1


def test_a_sketch_name_too_long_to_stage_is_refused_before_anything_is_written(
    project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A sketch name whose staged temporary name is past the file name limit is ``exploration.sketch_name`` before any
    intent, and nothing is written. The concept id holds 64 characters, so no sketch of a real file name reaches 255
    bytes any more, and the limit is lowered to the longest name's staged size less one."""
    monkeypatch.setattr(exploration_write, "_NAME_MAX", _staged_size(f"{LONGEST_CONCEPT}.png") - 1)
    _created(project)
    source = _image(project, "render.png", PNG)
    before = files_of(project.folder)
    content = {"title": "Long", "concepts": [{"id": LONGEST_CONCEPT, "label": "Knob", "status": "open"}]}

    result = _round(project, content, sketches=[{"concept": LONGEST_CONCEPT, "from": source}])

    assert (result["status"], codes(result)) == ("refused", ["exploration.sketch_name"])
    assert result["findings"][0]["pointer"] == "/sketches/0/concept"
    assert files_of(project.folder) == before


def test_a_sketch_name_that_stages_in_exactly_the_file_name_limit_is_written(
    project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The longest sketch name the plan stages within the limit is written (bead bhn-5trm5, review r1 P1): the
    64-character concept and ``.png`` stage in exactly the lowered limit."""
    monkeypatch.setattr(exploration_write, "_NAME_MAX", _staged_size(f"{LONGEST_CONCEPT}.png"))
    _created(project)
    concept = LONGEST_CONCEPT
    source = _image(project, "render.png", PNG)
    content = {"title": "Long", "concepts": [{"id": concept, "label": "Knob", "status": "open"}]}

    reply = _ok(_round(project, content, sketches=[{"concept": concept, "from": source}]))

    sketch = f"{FOLDER}/sketches/{concept}.png"
    assert reply["written"] == [ROUND_1, sketch]
    assert (project.folder / sketch).read_bytes() == PNG
    assert _toml(project, ROUND_1)["concepts"][0]["sketch"] == f"sketches/{concept}.png"


def test_a_concept_id_of_65_characters_is_refused_before_anything_is_written(project: Project) -> None:
    """The tool's contract holds a concept id to 64 characters (``ProjectEntityId``, bead bhn-lryp0), the longest
    the export tree and the FreeCAD document take, so the one past it is refused at the call's arguments."""
    _created(project)
    concept = "k" * 65
    before = files_of(project.folder)
    content = {"title": "Long", "concepts": [{"id": concept, "label": "Knob", "status": "open"}]}

    result = _round(project, content)

    assert (result["status"], codes(result)) == ("error", ["chain.validation.argument_invalid"])
    assert files_of(project.folder) == before
