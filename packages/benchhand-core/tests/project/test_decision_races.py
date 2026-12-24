# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Decision writes racing an editor, a linked folder and git's own maintenance, in this process (design-v8.7 §5
Decisions and One-path writes; bead bhn-gp6tx.13) [INV-1, C-17, ADR-0026].

An editor's action runs at a named fault point of the one-path write (:mod:`benchhand_core.project.faults`), so
no timing is in it: a save in place, or a move of the decision to another slug, between the call's read and its
install is ``write.conflict`` with the editor's bytes kept, and no file is made under the old name. A ``decisions/``
that is a link to a folder outside the project is ``write.path_outside``, and the folder it leads to is left as
it was. A retitle's objects are under B1 before its intent names them, and its retry needs no commit that a later
draft and ``git gc`` leave unreachable."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pygit2
import pytest
from benchhand_core.project import plan_records, refs
from benchhand_core.project.drafts import Drafted, take_draft
from benchhand_core.project.faults import fault_hook
from benchhand_core.project.open import Opened, open_project
from benchhand_core.project.store import Store, find_store
from benchhand_core.project.ulid import new_ulid
from git_support import git, plain_git, snapshot

from .decision_support import Inputs, Project, codes, server
from .decision_support import open_project as open_through_chain

pytestmark = pytest.mark.usefixtures(plain_git.__name__)

PINS = "decisions/DR-001-pins.md"
SHOP = "decisions/DR-001-shop-pins.md"
EDITED = "\nAn editor's line.\n"


@pytest.fixture(scope="module")
def run() -> tuple[Inputs, Any]:
    return server()


@pytest.fixture
def project(run: tuple[Inputs, Any], tmp_path: Path) -> Project:
    inputs, chain = run
    return open_through_chain(inputs, chain, tmp_path)


def _at(point: str, action: Callable[[], None]) -> Callable[[str], None]:
    """A fault hook that runs ``action`` once, at the first crossing of ``point``."""
    done: list[str] = []

    def hook(name: str) -> None:
        if name == point and not done:
            done.append(name)
            action()

    return hook


def _update(project: Project, created: dict[str, Any]) -> dict[str, Any]:
    return project.write(decision_id="DR-001", sha256=created["sha256"], body="Changed by the agent.\n")


def _approve(project: Project, created: dict[str, Any]) -> dict[str, Any]:
    return project.approve("DR-001", created["decision_sha256"])


_CALLS = {"update": _update, "approval": _approve}


# --- an editor between the read and the install ------------------------------------------------------------------


@pytest.mark.parametrize("point", ["plan.synced", "classified"])
@pytest.mark.parametrize("call", sorted(_CALLS))
def test_a_decision_moved_to_another_slug_mid_write_is_a_conflict_and_its_old_name_stays_free(
    project: Project, call: str, point: str
) -> None:
    created = project.create("Pins", body="Pins.\n")
    moved = project.folder / SHOP

    def move() -> None:
        (project.folder / PINS).rename(moved)
        moved.write_text(moved.read_text(encoding="utf-8") + EDITED, encoding="utf-8")

    with fault_hook(_at(point, move)):
        reply = _CALLS[call](project, created)

    assert (reply["status"], codes(reply)) == ("refused", ["write.conflict"]), reply
    assert moved.read_text(encoding="utf-8").endswith(EDITED)
    assert project.decisions() == ["DR-001-shop-pins.md"]


@pytest.mark.parametrize("point", ["plan.synced", "classified", "displaced"])
@pytest.mark.parametrize("call", sorted(_CALLS))
def test_an_editor_save_mid_write_is_a_conflict_and_the_editors_bytes_hold_the_path(
    project: Project, call: str, point: str
) -> None:
    """F8's orderings on a v8 project: a save after the call's read, before the displacement or between it and the
    install, is never overwritten."""
    created = project.create("Pins", body="Pins.\n")
    file = project.folder / PINS
    text = file.read_text(encoding="utf-8") + EDITED

    def save() -> None:  # at displaced the path is empty, and the save makes the file again
        file.write_text(text, encoding="utf-8")

    with fault_hook(_at(point, save)):
        reply = _CALLS[call](project, created)

    assert (reply["status"], codes(reply)) == ("refused", ["write.conflict"]), reply
    assert file.read_text(encoding="utf-8").endswith(EDITED)
    assert project.front(PINS)["status"] == "proposed"


