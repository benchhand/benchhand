# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``version.restore`` with no kill (design-v8.7 §5 Restore; bead bhn-gp6tx.11) [RI-1, FI-8].

A restore drafts D over the union of the current, head's and the target's source paths, so a file only the target's
config makes source keeps the user's bytes in D and in a slot. Git's ``HEAD``, the branch and the index stay as they
were. A retry of an ``op_id`` returns its stored reply and touches nothing, and an ``op_id`` past result retention
with no result is ``op.expired``."""

from __future__ import annotations

import time
from pathlib import Path

import pygit2
from benchhand_core.project.plan import Replayed
from benchhand_core.project.restore import RESULT_MAX_AGE_DAYS, restore_version
from benchhand_core.project.ulid import new_ulid
from git_support import snapshot

from .plan_support import codes, head, intent_exists, site_at, slots
from .restore_support import (
    EA,
    EB,
    TA,
    TB,
    A,
    B,
    Restorable,
    build,
    checkout,
    files,
    killed_at,
    project,
    restore_slots,
    template,
    ulid_at,
)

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
