# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The decision index and the rename's recovery on the write boundary (spec 001, FR-061, research R17; spec 012,
FR-008, FR-013; bead `bhn-mol-g7o.7`).

Each test writes a real project folder through `WriteBoundary` and reads it back. A kill is a fault injected at
one call of the record transaction, with its own roll-back switched off, as a killed process leaves it; the next
session's recovery then settles the journal. The update's refusals, its conflicts and its rewrites are tested in
`test_decision_update.py`."""

from __future__ import annotations

import errno
import json
import os
import re
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from benchhand_core.flow.boundary import WriteBoundary
from benchhand_core.flow.decision_index import INDEX_PATH
from benchhand_core.flow.decisions import DecisionUpdate, RecordStoreDecisionWriter, update_decision
from benchhand_core.flow.findings import CONFLICT
from benchhand_core.record import documents, store
from benchhand_core.record.model import Decision
from store_support import patch_store

DECISIONS = documents.DECISIONS_DIR
PRODUCT = documents.PRODUCT.path
PINS = "DR-003-press-fit-pivot-pins.md"
NEW_PINS = "DR-003-pivot-pins.md"
NOTE = f"{documents.PARTS_DIR}/LMP-0001/part.yaml"
CITING = f"{DECISIONS}/DR-005-print-the-petg-parts-in-house-on-a-bambu-lab-h2d.md"


def tree(root: Path) -> dict[str, bytes]:
    """Every file of the project but its state folder `.benchhand/`, by relative path."""
    found = {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }
    return {path: data for path, data in found.items() if not path.startswith(".benchhand/")}


def boundary(root: Path) -> WriteBoundary:
    return WriteBoundary(root, RecordStoreDecisionWriter())


def index_rows(root: Path) -> list[str]:
    text = (root / INDEX_PATH).read_text(encoding="utf-8")
    return [line for line in text.splitlines() if line.startswith("| [DR-")]


def commit_copy(root: Path, title: str = "A copy") -> str:
    """One flow write of a copy of the record's first decision, under `title`, with a change to product.yaml; the
    id it was given."""
    first = sorted(path.name for path in (root / DECISIONS).glob("DR-*.md"))[0]
    source = store.read_decision(root, first)
    decision = Decision(source.slug, source.front.model_copy(update={"title": title}), source.body)
    with boundary(root).write([PRODUCT]) as session:
        outcome = session.commit(
            decision, {PRODUCT: (root / PRODUCT).read_text(encoding="utf-8") + "# effect\n"}
        )
    assert outcome.findings == () and outcome.decision_id is not None, outcome.findings
    return outcome.decision_id


# --- the index is regenerated in the write's own commit ---------------------------------------------------


def test_a_new_decision_regenerates_the_index_from_every_decision_in_number_order(lamp_arm: Path) -> None:
    """FR-008: the index lists each decision file by number, the new one included, whatever the file held."""
    (lamp_arm / INDEX_PATH).write_text("a hand edit\n", encoding="utf-8")

    key = commit_copy(lamp_arm, "The eleventh")

    names = sorted(path.name for path in (lamp_arm / DECISIONS).glob("DR-*.md"))
    decisions = [store.read_decision(lamp_arm, name) for name in names]
    assert key == "DR-011" and decisions[-1].id == key
    assert index_rows(lamp_arm) == [
        f"| [{d.id}]({d.file_name}) | {d.front.title} | {d.front.status.value} | {d.front.date} |"
        for d in decisions
    ]
    assert "a hand edit" not in (lamp_arm / INDEX_PATH).read_text(encoding="utf-8")
    assert store.read_record(lamp_arm).errors == []  # the index is no decision


def test_the_index_is_created_when_the_project_has_none(lamp_arm: Path) -> None:
    (lamp_arm / INDEX_PATH).unlink()

    commit_copy(lamp_arm)

    assert len(index_rows(lamp_arm)) == len(list((lamp_arm / DECISIONS).glob("DR-*.md")))


def test_the_index_text_is_the_same_for_the_same_decisions(lamp_arm: Path) -> None:
    """The index is a function of the decisions alone: an update that changes no decision field leaves its
    bytes as the last write made them."""
    commit_copy(lamp_arm)
    written = (lamp_arm / INDEX_PATH).read_bytes()

    outcome = update_decision(boundary(lamp_arm), DecisionUpdate("DR-003", title="Press-fit pivot pins"))

    assert outcome.findings == ()
    assert (lamp_arm / INDEX_PATH).read_bytes() == written


def test_a_pipe_in_a_title_stays_in_its_table_cell(lamp_arm: Path) -> None:
    commit_copy(lamp_arm, "A | B")

    assert "| A \\| B | " in index_rows(lamp_arm)[-1]


def test_a_decision_file_that_does_not_read_refuses_the_write_and_changes_nothing(lamp_arm: Path) -> None:
    (lamp_arm / DECISIONS / PINS).write_text("no front matter here\n", encoding="utf-8")
    before = tree(lamp_arm)
    first = sorted(path.name for path in (lamp_arm / DECISIONS).glob("DR-*.md"))[0]
    decision = store.read_decision(lamp_arm, first)

    with boundary(lamp_arm).write([PRODUCT]) as session:
        outcome = session.commit(decision, {PRODUCT: "# lost\n"})

    assert not outcome.written and outcome.findings[0].code == "record.unreadable"
    assert tree(lamp_arm) == before


def test_an_update_regenerates_the_index_and_keeps_the_id_and_the_number(lamp_arm: Path) -> None:
    """FR-013, FR-014: a retitle and a status change give the row of the same id its new title and status; the set
    of ids, and the next number, stay."""
    ids = sorted(store.load_record(lamp_arm).decisions)

    outcome = update_decision(
        boundary(lamp_arm),
        DecisionUpdate(
            "DR-002", title="Rebaseline the masses", status="superseded", superseded_by=("DR-004",)
        ),
    )

    assert outcome.findings == () and outcome.decision is not None and outcome.decision.id == "DR-002"
    assert sorted(store.load_record(lamp_arm).decisions) == ids
    assert store.next_decision_id(lamp_arm) == "DR-011"
    row = next(line for line in index_rows(lamp_arm) if line.startswith("| [DR-002]"))
    assert row.startswith(f"| [DR-002]({outcome.decision.file_name}) | Rebaseline the masses | superseded | ")
    assert len(index_rows(lamp_arm)) == len(ids)


# --- a rename killed at each publish step ------------------------------------------------------------------


def cite(root: Path) -> None:
    """A part note and a decision body that link to DR-003's file."""
    with (root / NOTE).open("a", encoding="utf-8") as note:
        note.write(f"# pins: [DR-003](../../decisions/{PINS})\n")
    with (root / CITING).open("a", encoding="utf-8") as body:
        body.write(f"\nSee [the pins]({PINS}#context).\n")


