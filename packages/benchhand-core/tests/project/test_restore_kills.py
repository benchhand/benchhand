# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``version.restore`` killed partway, then finished by ``--resume`` and, in a copy, by ``--abort`` (design-v8.7 §5
Restore and What ``<W>/head`` claims; bead bhn-gp6tx.11) [K-2, C-18, FI-4, FI-8].

M2.2a's engine tests own the full kill table; these run the public restore through a real process killed with
``SIGKILL``: after its first path, after its result, after ``<W>/head`` moved and after its intent was deleted, with
an editor or git acting between the kill and the replay (WB5a, WB6a, WB24). A kill while the plan holds
``benchhand.toml`` in its slot leaves the folder with no config, and an ordinary open still finds the project and
reports the intent, so either replay puts a config back [C-14]."""

from __future__ import annotations

from pathlib import Path

import pygit2
import pytest
from benchhand_core.project.open import Opened, open_project
from benchhand_core.project.plan import ABORT, RESUME, Replayed, replay
from benchhand_core.project.ulid import new_ulid
from git_support import git, snapshot

from .plan_support import Child, codes, editor_save, head, intent_exists, site_at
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
    copy_of,
    files,
    inodes,
    killed_at,
    project,
    restore_slots,
    restoring,
    template,
)
from .save_support import saved

__all__ = ["project", "template"]  # the fixtures

_START = {A: EA, B: EB}
_TARGET = {A: TA, B: TB}
_OTHER_A = b"# the bracket's model on the other branch\n"


def _finished(outcome: object, direction: str = RESUME) -> Replayed:
    assert isinstance(outcome, Replayed) and outcome.finished, outcome
    assert outcome.direction == direction
    return outcome


def _draft_of(project: Restorable) -> str:
    """D: the commit the interrupted intent restores from."""
    repo = site_at(project.folder).store.repo
    reference = repo.references.get(site_at(project.folder).state.ref("intent"))
    assert reference is not None
    intent = repo[reference.target].peel(pygit2.Commit)
    return str(intent.parents[0].id)


def _other_branch(project: Restorable) -> None:
    """A branch ``other`` from ``main``'s commit whose a differs from every side of the restore."""
    root = project.world.root
    git(root, "branch", "other")
    git(root, "worktree", "add", "-q", str(root.parent / "side"), "other")
    (root.parent / "side" / A).write_bytes(_OTHER_A)
    git(root.parent / "side", "commit", "-q", "-am", "other's a")
    git(root, "worktree", "remove", str(root.parent / "side"))


@pytest.mark.parametrize("point", [f"displaced({A})", f"installed({A})"])
def test_a_restore_killed_after_its_first_path_is_finished_by_resume_and_in_a_copy_by_abort(
    project: Restorable, point: str
) -> None:
    killed_at(project, point)
    aborted = copy_of(project, "aborted")
    d = _draft_of(project)

    resume = replay(site_at(project.folder), RESUME)
    abort = replay(site_at(aborted.folder), ABORT)

    _finished(resume)
    _finished(abort, ABORT)
    assert (files(project.folder), head(project.folder), intent_exists(project.folder)) == (
        _TARGET,
        project.t,
        False,
    )
    assert (files(aborted.folder), head(aborted.folder), intent_exists(aborted.folder)) == (_START, d, False)


def test_c18_killed_after_the_result_abort_is_refused_resume_finishes_and_a_retry_returns_to_t(
    project: Restorable,
) -> None:
    before = checkout(project.world.root)
    op_id = killed_at(project, "result.created")
    unchanged = snapshot(project.world.root)

    refused = replay(site_at(project.folder), ABORT)
    assert codes(refused) == [("write.result_recorded", None)]
    assert snapshot(project.world.root) == unchanged

    _finished(replay(site_at(project.folder), RESUME))
    retried = _finished(project.restore(op_id))

    assert (retried.to, files(project.folder), head(project.folder)) == (project.t, _TARGET, project.t)
    assert checkout(project.world.root) == before


def test_wb24_a_retry_after_the_intent_was_deleted_returns_the_stored_reply_and_moves_nothing(
    project: Restorable,
) -> None:
    op_id = killed_at(project, "restore.intent_deleted")
    editor_save(project.folder / A, NA)
    inode = (project.folder / A).stat().st_ino
    refs = git(project.world.root, "for-each-ref", "refs/benchhand/")
    slots_before = restore_slots(project.folder)

    retried = _finished(project.restore(op_id))

    assert (retried.to, head(project.folder)) == (project.t, project.t)
    assert ((project.folder / A).read_bytes(), (project.folder / A).stat().st_ino) == (NA, inode)
    assert git(project.world.root, "for-each-ref", "refs/benchhand/") == refs
    assert restore_slots(project.folder) == slots_before


def test_wb24_a_retry_after_an_abort_finished_it_returns_the_abort_and_installs_nothing(
    project: Restorable,
) -> None:
    op_id = killed_at(project, f"displaced({A})")
    d = _draft_of(project)
    _finished(replay(site_at(project.folder), ABORT), ABORT)
    before = snapshot(project.world.root)

    retried = _finished(project.restore(op_id), ABORT)

    assert (retried.to, files(project.folder)) == (d, _START)
    assert snapshot(project.world.root) == before


