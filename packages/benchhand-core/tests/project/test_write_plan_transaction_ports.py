# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The record transaction's recovery and editor cases, ported to write plans (design-v8.7 §§5, 14 M5.4; bead
bhn-dvcjf.4).

Each test ports one case of ``tests/record/test_record_transaction.py``: a writer killed after its first write, a
recovery that put a path back and then failed before its folder sync, and a write built from bytes an editor has
since saved over. The journal is ``<W>/intent``, the store open's recovery is a replay, and the plan is WB1's
two-path fixture (``plan_support``). The linked-elsewhere variant of the second case retires: a path whose parent
folder is a link is ``write.path_outside`` before anything moves (``test_write_plan_containment.py``), and a path
that is itself a link holds neither the plan's start nor its goal, so it is ``write.conflict``."""

from __future__ import annotations

import errno
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pygit2
import pytest
from benchhand_contracts.models.store.intent_schema import PlanKind
from benchhand_core.project import plan
from benchhand_core.project.open import Opened, inspect_project, open_project
from benchhand_core.project.plan import (
    ABORT,
    RESUME,
    Plan,
    PlanStep,
    Replayed,
    begin_plan,
    interrupted,
    replay,
)
from benchhand_core.project.store import new_ulid
from benchhand_core.storage import atomic
from git_support import plain_git, snapshot

from .plan_support import (
    EA,
    EB,
    MODE,
    TA,
    TB,
    A,
    B,
    TwoPaths,
    blob,
    codes,
    editor_save,
    files,
    head,
    intent_exists,
    killed_at,
    site_at,
    slots,
    two_paths,
)

pytestmark = pytest.mark.usefixtures(plain_git.__name__)

ADDED = "extra/c.toml"  # in a folder of its own, which no other path of the plan syncs
TC = b'name = "Tc"\n'


def _opened_codes(folder: Path) -> list[str]:
    opened = open_project(folder)
    assert isinstance(opened, Opened), opened
    return [finding.code for finding in opened.findings]


def test_a_plan_killed_after_its_first_install_is_left_by_every_reader_and_abort_restores_every_file(
    tmp_path: Path,
) -> None:
    """Port of ``test_a_writer_killed_after_its_first_write_is_rolled_back_by_the_next_store_open``: a plan killed
    after the first of its two installs leaves the intent. Inspect, the mutators' check and Open report it and move
    nothing; ``--abort`` puts every file back byte for byte and names nothing; a second replay has nothing to do,
    and the project opens clean."""
    fixture = two_paths(tmp_path)
    killed_at(fixture, f"installed({A})")
    assert files(fixture.folder) == {A: TA, B: EB}  # the first install landed
    landed = snapshot(fixture.folder)

    assert isinstance(inspect_project(fixture.folder), Opened)
    pending = interrupted(site_at(fixture.folder))
    assert pending is not None and pending.code == "write.interrupted"
    assert _opened_codes(fixture.folder) == ["write.interrupted"]
    assert snapshot(fixture.folder) == landed  # no reader puts anything back

    aborted = replay(site_at(fixture.folder), ABORT)

    assert isinstance(aborted, Replayed) and aborted.finished and aborted.findings == ()
    assert files(fixture.folder) == {A: EA, B: EB}
    assert (head(fixture.folder), intent_exists(fixture.folder)) == (str(fixture.d), False)
    assert codes(replay(site_at(fixture.folder), ABORT)) == [("write.not_interrupted", None)]
    assert _opened_codes(fixture.folder) == []


def _put_back_earlier_bytes(tmp_path: Path) -> tuple[TwoPaths, str, Callable[[Path], bool]]:
    """A's install killed; the abort puts Ea back with a new file."""
    fixture = two_paths(tmp_path)
    return fixture, A, lambda folder: (folder / A).is_file() and (folder / A).read_bytes() == EA


