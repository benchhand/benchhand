# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``version.restore`` with no kill (design-v8.7 §5 Restore; bead bhn-gp6tx.11) [RI-1, FI-8].

A restore drafts D over the union of the current, head's and the target's source paths, so a file only the target's
config makes source keeps the user's bytes in D and in a slot. Git's ``HEAD``, the branch and the index stay as they
were. A retry of an ``op_id`` returns its stored reply and touches nothing, and an ``op_id`` past result retention
with no result is ``op.expired``, before a named save a kill left is settled. A settlement that stores a save's reply
under the restore's ``op_id`` refuses the restore. A restore with nothing to change stores its result with no intent,
and a path a plan can't record refuses it before any draft."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import pygit2
import pytest
from benchhand_core.project.pending_save import read_save_result
from benchhand_core.project.plan import Replayed
from benchhand_core.project.restore import RESULT_MAX_AGE_DAYS, restore_version
from benchhand_core.project.ulid import new_ulid
from git_support import refs, snapshot

from .plan_support import codes, head, intent_exists, site_at, slots
from .restore_support import (
    EA,
    EB,
    NA,
    TA,
    TB,
    A,
    B,
    Restorable,
    build,
    checkout,
    files,
    inodes,
    killed_at,
    project,
    restore_slots,
    template,
    ulid_at,
)
from .save_support import killed_at as save_killed_at
from .save_support import tokens

__all__ = ["project", "template"]  # the fixtures

_JIG = "jig.step"
_TJ = b"ISO-10303-21; the jig as saved\n"
_UJ = b"ISO-10303-21; the user's own jig\n"
_DAY_MS = 86_400_000


def _finished(outcome: object) -> Replayed:
    assert isinstance(outcome, Replayed) and outcome.finished, outcome
    return outcome


def test_a_restore_puts_t_on_disk_moves_head_to_t_and_keeps_d_in_slots(project: Restorable) -> None:
    restored = _finished(project.restore())

    assert (restored.to, files(project.folder), head(project.folder)) == (
        project.t,
        {A: TA, B: TB},
        project.t,
    )
    assert intent_exists(project.folder) is False
    assert restore_slots(project.folder) == [(A, EA), (B, EB)]


def test_ri1_a_file_the_targets_config_makes_source_keeps_the_users_bytes(tmp_path: Path) -> None:
    def add_jig(folder: Path) -> None:
        config = folder / "benchhand.toml"
        config.write_text(config.read_text() + f'\n[build.inputs]\njig = "{_JIG}"\n')
        (folder / _JIG).write_bytes(_TJ)

    project = build(tmp_path, add_jig)
    config = project.folder / "benchhand.toml"
    config.write_text(config.read_text().replace(f'\n[build.inputs]\njig = "{_JIG}"\n', ""))
    (project.folder / _JIG).write_bytes(_UJ)

    _finished(project.restore())

    assert (project.folder / _JIG).read_bytes() == _TJ
    [kept] = [slot for slot in slots(project.folder) if slot.record.path == _JIG]
    assert kept.file.read_bytes() == _UJ
    repo = site_at(project.folder).store.repo
    draft = repo[pygit2.Oid(hex=kept.record.start_held_by)].peel(pygit2.Commit)
    held = repo[draft.tree[_JIG].id]
    assert isinstance(held, pygit2.Blob) and held.data == _UJ


def test_a_restore_leaves_gits_head_branch_and_index_as_they_were(project: Restorable) -> None:
    before = checkout(project.world.root)

    _finished(project.restore())

    assert checkout(project.world.root) == before


def test_a_retried_op_id_returns_the_stored_reply_and_touches_nothing(project: Restorable) -> None:
    op_id = new_ulid()
    first = _finished(project.restore(op_id))
    (project.folder / A).write_bytes(EA)
    before = snapshot(project.world.root)

    again = _finished(project.restore(op_id))

    assert (again.direction, again.to) == (first.direction, project.t)
    assert snapshot(project.world.root) == before


def test_a_new_op_id_is_a_new_restore_of_what_the_paths_hold_then(project: Restorable) -> None:
    _finished(project.restore())
    (project.folder / A).write_bytes(EA)

    _finished(project.restore())

    assert [data for path, data in restore_slots(project.folder) if path == A] == [EA, EA]
    assert files(project.folder) == {A: TA, B: TB}