def test_wb5a_an_editor_save_after_install_stays_and_the_next_save_records_it(project: Restorable) -> None:
    point = f"installed({A})"
    child = Child(project.folder, restoring(project.version, new_ulid()), [point])
    child.wait_for(point)
    editor_save(project.folder / A, NA)
    child.release(point)
    outcome = child.finish()

    assert outcome["finished"] is True
    assert (head(project.folder), files(project.folder)) == (project.t, {A: NA, B: TB})
    version = saved(project.world.save("after the restore"))
    repo = site_at(project.folder).store.repo
    held = repo[repo[version.version_commit].peel(pygit2.Commit).tree[A].id]
    assert isinstance(held, pygit2.Blob) and held.data == NA


def test_wb5a_a_commit_before_the_replay_records_ta_and_neither_replay_touches_git(
    project: Restorable,
) -> None:
    killed_at(project, f"installed({A})")
    d = _draft_of(project)
    git(project.world.root, "add", A)
    git(project.world.root, "commit", "-q", "-m", "mid")
    aborted = copy_of(project, "aborted")
    repo = site_at(project.folder).store.repo
    committed = repo[repo.head.peel(pygit2.Commit).tree[A].id]
    before = (checkout(project.world.root), checkout(aborted.world.root))

    _finished(replay(site_at(project.folder), RESUME))
    _finished(replay(site_at(aborted.folder), ABORT), ABORT)

    assert isinstance(committed, pygit2.Blob) and committed.data == TA
    assert (checkout(project.world.root), checkout(aborted.world.root)) == before
    assert (head(project.folder), head(aborted.folder)) == (project.t, d)


def test_wb5a_after_git_switch_resume_is_checkout_changed_and_abort_names_the_conflict(
    project: Restorable,
) -> None:
    _other_branch(project)
    killed_at(project, f"installed({A})")
    git(project.world.root, "switch", "-q", "--discard-changes", "other")
    aborted = copy_of(project, "aborted")
    switched = (files(project.folder), inodes(project.folder))

    resume = replay(site_at(project.folder), RESUME)
    abort = replay(site_at(aborted.folder), ABORT)

    assert codes(resume) == [("write.checkout_changed", None)]
    assert (files(project.folder), inodes(project.folder)) == switched
    assert codes(abort) == [("write.conflict", A)]
    assert files(aborted.folder, (A,)) == {A: _OTHER_A}

    git(project.world.root, "switch", "-q", "--discard-changes", "main")
    again = replay(site_at(project.folder), RESUME)
    assert codes(again) == [("write.conflict", A)]


def test_wb6a_a_commit_after_head_moved_is_kept_by_resume_and_abort_is_result_recorded(
    project: Restorable,
) -> None:
    killed_at(project, "head.moved")
    editor_save(project.folder / A, NA)
    git(project.world.root, "add", A)
    git(project.world.root, "commit", "-q", "-m", "the editor's a")
    commit = git(project.world.root, "rev-parse", "HEAD")
    aborted = copy_of(project, "aborted")

    _finished(replay(site_at(project.folder), RESUME))
    abort = replay(site_at(aborted.folder), ABORT)

    assert (intent_exists(project.folder), files(project.folder, (A,))) == (False, {A: NA})
    assert git(project.world.root, "rev-parse", "HEAD") == commit
    assert codes(abort) == [("write.result_recorded", None)]
    assert (files(aborted.folder, (A,)), head(aborted.folder)) == ({A: NA}, project.t)


def test_wb6a_a_switch_after_head_moved_is_checkout_changed_and_abort_is_result_recorded(
    project: Restorable,
) -> None:
    _other_branch(project)
    killed_at(project, "head.moved")
    git(project.world.root, "switch", "-q", "--discard-changes", "other")
    aborted = copy_of(project, "aborted")
    before = snapshot(project.world.root)

    resume = replay(site_at(project.folder), RESUME)
    abort = replay(site_at(aborted.folder), ABORT)

    assert codes(resume) == [("write.checkout_changed", None)]
    assert snapshot(project.world.root) == before
    assert codes(abort) == [("write.result_recorded", None)]


_JIG = "jig.step"
_TJ = b"ISO-10303-21; the jig as saved\n"
_UJ = b"ISO-10303-21; the user's own jig\n"
_BINDING = f'\n[build.inputs]\njig = "{_JIG}"\n'


def test_killed_at_config_displacement_can_reopen_and_replay(tmp_path: Path) -> None:
    def add_jig(folder: Path) -> None:
        config = folder / "benchhand.toml"
        config.write_text(config.read_text() + _BINDING)
        (folder / _JIG).write_bytes(_TJ)

    project = build(tmp_path, add_jig)
    config = project.folder / "benchhand.toml"
    t_config = config.read_bytes()
    d_config = t_config.replace(_BINDING.encode(), b"")
    config.write_bytes(d_config)
    (project.folder / _JIG).write_bytes(_UJ)
    killed_at(project, "displaced(benchhand.toml)")
    assert not config.exists()
    aborted = copy_of(project, "aborted")

    opened = open_project(project.folder)

    assert isinstance(opened, Opened), opened
    assert ("write.interrupted", None) in [(finding.code, finding.path) for finding in opened.findings]
    assert not config.exists()
    _finished(replay(site_at(project.folder), RESUME))
    _finished(replay(site_at(aborted.folder), ABORT), ABORT)
    assert files(project.folder, ("benchhand.toml", _JIG, A, B)) == {
        "benchhand.toml": t_config,
        _JIG: _TJ,
        A: TA,
        B: TB,
    }
    assert files(aborted.folder, ("benchhand.toml", _JIG, A, B)) == {
        "benchhand.toml": d_config,
        _JIG: _UJ,
        A: EA,
        B: EB,
    }
