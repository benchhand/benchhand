# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``version.restore`` killed partway, then finished by ``--resume`` and, in a copy, by ``--abort`` (design-v8.7 §5
Restore and What ``<W>/head`` claims; bead bhn-gp6tx.11) [K-2, C-18, FI-4, FI-8].

M2.2a's engine tests own the full kill table; these run the public restore through a real process killed with
``SIGKILL``: after its first path, after its result, after ``<W>/head`` moved and after its intent was deleted, with
an editor or git acting between the kill and the replay (WB5a, WB6a, WB24). A kill while the plan holds
``benchhand.toml`` in its slot leaves the folder with no config, and an ordinary open still finds the project and
reports the intent, so either replay puts a config back, also when a branch switch left a second project recorded in
the folder; one killed once it installed a saved config that ordinary validation refuses is admitted for its replay
the same way [C-14]."""

from __future__ import annotations

import json
from pathlib import Path

import pygit2
import pytest
from benchhand_contracts import Finding
from benchhand_core.project.named_save import SaveRequest, save_version
from benchhand_core.project.open import Opened, Refused, inspect_project, open_project
from benchhand_core.project.plan import ABORT, RESUME, Replayed, replay
from benchhand_core.project.plan_records import read_intent
from benchhand_core.project.ulid import new_ulid
from git_support import git, snapshot

from .plan_support import Child, as_rc8, codes, editor_save, head, intent_exists, site_at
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
from .save_support import saved, saving_failed_checks, stopped, tags, world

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


@pytest.mark.parametrize("linked_main", [False, True], ids=["alone", "beside-a-linked-main"])
def test_c18_killed_by_rc8_after_the_result_every_replay_and_retry_after_the_upgrade_is_refused(
    project: Restorable, linked_main: bool
) -> None:
    """rc.8 kept the result under the worktree's folder name, ``main``, which a linked worktree can share, so
    nothing shows it is this plan's: ``--abort``, ``--resume`` and a retry are each ``write.result_owner_unknown``.
    Nothing moves, the intent and the result stay, and no resume runs whose reply a lost response would leave the
    ``op_id`` unable to give (the review's shared-bucket case)."""
    op_id = killed_at(project, "result.created")
    root = project.world.root
    if linked_main:
        git(root, "worktree", "add", "-q", "--detach", str(root.parent / "linked" / "main"))
    legacy = as_rc8(project.folder, op_id)
    unchanged = snapshot(root)

    outcomes = [replay(site_at(project.folder), ABORT), replay(site_at(project.folder), RESUME)]
    retried = project.restore(op_id)

    assert [codes(outcome) for outcome in outcomes] == [[("write.result_owner_unknown", None)]] * 2
    assert isinstance(retried, Finding) and retried.code == "write.result_owner_unknown", retried
    assert op_id in retried.message and legacy == retried.subject
    assert snapshot(root) == unchanged
    assert intent_exists(project.folder)


def test_c18_killed_by_rc8_after_the_result_the_refused_replay_names_the_delete_that_lets_resume_finish(
    project: Restorable,
) -> None:
    """A replay that rc.8's result refuses names its way out: read the record, and when it holds this plan's id,
    delete that ref with the matching ``git update-ref -d``. ``--resume``, the direction the reply records, then
    finishes the restore, and a retry returns its reply "to T"."""
    op_id = killed_at(project, "result.created")
    legacy = as_rc8(project.folder, op_id)
    site = site_at(project.folder)
    found = read_intent(site)
    assert isinstance(found, tuple), found
    plan_id = found[1].plan_id
    target = site.store.repo.references[legacy].target

    refusals = [replay(site_at(project.folder), direction) for direction in (ABORT, RESUME)]

    assert [refusal.action for refusal in refusals if isinstance(refusal, Finding)] == [
        f"Read it with `git cat-file -p {target}`. If its plan_id is {plan_id}, it is this plan's reply: delete it "
        f"with `git update-ref -d {legacy} {target}`, then run `benchhand replay --resume` or `benchhand replay "
        "--abort`, the direction its reply records. If it names another plan, it is another worktree's reply: "
        "leave it."
    ] * 2
    assert json.loads(git(project.world.root, "cat-file", "-p", str(target)))["plan_id"] == plan_id
    git(project.world.root, "update-ref", "-d", legacy, str(target))
    _finished(replay(site_at(project.folder), RESUME))
    retried = _finished(project.restore(op_id))

    assert (retried.to, files(project.folder), head(project.folder)) == (project.t, _TARGET, project.t)
    assert not intent_exists(project.folder)


def test_c18_killed_after_the_result_a_retry_before_the_replay_is_interrupted_and_moves_nothing(
    project: Restorable,
) -> None:
    """The stored reply says "to T", and ``<W>/head`` is still D with the intent kept: a retry with the ``op_id``
    before any replay is ``write.interrupted``, never that reply, and touches nothing; once ``--resume`` finished
    it, the same retry returns it."""
    op_id = killed_at(project, "result.created")
    d = _draft_of(project)
    unchanged = snapshot(project.world.root)

    early = project.restore(op_id)

    assert isinstance(early, Finding), early
    assert (early.code, early.severity.value) == ("write.interrupted", "error")
    assert (head(project.folder), intent_exists(project.folder)) == (d, True)
    assert snapshot(project.world.root) == unchanged
    _finished(replay(site_at(project.folder), RESUME))
    retried = _finished(project.restore(op_id))
    assert (retried.to, head(project.folder), intent_exists(project.folder)) == (project.t, project.t, False)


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


def _config_restore(tmp_path: Path) -> tuple[Restorable, bytes, bytes]:
    """A project whose version T binds a jig in benchhand.toml, with the binding gone and the user's own jig on
    disk: a restore to T replaces benchhand.toml. Gives the project, T's config and the one on disk."""

    def add_jig(folder: Path) -> None:
        config = folder / "benchhand.toml"
        config.write_text(config.read_text() + _BINDING)
        (folder / _JIG).write_bytes(_TJ)

    root = tmp_path / "project"  # copy_of puts each copy beside it
    root.mkdir()
    project = build(root, add_jig)
    config = project.folder / "benchhand.toml"
    t_config = config.read_bytes()
    d_config = t_config.replace(_BINDING.encode(), b"")
    config.write_bytes(d_config)
    (project.folder / _JIG).write_bytes(_UJ)
    return project, t_config, d_config


def _another_project_from_another_branch(project: Restorable, d_config: bytes) -> None:
    """Project Q recorded in the project's folder in this worktree too, as a branch switch leaves it: branch
    ``other`` holds Q's benchhand.toml, opened there, and the switch back to ``main`` brings the project's own back.
    This worktree then has two location refs that name the folder."""
    root, config = project.world.root, project.folder / "benchhand.toml"
    other_id = new_ulid()
    git(root, "switch", "-q", "-c", "other")
    config.write_text(f'[project]\nid = "{other_id}"\n')
    git(root, "commit", "-q", "-m", "project Q", "--", "benchhand.toml")
    opened = open_project(project.folder)
    assert isinstance(opened, Opened) and opened.project_id == other_id, opened
    git(root, "switch", "-q", "main")
    config.write_bytes(d_config)


def _interrupted_as(outcome: Opened | Refused, project_id: str) -> None:
    assert isinstance(outcome, Opened) and outcome.project_id == project_id, outcome
    assert ("write.interrupted", None) in [(finding.code, finding.path) for finding in outcome.findings]


@pytest.mark.parametrize(
    "another_owner", [False, True], ids=["one owner", "two owners after a branch switch"]
)
def test_killed_at_config_displacement_can_reopen_and_replay(tmp_path: Path, another_owner: bool) -> None:
    """With two location refs naming the folder, the one whose intent plans benchhand.toml in it is the project."""
    project, t_config, d_config = _config_restore(tmp_path)
    project_id = project.open().project_id
    if another_owner:
        _another_project_from_another_branch(project, d_config)
    config = project.folder / "benchhand.toml"
    killed_at(project, "displaced(benchhand.toml)")
    assert not config.exists()
    aborted = copy_of(project, "aborted")

    _interrupted_as(open_project(project.folder), project_id)
    _interrupted_as(inspect_project(project.folder), project_id)
    _interrupted_as(inspect_project(aborted.folder), project_id)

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


_EXTRA = b"\n[source]\nextra = 5\n"


def test_killed_after_installing_a_saved_config_with_a_schema_finding_is_inspected_and_aborted(
    tmp_path: Path,
) -> None:
    """A handle opened before the config gained a schema finding saves it, as an older benchhand did; a restore to
    that version killed once it installed the config leaves a file that ordinary validation refuses, and the intent
    that accounts for it keeps the project open for its replay, either way."""
    root = tmp_path / "project"  # copy_of puts each copy beside it
    root.mkdir()
    bracket = world(root)
    opened = bracket.open()
    config = bracket.folder / "benchhand.toml"
    valid = config.read_bytes()
    config.write_bytes(valid + _EXTRA)
    (bracket.folder / B).write_bytes(TB)
    with saving_failed_checks():  # a version an older benchhand saved over its schema failure
        version = saved(
            save_version(opened, SaveRequest("a config with a finding", new_ulid(), library=bracket.library))
        )
    finding = open_project(bracket.folder)
    assert isinstance(finding, Refused), finding
    config.write_bytes(valid)
    (bracket.folder / B).write_bytes(EB)
    project = Restorable(bracket, version.version, str(version.version_commit))
    killed_at(project, "installed(benchhand.toml)")
    assert config.read_bytes() == valid + _EXTRA
    resumed = copy_of(project, "resumed")

    _interrupted_as(inspect_project(project.folder), opened.project_id)
    _interrupted_as(open_project(project.folder), opened.project_id)

    _finished(replay(site_at(project.folder), ABORT), ABORT)
    _finished(replay(site_at(resumed.folder), RESUME))
    assert files(project.folder, ("benchhand.toml", B)) == {"benchhand.toml": valid, B: EB}
    assert isinstance(open_project(project.folder), Opened)
    assert files(resumed.folder, ("benchhand.toml", B)) == {"benchhand.toml": valid + _EXTRA, B: TB}
    again = open_project(resumed.folder)
    assert isinstance(again, Refused) and again.finding.code == finding.finding.code, again


def test_a_named_save_is_refused_while_a_restore_is_interrupted_by_a_retained_handle_and_a_new_open(
    project: Restorable,
) -> None:
    """Design-v8.7 §5: a half-restored tree must never become a version; the save refuses until resume or abort."""
    retained = project.open()
    killed_at(project, f"installed({A})")
    before = (snapshot(project.world.root), tags(project.world.root))
    assert before[1] == ["v0.1.0"]  # the fixture's one saved version

    for opened in (retained, project.open()):
        refused = stopped(
            save_version(
                opened, SaveRequest("a half-restored tree", new_ulid(), library=project.world.library)
            )
        )
        assert (refused.finding.code, refused.finding.severity.value) == ("write.interrupted", "error")
        assert "--resume" in refused.finding.message and "--abort" in refused.finding.message

    assert (snapshot(project.world.root), tags(project.world.root)) == before
    assert files(project.folder) == {A: TA, B: EB}
