# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The record transaction's crash outcomes (spec 005, FR-006, FR-081, SC-017; ADR-0026 cut 15).

A writer, or a recovery, is killed at one step by a fault injected at that exact call (`os._exit` in a child
process), never by timing. The next store open must then leave one committed state: every target as it was, from
the journal it restores, or every target new, once the killed writer had renamed its journal away. A target
edited between the kill and the recovery is never overwritten: the recovery refuses with
`record.recovery_conflict` and changes nothing. A sync that fails after the commit rename gives
`record.commit_unconfirmed` and no rollback. A `/1` journal, as the previous release wrote it, is restored.
Every test runs on a copy of the migrated lamp-arm record in tmp_path, which has no `.benchhand/` yet."""

from __future__ import annotations

import errno
import json
import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from benchhand_core.record import documents, store
from benchhand_core.record.errors import RecordError, RecordTransactionError, WorkLimit
from benchhand_core.storage import atomic
from store_support import patch_store

from .test_record_transaction import PRODUCT, REQUIREMENTS, WAIT, changed_pair, record_files, tree

CRASHED = 17  # the exit status of a process killed at its crash point
_LEFTOVER = (store._DISCARD_PREFIX, store._STAGING_PREFIX)
JOURNAL_1 = Path(__file__).parent / "journal_fixtures" / "v1" / "journal"

_CRASHER = r"""
import json, os, sys
from pathlib import Path

from benchhand_core.record import store

root, plan = Path(sys.argv[1]), json.loads(sys.argv[2])
kind, name, when = plan["crash"]
kinds = ["rename", "replace"] if kind == "rename" else [kind]  # write_atomic renames by os.replace

def hit(args):
    shown = os.path.basename(str(args[1] if kind == "rename" else args[0]))
    return shown.startswith(name) if name.endswith("-") else shown == name

def crashing(real):
    def crashed(*args, **kwargs):
        if hit(args) and when == "before":
            os._exit(17)
        found = real(*args, **kwargs)
        if hit(args) and when == "after":
            os._exit(17)
        return found
    return crashed

for each in kinds:
    setattr(os, each, crashing(getattr(os, each)))
if plan["writes"] is None:
    store.recover(root)
else:
    with store.RecordTransaction(root) as transaction:
        for path, text in plan["writes"].items():
            transaction.write(path, text)