def rename(root: Path) -> None:
    outcome = update_decision(boundary(root), DecisionUpdate("DR-003", slug="pivot-pins"))
    assert outcome.findings == () and set(outcome.rewritten) == {INDEX_PATH, CITING, NOTE}


def killed_at(monkeypatch: pytest.MonkeyPatch, point: str, action: Callable[[], Any]) -> None:
    """Run `action`, a write whose record transaction is stopped as a kill stops it and leaves its journal: before
    its `point`th file write (`write-N`) or before the step of that name (`_bump_generation`, `_commit`, ...)."""
    patch_store(monkeypatch, "_roll_back", lambda *_: None)
    if point.startswith("write-"):
        stop_before, writes = int(point.removeprefix("write-")), 0
        for name in ("_create_target", "_write_target"):
            real = getattr(store, name)

            def stopping(*args: Any, real: Callable[..., Any] = real) -> Any:
                nonlocal writes
                writes += 1
                if writes == stop_before:
                    raise OSError(errno.EIO, "stopped")
                return real(*args)

            patch_store(monkeypatch, name, stopping)
    else:

        def stop(*_: Any) -> None:
            raise OSError(errno.EIO, "stopped")

        patch_store(monkeypatch, point, stop)
    with pytest.raises(OSError):
        action()
    monkeypatch.undo()


# a rename stages 5 files: the new decision file, the removal of the old one, the index, the citing decision and
# the part note. A kill before the commit point, the rename of the journal away, leaves the old record; one
# after it leaves the new.
BEFORE_COMMIT = [f"write-{n}" for n in range(1, 6)] + ["_bump_generation", "_rename_journal_away"]
AFTER_COMMIT = ["_commit"]


def recover(root: Path) -> list[str]:
    """The next flow write session's recovery, and what it restored."""
    with boundary(root).write([]) as session:
        return [finding.code for finding in session.state.records]


