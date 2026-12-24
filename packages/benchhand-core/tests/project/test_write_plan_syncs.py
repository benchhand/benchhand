# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A write plan's replay repeats each sync an earlier run failed before it deletes the intent (design-v8.7 §5 Write
plans; bead bhn-aece6).

Each case fails one sync of a run with ``EIO``, which leaves the intent, then replays with every sync recorded and
checks the one that failed ran again before the intent's delete: the sync of the folder above a folder the install
made, and the sync of the result ref and of ``<W>/head`` once each is in place. That barrier opens the ref from the
common dir with no link followed, so a link there at the barrier fails it and keeps the intent."""

from __future__ import annotations

import errno
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pygit2
import pytest
from benchhand_contracts.models.store.intent_schema import PlanKind
from benchhand_core.project import plan, refs
from benchhand_core.project.plan import RESUME, Plan, PlanStep, Replayed, begin_plan, replay
from benchhand_core.project.plan_records import result_ref
from benchhand_core.project.store import new_ulid
from benchhand_core.storage import atomic
from git_support import plain_git

from .plan_support import MODE, TA, TB, A, B, TwoPaths, blob, files, head, intent_exists, site_at, two_paths

pytestmark = pytest.mark.usefixtures(plain_git.__name__)

DEEP = "extra/deep/c.toml"  # two folders the install makes, the upper one synced by nothing else of the plan
TC = b'name = "Tc"\n'


def _injected() -> OSError:
    return OSError(errno.EIO, "injected")


def _deleting(events: list[object]) -> Callable[..., None]:
    real_delete = plan.delete_ref

    def deleting(*args: Any) -> None:
        events.append("intent deleted")
        real_delete(*args)

    return deleting


def _identity(fd: int) -> tuple[int, int]:
    status = os.fstat(fd)
    return status.st_dev, status.st_ino


def _identity_of(folder: Path) -> tuple[int, int]:
    status = os.stat(folder)
    return status.st_dev, status.st_ino


def _with_deep_addition(tmp_path: Path) -> TwoPaths:
    """WB1's plan, which also adds ``extra/deep/c.toml``, absent at D."""
    fixture = two_paths(tmp_path)
    repo = site_at(fixture.folder).store.repo
    builder = pygit2.Index()
    builder.read_tree(repo[fixture.t].peel(pygit2.Tree))
    builder.add(pygit2.IndexEntry(DEEP, repo.create_blob(TC), pygit2.enums.FileMode.BLOB))
    signature = pygit2.Signature("Test", "test@example.invalid", 1767225600, 0)
    t = repo.create_commit(None, signature, signature, "draft", builder.write_tree(repo), [])
    steps = [*fixture.plan.steps, PlanStep(DEEP, None, blob(TC), None, MODE)]
    return TwoPaths(fixture.folder, fixture.d, t, Plan(PlanKind.restore, new_ulid(), fixture.d, t, steps))


