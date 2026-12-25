# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The write plan's records and its ``op_id`` (design-v8.7 §§3, 5 Write plans, Restore; bead bhn-gp6tx.2) [C-18,
C-40, FI-8].

A call with an ``op_id`` whose result exists returns that stored reply and touches nothing, even after ``<W>/head``
moved on; a stored reply that another plan wrote is never taken for the intent's own. Every record the engine
publishes is one it reads back: an intent past its read cap isn't started, and a result whose recovered slots don't
fit names the ones that do and counts the rest. A record nested too deeply to parse is ``write.record_invalid``."""

from __future__ import annotations

from pathlib import Path

import pygit2
import pytest
from benchhand_contracts.models.store.intent_schema import PlanKind
from benchhand_contracts.models.store.result_schema import Direction, Kind, PlanReply, ResultRecord
from benchhand_core.project import plan_records
from benchhand_core.project.open import Opened, open_project
from benchhand_core.project.plan import (
    ABORT,
    RESUME,
    Plan,
    PlanStep,
    Replayed,
    begin_plan,
    replay,
    replay_directions,
)
from benchhand_core.project.plan_records import read_result, result_ref, utc_now, write_result
from benchhand_core.project.refs import update_ref
from benchhand_core.project.store import new_ulid
from git_support import git, plain_git, repository, snapshot

from .plan_support import (
    EA,
    MODE,
    TA,
    TB,
    A,
    B,
    blob,
    codes,
    copy,
    files,
    head,
    intent_exists,
    killed_at,
    site_at,
    slots,
    two_paths,
)

pytestmark = pytest.mark.usefixtures(plain_git.__name__)

_APPENDED = b"# written through an old descriptor\n"


def _commit(repo: pygit2.Repository, files: dict[str, bytes]) -> pygit2.Oid:
    index = pygit2.Index()
    for path, data in files.items():
        index.add(pygit2.IndexEntry(path, repo.create_blob(data), pygit2.enums.FileMode.BLOB))
    signature = pygit2.Signature("Test", "test@example.invalid", 1767225600, 0)
    return repo.create_commit(None, signature, signature, "draft", index.write_tree(repo), [])


def test_a_retry_with_a_finished_op_id_returns_its_stored_reply_and_touches_nothing_after_head_moved_on(
    tmp_path: Path,
) -> None:
    fixture = two_paths(tmp_path)
    first = begin_plan(site_at(fixture.folder), fixture.plan)
    assert isinstance(first, Replayed) and first.finished
    site = site_at(fixture.folder)
    newer = _commit(site.store.repo, {A: TA, B: TB, "c.toml": b"c = 1\n"})  # a newer draft D'
    update_ref(site.store, site.state.ref("head"), fixture.t, newer)
    goal = _commit(site.store.repo, {A: EA, B: TB})
    retry = Plan(
        PlanKind.restore, fixture.plan.op_id, newer, goal, [PlanStep(A, blob(TA), blob(EA), MODE, MODE)]
    )
    before = snapshot(fixture.folder)

    again = begin_plan(site_at(fixture.folder), retry)

    assert again == first
    assert snapshot(fixture.folder) == before
    assert (head(fixture.folder), intent_exists(fixture.folder)) == (str(newer), False)


def test_a_stored_reply_of_another_plan_is_record_invalid_in_either_direction_and_nothing_moves(
    tmp_path: Path,
) -> None:
    fixture = two_paths(tmp_path)
    killed_at(fixture, "intent.created")
    site = site_at(fixture.folder)
    foreign = ResultRecord(
        format="benchhand.result/1",
        op_id=fixture.plan.op_id,
        kind=Kind.restore,
        plan_id=new_ulid(),
        at=utc_now(),
        reply=PlanReply(direction=Direction.resume, to=str(fixture.t), recovered=[], recovered_omitted=0),
    )
    write_result(site, foreign)
    before = snapshot(fixture.folder)

    for direction in (RESUME, ABORT):
        assert codes(replay(site_at(fixture.folder), direction)) == [("write.record_invalid", None)]
    assert snapshot(fixture.folder) == before
    assert head(fixture.folder) == str(fixture.d)


def test_an_intent_past_its_read_cap_is_not_started_and_nothing_is_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fixture = two_paths(tmp_path)
    monkeypatch.setattr(plan_records, "_INTENT_CAP", 256)
    before = snapshot(fixture.folder)

    refused = begin_plan(site_at(fixture.folder), fixture.plan)

    assert codes(refused) == [("write.plan_too_large", None)]
    assert snapshot(fixture.folder) == before


def test_a_result_whose_recovered_slots_pass_its_cap_names_those_that_fit_and_the_plan_finishes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fixture = two_paths(tmp_path)
    killed_at(fixture, f"installed({B})")
    for entry in slots(fixture.folder):  # an editor's in-place write into each displaced file
        with entry.file.open("ab") as written:
            written.write(_APPENDED)
    measured = copy(fixture.folder, "measured")
    whole = replay(site_at(measured), RESUME)
    assert isinstance(whole, Replayed) and len(whole.findings) == 2
    site = site_at(measured)
    stored_blob = site.store.repo.get(site.store.repo.references[result_ref(site, fixture.plan.op_id)].target)
    assert isinstance(stored_blob, pygit2.Blob)
    monkeypatch.setattr(plan_records, "_RESULT_CAP", stored_blob.size - 1)

    finished = replay(site_at(fixture.folder), RESUME)

    assert isinstance(finished, Replayed) and finished.finished
    assert codes(finished) == [codes(whole)[0], ("write.recovered", None)]
    stored = read_result(site_at(fixture.folder), fixture.plan.op_id)
    assert isinstance(stored, ResultRecord) and isinstance(stored.reply, PlanReply)
    assert stored.reply.recovered_omitted == 1
    assert (files(fixture.folder), head(fixture.folder)) == ({A: TA, B: TB}, str(fixture.t))
    assert begin_plan(site_at(fixture.folder), fixture.plan) == finished


def test_a_record_nested_too_deeply_to_parse_is_record_invalid_and_nothing_moves(
    tmp_path: Path,
) -> None:
    fixture = two_paths(tmp_path)
    killed_at(fixture, f"checked({A})")
    (record,) = (fixture.folder / ".benchhand/recovered").glob("*/*.check.json")
    depth = 20_000
    record.write_bytes(b'{"format": "benchhand.slot-check/1", "x": ' + b"[" * depth + b"]" * depth + b"}")
    before = snapshot(fixture.folder)
    invalid = [("write.record_invalid", record.relative_to(fixture.folder).as_posix())]

    directions = replay_directions(site_at(fixture.folder))
    found = replay(site_at(fixture.folder), RESUME)

    assert codes(found) == invalid
    assert snapshot(fixture.folder) == before
    # The guide's read-only check reads the slots as the replay does, so it offers neither direction (fix2, P1).
    assert directions is not None and directions.possible == ()
    assert {direction: codes(refusal) for direction, refusal in directions.refused.items()} == {
        RESUME: invalid,
        ABORT: invalid,
    }


def test_a_linked_worktree_named_main_keeps_its_own_results_bucket(tmp_path: Path) -> None:
    """The primary worktree and a linked one whose folder is ``main`` store the same ``op_id`` apart: each result
    sits under ``by-id/``, ``wt-`` and its worktree's id, and each worktree reads back its own reply."""
    primary = repository(tmp_path / "project")
    opened = open_project(primary, init=True)
    assert isinstance(opened, Opened), opened
    git(primary, "add", "-A")
    git(primary, "commit", "-q", "-m", "project")
    linked = tmp_path / "linked" / "main"
    git(primary, "worktree", "add", "-q", "--detach", str(linked))
    other = open_project(linked)
    assert isinstance(other, Opened), other
    sites = (site_at(primary), site_at(linked))
    op_id = new_ulid()

    for site in sites:
        stored = ResultRecord(
            format="benchhand.result/1",
            op_id=op_id,
            kind=Kind.restore,
            plan_id=new_ulid(),
            at=utc_now(),
            reply=PlanReply(direction=Direction.resume, to="a" * 40, recovered=[], recovered_omitted=0),
        )
        assert write_result(site, stored) == stored

    refs = [result_ref(site, op_id) for site in sites]
    assert refs == [
        f"refs/benchhand/{opened.project_id}/results/by-id/wt-{opened.worktree_id}/{op_id}",
        f"refs/benchhand/{opened.project_id}/results/by-id/wt-{other.worktree_id}/{op_id}",
    ]
    assert opened.worktree_id != other.worktree_id
    read = [read_result(site, op_id) for site in sites]
    assert all(isinstance(found, ResultRecord) for found in read)
    assert read[0] != read[1]