def _removed_addition(tmp_path: Path) -> tuple[TwoPaths, str, Callable[[Path], bool]]:
    """A plan that also adds ``extra/c.toml``, killed after that install; the abort moves the new file to a slot."""
    fixture = two_paths(tmp_path)
    repo = site_at(fixture.folder).store.repo
    tree = repo[fixture.t].peel(pygit2.Tree)
    builder = pygit2.Index()
    builder.read_tree(tree)
    builder.add(pygit2.IndexEntry(ADDED, repo.create_blob(TC), pygit2.enums.FileMode.BLOB))
    signature = pygit2.Signature("Test", "test@example.invalid", 1767225600, 0)
    t = repo.create_commit(None, signature, signature, "draft", builder.write_tree(repo), [])
    steps = [*fixture.plan.steps, PlanStep(ADDED, None, blob(TC), None, MODE)]
    added = TwoPaths(fixture.folder, fixture.d, t, Plan(PlanKind.restore, new_ulid(), fixture.d, t, steps))
    return added, ADDED, lambda folder: not os.path.lexists(folder / ADDED)


def _identity(fd: int) -> tuple[int, int]:
    status = os.fstat(fd)
    return status.st_dev, status.st_ino


def _identity_of(folder: Path) -> tuple[int, int]:
    status = os.stat(folder)
    return status.st_dev, status.st_ino


def _aborts_slots(folder: Path, path: str) -> list[tuple[int, int]]:
    """The identity of each slot folder the ``--abort`` moved ``path`` into."""
    return [
        _identity_of(entry.slot_dir)
        for entry in slots(folder)
        if entry.record.path == path and entry.record.direction.value == ABORT
    ]


def _recording(events: list[object], real_sync: Callable[[int], None]) -> Callable[[int], None]:
    def recording(fd: int) -> None:
        real_sync(fd)
        events.append(_identity(fd))

    return recording


def _deleting(events: list[object]) -> Callable[..., None]:
    real_delete = plan.delete_ref

    def deleting(*args: Any) -> None:
        events.append("intent deleted")
        real_delete(*args)

    return deleting


@pytest.mark.parametrize(
    "case", [_put_back_earlier_bytes, _removed_addition], ids=["earlier-bytes", "absent-before"]
)
def test_a_put_back_whose_folder_sync_failed_has_that_folder_synced_before_the_intent_is_deleted(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    case: Callable[[Path], tuple[TwoPaths, str, Callable[[Path], bool]]],
) -> None:
    """Port of ``test_a_restore_a_killed_recovery_left_unflushed_has_its_folder_flushed_before_the_journal_is_
    retired``: the plan is killed after an install, and the ``--abort`` that follows puts the path back, by a new
    file of its earlier bytes or by moving a file the plan created to a slot, then fails to sync the path's folder.
    The intent stays. The next ``--abort`` finds the path at its goal and moves nothing, yet syncs that folder
    before it deletes the intent, so no power loss brings the plan's entry back with no intent to undo it. The slot
    folder the abort moved the path's file into was synced too, by one run or the other, before the intent went,
    so the file the plan displaced keeps a name a power loss can't take."""
    fixture, path, put_back = case(tmp_path)
    killed_at(fixture, f"installed({path})")
    folder = fixture.folder
    parent = folder / path.rsplit("/", 1)[0]
    real_sync = atomic._sync
    events: list[object] = []
    recording = _recording(events, real_sync)

    def failing(fd: int) -> None:
        if _identity(fd) == _identity_of(parent) and put_back(folder):
            raise OSError(errno.EIO, "injected")
        recording(fd)

    with monkeypatch.context() as patched:
        patched.setattr(atomic, "_sync", failing)
        with pytest.raises(OSError) as caught:
            replay(site_at(folder), ABORT)
    assert caught.value.errno == errno.EIO
    assert put_back(folder) and intent_exists(folder)
    moved = (files(folder), [(entry.record.path, entry.file.read_bytes()) for entry in slots(folder)])
    failed_at = len(events)

    monkeypatch.setattr(atomic, "_sync", recording)
    monkeypatch.setattr(plan, "delete_ref", _deleting(events))
    again = replay(site_at(folder), ABORT)

    assert isinstance(again, Replayed) and again.finished and again.findings == ()
    assert (files(folder), [(entry.record.path, entry.file.read_bytes()) for entry in slots(folder)]) == moved
    assert files(folder) == {A: EA, B: EB}
    assert not intent_exists(folder)
    before_delete = events[: events.index("intent deleted")]
    assert _identity_of(parent) in before_delete[failed_at:]
    displaced = _aborts_slots(folder, path)
    assert displaced and set(displaced) <= set(before_delete)