# --- a linked decisions/ [ADR-0026] -------------------------------------------------------------------------------


def _linked_away(project: Project) -> tuple[Path, dict[str, str]]:
    """``decisions/`` made a link to a sibling folder outside the project, which holds a decision of its own."""
    sibling = project.folder.parent / "sibling"
    sibling.mkdir()
    (sibling / "DR-007-elsewhere.md").write_text("not this project's\n", encoding="utf-8")
    (project.folder / "decisions").symlink_to(sibling, target_is_directory=True)
    return sibling, snapshot(sibling)


def test_a_create_through_a_linked_decisions_folder_is_path_outside_and_writes_nothing_there(
    project: Project,
) -> None:
    sibling, before = _linked_away(project)

    refused = project.write(title="Hinge pin")

    assert (refused["status"], codes(refused)) == ("refused", ["write.path_outside"]), refused
    assert snapshot(sibling) == before


# --- a retitle's objects and its retry ---------------------------------------------------------------------------


def _store(project: Project) -> Store:
    store = find_store(project.folder)
    assert isinstance(store, Store)
    return store


def _objects(repo: pygit2.Repository, tree: pygit2.Tree) -> Iterator[pygit2.Oid]:
    """Every tree and blob that ``tree`` reaches, itself included."""
    yield tree.id
    for entry in tree:
        if isinstance(entry, pygit2.Tree):
            yield from _objects(repo, entry)
        else:
            yield entry.id


def test_a_retitles_intent_is_created_only_after_b1_covers_t_and_every_object_made_for_it(
    project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    created = project.create("Pins")
    (project.folder / "spec.md").write_text("See [the pins](decisions/DR-001-pins.md).\n", encoding="utf-8")
    synced: set[pygit2.Oid] = set()
    at_intent: list[set[pygit2.Oid]] = []
    real_sync, real_create = refs.sync_objects, plan_records.create_ref

    def sync_objects(store: Store, oids: Any) -> None:
        oids = list(oids)
        synced.update(oids)
        real_sync(store, oids)

    def create_ref(store: Store, name: str, target: pygit2.Oid, **kwargs: Any) -> None:
        real_create(store, name, target, **kwargs)
        if name.endswith("/intent"):
            at_intent.append(set(synced))

    monkeypatch.setattr(refs, "sync_objects", sync_objects)
    monkeypatch.setattr(plan_records, "create_ref", create_ref)

    retitled = project.write(decision_id="DR-001", sha256=created["sha256"], title="Shoulder pins")

    assert retitled["status"] == "ok", retitled
    repo = _store(project).repo
    head = next(ref for ref in repo.references if ref.endswith("/head") and "/wt/" in ref)
    t = repo[repo.references[head].target].peel(pygit2.Commit)
    d = t.parents[0]
    made = {t.id, *_objects(repo, t.tree)} - set(_objects(repo, d.tree))
    assert made and len(at_intent) == 1
    assert made <= at_intent[0], made - at_intent[0]


def test_a_retry_of_a_retitle_after_another_draft_and_git_gc_returns_its_first_reply(
    project: Project,
) -> None:
    created = project.create("Pins", body="Pins.\n")
    op_id = new_ulid()
    arguments = {"decision_id": "DR-001", "sha256": created["sha256"], "title": "Shoulder pins"}
    first = project.write(op_id, **arguments)
    assert first["status"] == "ok", first
    (project.folder / "spec.md").write_text("# Lamp, again\n", encoding="utf-8")
    opened = open_project(project.folder)
    assert isinstance(opened, Opened), opened
    drafted = take_draft(opened)  # <W>/head leaves T, and nothing else names it
    assert isinstance(drafted, Drafted) and drafted.draft is not None
    git(project.folder, "-c", "gc.reflogExpire=now", "gc", "--prune=now", "--quiet")

    again = project.write(op_id, **arguments)

    assert again["status"] == "ok", again
    assert again["payload"] == first["payload"]
