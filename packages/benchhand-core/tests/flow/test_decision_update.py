# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The decision update (spec 012, FR-013; bead `bhn-uoi`) on the converted lamp-arm record.

Each test changes a real project folder through `update_decision` and reads the folder back: the decision file,
its new name, the links that cite it, and, for a refusal, that no file changed."""

from __future__ import annotations

import dataclasses
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from benchhand_core.flow import boundary as boundary_module
from benchhand_core.flow import decisions
from benchhand_core.flow.boundary import WriteBoundary
from benchhand_core.flow.decisions import (
    MAX_SLUG,
    DecisionUpdate,
    RecordStoreDecisionWriter,
    rewrite_links,
    slug_of,
    update_decision,
)
from benchhand_core.flow.findings import CONFLICT, READ_BACK, UNKNOWN_DECISION
from benchhand_core.record import documents, store
from benchhand_core.record.errors import RecordError, WorkLimit
from benchhand_core.record.model import Decision, as_json
from benchhand_core.record.rules import evidence_cells

DECISIONS = documents.DECISIONS_DIR
PINS = "DR-003-press-fit-pivot-pins.md"
INDEX = f"{DECISIONS}/index.md"
NOTE = f"{documents.PARTS_DIR}/LMP-0001/part.yaml"
CITING = f"{DECISIONS}/DR-005-print-the-petg-parts-in-house-on-a-bambu-lab-h2d.md"


def tree(root: Path) -> dict[str, bytes]:
    """Every file under `root` but the state folder `.benchhand/` (the lock and the transaction counter), by its relative path."""
    found = {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }
    return {path: data for path, data in found.items() if not path.startswith(".benchhand/")}


def boundary(root: Path) -> WriteBoundary:
    return WriteBoundary(root, RecordStoreDecisionWriter())


def cite_pins(root: Path) -> None:
    """A part note and a decision body that link to DR-003's file, and a code span and a fenced block that only
    show its name."""
    with (root / NOTE).open("a", encoding="utf-8") as note:
        note.write(f"# pins: [DR-003](../../decisions/{PINS})\n")
    with (root / CITING).open("a", encoding="utf-8") as body:
        body.write(f"\nSee [the pins]({PINS}#context) and `[x]({PINS})`.\n\n```\n[x]({PINS})\n```\n")


@pytest.fixture
def cited(lamp_arm: Path) -> Path:
    cite_pins(lamp_arm)
    assert PINS in (lamp_arm / INDEX).read_text(encoding="utf-8")
    return lamp_arm


def test_a_retitle_renames_the_file_and_rewrites_every_link_to_it(cited: Path) -> None:
    """FR-013, IR-214: the title and the file name change, the id stays, and each link that cited the old file name
    (the index, a decision body, a part note) cites the new one; the other decisions read as before."""
    before = tree(cited)
    new_name = "DR-003-press-fit-pivot-pins-with-a-shoulder.md"

    outcome = update_decision(
        boundary(cited), DecisionUpdate("DR-003", title="Press-fit pivot pins, with a shoulder")
    )

    assert outcome.findings == ()
    assert outcome.decision is not None and outcome.decision.file_name == new_name
    after = tree(cited)
    assert f"{DECISIONS}/{PINS}" not in after and f"{DECISIONS}/{new_name}" in after
    assert store.read_decision(cited, new_name).front.title == "Press-fit pivot pins, with a shoulder"
    assert store.read_decision(cited, new_name).id == "DR-003"
    assert set(outcome.rewritten) == {INDEX, CITING, NOTE}
    assert f"[DR-003]({new_name})" in after[INDEX].decode()
    assert f"]({new_name}#context)" in after[CITING].decode()
    assert f"../../decisions/{new_name})" in after[NOTE].decode()
    # the code span and the fenced block only show the old name, and are left alone
    assert f"`[x]({PINS})`" in after[CITING].decode() and f"```\n[x]({PINS})\n```" in after[CITING].decode()
    untouched = set(before) - {INDEX, CITING, NOTE, f"{DECISIONS}/{PINS}"}
    assert all(after[path] == before[path] for path in untouched)
    assert PINS not in "".join(after[path].decode() for path in after if path not in {CITING})
    store.load_record(cited)  # every decision and document still reads


def test_a_retitle_to_the_same_slug_rewrites_the_title_and_renames_nothing(lamp_arm: Path) -> None:
    before = tree(lamp_arm)

    outcome = update_decision(boundary(lamp_arm), DecisionUpdate("DR-003", title="Press-fit pivot pins!"))

    assert outcome.findings == () and outcome.rewritten == ()
    after = tree(lamp_arm)
    assert set(after) == set(before)
    assert {path for path in after if after[path] != before[path]} == {f"{DECISIONS}/{PINS}", INDEX}
    assert store.read_decision(lamp_arm, PINS).front.title == "Press-fit pivot pins!"
    assert f"| [DR-003]({PINS}) | Press-fit pivot pins! | " in after[INDEX].decode()


def test_a_status_change_to_superseded_writes_superseded_by_and_keeps_the_file(lamp_arm: Path) -> None:
    before = tree(lamp_arm)
    name = "DR-002-rebaseline-part-mass-targets-from-f3-references.md"
    body = store.read_decision(lamp_arm, name).body

    outcome = update_decision(
        boundary(lamp_arm), DecisionUpdate("DR-002", status="superseded", superseded_by=("DR-004",))
    )

    assert outcome.findings == ()
    front = as_json(store.read_decision(lamp_arm, name).front)
    assert (front["status"], front["superseded_by"]) == ("superseded", ["DR-004"])
    after = tree(lamp_arm)
    assert {path for path in after if after[path] != before.get(path)} == {f"{DECISIONS}/{name}", INDEX}
    assert store.read_decision(lamp_arm, name).body == body
    store.load_record(lamp_arm)


def test_a_status_change_away_from_superseded_drops_superseded_by(lamp_arm: Path) -> None:
    outcome = update_decision(boundary(lamp_arm), DecisionUpdate("DR-003", status="accepted"))

    assert outcome.findings == ()
    front = as_json(store.read_decision(lamp_arm, PINS).front)
    assert front["status"] == "accepted" and "superseded_by" not in front


def test_a_slug_rename_without_a_retitle_renames_the_file_and_rewrites_links(cited: Path) -> None:
    outcome = update_decision(boundary(cited), DecisionUpdate("DR-003", slug="pivot-pins"))

    assert outcome.findings == ()
    after = tree(cited)
    assert f"{DECISIONS}/DR-003-pivot-pins.md" in after and f"{DECISIONS}/{PINS}" not in after
    assert store.read_decision(cited, "DR-003-pivot-pins.md").front.title == "Press-fit pivot pins"
    assert "[DR-003](DR-003-pivot-pins.md)" in after[INDEX].decode()


def test_a_decision_citing_its_own_file_name_cites_the_new_one(lamp_arm: Path) -> None:
    path = lamp_arm / DECISIONS / PINS
    path.write_text(path.read_text(encoding="utf-8") + f"\nThis file: [here]({PINS}).\n", encoding="utf-8")

    outcome = update_decision(boundary(lamp_arm), DecisionUpdate("DR-003", slug="pivot-pins"))

    assert outcome.findings == ()
    assert "[here](DR-003-pivot-pins.md)" in (lamp_arm / DECISIONS / "DR-003-pivot-pins.md").read_text()


REFUSED = {
    "an id no file holds": (DecisionUpdate("DR-099", title="Nothing"), UNKNOWN_DECISION),
    "a status the kind doesn't have": (DecisionUpdate("DR-002", status="approved"), "record.schema"),
    "superseded with no replacement": (DecisionUpdate("DR-002", status="superseded"), "record.schema"),
    "a replacement no file holds": (
        DecisionUpdate("DR-002", status="superseded", superseded_by=("DR-099",)),
        "decision.reference",
    ),
    "a decision replacing itself": (
        DecisionUpdate("DR-002", status="superseded", superseded_by=("DR-002",)),
        "decision.reference",
    ),
    "a slug that isn't lowercase words": (DecisionUpdate("DR-002", slug="Not A Slug"), "decision.file_name"),
    "a slug past the length cap": (DecisionUpdate("DR-002", slug="a" * (MAX_SLUG + 1)), "decision.file_name"),
    "a title with no letter": (DecisionUpdate("DR-002", title="???"), "decision.file_name"),
    "a title over a line": (DecisionUpdate("DR-002", title="two\nlines"), "record.schema"),
}


@pytest.mark.parametrize("update", [pair[0] for pair in REFUSED.values()], ids=list(REFUSED))
def test_a_refused_update_changes_nothing(cited: Path, update: DecisionUpdate) -> None:
    """A refusal names its finding and leaves every file of the project as it was."""
    before = tree(cited)
    expected = next(code for given, code in REFUSED.values() if given is update)

    outcome = update_decision(boundary(cited), update)

    assert outcome.decision is None and outcome.rewritten == ()
    assert [finding.code for finding in outcome.findings] == [expected]
    assert tree(cited) == before


def test_a_decision_that_does_not_read_is_not_updated(lamp_arm: Path) -> None:
    path = lamp_arm / DECISIONS / PINS
    path.write_text("no front matter here\n", encoding="utf-8")
    before = tree(lamp_arm)

    outcome = update_decision(boundary(lamp_arm), DecisionUpdate("DR-003", title="Another title"))

    assert outcome.decision is None and [finding.code for finding in outcome.findings] != []
    assert tree(lamp_arm) == before


def test_a_file_edited_after_the_call_read_it_refuses_the_update_and_is_kept(cited: Path) -> None:
    """A save between the session's read and the commit gives `flow.write.conflict`; neither the rename nor any
    rewrite is made, and the editor's save stands. Driven through the session, the way the engine's calls are."""
    with boundary(cited).write(decisions._linked_files) as session:
        files = session.state.files
        old_path = f"{DECISIONS}/{PINS}"
        current = store.read_decision(cited, PINS)
        updated = decisions._updated(current, DecisionUpdate("DR-003", slug="pivot-pins"), {"DR-004"})
        (cited / NOTE).write_text((cited / NOTE).read_text() + "# edited by hand\n", encoding="utf-8")
        edited = tree(cited)
        rewrites = decisions._rewrites(files, old_path, f"{DECISIONS}/{updated.file_name}")
        outcome = session.commit_update(old_path, updated, rewrites)

    assert [finding.code for finding in outcome.findings] == [CONFLICT]
    assert tree(cited) == edited


def test_a_link_with_a_host_or_to_a_same_named_file_elsewhere_is_not_rewritten(cited: Path) -> None:
    """Only the link that resolves to the old decision file changes: the URL and the file of another folder that
    share its name stay as they were."""
    with (cited / NOTE).open("a", encoding="utf-8") as note:
        note.write(f"# [web](https://example.com/{PINS}) [other](../../other/{PINS})\n")

    outcome = update_decision(boundary(cited), DecisionUpdate("DR-003", slug="pivot-pins"))

    assert outcome.findings == ()
    text = (cited / NOTE).read_text(encoding="utf-8")
    assert f"[web](https://example.com/{PINS}) [other](../../other/{PINS})" in text
    assert "../../decisions/DR-003-pivot-pins.md)" in text


def test_a_decision_file_removed_between_the_listing_and_the_read_is_a_conflict(
    cited: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An editor that moves the decision after the call listed it gives `flow.write.conflict`, not a crash; the
    update writes nothing."""
    target = cited / DECISIONS / PINS
    real = decisions.read_confined

    def vanishing(root: object, path: str, **bound: int) -> bytes | None:
        if path == f"{DECISIONS}/{PINS}":
            target.unlink()
        return real(root, path, **bound)  # type: ignore[arg-type]

    monkeypatch.setattr(decisions, "read_confined", vanishing)
    before = tree(cited)
    del before[f"{DECISIONS}/{PINS}"]

    outcome = update_decision(boundary(cited), DecisionUpdate("DR-003", title="A later title"))

    assert outcome.decision is None and [finding.code for finding in outcome.findings] == [CONFLICT]
    assert tree(cited) == before