def test_a_folder_an_install_made_whose_parent_sync_failed_has_that_parent_synced_before_the_intent_is_deleted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The install of ``extra/deep/c.toml`` makes ``extra/deep/``, and the sync of ``extra/`` that follows fails: the
    intent stays, with ``extra/deep/`` visible. The replay finds the folder there and makes nothing, yet syncs
    ``extra/`` before it deletes the intent, so no power loss takes the folder the installed file is in."""
    fixture = _with_deep_addition(tmp_path)
    folder = fixture.folder
    real_sync = atomic._sync

    def parent_fails(fd: int) -> None:
        made = (folder / "extra" / "deep").is_dir() and not os.path.lexists(folder / DEEP)
        if made and _identity(fd) == _identity_of(folder / "extra"):
            raise _injected()
        real_sync(fd)

    with monkeypatch.context() as patched:
        patched.setattr(atomic, "_sync", parent_fails)
        with pytest.raises(OSError) as caught:
            begin_plan(site_at(folder), fixture.plan)
    assert caught.value.errno == errno.EIO
    assert intent_exists(folder) and (folder / "extra" / "deep").is_dir()
    assert not os.path.lexists(folder / DEEP)

    events: list[object] = []

    def recording(fd: int) -> None:
        real_sync(fd)
        events.append(_identity(fd))

    monkeypatch.setattr(atomic, "_sync", recording)
    monkeypatch.setattr(plan, "delete_ref", _deleting(events))
    again = replay(site_at(folder), RESUME)

    assert isinstance(again, Replayed) and again.finished and again.findings == ()
    assert files(folder) == {A: TA, B: TB}
    assert (folder / DEEP).read_bytes() == TC
    assert (head(folder), intent_exists(folder)) == (str(fixture.t), False)
    assert _identity_of(folder / "extra") in events[: events.index("intent deleted")]


def _result_name(fixture: TwoPaths) -> str:
    return result_ref(site_at(fixture.folder), fixture.plan.op_id)


def _head_name(fixture: TwoPaths) -> str:
    return site_at(fixture.folder).state.ref("head")


def _failed_ref_sync(
    fixture: TwoPaths, monkeypatch: pytest.MonkeyPatch, ref: Callable[[TwoPaths], str]
) -> Path:
    """Run the plan with the B2 of ``ref``'s loose file failing, which leaves the intent and the ref in place, and
    return that loose file."""
    folder = fixture.folder
    loose = site_at(folder).store.common_dir.joinpath(*ref(fixture).split("/"))
    real_sync_file = refs.sync_file

    def loose_fails(path: Path) -> None:
        if path == loose:
            raise _injected()
        real_sync_file(path)

    with monkeypatch.context() as patched:
        patched.setattr(refs, "sync_file", loose_fails)
        with pytest.raises(OSError) as caught:
            begin_plan(site_at(folder), fixture.plan)
    assert caught.value.errno == errno.EIO
    assert intent_exists(folder) and loose.is_file()
    return loose


@pytest.mark.parametrize("ref", [_result_name, _head_name], ids=["result", "head"])
def test_a_ref_whose_sync_failed_once_in_place_is_synced_again_before_the_intent_is_deleted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ref: Callable[[TwoPaths], str]
) -> None:
    """The plan creates its result, or moves ``<W>/head`` to T, and the sync of that ref's loose file fails: the
    intent stays, with the ref in place. The ``--resume`` finds the result stored, or the head at T, and writes
    neither again, yet syncs the ref's loose file before it deletes the intent, so no power loss takes the commit
    point with no intent left to finish it."""
    fixture = two_paths(tmp_path)
    folder = fixture.folder
    loose = _failed_ref_sync(fixture, monkeypatch, ref)

    events: list[object] = []
    real_sync_found = refs._sync_ref_file

    def recording(fd: int, path: Path) -> None:
        real_sync_found(fd, path)
        events.append(path)

    monkeypatch.setattr(refs, "_sync_ref_file", recording)
    monkeypatch.setattr(plan, "delete_ref", _deleting(events))
    again = replay(site_at(folder), RESUME)

    assert isinstance(again, Replayed) and again.finished and again.findings == ()
    assert files(folder) == {A: TA, B: TB}
    assert (head(folder), intent_exists(folder)) == (str(fixture.t), False)
    assert loose in events[: events.index("intent deleted")]


def _linking_at_barrier(monkeypatch: pytest.MonkeyPatch, name: str, link: Callable[[], object]) -> None:
    """Run ``link`` when the replay's barrier for the ref ``name`` begins, after the replay looked the ref up."""
    real_sync_ref = plan.sync_ref

    def linking(store: Any, synced: str, **options: Any) -> None:
        if synced == name:
            link()
        real_sync_ref(store, synced, **options)

    monkeypatch.setattr(plan, "sync_ref", linking)


def _recorded_syncs(monkeypatch: pytest.MonkeyPatch) -> list[tuple[int, int]]:
    """The identity of each file and folder synced from now on."""
    synced: list[tuple[int, int]] = []
    real_sync = atomic._sync

    def recording(fd: int) -> None:
        synced.append(_identity(fd))
        real_sync(fd)

    monkeypatch.setattr(atomic, "_sync", recording)
    return synced


def _moved_behind_link(entry: Path, outside: Path) -> Path:
    """Move ``entry`` into the folder ``outside`` and leave a link to it at its name; return where it went."""
    outside.mkdir(exist_ok=True)
    moved = outside / entry.name
    entry.rename(moved)
    entry.symlink_to(moved, target_is_directory=moved.is_dir())
    return moved


