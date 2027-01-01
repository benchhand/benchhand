# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Fault injection for ``benchhand gc``'s sweep of gone worktrees (design-v8.7 §3 What ``published`` means, §9 Gone
worktrees; §14 M5.5; bead bhn-dvcjf.5) [VI-RI5, E13].

A sweep deletes only state refs and publishes nothing, so an ENOSPC or EIO that stops it is ``published: false``. The
collection stops there and removes no large file; the gone worktree's refs that are left count as live until the next
gc, which clears them and the file. The ENOSPC comes at the fault point before the first delete; the EIO is a failing
``fsync`` of the folder that held the first ref, its B2."""

from __future__ import annotations

import contextlib
import errno
from collections.abc import Callable
from contextlib import AbstractContextManager
from pathlib import Path

import pytest
from benchhand_core.project import refs
from benchhand_core.project.faults import fault_hook
from benchhand_core.project.gc import Collected, Stopped, collect
from benchhand_core.project.open import Opened, open_project
from git_support import git

from .save_support import World, world
from .test_gc import _ORPHAN, _held, _linked, _put, _store

_Arm = Callable[[pytest.MonkeyPatch], AbstractContextManager[object]]


def _enospc_at_the_first_delete(_: pytest.MonkeyPatch) -> AbstractContextManager[object]:
    armed = [True]

    def hook(name: str) -> None:
        if name == "sweep.clearing" and armed:
            armed.pop()
            raise OSError(errno.ENOSPC, "No space left on device")

    return fault_hook(hook)


def _eio_on_the_first_b2(monkeypatch: pytest.MonkeyPatch) -> AbstractContextManager[object]:
    synced, armed = refs.sync_folder, [True]

    def sync_folder(path: Path) -> None:
        if "/wt/" in Path(path).as_posix() and armed:
            armed.pop()
            raise OSError(errno.EIO, "Input/output error")
        synced(path)

    monkeypatch.setattr(refs, "sync_folder", sync_folder)
    return contextlib.nullcontext()


def _gone_refs(project: World, prefix: str) -> list[str]:
    return git(project.root, "for-each-ref", "--format=%(refname)", prefix).splitlines()


_CASES = [
    ("enospc-before-the-first-delete", _enospc_at_the_first_delete, "store.write_failed", 2),
    ("eio-on-the-first-b2", _eio_on_the_first_b2, "store.sync_failed", 1),
]


@pytest.mark.parametrize(("arm", "code", "left"), [row[1:] for row in _CASES], ids=[row[0] for row in _CASES])
def test_enospc_and_eio_in_the_sweep_are_unpublished_remove_no_large_file_and_the_next_gc_finishes(
    tmp_path: Path, arm: _Arm, code: str, left: int
) -> None:
    project = world(tmp_path)
    project_id = project.open().project_id
    store = _store(project.folder)
    orphan = _put(store, project_id, _ORPHAN)
    gone = _linked(project, "gone")
    opened = open_project(gone)
    assert isinstance(opened, Opened), opened
    git(project.root, "worktree", "remove", "--force", str(gone))
    state = f"refs/benchhand/{project_id}/wt/{opened.worktree_id}/"
    git(project.root, "update-ref", f"{state}head", "HEAD")  # a second ref, so a sweep can stop between two
    assert len(_gone_refs(project, state)) == 2

    with pytest.MonkeyPatch.context() as monkeypatch, arm(monkeypatch):
        found = collect(store, project_id)

    assert isinstance(found, Stopped), found
    assert (found.stopped.finding.code, found.stopped.published) == (code, False)
    assert (found.done.swept.cleared, found.done.large) == ((), ())  # the worktree was not cleared whole
    assert (len(_gone_refs(project, state)), _held(store, project_id)) == (left, [orphan])
    again = collect(store, project_id)
    assert isinstance(again, Collected), again
    assert (again.large, [each.code for each in again.findings]) == ((orphan,), ["worktree.gone_cleared"])
    assert (_gone_refs(project, state), _held(store, project_id)) == ([], [])