@pytest.mark.parametrize("point", [*BEFORE_COMMIT, *AFTER_COMMIT])
def test_a_rename_killed_at_each_publish_step_recovers_to_the_old_or_the_new_record_never_a_mix(
    lamp_arm: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, point: str
) -> None:
    """FR-061, R17: the renamed decision file, its link rewrites and the index are one commit. Killed at any of its
    steps, the next session recovers to every file as it was, or every file as the rename left it, never the
    renamed file with a stale link, nor a link to a file that isn't there."""
    cite(lamp_arm)
    clean = tmp_path / "clean"
    shutil.copytree(lamp_arm, clean)
    rename(clean)
    old, new = tree(lamp_arm), tree(clean)
    assert f"{DECISIONS}/{NEW_PINS}" in new and f"{DECISIONS}/{PINS}" not in new

    killed_at(monkeypatch, point, lambda: rename(lamp_arm))
    recovered = recover(lamp_arm)

    after = tree(lamp_arm)
    if point in BEFORE_COMMIT:
        assert (after, recovered) == (old, ["record.transaction_recovered"])
    else:
        assert (after, recovered) == (new, [])
    assert not (lamp_arm / store.TXN_JOURNAL).exists()
    assert store.load_record(lamp_arm).decisions["DR-003"].id == "DR-003"  # the record reads


@pytest.mark.parametrize(
    "point", ["write-1", "write-2", "write-3", "_bump_generation", "_rename_journal_away", "_commit"]
)
def test_a_new_decision_killed_at_each_publish_step_leaves_its_file_effect_and_index_all_or_none(
    lamp_arm: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, point: str
) -> None:
    """FR-061: the decision file, product.yaml's effect and the regenerated index land together or not at all."""
    clean = tmp_path / "clean"
    shutil.copytree(lamp_arm, clean)
    commit_copy(clean)
    old, new = tree(lamp_arm), tree(clean)
    assert {path for path in new if new[path] != old.get(path)} >= {INDEX_PATH, PRODUCT}

    killed_at(monkeypatch, point, lambda: commit_copy(lamp_arm))
    recover(lamp_arm)

    assert tree(lamp_arm) == (new if point == "_commit" else old)


# --- a file that is not among the ones the call read -----------------------------------------------------------


def test_an_update_that_rewrites_a_file_the_call_did_not_read_is_refused_and_changes_nothing(
    lamp_arm: Path,
) -> None:
    cite(lamp_arm)
    before = tree(lamp_arm)
    old_path = f"{DECISIONS}/{PINS}"
    current = store.read_decision(lamp_arm, PINS)
    renamed = Decision("pivot-pins", current.front, current.body)

    with boundary(lamp_arm).write([old_path]) as session, pytest.raises(ValueError, match="rewrite target"):
        session.commit_update(old_path, renamed, {NOTE: "# not read\n"})

    assert tree(lamp_arm) == before


def test_a_file_that_lands_at_the_new_name_while_the_call_writes_is_a_conflict_and_changes_nothing(
    lamp_arm: Path,
) -> None:
    """The renamed file is created by a link that never replaces one: a file saved at its name meanwhile stands."""
    cite(lamp_arm)
    landed = lamp_arm / DECISIONS / NEW_PINS

    class Saving(RecordStoreDecisionWriter):
        def render(self, decision: Decision) -> tuple[str, str]:
            landed.write_text("saved by hand\n", encoding="utf-8")
            return super().render(decision)

    before = tree(lamp_arm)
    outcome = update_decision(WriteBoundary(lamp_arm, Saving()), DecisionUpdate("DR-003", slug="pivot-pins"))

    assert outcome.decision is None and [finding.code for finding in outcome.findings] == [CONFLICT]
    assert tree(lamp_arm) == {**before, f"{DECISIONS}/{NEW_PINS}": b"saved by hand\n"}


# --- what the index reads, and what it refuses ---------------------------------------------------------------


def retitle_file(path: Path, title: str) -> None:
    """The decision file `path` with its front matter's title set to `title`."""
    text = path.read_text(encoding="utf-8")
    path.write_text(
        re.sub(r"(?m)^title: .*$", lambda _: f"title: {json.dumps(title)}", text, count=1), "utf-8"
    )


def first_decision(root: Path) -> Decision:
    return store.read_decision(root, sorted(path.name for path in (root / DECISIONS).glob("DR-*.md"))[0])