@pytest.mark.parametrize("ref", [_result_name, _head_name], ids=["result", "head"])
def test_a_ref_whose_folder_is_a_link_at_the_retry_barrier_fails_it_syncs_nothing_outside_and_keeps_the_intent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ref: Callable[[TwoPaths], str]
) -> None:
    """The ref's loose sync failed once; at the replay's barrier for it, its folder in the common dir is a link to a
    folder elsewhere. The barrier opens each folder with no link followed, so it fails, syncs neither that folder
    nor the ref file in it, and the intent stays for a replay once the folder is a real one again."""
    fixture = two_paths(tmp_path)
    folder = fixture.folder
    loose = _failed_ref_sync(fixture, monkeypatch, ref)
    moved: list[Path] = []
    synced = _recorded_syncs(monkeypatch)
    _linking_at_barrier(  # what was synced before the move was inside, so only what is synced after it counts
        monkeypatch,
        ref(fixture),
        lambda: (synced.clear(), moved.append(_moved_behind_link(loose.parent, tmp_path / "outside"))),
    )

    with pytest.raises(refs.RefSyncError):
        replay(site_at(folder), RESUME)

    assert moved and loose.parent.is_symlink()
    assert {_identity_of(moved[0]), _identity_of(moved[0] / loose.name)}.isdisjoint(synced)
    assert intent_exists(folder)


def test_a_packed_ref_whose_packed_refs_is_a_link_at_the_retry_barrier_fails_it_and_keeps_the_intent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The result's loose sync failed once, then the refs were packed, so ``packed-refs`` holds the result. At the
    replay's barrier for it ``packed-refs`` is a link to a file elsewhere: the barrier opens it with no link followed,
    so it fails, never syncs that file, and the intent stays."""
    fixture = two_paths(tmp_path)
    folder = fixture.folder
    _failed_ref_sync(fixture, monkeypatch, _result_name)
    store = site_at(folder).store
    store.repo.compress_references()
    packed = store.common_dir / "packed-refs"
    assert packed.is_file() and not store.common_dir.joinpath(*_result_name(fixture).split("/")).exists()
    moved: list[Path] = []
    synced = _recorded_syncs(monkeypatch)
    _linking_at_barrier(  # what was synced before the move was inside, so only what is synced after it counts
        monkeypatch,
        _result_name(fixture),
        lambda: (synced.clear(), moved.append(_moved_behind_link(packed, tmp_path / "outside"))),
    )

    with pytest.raises(refs.RefSyncError):
        replay(site_at(folder), RESUME)

    assert moved and packed.is_symlink()
    assert _identity_of(moved[0]) not in synced
    assert intent_exists(folder)


def test_a_plan_with_no_path_whose_head_sync_failed_syncs_the_head_again_before_its_retry_creates_the_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A plan with no path moves ``<W>/head`` from D to T, and the sync of the head's loose file fails, so no result
    is created. The retry of its ``op_id`` plans nothing from T to T, moves nothing, yet syncs the head's loose file
    before it creates the result, so no power loss takes the head back once the reply is stored."""
    fixture = two_paths(tmp_path)
    folder = fixture.folder
    op_id = new_ulid()
    loose = site_at(folder).store.common_dir.joinpath(*_head_name(fixture).split("/"))
    real_sync_file = refs.sync_file

    def loose_fails(path: Path) -> None:
        if path == loose:
            raise _injected()
        real_sync_file(path)

    with monkeypatch.context() as patched:
        patched.setattr(refs, "sync_file", loose_fails)
        with pytest.raises(OSError) as caught:
            begin_plan(site_at(folder), Plan(PlanKind.restore, op_id, fixture.d, fixture.t, ()))
    assert caught.value.errno == errno.EIO
    assert head(folder) == str(fixture.t) and not intent_exists(folder)

    events: list[object] = []
    real_sync_found = refs._sync_ref_file
    real_write_result = plan.write_result

    def recording(fd: int, path: Path) -> None:
        real_sync_found(fd, path)
        events.append(path)

    def writing(*args: Any) -> Any:
        events.append("result created")
        return real_write_result(*args)

    monkeypatch.setattr(refs, "_sync_ref_file", recording)
    monkeypatch.setattr(plan, "write_result", writing)
    again = begin_plan(site_at(folder), Plan(PlanKind.restore, op_id, fixture.t, fixture.t, ()))

    assert isinstance(again, Replayed) and again.finished and again.to == str(fixture.t)
    assert loose in events[: events.index("result created")]