def test_a_displacement_whose_first_folder_sync_failed_keeps_the_intent_until_both_folders_are_synced(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The ``--abort`` of a plan that added ``extra/c.toml`` moves that file into a slot, and the first folder sync
    after the rename fails. A replay whose sync of the slot folder fails keeps the intent. The next replay syncs the
    slot folder, which holds the file's only name, and ``extra/``, which lost it, before it deletes the intent."""
    fixture, path, _ = _removed_addition(tmp_path)
    killed_at(fixture, f"installed({path})")
    folder = fixture.folder
    real_sync = atomic._sync

    def first_fails(fd: int) -> None:
        if not os.path.lexists(folder / path):
            raise OSError(errno.EIO, "injected")
        real_sync(fd)

    with monkeypatch.context() as patched:
        patched.setattr(atomic, "_sync", first_fails)
        with pytest.raises(OSError) as caught:
            replay(site_at(folder), ABORT)
    assert caught.value.errno == errno.EIO
    [slot_dir] = _aborts_slots(folder, path)

    def slot_fails(fd: int) -> None:
        if _identity(fd) == slot_dir:
            raise OSError(errno.EIO, "injected")
        real_sync(fd)

    with monkeypatch.context() as patched:
        patched.setattr(atomic, "_sync", slot_fails)
        with pytest.raises(OSError) as caught:
            replay(site_at(folder), ABORT)
    assert caught.value.errno == errno.EIO
    assert intent_exists(folder) and not os.path.lexists(folder / path)

    events: list[object] = []
    monkeypatch.setattr(atomic, "_sync", _recording(events, real_sync))
    monkeypatch.setattr(plan, "delete_ref", _deleting(events))
    again = replay(site_at(folder), ABORT)

    assert isinstance(again, Replayed) and again.finished and again.findings == ()
    assert not intent_exists(folder)
    assert [
        (entry.record.path, entry.file.read_bytes()) for entry in slots(folder) if entry.record.path == path
    ] == [(path, TC)]
    before_delete = events[: events.index("intent deleted")]
    assert {slot_dir, _identity_of(folder / "extra")} <= set(before_delete)


def test_a_plan_built_from_bytes_an_editor_has_since_saved_over_writes_nothing_and_lands_once_they_are_back(
    tmp_path: Path,
) -> None:
    """Port of ``test_a_write_built_from_bytes_an_editor_has_since_saved_over_is_refused_and_nothing_is_written``:
    the plan was built from Ea, then an editor saved over ``a``. The run stops at ``a`` with ``write.conflict``,
    the editor's save stays, ``b`` is never written, and nothing is displaced. Once ``a`` holds the bytes the plan
    was built from again, the same plan lands on ``--resume``."""
    fixture = two_paths(tmp_path)
    saved = EA + b"# saved by an editor\n"
    editor_save(fixture.folder / A, saved)

    stopped = begin_plan(site_at(fixture.folder), fixture.plan)

    assert isinstance(stopped, Replayed) and not stopped.finished
    assert codes(stopped) == [("write.conflict", A)]
    assert files(fixture.folder) == {A: saved, B: EB}
    assert slots(fixture.folder) == []
    assert head(fixture.folder) == str(fixture.d)

    editor_save(fixture.folder / A, EA)
    landed = replay(site_at(fixture.folder), RESUME)

    assert isinstance(landed, Replayed) and landed.finished and landed.findings == ()
    assert files(fixture.folder) == {A: TA, B: TB}
    assert (head(fixture.folder), intent_exists(fixture.folder)) == (str(fixture.t), False)