def create_outcome(root: Path) -> Any:
    """One flow write of a copy of the first decision, with a change to product.yaml, and its outcome."""
    with boundary(root).write([PRODUCT]) as session:
        return session.commit(first_decision(root), {PRODUCT: "# effect\n"})


@pytest.mark.parametrize("kind", ["link to a decision", "folder"])
def test_an_index_that_is_a_link_or_not_a_file_refuses_the_write_and_changes_nothing(
    lamp_arm: Path, kind: str
) -> None:
    """The index is written through the path, so a link there would replace the decision it points to."""
    index = lamp_arm / INDEX_PATH
    index.unlink()
    if kind == "folder":
        index.mkdir()
    else:
        index.symlink_to(PINS)
    before = tree(lamp_arm)

    outcome = create_outcome(lamp_arm)

    assert not outcome.written
    assert [finding.code for finding in outcome.findings] == (
        [CONFLICT] if kind != "folder" else ["flow.file.not_regular"]
    )
    assert tree(lamp_arm) == before
    assert index.is_symlink() == (kind != "folder")


def test_a_title_that_links_to_a_renamed_file_leaves_no_stale_link_in_the_index(lamp_arm: Path) -> None:
    """The rename rewrites the other decision's title; the index is made from that rewritten title, as text."""
    retitle_file(lamp_arm / CITING, f"See [the pins]({PINS}) first")

    outcome = update_decision(boundary(lamp_arm), DecisionUpdate("DR-003", slug="pivot-pins"))

    assert outcome.findings == ()
    index = (lamp_arm / INDEX_PATH).read_text(encoding="utf-8")
    assert PINS not in index
    assert f"See \\[the pins\\]({NEW_PINS}) first" in index
    assert (
        store.read_decision(lamp_arm, CITING.rpartition("/")[2]).front.title
        == f"See [the pins]({NEW_PINS}) first"
    )


def test_a_title_is_plain_text_in_its_cell(lamp_arm: Path) -> None:
    commit_copy(lamp_arm, "`code` *a* _b_ <x> [l](u) \\ | R&amp;D ~~Draft~~")

    assert index_rows(lamp_arm)[-1].split(" | ")[1] == (
        "\\`code\\` \\*a\\* \\_b\\_ \\<x\\> \\[l\\](u) \\\\ \\| R\\&amp;D \\~\\~Draft\\~\\~"
    )


@pytest.mark.parametrize(
    ("title", "cell"),
    [
        ("see https://example.com/a now", "see https\\://example.com/a now"),
        ("HTTP://X.test and ftp://h", "HTTP\\://X.test and ftp\\://h"),
        ("www.example.com", "www\\.example.com"),
        ("WWW.Example.com and awww.x", "WWW\\.Example.com and awww.x"),
        ("mail me@example.com", "mail me\\@example.com"),
        ("Version 1.2: pins at 3.5", "Version 1.2: pins at 3.5"),
    ],
)
def test_a_title_is_left_no_bare_url_for_autolinking(lamp_arm: Path, title: str, cell: str) -> None:
    commit_copy(lamp_arm, title)

    assert index_rows(lamp_arm)[-1].split(" | ")[1] == cell


def changed_decision(root: Path) -> dict[str, bytes | None]:
    """An editor's save of one decision: the files it leaves changed, by path."""
    path = root / DECISIONS / "DR-002-rebaseline-part-mass-targets-from-f3-references.md"
    path.write_bytes(path.read_bytes() + b"\nsaved\n")
    return {f"{DECISIONS}/{path.name}": path.read_bytes()}


def added_decision(root: Path) -> dict[str, bytes | None]:
    path = root / DECISIONS / "DR-099-late.md"
    path.write_text("saved by hand\n", encoding="utf-8")
    return {f"{DECISIONS}/{path.name}": path.read_bytes()}


def removed_decision(root: Path) -> dict[str, bytes | None]:
    path = root / DECISIONS / "DR-002-rebaseline-part-mass-targets-from-f3-references.md"
    path.unlink()
    return {f"{DECISIONS}/{path.name}": None}


def folder_decision(root: Path) -> dict[str, bytes | None]:
    """An editor's save that leaves a folder where the decision file was."""
    path = root / DECISIONS / "DR-002-rebaseline-part-mass-targets-from-f3-references.md"
    path.unlink()
    path.mkdir()
    return {f"{DECISIONS}/{path.name}": None}


