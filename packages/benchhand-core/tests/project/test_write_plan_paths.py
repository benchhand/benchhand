# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A write plan's additions and deletions (design-v8.7 §5 Write plans, steps 4 and 5; bead bhn-gp6tx.2) [FI-3]: an
install takes the mode the plan records for its direction, a deletion ends at its checked displacement, and a folder
goes only when it is empty and absent from the goal's tree. Where the file system has no no-replace rename, an
install keeps its goal's other name and the reply names it."""

from __future__ import annotations

import os
import stat
from pathlib import Path, PurePosixPath

import pygit2
import pytest
from benchhand_contracts import Finding
from benchhand_contracts.models.store.intent_schema import PlanKind
from benchhand_core.project.open import Opened, open_project
from benchhand_core.project.plan import ABORT, RESUME, Plan, PlanStep, Replayed, begin_plan, replay
from benchhand_core.project.recovered import clear_slots, list_slots
from benchhand_core.project.refs import create_ref
from benchhand_core.project.store import new_ulid
from benchhand_core.storage import atomic
from git_support import plain_git, repository

from .plan_support import EA, EB, TA, TB, A, B, files, killed_at, site_at, slot_bytes, two_paths

pytestmark = pytest.mark.usefixtures(plain_git.__name__)

ADDED, DELETED = "tools/jig.step", "old/d.toml"
TC, ED = b"jig\n", b"d = 1\n"


def _kept_goals(folder: Path) -> list[Path]:
    """Every goal name a link install kept, ``recovered/<plan>/kept-<ulid>/<path>``."""
    return sorted(
        path for path in (folder / ".benchhand" / "recovered").glob("*/kept-*/**/*") if path.is_file()
    )


def _below_goal_folder(file: str) -> str:
    """A kept goal's name below its ``kept-<ulid>/`` folder: ``.benchhand/recovered/<plan>/kept-<ulid>/<path>``."""
    return PurePosixPath(*PurePosixPath(file).parts[4:]).as_posix()


def _commit(repo: pygit2.Repository, files: dict[str, tuple[bytes, pygit2.enums.FileMode]]) -> pygit2.Oid:
    index = pygit2.Index()
    for path, (data, mode) in files.items():
        index.add(pygit2.IndexEntry(path, repo.create_blob(data), mode))
    signature = pygit2.Signature("Test", "test@example.invalid", 1767225600, 0)
    return repo.create_commit(None, signature, signature, "draft", index.write_tree(repo), [])


def _mode(path: Path) -> int:
    return stat.S_IMODE(os.stat(path).st_mode)


def test_an_addition_installs_its_mode_and_a_deletion_removes_its_empty_folder_and_abort_reverses_both(
    tmp_path: Path,
) -> None:
    folder = repository(tmp_path / "project")
    assert isinstance(open_project(folder, init=True), Opened)
    (folder / "old").mkdir()
    (folder / DELETED).write_bytes(ED)
    os.chmod(folder / DELETED, 0o600)
    site = site_at(folder)
    repo = site.store.repo
    d = _commit(repo, {DELETED: (ED, pygit2.enums.FileMode.BLOB)})
    t = _commit(repo, {ADDED: (TC, pygit2.enums.FileMode.BLOB_EXECUTABLE)})
    create_ref(site.store, site.state.ref("head"), d)
    steps = [
        PlanStep(ADDED, None, pygit2.hash(TC), None, 0o755),
        PlanStep(DELETED, pygit2.hash(ED), None, 0o600, None),
    ]

    done = begin_plan(site, Plan(PlanKind.restore, new_ulid(), d, t, steps))

    assert isinstance(done, Replayed) and done.finished and done.findings == ()
    assert ((folder / ADDED).read_bytes(), _mode(folder / ADDED)) == (TC, 0o755)
    assert not (folder / "old").exists()
    assert slot_bytes(folder) == [(DELETED, ED)]

    # A second plan from T back to D is the abort of the first's paths: the addition goes to a slot, the deletion
    # comes back with the mode the plan records.
    back = [
        PlanStep(ADDED, pygit2.hash(TC), None, 0o755, None),
        PlanStep(DELETED, None, pygit2.hash(ED), None, 0o600),
    ]
    undone = begin_plan(site_at(folder), Plan(PlanKind.restore, new_ulid(), t, d, back))

    assert isinstance(undone, Replayed) and undone.finished
    assert ((folder / DELETED).read_bytes(), _mode(folder / DELETED)) == (ED, 0o600)
    assert not (folder / "tools").exists()
    assert sorted(slot_bytes(folder)) == [(DELETED, ED), (ADDED, TC)]
    nothing = replay(site_at(folder), ABORT)
    assert isinstance(nothing, Finding) and nothing.code == "write.not_interrupted"


def test_without_a_no_replace_rename_each_install_keeps_its_goal_under_a_second_name_and_names_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A file system with no no-replace rename: each goal is published by a link, and its other name stays under
    ``.benchhand/recovered/<plan>/kept-<ulid>/``, where an editor's in-place save outlives a later rename-save
    [FI-1]."""
    fixture = two_paths(tmp_path)
    monkeypatch.setattr(atomic, "_load_rename_new", lambda: None)

    outcome = begin_plan(site_at(fixture.folder), fixture.plan)

    assert isinstance(outcome, Replayed) and outcome.finished
    kept = _kept_goals(fixture.folder)
    assert [(finding.code, finding.severity.value) for finding in outcome.findings] == [
        ("write.goal_kept", "info"),
        ("write.goal_kept", "info"),
    ]
    assert sorted(str(finding.path) for finding in outcome.findings) == sorted(
        path.relative_to(fixture.folder).as_posix() for path in kept
    )
    assert sorted(os.stat(path).st_ino for path in kept) == sorted(
        os.stat(fixture.folder / path).st_ino for path in (A, B)
    )
    assert files(fixture.folder) == {A: TA, B: TB}
    assert slot_bytes(fixture.folder) == [(A, EA), (B, EB)]


def test_a_replay_after_a_kill_past_both_linked_installs_names_each_kept_goal_and_recovered_list_lists_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The replay finds both paths at their goal and installs nothing, yet its reply names each goal name the killed
    run kept, with the path it is of; ``recovered list`` lists them, and ``recovered clear`` deletes them."""
    fixture = two_paths(tmp_path)
    monkeypatch.setattr(atomic, "_load_rename_new", lambda: None)
    killed_at(fixture, f"installed({B})")
    kept = _kept_goals(fixture.folder)
    site = site_at(fixture.folder)

    resumed = replay(site, RESUME)

    assert isinstance(resumed, Replayed) and resumed.finished
    shown = sorted(path.relative_to(fixture.folder).as_posix() for path in kept)
    named = [(finding.code, str(finding.path)) for finding in resumed.findings]
    assert sorted(named) == [("write.goal_kept", path) for path in shown]
    listed = list_slots(site)
    assert not isinstance(listed, Finding)
    goals = listed.slots.goals_kept
    assert sorted(goal.file for goal in goals) == shown
    assert sorted((goal.path, _below_goal_folder(goal.file), goal.state.value) for goal in goals) == sorted(
        [(A, A, "installed"), (B, B, "installed")]
    )
    retried = begin_plan(site, fixture.plan)
    assert (
        isinstance(retried, Replayed) and sorted(str(finding.path) for finding in retried.findings) == shown
    )
    cleared = clear_slots(site, None)
    assert not isinstance(cleared, Finding) and len(cleared.slots.goals_kept) == 2
    assert list((fixture.folder / ".benchhand" / "recovered").iterdir()) == []