def test_an_op_id_past_result_retention_with_no_result_is_op_expired(project: Restorable) -> None:
    old = ulid_at(time.time_ns() // 1_000_000 - (RESULT_MAX_AGE_DAYS + 1) * _DAY_MS)
    before = snapshot(project.world.root)

    refused = project.restore(old)

    assert codes(refused) == [("op.expired", None)]
    assert snapshot(project.world.root) == before


def test_a_version_the_project_never_saved_is_version_unknown(project: Restorable) -> None:
    before = snapshot(project.world.root)

    refused = restore_version(project.open(), "9.9.9", new_ulid())

    assert codes(refused) == [("restore.version_unknown", None)]
    assert snapshot(project.world.root) == before


def test_a_link_at_a_path_the_restore_changes_is_link_unsupported_and_no_intent(project: Restorable) -> None:
    (project.folder / B).unlink()
    (project.folder / B).symlink_to("parts")

    refused = project.restore()

    assert codes(refused) == [("restore.link_unsupported", B)]
    assert (intent_exists(project.folder), files(project.folder, (A,))) == (False, {A: EA})
    assert (project.folder / B).is_symlink()


def test_a_restore_while_another_plan_is_interrupted_is_refused_and_moves_nothing(
    project: Restorable,
) -> None:
    killed_at(project, "intent.created")
    before = snapshot(project.world.root)

    refused = project.restore()

    assert codes(refused) == [("write.interrupted", None)]
    assert snapshot(project.world.root) == before
    assert files(project.folder) == {A: EA, B: EB}


def test_an_expired_op_id_settles_no_save_a_kill_left(project: Restorable, tmp_path: Path) -> None:
    opened = project.open()
    save_killed_at(tmp_path, lambda: project.world.save(), "published")
    old = ulid_at(time.time_ns() // 1_000_000 - (RESULT_MAX_AGE_DAYS + 1) * _DAY_MS)
    before = (refs(project.world.root), tokens(project.world.root))
    assert before[1] == ["HEAD.lock"]

    refused = restore_version(opened, project.version, old)

    assert codes(refused) == [("op.expired", None)]
    assert (refs(project.world.root), tokens(project.world.root)) == before


def test_restore_cannot_reserve_the_op_id_of_a_save_it_settles(project: Restorable, tmp_path: Path) -> None:
    opened = project.open()
    op_id = new_ulid()
    save_killed_at(tmp_path, lambda: project.world.save(op_id=op_id), "published")

    refused = restore_version(opened, project.version, op_id)

    assert codes(refused) == [("write.record_invalid", None)]
    assert read_save_result(site_at(project.folder), op_id) is not None  # the save settled
    assert (intent_exists(project.folder), restore_slots(project.folder)) == (False, [])
    assert files(project.folder) == {A: EA, B: EB}
    _finished(restore_version(opened, project.version, new_ulid()))
    assert files(project.folder) == {A: TA, B: TB}


def test_a_restore_with_nothing_to_change_stores_its_result_with_no_intent(project: Restorable) -> None:
    (project.folder / A).write_bytes(TA)
    (project.folder / B).write_bytes(TB)
    before = inodes(project.folder)
    op_id = new_ulid()

    first = _finished(project.restore(op_id))
    again = _finished(project.restore(op_id))

    assert (first.to, again.to, head(project.folder)) == (project.t, project.t, project.t)
    assert (intent_exists(project.folder), restore_slots(project.folder)) == (False, [])
    assert (files(project.folder), inodes(project.folder)) == ({A: TA, B: TB}, before)


def test_a_path_a_plan_cant_record_is_path_unsupported_before_any_draft(project: Restorable) -> None:
    (project.folder / "lib").mkdir()
    (project.folder / "lib" / "helper\x01.py").write_bytes(b"# a helper\n")
    before = refs(project.world.root)

    refused = project.restore()

    assert codes(refused) == [("restore.path_unsupported", None)]
    assert refs(project.world.root) == before
    assert files(project.folder) == {A: EA, B: EB}


def test_a_retry_gives_the_first_reply_findings_and_none_of_the_call_own_notes(project: Restorable) -> None:
    (project.folder / ".gitignore").write_text("spec.md\n")
    op_id = new_ulid()

    first = _finished(project.restore(op_id))
    again = _finished(project.restore(op_id))

    assert first.findings == again.findings
    assert ("save.source_ignored", B) in [(note.code, note.path) for note in first.notes]


def test_a_folder_moved_out_once_the_restore_published_its_file_keeps_an_editors_save_in_place(
    project: Restorable, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Right after the rename that publishes Ta at ``parts/P-0001/model.py``, an editor moves ``parts/P-0001`` out of
    the project and saves NA into the moved ``model.py`` in place, the same inode. The restore is
    ``write.path_outside`` and the moved file keeps NA: benchhand never removes a file it can't tell from an
    editor's (bead bhn-5trm5, review r1 P0)."""
    from benchhand_core.storage import atomic

    real = atomic.rename_new_at
    moved = tmp_path / "moved"

    def editor_after(*arguments: Any) -> Any:
        published = real(*arguments)
        if published and arguments[3] == "model.py" and not moved.exists():
            (project.folder / A).parent.rename(moved)
            with (moved / "model.py").open("r+b") as saved:  # in place, the inode kept
                saved.write(NA)
                saved.truncate()
        return published

    monkeypatch.setattr(atomic, "rename_new_at", editor_after)

    outcome = project.restore()

    assert ("write.path_outside", A) in codes(outcome)
    assert (moved / "model.py").read_bytes() == NA