def oversized_decision(root: Path) -> dict[str, bytes | None]:
    """An editor's save that grows the decision file past the record store's byte cap."""
    path = root / DECISIONS / "DR-002-rebaseline-part-mass-targets-from-f3-references.md"
    path.write_bytes(b"x" * (store.MAX_DOCUMENT_BYTES.value + 1))
    return {f"{DECISIONS}/{path.name}": path.read_bytes()}


@pytest.mark.parametrize(
    "save",
    [changed_decision, added_decision, removed_decision, folder_decision, oversized_decision],
)
def test_a_decision_saved_after_the_index_read_it_is_a_conflict_and_publishes_nothing(
    lamp_arm: Path, monkeypatch: pytest.MonkeyPatch, save: Callable[[Path], dict[str, bytes | None]]
) -> None:
    """A write of product.yaml alone reads no decision for its own sake; the index does, so the write's last check
    covers the decision files it was made from and the folder's listing."""
    before = tree(lamp_arm)
    saved: dict[str, bytes | None] = {}
    real = store.RecordTransaction.write

    def writing(self: store.RecordTransaction, path: str, text: str, *rest: Any) -> Any:
        if path == INDEX_PATH:  # the index is made: an editor saves a decision now
            saved.update(save(lamp_arm))
        return real(self, path, text, *rest)

    monkeypatch.setattr(store.RecordTransaction, "write", writing)
    outcome = create_outcome(lamp_arm)

    assert not outcome.written and [finding.code for finding in outcome.findings] == [CONFLICT]
    expected = {**before, **saved}
    assert tree(lamp_arm) == {path: data for path, data in expected.items() if data is not None}


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads any file")
def test_an_unreadable_decision_file_refuses_the_write_as_unreadable_instead_of_raising(
    lamp_arm: Path,
) -> None:
    locked = lamp_arm / DECISIONS / "DR-002-rebaseline-part-mass-targets-from-f3-references.md"
    before = tree(lamp_arm)
    locked.chmod(0)
    try:
        outcome = create_outcome(lamp_arm)
    finally:
        locked.chmod(0o644)

    assert not outcome.written
    assert [(finding.code, finding.path) for finding in outcome.findings] == [
        ("record.unreadable", f"{DECISIONS}/{locked.name}")
    ]
    assert tree(lamp_arm) == before


@pytest.mark.parametrize("taken", ["folder", "file past the byte cap", "readable file with the same id"])
def test_a_rename_to_a_taken_name_is_a_conflict_whatever_stands_there(lamp_arm: Path, taken: str) -> None:
    """`update_decision` judges the name by what stands there, before it reads anything at it."""
    target = lamp_arm / DECISIONS / NEW_PINS
    if taken == "folder":
        target.mkdir()
    elif taken == "file past the byte cap":
        target.write_bytes(b"x" * (store.MAX_DOCUMENT_BYTES.value + 1))
    else:
        target.write_bytes((lamp_arm / DECISIONS / PINS).read_bytes())
    before = tree(lamp_arm)

    outcome = update_decision(boundary(lamp_arm), DecisionUpdate("DR-003", slug="pivot-pins"))

    assert outcome.decision is None
    assert [(finding.code, finding.path) for finding in outcome.findings] == [
        (CONFLICT, f"{DECISIONS}/{NEW_PINS}")
    ]
    assert tree(lamp_arm) == before


def test_two_decision_files_with_one_id_refuse_the_write_naming_both_and_change_nothing(
    lamp_arm: Path,
) -> None:
    twin = lamp_arm / DECISIONS / "DR-003-twin.md"
    twin.write_bytes((lamp_arm / DECISIONS / PINS).read_bytes())
    before = tree(lamp_arm)

    outcome = create_outcome(lamp_arm)

    assert not outcome.written
    (finding,) = outcome.findings
    assert finding.code == "decision.duplicate"
    assert PINS in finding.message and finding.path == f"{DECISIONS}/{twin.name}"
    assert tree(lamp_arm) == before