"""
"""A writer of `plan["writes"]`, or a recovery when they are null, killed by `os._exit` right before or right
after its first `os.<kind>` call on the name `plan["crash"]` gives (a name ending in `-` is a prefix). A `rename`
is `os.rename` or `os.replace`."""


def _new_part(root: Path) -> tuple[str, str]:
    """A part file absent before the transaction, in a part folder the transaction creates."""
    part = documents.part("LMP-0099").path
    return part, (root / documents.part("LMP-0001").path).read_text(encoding="utf-8")


def _writes(root: Path) -> dict[str, str]:
    """product.yaml and requirements.yaml replaced, and a new part created in a new part folder, in that order."""
    part, text = _new_part(root)
    return changed_pair(root) | {part: text}


def _txn(root: Path) -> Path:
    return root / store.TXN_FOLDER


def _write(root: Path, writes: dict[str, str]) -> None:
    with store.RecordTransaction(root) as transaction:
        for path, text in writes.items():
            transaction.write(path, text)


def crash(root: Path, writes: dict[str, str] | None, point: tuple[str, str, str]) -> None:
    """Run a writer of `writes`, or a recovery when None, in a child process that dies at `point`, and check that
    it did."""
    plan = {"writes": writes, "crash": list(point)}
    command = [sys.executable, "-c", _CRASHER, str(root), json.dumps(plan)]
    done = subprocess.run(command, capture_output=True, text=True, timeout=WAIT, check=False)
    assert done.returncode == CRASHED, done.stderr[-2000:]


def leftovers(root: Path) -> list[str]:
    if not _txn(root).exists():  # no write that passed staging ever ran here
        return []
    return sorted(name for name in os.listdir(_txn(root)) if name.startswith(_LEFTOVER))


def settled(root: Path) -> bool:
    """No journal and nothing a killed writer left in `.benchhand/record-txn/`."""
    return leftovers(root) == [] and not os.path.lexists(root / store.TXN_JOURNAL)


# --- a writer killed at each step ------------------------------------------------------------------------------

# what the next store open finds: a journal it restores, a write that never journalled, or a commit that stands.
RESTORED, UNTOUCHED, COMMITTED = "restored", "untouched", "committed"
PART = Path(documents.part("LMP-0099").path).name
WRITER_CRASH_POINTS: dict[str, tuple[tuple[str, str, str], str]] = {
    "state-folder-made": (("mkdir", "record-txn", "after"), UNTOUCHED),
    "journal-written-not-named": (("rename", "journal", "before"), UNTOUCHED),
    "journal-named": (("rename", "journal", "after"), RESTORED),
    "first-target-replaced": (("rename", Path(PRODUCT).name, "after"), RESTORED),
    "second-target-replaced": (("rename", Path(REQUIREMENTS).name, "after"), RESTORED),
    "new-folder-made": (("mkdir", "LMP-0099", "after"), RESTORED),
    "new-target-created": (("rename", PART, "after"), RESTORED),
    "generation-bumped": (("rename", "generation", "after"), RESTORED),
    "journal-renamed-away": (("rename", store._DISCARD_PREFIX, "after"), COMMITTED),
    "discard-removed": (("unlink", store._DISCARD_PREFIX, "after"), COMMITTED),
}


@pytest.mark.parametrize("point", WRITER_CRASH_POINTS.values(), ids=WRITER_CRASH_POINTS.keys())
def test_a_save_killed_at_each_step_on_a_fresh_project_is_left_whole_or_absent_by_the_next_store_open(
    lamp_arm: Path, point: tuple[tuple[str, str, str], str]
) -> None:
    """FR-006, FR-081: a first save on a project with no .benchhand/, of product.yaml, requirements.yaml and a new
    part in a new part folder, is killed at one step. The next store open restores every file as it was, while the
    journal is named, or keeps every new file, once it was renamed away; and leaves no journal or leftover."""
    change, found = point
    assert not (lamp_arm / ".benchhand").exists()
    before = record_files(lamp_arm)
    writes = _writes(lamp_arm)
    crash(lamp_arm, writes, change)

    recovered = store.recover(lamp_arm)

    assert [finding.code for finding in recovered] == (
        ["record.transaction_recovered"] if found == RESTORED else []
    )
    after = before | {path: text.encode() for path, text in writes.items()}
    assert record_files(lamp_arm) == (after if found == COMMITTED else before)
    assert settled(lamp_arm)
    assert "record.transaction_open" not in [error.code for error in store.read_record(lamp_arm).errors]


# --- a recovery killed at each step ----------------------------------------------------------------------------

RECOVERY_CRASH_POINTS: dict[str, tuple[str, str, str]] = {
    "first-target-restored": ("rename", Path(PRODUCT).name, "after"),
    "second-target-restored": ("rename", Path(REQUIREMENTS).name, "after"),
    "new-target-removed": ("unlink", PART, "after"),
    "generation-bumped": ("rename", "generation", "after"),
    "journal-renamed-away": ("rename", store._DISCARD_PREFIX, "after"),
}


@pytest.mark.parametrize("point", RECOVERY_CRASH_POINTS.values(), ids=RECOVERY_CRASH_POINTS.keys())
def test_a_recovery_killed_at_each_step_is_finished_by_the_next_store_open(
    lamp_arm: Path, point: tuple[str, str, str]
) -> None:
    """FR-081: a writer is killed once every target is written, so all three are in their after-state. The
    recovery that follows is killed at one step, leaving some targets restored and some not. Each target then
    holds its earlier bytes or its after-state, so the next store open is no conflict: it finishes the restore,
    or finds it finished, and leaves every file as it was before the save."""
    before = record_files(lamp_arm)
    crash(lamp_arm, _writes(lamp_arm), ("rename", "generation", "after"))
    crash(lamp_arm, None, point)

    store.recover(lamp_arm)

    assert record_files(lamp_arm) == before
    assert settled(lamp_arm)
    assert store.recover(lamp_arm) == []


def test_a_restore_whose_new_folder_was_removed_finds_the_file_absent_and_retires_the_journal(
    lamp_arm: Path,
) -> None:
    """A writer is killed once it has created a new part in a new part folder, and the part folder is then
    removed by hand. The part was absent before, and is absent again, so the recovery has nothing to restore for
    it: it restores the rest and retires the journal."""
    before = record_files(lamp_arm)
    part = _new_part(lamp_arm)[0]
    crash(lamp_arm, _writes(lamp_arm), ("rename", PART, "after"))
    shutil.rmtree((lamp_arm / part).parent)

    recovered = store.recover(lamp_arm)

    assert [finding.code for finding in recovered] == ["record.transaction_recovered"]
    assert record_files(lamp_arm) == before
    assert settled(lamp_arm)


def test_a_journal_whose_folder_sync_fails_once_it_is_named_is_retired_and_touches_no_target(
    lamp_arm: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #250 review r1, P2 (FR-081): the journal is renamed into place, and the sync of .benchhand/record-txn/
    that follows fails (EIO). No target was touched, so the save is refused and the published journal retired: no
    journal or leftover is left, every record file is as it was, and a reader finds no open transaction."""
    _write(lamp_arm, {PRODUCT: (lamp_arm / PRODUCT).read_text() + "\n"})
    before = tree(lamp_arm, documents.DESIGN)
    real = atomic.sync_folder
    txn = _txn(lamp_arm)
    failed: list[Path] = []

    def failing(folder: Path) -> None:
        if folder == txn and (txn / "journal").is_file() and not failed:
            failed.append(folder)
            raise OSError(errno.EIO, "the sync failed")
        real(folder)

    monkeypatch.setattr(atomic, "sync_folder", failing)

    with pytest.raises(RecordError) as caught:
        _write(lamp_arm, changed_pair(lamp_arm))
    monkeypatch.undo()

    assert failed == [txn]
    assert (caught.value.code, caught.value.path) == ("record.error", store.TXN_JOURNAL)
    assert settled(lamp_arm)
    assert tree(lamp_arm, documents.DESIGN) == before
    assert "record.transaction_open" not in [error.code for error in store.read_record(lamp_arm).errors]


