# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A write plan's replay repeats each sync an earlier run failed before it deletes the intent (design-v8.7 §5 Write
plans; bead bhn-aece6).

Each case fails one sync of a run with ``EIO``, which leaves the intent, then replays with every sync recorded and
checks the one that failed ran again before the intent's delete: the sync of the folder above a folder the install
made, and the sync of the result ref and of ``<W>/head`` once each is in place."""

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
    store = site_at(folder).store
    loose = store.common_dir.joinpath(*ref(fixture).split("/"))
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

    events: list[object] = []

    def recording(path: Path) -> None:
        real_sync_file(path)
        events.append(path)

    monkeypatch.setattr(refs, "sync_file", recording)
    monkeypatch.setattr(plan, "delete_ref", _deleting(events))
    again = replay(site_at(folder), RESUME)

    assert isinstance(again, Replayed) and again.finished and again.findings == ()
    assert files(folder) == {A: TA, B: TB}
    assert (head(folder), intent_exists(folder)) == (str(fixture.t), False)
    assert loose in events[: events.index("intent deleted")]