@pytest.mark.skipif(os.geteuid() == 0, reason="root searches any folder")
def test_a_decisions_folder_that_cannot_be_searched_refuses_a_create_instead_of_raising(
    lamp_arm: Path,
) -> None:
    decision = first_decision(lamp_arm)
    folder = lamp_arm / DECISIONS
    folder.chmod(0)
    try:
        with boundary(lamp_arm).write([PRODUCT]) as session:
            outcome = session.commit(decision, {PRODUCT: "# effect\n"})
    finally:
        folder.chmod(0o755)

    assert not outcome.written
    assert [finding.code for finding in outcome.findings] == ["record.unreadable"]
    assert all((finding.path or "").startswith(DECISIONS) for finding in outcome.findings)


@pytest.mark.skipif(os.geteuid() == 0, reason="root searches any folder")
def test_a_decisions_folder_that_cannot_be_searched_refuses_an_update_instead_of_raising(
    lamp_arm: Path,
) -> None:
    folder = lamp_arm / DECISIONS
    folder.chmod(0)
    try:
        outcome = update_decision(boundary(lamp_arm), DecisionUpdate("DR-003", status="accepted"))
    finally:
        folder.chmod(0o755)

    assert outcome.decision is None
    assert [finding.code for finding in outcome.findings] == ["record.unreadable"]
    assert all((finding.path or "").startswith(DECISIONS) for finding in outcome.findings)


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads any folder")
def test_an_update_keeps_an_index_refusal_on_the_decisions_folder(
    lamp_arm: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = lamp_arm / DECISIONS
    before = tree(lamp_arm)
    real = store.RecordTransaction.write

    def writing(self: store.RecordTransaction, path: str, text: str, *rest: Any) -> Any:
        if path == INDEX_PATH:  # the index is staged: the folder stays searchable but stops being listable
            folder.chmod(0o311)
        return real(self, path, text, *rest)

    monkeypatch.setattr(store.RecordTransaction, "write", writing)
    try:
        outcome = update_decision(boundary(lamp_arm), DecisionUpdate("DR-003", status="accepted"))
    finally:
        folder.chmod(0o755)

    assert outcome.decision is None
    assert [(finding.code, finding.path) for finding in outcome.findings] == [
        ("record.unreadable", DECISIONS)
    ]
    assert tree(lamp_arm) == before


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads any file")
def test_a_decision_that_becomes_unreadable_after_the_index_read_refuses_the_write_instead_of_raising(
    lamp_arm: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    locked = lamp_arm / DECISIONS / "DR-002-rebaseline-part-mass-targets-from-f3-references.md"
    before = tree(lamp_arm)
    real = store.RecordTransaction.write

    def writing(self: store.RecordTransaction, path: str, text: str, *rest: Any) -> Any:
        if path == INDEX_PATH:  # the index is made: the file stops being readable now
            locked.chmod(0)
        return real(self, path, text, *rest)

    monkeypatch.setattr(store.RecordTransaction, "write", writing)
    try:
        outcome = create_outcome(lamp_arm)
    finally:
        locked.chmod(0o644)

    assert not outcome.written
    assert [(finding.code, finding.path) for finding in outcome.findings] == [
        ("record.unreadable", f"{DECISIONS}/{locked.name}")
    ]
    assert tree(lamp_arm) == before


def test_an_update_with_two_decision_files_of_one_id_names_both(lamp_arm: Path) -> None:
    """The refusal of the index keeps the location of the files it came from, for an update as for a create."""
    twin = lamp_arm / DECISIONS / "DR-003-twin.md"
    twin.write_bytes((lamp_arm / DECISIONS / PINS).read_bytes())
    before = tree(lamp_arm)

    outcome = update_decision(boundary(lamp_arm), DecisionUpdate("DR-002", status="accepted"))

    assert outcome.decision is None
    (finding,) = outcome.findings
    assert finding.code == "decision.duplicate"
    assert finding.path == f"{DECISIONS}/{twin.name}" and PINS in finding.message
    assert tree(lamp_arm) == before


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads any file")
def test_an_update_with_an_unreadable_unrelated_decision_names_that_file(lamp_arm: Path) -> None:
    locked = lamp_arm / DECISIONS / PINS
    before = tree(lamp_arm)
    locked.chmod(0)
    try:
        outcome = update_decision(boundary(lamp_arm), DecisionUpdate("DR-002", status="accepted"))
    finally:
        locked.chmod(0o644)

    assert outcome.decision is None
    assert [(finding.code, finding.path) for finding in outcome.findings] == [
        ("record.unreadable", f"{DECISIONS}/{PINS}")
    ]
    assert tree(lamp_arm) == before