def test_a_save_whose_journal_would_pass_its_fixed_cap_is_refused_before_anything_is_written(
    lamp_arm: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #250 review r1, P1 (FR-081): a save whose serialized journal would be past MAX_JOURNAL_BYTES, the cap a
    recovery reads, is refused with record.transaction_too_large before the journal or any target is written, so
    a crash can never leave a journal the next store open can't read. The cap is lowered here."""
    before = tree(lamp_arm, documents.DESIGN) | tree(lamp_arm, store.TXN_FOLDER)
    patch_store(monkeypatch, "MAX_JOURNAL_BYTES", 1024)

    with pytest.raises(RecordTransactionError) as caught:
        _write(lamp_arm, changed_pair(lamp_arm))

    assert (caught.value.code, caught.value.path) == ("record.transaction_too_large", store.TXN_JOURNAL)
    assert settled(lamp_arm)
    assert tree(lamp_arm, documents.DESIGN) | tree(lamp_arm, store.TXN_FOLDER) == before


def test_a_staged_file_past_the_text_cap_a_recovery_reads_is_refused_when_it_is_staged(
    lamp_arm: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #250 review r1, P1 (FR-081): a recovery reads a target within the text cap to recognise its after-state,
    so `RecordTransaction.write` refuses a text whose UTF-8 bytes pass that cap with record.too_large, and the
    save writes nothing. The cap is lowered here, and the text, of a new part, is within it in characters but not
    in bytes."""
    store.recover(lamp_arm)  # makes .benchhand/lock, and no journal folder
    before = tree(lamp_arm)
    part = _new_part(lamp_arm)[0]
    patch_store(monkeypatch, "MAX_DOCUMENT_BYTES", WorkLimit("record.text_bytes", 64, "bytes"))

    with pytest.raises(RecordError) as caught:
        _write(lamp_arm, {part: "é" * 33})

    assert (caught.value.code, caught.value.path) == ("record.too_large", part)
    assert settled(lamp_arm)
    assert tree(lamp_arm) == before


@pytest.mark.parametrize("prefix", _LEFTOVER)
def test_a_leftover_that_links_to_a_folder_outside_is_unlinked_and_the_folder_is_left_alone(
    lamp_arm: Path, tmp_path: Path, prefix: str
) -> None:
    """PR #242 review r1, P1 (FR-080): the clean-up of what a killed writer left in record-txn/ descends only into a
    real folder. A discard or staging name that is a link to a folder outside the project is unlinked itself, never
    followed, so the folder it leads to and its files stay as they were."""
    _txn(lamp_arm).mkdir(mode=store.TXN_FOLDER_MODE, parents=True)  # the journal folder an earlier write made
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "0").write_bytes(b"a file outside the project\n")
    (outside / "manifest.json").write_bytes(b"{}")
    link = _txn(lamp_arm) / f"{prefix}{'0' * 16}"
    link.symlink_to(outside, target_is_directory=True)

    assert store.recover(lamp_arm) == []

    assert tree(outside) == {"0": b"a file outside the project\n", "manifest.json": b"{}"}
    assert not os.path.lexists(link) and leftovers(lamp_arm) == []


# --- an edit between the kill and the recovery ------------------------------------------------------------------


def _edit_replaced(root: Path) -> str:
    """product.yaml, which the killed writer replaced, edited by hand: neither its earlier bytes nor its
    after-state."""
    (root / PRODUCT).write_text("# edited by hand\n", encoding="utf-8")
    return PRODUCT


def _edit_created(root: Path) -> str:
    """The new part, which the killed writer created, edited by hand."""
    part = _new_part(root)[0]
    (root / part).write_text("# edited by hand\n", encoding="utf-8")
    return part


def _delete_replaced(root: Path) -> str:
    """product.yaml, which existed before and after, deleted by hand."""
    (root / PRODUCT).unlink()
    return PRODUCT


@pytest.mark.parametrize("edit", [_edit_replaced, _edit_created, _delete_replaced])
def test_an_edit_between_a_kill_and_the_recovery_gives_recovery_conflict_and_changes_nothing(
    lamp_arm: Path, edit: Callable[[Path], str]
) -> None:
    """FR-081, ADR-0026 risk 4: a writer is killed once every target is written, and one target is then edited or
    deleted by hand. The next store open, and every save, refuses with record.recovery_conflict naming that path,
    and changes nothing: every file and the journal stay byte for byte. A reader reports the transaction open.
    Once the journal is deleted by hand, as the fix says, the edit stands and saves go on."""
    crash(lamp_arm, _writes(lamp_arm), ("rename", "generation", "after"))
    edited = edit(lamp_arm)
    left = tree(lamp_arm)  # every file, the journal included

    with pytest.raises(RecordTransactionError) as on_open:
        store.recover(lamp_arm)
    with pytest.raises(RecordTransactionError) as on_write:
        store.save_document_text(
            lamp_arm, documents.ASSEMBLY, (lamp_arm / documents.ASSEMBLY.path).read_text()
        )

    for caught in (on_open, on_write):
        assert (caught.value.code, caught.value.path) == ("record.recovery_conflict", store.TXN_JOURNAL)
        assert edited in caught.value.message
        assert f"delete {store.TXN_JOURNAL}" in caught.value.message
    assert tree(lamp_arm) == left
    assert (lamp_arm / store.TXN_JOURNAL).is_file()
    assert [error.code for error in store.read_record(lamp_arm).errors] == ["record.transaction_open"]

    (lamp_arm / store.TXN_JOURNAL).unlink()
    assert store.recover(lamp_arm) == []
    assert tree(lamp_arm) == {path: data for path, data in left.items() if path != store.TXN_JOURNAL}


@pytest.mark.parametrize("edited", [PRODUCT, documents.part("LMP-0099").path], ids=["replaced", "created"])
def test_an_edit_saved_after_the_recovery_check_and_before_its_restore_gives_recovery_conflict_and_stands(
    lamp_arm: Path, monkeypatch: pytest.MonkeyPatch, edited: str
) -> None:
    """PR #250 review r1, P1 (FR-081): a writer is killed once every target is written, so each passes the
    recovery's all-target check. A target, one the writer replaced or one it created, is then edited after that
    check and just before its own restore. The restore rereads it, finds neither its earlier bytes nor its
    after-state, and stops with record.recovery_conflict: the journal stays and the edit stands."""
    crash(lamp_arm, _writes(lamp_arm), ("rename", "generation", "after"))
    real = store._refuse_conflicts

    def edit_after_check(root: Path, entries: list[store.Journalled]) -> None:
        real(root, entries)
        (root / edited).write_bytes(b"# edited after the check\n")

    patch_store(monkeypatch, "_refuse_conflicts", edit_after_check)

    with pytest.raises(RecordTransactionError) as caught:
        store.recover(lamp_arm)

    assert (caught.value.code, caught.value.path) == ("record.recovery_conflict", store.TXN_JOURNAL)
    assert edited in caught.value.message
    assert (lamp_arm / store.TXN_JOURNAL).is_file()
    assert (lamp_arm / edited).read_bytes() == b"# edited after the check\n"


# --- the commit point -------------------------------------------------------------------------------------------


def test_a_sync_that_fails_after_the_commit_rename_gives_commit_unconfirmed_and_keeps_the_save(
    lamp_arm: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-081: the journal is renamed away, and the sync of .benchhand/record-txn/ that follows fails (EIO). The
    save gives record.commit_unconfirmed, not a rollback: every target holds its new bytes, no journal is left, and
    the next store open restores nothing."""
    writes = _writes(lamp_arm)
    before = record_files(lamp_arm)
    real = store.sync_folder
    txn = _txn(lamp_arm)

    def failing(folder: Path) -> None:
        renamed_away = any(name.startswith(store._DISCARD_PREFIX) for name in os.listdir(txn))
        if folder == txn and renamed_away:
            raise OSError(errno.EIO, "the sync failed")
        real(folder)

    patch_store(monkeypatch, "sync_folder", failing)

    with pytest.raises(RecordError) as caught:
        _write(lamp_arm, writes)
    monkeypatch.undo()

    assert (caught.value.code, caught.value.path) == ("record.commit_unconfirmed", store.TXN_JOURNAL)
    assert record_files(lamp_arm) == before | {path: text.encode() for path, text in writes.items()}
    assert settled(lamp_arm)
    assert store.recover(lamp_arm) == []


# --- a journal of the previous release, format /1 ----------------------------------------------------------------


def _with_journal_1(root: Path) -> Path:
    """`root` as the previous release's writer left it, killed once it replaced design/product.yaml: the /1
    journal of journal_fixtures/v1, written by that release, which records product.yaml's earlier bytes and the
    new part LMP-0099 as absent before."""
    shutil.copytree(JOURNAL_1, root / store.TXN_JOURNAL)
    (root / PRODUCT).write_bytes(b"# edited since the kill\n")
    part = root / documents.part("LMP-0099").path
    part.parent.mkdir(parents=True)
    part.write_bytes(b"after part\n")
    return root / store.TXN_JOURNAL


def test_a_journal_1_written_by_the_previous_release_is_restored(lamp_arm: Path) -> None:
    """ADR-0026 cut 15: a /1 journal records no after-state, so it is restored as before, without the conflict
    check: product.yaml gets its journalled earlier bytes back, over any edit since, and the new part is removed."""
    manifest = json.loads((JOURNAL_1 / "manifest.json").read_bytes())
    assert manifest["format"] == "benchhand.record-txn.journal/1"
    _with_journal_1(lamp_arm)

    recovered = store.recover(lamp_arm)

    assert [(finding.code, finding.path) for finding in recovered] == [
        ("record.transaction_recovered", store.TXN_JOURNAL)
    ]
    assert (lamp_arm / PRODUCT).read_bytes() == b"earlier product\n"
    assert not (lamp_arm / documents.part("LMP-0099").path).exists()
    assert settled(lamp_arm)


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads any file")
def test_a_journal_1_removes_a_created_file_it_cant_read(lamp_arm: Path) -> None:
    """A /1 entry for a file the save created needs no read: the part is removed even when it is unreadable,
    since its folder allows the removal."""
    _with_journal_1(lamp_arm)
    part = lamp_arm / documents.part("LMP-0099").path
    part.chmod(0o200)

    recovered = store.recover(lamp_arm)

    assert [finding.code for finding in recovered] == ["record.transaction_recovered"]
    assert not part.exists()
    assert (lamp_arm / PRODUCT).read_bytes() == b"earlier product\n"


def test_a_journal_1_whose_earlier_copy_has_another_length_is_unrecoverable_and_changes_nothing(
    lamp_arm: Path,
) -> None:
    """A /1 journal's earlier copy of product.yaml is cut short: its length differs from the manifest's, so the
    recovery refuses with record.transaction_unrecoverable and changes nothing."""
    journal = _with_journal_1(lamp_arm)
    (journal / "0").write_bytes(b"earlier\n")
    left = tree(lamp_arm)

    with pytest.raises(RecordTransactionError) as caught:
        store.recover(lamp_arm)

    assert caught.value.code == "record.transaction_unrecoverable"
    assert tree(lamp_arm) == left | {".benchhand/lock": b""}  # the recovery took the project lock


def _write_journal_1(root: Path, sizes: list[int]) -> None:
    """A /1 journal of product.yaml and requirements.yaml, whose manifest records `sizes`, with an earlier copy of
    each, cut to 3,000 bytes."""
    journal = root / store.TXN_JOURNAL
    journal.mkdir(parents=True)
    entries = []
    for index, (path, size) in enumerate(zip([PRODUCT, REQUIREMENTS], sizes, strict=False)):
        entries.append({"destination": path, "size": size, "sha256": None})
        (journal / str(index)).write_bytes(b"x" * min(size, 3000))
    manifest = {"format": "benchhand.record-txn.journal/1", "entries": entries}
    (journal / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")


@pytest.mark.parametrize(
    ("sizes", "cap"),
    [([2**70], store.MAX_JOURNAL_BYTES), ([3000, 3000], 4096)],
    ids=["one-past-the-platform-range", "total-past-the-cap"],
)
def test_a_journal_1_whose_sizes_pass_the_fixed_read_cap_is_unrecoverable_and_changes_nothing(
    lamp_arm: Path, monkeypatch: pytest.MonkeyPatch, sizes: list[int], cap: int
) -> None:
    """PR #250 review r1, P1 (FR-081): a /1 manifest records an earlier copy past the journal's fixed read cap,
    one past the platform's integer range, or copies each within the cap whose total passes it (the cap lowered
    here). The recovery refuses with record.transaction_unrecoverable before it reads a copy, and changes
    nothing."""
    _write_journal_1(lamp_arm, sizes)
    left = tree(lamp_arm)
    patch_store(monkeypatch, "MAX_JOURNAL_BYTES", cap)

    with pytest.raises(RecordTransactionError) as caught:
        store.recover(lamp_arm)

    assert caught.value.code == "record.transaction_unrecoverable"
    assert tree(lamp_arm) == left | {".benchhand/lock": b""}


def test_a_journal_2_whose_earlier_copy_is_not_ascii_is_unrecoverable_and_changes_nothing(
    lamp_arm: Path,
) -> None:
    """PR #250 review r1, P1 (FR-081): a /2 journal's earlier copy is text that isn't ASCII, which base64 decoding
    refuses with a ValueError. The recovery refuses with record.transaction_unrecoverable and changes nothing."""
    crash(lamp_arm, _writes(lamp_arm), ("rename", "generation", "after"))
    journal = lamp_arm / store.TXN_JOURNAL
    document = json.loads(journal.read_bytes())
    document["entries"][0]["earlier"] = "éééé"
    journal.write_text(json.dumps(document), encoding="utf-8")
    left = tree(lamp_arm)

    with pytest.raises(RecordTransactionError) as caught:
        store.recover(lamp_arm)

    assert caught.value.code == "record.transaction_unrecoverable"
    assert tree(lamp_arm) == left


def test_a_journal_1_discard_a_killed_writer_left_is_synced_before_its_first_file_is_removed(
    lamp_arm: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #250 review r1, P1 (FR-081), after PR #184 review r4: a /1 journal renamed to a discard, a folder, by a
    writer killed before it synced that rename. The next store open syncs .benchhand/record-txn/ before it removes
    the discard's first file, so a power loss can never bring back `journal` naming a folder it half emptied."""
    _txn(lamp_arm).mkdir(mode=store.TXN_FOLDER_MODE, parents=True)  # the journal folder an earlier write made
    txn = _txn(lamp_arm)
    discard = txn / f"{store._DISCARD_PREFIX}{'0' * 16}"
    shutil.copytree(JOURNAL_1, discard)
    events: list[tuple[str, Path]] = []
    real_sync, real_unlink = store.sync_folder, os.unlink

    def sync(folder: Path) -> None:
        events.append(("sync", folder))
        real_sync(folder)

    def unlink(path: Any, *args: Any, **kwargs: Any) -> None:
        events.append(("unlink", Path(path).parent))
        real_unlink(path, *args, **kwargs)

    patch_store(monkeypatch, "sync_folder", sync)
    monkeypatch.setattr(os, "unlink", unlink)

    assert store.recover(lamp_arm) == []
    monkeypatch.undo()

    first_removal = events.index(("unlink", discard))
    assert ("sync", txn) in events[:first_removal]
    assert settled(lamp_arm)


def test_a_journal_1_restored_whose_retiring_sync_fails_keeps_its_discard_until_the_next_open(
    lamp_arm: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #250 review r1, P1 (FR-081): a /1 journal is restored and renamed away, and the sync of
    .benchhand/record-txn/ that follows fails (EIO). The discard, a folder, stays whole, since emptying it before
    that rename is on disk could bring back a half-emptied journal; the next store open syncs and removes it."""
    _with_journal_1(lamp_arm)
    txn = _txn(lamp_arm)
    real = store.sync_folder

    def failing(folder: Path) -> None:
        if folder == txn and any(name.startswith(store._DISCARD_PREFIX) for name in os.listdir(txn)):
            raise OSError(errno.EIO, "the sync failed")
        real(folder)

    patch_store(monkeypatch, "sync_folder", failing)

    assert [finding.code for finding in store.recover(lamp_arm)] == ["record.transaction_recovered"]
    monkeypatch.undo()

    [discard] = leftovers(lamp_arm)
    assert discard.startswith(store._DISCARD_PREFIX)
    assert tree(JOURNAL_1) == tree(txn / discard)
    assert store.recover(lamp_arm) == []
    assert settled(lamp_arm)