def test_a_journal_past_its_cap_is_refused_with_a_fixed_message_and_writes_nothing(
    cited: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The real journal refuses a rename whose save it can't hold: `record.transaction_too_large` on the
    decision's own file, with no file written and the new slug quoted nowhere."""
    monkeypatch.setattr(store, "MAX_JOURNAL_BYTES", 1024)
    before = tree(cited)

    outcome = update_decision(boundary(cited), DecisionUpdate("DR-003", slug="leaked-slug"))

    assert outcome.decision is None and outcome.rewritten == ()
    assert [finding.code for finding in outcome.findings] == [store.TRANSACTION_TOO_LARGE]
    assert {finding.path for finding in outcome.findings} == {f"{DECISIONS}/{PINS}"}
    assert "leaked" not in outcome.findings[0].model_dump_json()
    assert tree(cited) == before


def test_a_rename_past_the_staged_text_cap_does_not_quote_the_new_slug(lamp_arm: Path) -> None:
    """A decision at the text cap whose self-link grows with the new slug is refused by the transaction's
    staging; its finding keeps the code and the limit's name, and is on the old file with a fixed message."""
    path = lamp_arm / DECISIONS / PINS
    text = path.read_text(encoding="utf-8") + f"\n[here]({PINS})\n"
    padding = store.MAX_DOCUMENT_BYTES.value - len(text.encode("utf-8"))
    path.write_text(text + "x" * padding, encoding="utf-8")
    before = tree(lamp_arm)

    outcome = update_decision(boundary(lamp_arm), DecisionUpdate("DR-003", slug="leaked-" + "a" * 60))

    assert outcome.decision is None
    assert [finding.code for finding in outcome.findings] == ["record.too_large"]
    assert outcome.findings[0].subject == store.MAX_DOCUMENT_BYTES.name
    assert {finding.path for finding in outcome.findings} == {f"{DECISIONS}/{PINS}"}
    assert "leaked" not in outcome.findings[0].model_dump_json()
    assert tree(lamp_arm) == before


def test_a_citing_document_past_the_text_cap_after_its_rewrite_is_named_in_the_refusal(
    lamp_arm: Path,
) -> None:
    """When the rewrite of a document that links to the decision is what goes past the text cap, the refusal is on
    that document, whose name is the project's own, with the fixed message: not on the decision."""
    citing = f"{documents.DESIGN}/notes.md"  # a document that is not a decision
    text = f"# Notes\n\n[pins](decisions/{PINS})\n"
    padding = store.MAX_DOCUMENT_BYTES.value - len(text.encode("utf-8"))
    (lamp_arm / citing).write_text(text + "x" * padding, encoding="utf-8")
    before = tree(lamp_arm)

    outcome = update_decision(boundary(lamp_arm), DecisionUpdate("DR-003", slug="leaked-" + "a" * 60))

    assert outcome.decision is None
    assert [finding.code for finding in outcome.findings] == ["record.too_large"]
    assert {finding.path for finding in outcome.findings} == {citing}
    assert "decision" not in outcome.findings[0].message
    assert "leaked" not in outcome.findings[0].model_dump_json()
    assert tree(lamp_arm) == before


def test_a_link_at_the_old_name_is_refused_and_the_file_it_points_to_is_kept(lamp_arm: Path) -> None:
    """The removal of the old name would remove what a link there points to: the update is a conflict instead."""
    old = lamp_arm / DECISIONS / PINS
    kept = lamp_arm / documents.DESIGN / "kept-decision.md"
    kept.write_bytes(old.read_bytes())
    old.unlink()
    old.symlink_to(kept)
    before = tree(lamp_arm)

    outcome = update_decision(boundary(lamp_arm), DecisionUpdate("DR-003", slug="pivot-pins"))

    assert outcome.decision is None and [finding.code for finding in outcome.findings] == [CONFLICT]
    assert old.is_symlink() and kept.is_file()
    assert tree(lamp_arm) == before


def test_a_rename_leaves_verification_csv_alone_and_its_stale_evidence_cell_is_reported(cited: Path) -> None:
    """A rename rewrites Markdown links in `.md` and `.yaml` files of design/. An evidence cell of
    verification.csv names a file by its path, not by a link, so the rename leaves the file byte for byte and
    the cell is a path to a file that is gone, which validate's evidence-cell rule reports."""
    matrix = cited / documents.VERIFICATION.path
    lines = matrix.read_text(encoding="utf-8").splitlines(keepends=True)
    lines[1] = lines[1].removesuffix(",\n") + f",{DECISIONS}/{PINS}\n"
    matrix.write_text("".join(lines), encoding="utf-8")
    before = matrix.read_bytes()
    assert evidence_cells.check(cited, store.matrix_from_text(matrix.read_text(encoding="utf-8"))[0]) == []

    outcome = update_decision(boundary(cited), DecisionUpdate("DR-003", slug="pivot-pins"))

    assert outcome.findings == () and documents.VERIFICATION.path not in outcome.rewritten
    assert matrix.read_bytes() == before
    stale = evidence_cells.check(cited, store.matrix_from_text(matrix.read_text(encoding="utf-8"))[0])
    assert [finding.path for finding in stale] == [documents.VERIFICATION.path]


def test_a_document_that_grows_past_the_text_cap_before_the_final_check_is_a_conflict(cited: Path) -> None:
    """A save that takes a citing document past the record store's cap between the first read and the last check
    is a `flow.write.conflict` on that document, not a crash or a rewrite of the grown file."""
    grown = cited / NOTE

    class Growing(RecordStoreDecisionWriter):
        def render(self, decision: Decision) -> tuple[str, str]:
            grown.write_bytes(b"x" * (store.MAX_DOCUMENT_BYTES.value + 1))
            return super().render(decision)

    outcome = update_decision(WriteBoundary(cited, Growing()), DecisionUpdate("DR-003", slug="pivot-pins"))

    assert outcome.decision is None
    assert [(finding.code, finding.path) for finding in outcome.findings] == [(CONFLICT, NOTE)]
    assert grown.read_bytes() == b"x" * (store.MAX_DOCUMENT_BYTES.value + 1)
    assert (cited / DECISIONS / PINS).is_file()


def test_a_link_that_replaces_the_old_name_before_the_commit_is_a_conflict(lamp_arm: Path) -> None:
    """The link appears after the first check, with the same bytes, so only the final check sees it."""
    old = lamp_arm / DECISIONS / PINS
    kept = lamp_arm / documents.DESIGN / "kept-decision.md"

    class Swapping(RecordStoreDecisionWriter):
        def render(self, decision: Decision) -> tuple[str, str]:
            kept.write_bytes(old.read_bytes())
            old.unlink()
            old.symlink_to(kept)
            return super().render(decision)

    outcome = update_decision(
        WriteBoundary(lamp_arm, Swapping()), DecisionUpdate("DR-003", slug="pivot-pins")
    )

    assert outcome.decision is None and [finding.code for finding in outcome.findings] == [CONFLICT]
    assert old.is_symlink() and kept.is_file()
    assert not (lamp_arm / DECISIONS / "DR-003-pivot-pins.md").exists()


def test_a_commit_whose_sync_fails_returns_the_decision_as_written(
    cited: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`record.commit_unconfirmed` is a write that stays: the decision comes back as written, with the finding."""
    real = store.sync_folder

    def failing(folder: Path) -> None:
        if folder.name == "record-txn" and not (folder / "journal").exists():
            raise OSError("sync refused")
        real(folder)

    monkeypatch.setattr(store, "sync_folder", failing)

    outcome = update_decision(boundary(cited), DecisionUpdate("DR-003", slug="leaked-slug"))

    assert [finding.code for finding in outcome.findings] == ["record.commit_unconfirmed"]
    assert "leaked" not in outcome.findings[0].message
    assert outcome.decision is not None and outcome.decision.file_name == "DR-003-leaked-slug.md"
    assert set(outcome.rewritten) == {INDEX, CITING, NOTE}
    assert (cited / DECISIONS / "DR-003-leaked-slug.md").is_file() and not (cited / DECISIONS / PINS).exists()


def test_a_read_back_that_cannot_read_the_file_says_it_was_committed(
    lamp_arm: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An I/O or permission failure of the read-back, after the commit, is `flow.decision.read_back` too."""
    new_path = lamp_arm / DECISIONS / "DR-003-pivot-pins.md"
    real = decisions.read_confined

    def unreadable(root: object, path: str, **bound: int) -> bytes | None:
        if new_path.exists():
            raise PermissionError(13, "denied")
        return real(root, path, **bound)  # type: ignore[arg-type]

    monkeypatch.setattr(decisions, "read_confined", unreadable)

    outcome = update_decision(boundary(lamp_arm), DecisionUpdate("DR-003", slug="pivot-pins"))

    assert [finding.code for finding in outcome.findings] == [READ_BACK]
    assert outcome.decision is not None and outcome.decision.file_name == "DR-003-pivot-pins.md"
    assert new_path.is_file() and not (lamp_arm / DECISIONS / PINS).exists()


def test_a_committed_update_whose_read_back_fails_says_it_was_committed(
    lamp_arm: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An editor saves the new file between the commit and the read-back: the outcome is not the refusal that
    says nothing was written. It carries the decision as written, with `flow.decision.read_back`."""
    new_path = lamp_arm / DECISIONS / "DR-003-pivot-pins.md"
    real = decisions.read_confined

    def saving(root: object, path: str, **bound: int) -> bytes | None:
        if new_path.exists():
            new_path.write_text(new_path.read_text(encoding="utf-8") + "\nedited by hand\n", encoding="utf-8")
        return real(root, path, **bound)  # type: ignore[arg-type]

    monkeypatch.setattr(decisions, "read_confined", saving)

    outcome = update_decision(boundary(lamp_arm), DecisionUpdate("DR-003", slug="pivot-pins"))

    assert [finding.code for finding in outcome.findings] == [READ_BACK]
    assert outcome.decision is not None and outcome.decision.file_name == "DR-003-pivot-pins.md"
    assert new_path.is_file() and not (lamp_arm / DECISIONS / PINS).exists()
    assert "edited by hand" in new_path.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "update",
    [
        DecisionUpdate("DR-002", title="LEAKED-title\nsecond line"),
        DecisionUpdate("DR-002", status="LEAKED-status"),
        DecisionUpdate("DR-002", slug="LEAKED slug"),
    ],
    ids=["title", "status", "slug"],
)
def test_a_refusal_carries_the_code_and_the_file_but_not_the_rejected_value(
    lamp_arm: Path, update: DecisionUpdate
) -> None:
    """The finding is on the decision's own file, so it quotes neither the value nor a file name made from it."""
    name = next((lamp_arm / DECISIONS).glob("DR-002-*.md")).name

    outcome = update_decision(boundary(lamp_arm), update)

    assert outcome.decision is None and outcome.findings
    assert not any("LEAKED" in finding.model_dump_json().upper() for finding in outcome.findings)
    assert {finding.path for finding in outcome.findings} == {f"{DECISIONS}/{name}"}


def test_a_front_matter_id_that_mismatches_its_file_name_is_not_quoted(lamp_arm: Path) -> None:
    path = lamp_arm / DECISIONS / PINS
    path.write_text(path.read_text(encoding="utf-8").replace("id: DR-003", "id: DR-077", 1), encoding="utf-8")

    outcome = update_decision(boundary(lamp_arm), DecisionUpdate("DR-003", title="Another title"))

    assert [finding.code for finding in outcome.findings] == ["decision.id_mismatch"]
    assert "DR-077" not in outcome.findings[0].model_dump_json()


def test_a_replacement_whose_file_does_not_read_is_refused(lamp_arm: Path) -> None:
    """A file named for DR-004 that holds no decision is not a decision that can replace DR-002."""
    replacement = next((lamp_arm / DECISIONS).glob("DR-004-*.md"))
    replacement.write_text("no front matter here\n", encoding="utf-8")
    before = tree(lamp_arm)

    outcome = update_decision(
        boundary(lamp_arm), DecisionUpdate("DR-002", status="superseded", superseded_by=("DR-004",))
    )

    assert outcome.decision is None and [finding.code for finding in outcome.findings] == [
        "decision.reference"
    ]
    assert tree(lamp_arm) == before


@pytest.fixture
def reads(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The project path of each file the update's snapshot reads, by the boundary or by the update."""
    read: list[str] = []
    real = decisions.read_confined

    def spy(root: object, path: str, **bound: int) -> bytes | None:
        read.append(path)
        return real(root, path, **bound)  # type: ignore[arg-type]

    monkeypatch.setattr(decisions, "read_confined", spy)
    monkeypatch.setattr(boundary_module, "read_confined", spy)
    return read


@pytest.mark.parametrize(
    "update",
    [DecisionUpdate("DR-003", status="accepted"), DecisionUpdate("DR-003", title="Press-fit pivot pins!")],
    ids=["status only", "same slug"],
)
def test_an_update_that_keeps_the_slug_reads_the_decision_alone(
    lamp_arm: Path, reads: list[str], update: DecisionUpdate
) -> None:
    outcome = update_decision(boundary(lamp_arm), update)

    assert outcome.findings == ()
    assert set(reads) == {f"{DECISIONS}/{PINS}"}


def test_a_rename_that_reads_past_the_byte_cap_is_refused_and_writes_nothing(
    lamp_arm: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cap = WorkLimit("record.link_bytes", (lamp_arm / DECISIONS / PINS).stat().st_size + 500, "bytes")
    monkeypatch.setattr(decisions, "MAX_LINKED_BYTES", cap)
    before = tree(lamp_arm)
    assert sum(len(data) for data in before.values()) > cap.value

    renamed = update_decision(boundary(lamp_arm), DecisionUpdate("DR-003", slug="pivot-pins"))

    assert renamed.decision is None and [finding.code for finding in renamed.findings] == ["record.too_large"]
    assert renamed.findings[0].subject == "record.link_bytes"
    assert tree(lamp_arm) == before
    assert update_decision(boundary(lamp_arm), DecisionUpdate("DR-003", status="accepted")).findings == ()


def test_the_next_new_decision_still_takes_the_number_after_the_highest(lamp_arm: Path) -> None:
    """The update never moves a number (FR-014): a rewrite of DR-003 leaves the next id where it was."""
    assert store.next_decision_id(lamp_arm) == "DR-011"

    update_decision(boundary(lamp_arm), DecisionUpdate("DR-003", title="A new title for the pins"))

    assert store.next_decision_id(lamp_arm) == "DR-011"


# --- rewrite_links, slug_of ---------------------------------------------------------------------------------

OLD, NEW = f"{DECISIONS}/DR-003-old.md", f"{DECISIONS}/DR-003-new.md"
FROM_DECISIONS = f"{DECISIONS}/index.md"


def test_a_replacement_that_is_a_link_is_not_rewritten_through_it(lamp_arm: Path) -> None:
    """A decision file that is a link is no file of the record's, so the rename's link rewrite leaves what it
    points to alone, though the update names it as a replacement and so reads it."""
    link = lamp_arm / DECISIONS / next((lamp_arm / DECISIONS).glob("DR-004-*.md")).name
    kept = lamp_arm / "elsewhere.txt"
    kept.write_bytes(link.read_bytes() + f"\nSee [pins]({PINS}).\n".encode())
    assert PINS.encode() in kept.read_bytes()
    link.unlink()
    link.symlink_to(kept)
    before = kept.read_bytes()

    outcome = update_decision(
        boundary(lamp_arm),
        DecisionUpdate("DR-003", slug="pivot-pins", status="superseded", superseded_by=("DR-004",)),
    )

    assert outcome.findings == ()
    assert link.is_symlink() and kept.read_bytes() == before
    assert f"{DECISIONS}/{link.name}" not in outcome.rewritten


FROM_PARTS = f"{documents.PARTS_DIR}/x.md"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("see [a](DR-003-old.md)", "see [a](DR-003-new.md)"),
        ("see [a](../decisions/DR-003-old.md#why)", "see [a](../decisions/DR-003-new.md#why)"),
        ("see [a](<DR-003-old.md> 'title')", "see [a](<DR-003-new.md> 'title')"),
        ("[a]: DR-003-old.md\n", "[a]: DR-003-new.md\n"),
        ("a [x](DR-003-old.md) b [y](DR-003-old.md)", "a [x](DR-003-new.md) b [y](DR-003-new.md)"),
        ("a `[x](DR-003-old.md)` b [y](DR-003-old.md)", "a `[x](DR-003-old.md)` b [y](DR-003-new.md)"),
        (
            "```\n[x](DR-003-old.md)\n```\n[y](DR-003-old.md)",
            "```\n[x](DR-003-old.md)\n```\n[y](DR-003-new.md)",
        ),
        ("~~~md\n[x](DR-003-old.md)\n~~~\n", "~~~md\n[x](DR-003-old.md)\n~~~\n"),
        ("a\r\n[x](DR-003-old.md)\r\n", "a\r\n[x](DR-003-new.md)\r\n"),
        (
            "> ```\n> [x](DR-003-old.md)\n> ```\n[y](DR-003-old.md)",
            "> ```\n> [x](DR-003-old.md)\n> ```\n[y](DR-003-new.md)",
        ),
        (">> ~~~\n>>[x](DR-003-old.md)\n>> ~~~\n", ">> ~~~\n>>[x](DR-003-old.md)\n>> ~~~\n"),
        (
            "``a `[x](DR-003-old.md)` b`` [y](DR-003-old.md)",
            "``a `[x](DR-003-old.md)` b`` [y](DR-003-new.md)",
        ),
        pytest.param(
            "a `x\n[y](DR-003-old.md) z` b [w](DR-003-old.md)",
            "a `x\n[y](DR-003-old.md) z` b [w](DR-003-new.md)",
            id="a-code-span-crosses-a-line-break",
        ),
        pytest.param(
            "a `x\n\n[y](DR-003-old.md) z`",
            "a `x\n\n[y](DR-003-new.md) z`",
            id="a-blank-line-ends-a-code-span",
        ),
        pytest.param(
            "a `x\n```\nfenced\n```\n[z](DR-003-old.md)",
            "a `x\n```\nfenced\n```\n[z](DR-003-new.md)",
            id="a-fence-ends-a-code-span",
        ),
        pytest.param(
            "[a]:\n    DR-003-old.md\n",
            "[a]:\n    DR-003-new.md\n",
            id="a-definition-destination-on-the-next-line",
        ),
        pytest.param(
            "[a]: <\nDR-003-old.md#x>\n\nDR-003-old.md",
            "[a]: <\nDR-003-old.md#x>\n\nDR-003-old.md",
            id="a-definition-destination-after-a-blank-line-is-not-one",
        ),
    ],
)
def test_rewrite_links_changes_the_links_to_the_old_name_only(text: str, expected: str) -> None:
    assert rewrite_links(text, FROM_DECISIONS, OLD, NEW) == expected


@pytest.mark.parametrize(
    "text",
    [
        "[a](DR-003-old.md.bak)",
        "[a](DR-003-older.md)",
        "[a](DR-003-old.md/)",
        "[a](DR-003-old.md/#x)",
        "[a](XDR-003-old.md)",
        "plain DR-003-old.md mention",
        "[DR-003-old.md](other.md)",
    ],
)
def test_rewrite_links_leaves_what_is_not_a_link_to_the_old_name(text: str) -> None:
    assert rewrite_links(text, FROM_DECISIONS, OLD, NEW) == text


@pytest.mark.parametrize(
    "text",
    [
        "[a](https://example.com/DR-003-old.md)",
        "[a](https://example.com/design/decisions/DR-003-old.md#x)",
        "[a](//example.com/DR-003-old.md)",
        "[a](/DR-003-old.md)",
        "[a](/design/decisions/DR-003-old.md)",
        "[a](mailto:x/DR-003-old.md)",
        "[a](../parts/DR-003-old.md)",
        "[a](sub/DR-003-old.md)",
        "[a]: https://example.com/DR-003-old.md\n",
        "[a]: ../parts/DR-003-old.md\n",
    ],
)
def test_rewrite_links_leaves_a_url_and_a_file_elsewhere_with_the_same_name(text: str) -> None:
    assert rewrite_links(text, FROM_DECISIONS, OLD, NEW) == text


def test_rewrite_links_resolves_a_link_from_the_folder_of_its_own_document() -> None:
    """The same text is a link to the old decision from `design/parts/` only when it climbs to `decisions/`."""
    assert rewrite_links("[a](../decisions/DR-003-old.md)", FROM_PARTS, OLD, NEW) == (
        "[a](../decisions/DR-003-new.md)"
    )
    assert rewrite_links("[a](DR-003-old.md)", FROM_PARTS, OLD, NEW) == "[a](DR-003-old.md)"


def test_rewrite_links_closes_a_fence_only_with_a_run_as_long_as_its_opener() -> None:
    """A three-backtick line inside a four-backtick fence is code, so the link after it stays; the run that is
    as long closes it, and a tilde run does not."""
    text = "````\n```\n[a](DR-003-old.md)\n~~~~\n[b](DR-003-old.md)\n````\n[c](DR-003-old.md)\n"
    expected = "````\n```\n[a](DR-003-old.md)\n~~~~\n[b](DR-003-old.md)\n````\n[c](DR-003-new.md)\n"
    assert rewrite_links(text, FROM_DECISIONS, OLD, NEW) == expected


@dataclasses.dataclass
class ScanWork:
    """What one `rewrite_links` call read, counted at the steps a quadratic scan would repeat. The counts are the
    work of the call, and they don't depend on how fast the machine is."""

    runs_read: int = 0  # backtick runs the scan took from a line
    closer_lookups: int = 0  # looks for the run that closes a code span
    index_probes: int = (
        0  # entries of the sorted run indexes that those looks read: a binary search reads few
    )
    escape_checks: int = 0  # checks of whether a run's first backtick follows a backslash
    quote_markers: int = 0  # attempts to match a block-quote marker


class _Probed(list[int]):
    """The sorted run indexes of one length, counting each entry a look-up reads: by index, by iteration (a
    linear scan) or by slice (the entries of the copy)."""

    def __init__(self, indexes: list[int], work: ScanWork) -> None:
        super().__init__(indexes)
        self._work = work

    def __getitem__(self, item: Any) -> Any:
        found = super().__getitem__(item)
        self._work.index_probes += len(found) if isinstance(item, slice) else 1
        return found

    def __iter__(self) -> Iterator[int]:
        for at in range(len(self)):
            self._work.index_probes += 1
            yield super().__getitem__(at)


@pytest.fixture
def scan_work(monkeypatch: pytest.MonkeyPatch) -> ScanWork:
    work = ScanWork()
    backticks, markers = decisions._BACKTICK_RUN, decisions._QUOTE_MARKER  # noqa: SLF001
    escaped, next_run = decisions._escaped, decisions._next_run  # noqa: SLF001

    class Runs:
        @staticmethod
        def finditer(line: str) -> Iterator[re.Match[str]]:
            for run in backticks.finditer(line):
                work.runs_read += 1
                yield run

    class Markers:
        @staticmethod
        def match(line: str, position: int) -> re.Match[str] | None:
            work.quote_markers += 1
            return markers.match(line, position)

    def counted_escape(line: str, at: int) -> bool:
        work.escape_checks += 1
        return escaped(line, at)

    probed: dict[int, tuple[list[int], _Probed]] = {}  # each list kept, so its id is not reused

    def counted_lookup(indexes: list[int], after: int) -> int | None:
        work.closer_lookups += 1
        _, watched = probed.setdefault(id(indexes), (indexes, _Probed(indexes, work)))
        return next_run(watched, after)

    monkeypatch.setattr(decisions, "_BACKTICK_RUN", Runs)
    monkeypatch.setattr(decisions, "_QUOTE_MARKER", Markers)
    monkeypatch.setattr(decisions, "_escaped", counted_escape)
    monkeypatch.setattr(decisions, "_next_run", counted_lookup)
    return work


def test_rewrite_links_scans_a_long_backtick_run_once(scan_work: ScanWork) -> None:
    """A run of backticks with no closer, then a long plain text, is not rescanned for each shorter run: the
    run is read once, and its closer is looked up once."""
    text = "a " + "`" * 10_000 + "x" * 100_000 + " [a](DR-003-old.md)\n"

    rewritten = rewrite_links(text, FROM_DECISIONS, OLD, NEW)

    assert rewritten == text.replace("DR-003-old.md", "DR-003-new.md")
    assert (scan_work.runs_read, scan_work.closer_lookups, scan_work.escape_checks) == (1, 1, 1)
    assert scan_work.index_probes == 1


def test_rewrite_links_scans_many_distinct_runs_without_closers_with_one_lookup_each(
    scan_work: ScanWork,
) -> None:
    """Runs of every length from 1 to 2,047, then 10,000 characters of text: each run is read once and its closer
    is a look-up, not a line scan, so the work is 2,047 of each and not a rescan of the text for every run."""
    runs = " ".join("`" * length for length in range(1, 2048))
    text = "a " + runs + " " + "x" * 10_000 + " [a](DR-003-old.md)\n"

    rewritten = rewrite_links(text, FROM_DECISIONS, OLD, NEW)

    assert rewritten == text.replace("DR-003-old.md", "DR-003-new.md")
    assert (scan_work.runs_read, scan_work.closer_lookups, scan_work.escape_checks) == (2047, 2047, 2047)
    assert scan_work.index_probes == 2047  # each look-up reads the one entry of its length's list


@pytest.mark.parametrize(
    ("line", "expected_work"),
    [
        pytest.param(
            "a " + "` " * 10_000,
            (10_000, 5_000, 5_000, 5, 71_809),
            id="ten-thousand-alternating-backticks-pair-up-into-5000-spans",
        ),
        pytest.param(
            "a " + "\\" * 10_000 + "`" * 100,
            (1, 1, 1, 5, 1),
            id="a-long-backslash-run-before-backticks-is-checked-once",
        ),
        pytest.param(
            ">" * 20_000,
            (0, 0, 0, 2 * 20_000 + 5, 0),
            id="twenty-thousand-quote-markers-are-each-matched-once-per-reading",
        ),
    ],
)
def test_rewrite_links_scans_a_dense_line_in_work_that_grows_with_its_length(
    scan_work: ScanWork, line: str, expected_work: tuple[int, int, int, int, int]
) -> None:
    """The line is a code fence's content, which only the quote markers of the fence check read, then a paragraph
    line that is read for code spans. The expected counts are literal: the quote markers are read once for each
    reading of the line, and the runs, the lookups and the escape checks once for each run. The 10,000 alternating
    backticks are one list of 10,000 run indexes, so each of the 5,000 look-ups is a binary search of about 14
    entries (71,809 in all), where a scan from the start of the list would read millions."""
    text = "```\n" + line + "\n```\n" + line + "\n[a](DR-003-old.md)\n"

    rewritten = rewrite_links(text, FROM_DECISIONS, OLD, NEW)

    assert rewritten == text.replace("DR-003-old.md", "DR-003-new.md")
    work = (
        scan_work.runs_read,
        scan_work.closer_lookups,
        scan_work.escape_checks,
        scan_work.quote_markers,
        scan_work.index_probes,
    )
    assert work == expected_work


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        pytest.param(
            "```\n> ```\n[a](DR-003-old.md)\n```\n[b](DR-003-old.md)\n",
            "```\n> ```\n[a](DR-003-old.md)\n```\n[b](DR-003-new.md)\n",
            id="a-quoted-fence-line-inside-a-top-level-fence-does-not-close-it",
        ),
        pytest.param(
            "> ```\n> [a](DR-003-old.md)\n\n[b](DR-003-old.md)\n",
            "> ```\n> [a](DR-003-old.md)\n\n[b](DR-003-new.md)\n",
            id="a-quoted-fence-ends-with-its-block-quote",
        ),
        pytest.param(
            "a \\``[x](DR-003-old.md)` [y](DR-003-old.md)\n",
            "a \\``[x](DR-003-old.md)` [y](DR-003-new.md)\n",
            id="an-escaped-backtick-leaves-the-rest-of-its-run-to-open-a-span",
        ),
        pytest.param(
            "a \\\\`[x](DR-003-old.md)` [y](DR-003-old.md)\n",
            "a \\\\`[x](DR-003-old.md)` [y](DR-003-new.md)\n",
            id="an-escaped-backslash-does-not-escape-the-backtick",
        ),
    ],
)
def test_rewrite_links_reads_quotes_and_escapes_as_markdown_does(text: str, expected: str) -> None:
    assert rewrite_links(text, FROM_DECISIONS, OLD, NEW) == expected


@pytest.mark.parametrize(
    ("title", "slug"),
    [
        ("Press-fit pivot pins", "press-fit-pivot-pins"),
        ("  Bushings, lampholder insert & rings!  ", "bushings-lampholder-insert-rings"),
        ("Ünïcode plus ASCII 42", "n-code-plus-ascii-42"),
    ],
)
def test_slug_of_takes_lowercase_ascii_words(title: str, slug: str) -> None:
    assert slug_of(title) == slug


def test_slug_of_ends_a_long_title_at_a_whole_word() -> None:
    slug = slug_of(" ".join(["word"] * 60))

    assert len(slug) <= MAX_SLUG and slug.endswith("word") and not slug.endswith("-")


def test_slug_of_refuses_a_title_with_no_ascii_letter_or_digit() -> None:
    with pytest.raises(RecordError):
        slug_of("???")
