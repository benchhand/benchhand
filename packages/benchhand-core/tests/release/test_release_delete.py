# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``version.delete`` against a release of the lamp, and ``release.withdraw`` (design-v8.7 §5 Delete and Release;
§14 M5.3) [RI-7, V7-11].

Each case builds, attaches and saves a copy of ``tests/fixtures/lamp-fdm`` as ``test_release_compose.py`` does, then
saves a second version, so this worktree's head no longer names the first, and releases or deletes the first with the
real :func:`~benchhand_core.release.approve.approve`, :func:`~benchhand_core.release.compose.compose`,
:func:`~benchhand_core.release.withdraw.withdraw` and :func:`~benchhand_core.project.delete.delete_version`. A race
holds one of them at a pause point inside the project lock in a forked process while the other runs in this one, so
the other waits on the lock. On main, ``benchhand_core.project.delete`` doesn't exist."""

from __future__ import annotations

import os
import shutil
import threading
import time
import traceback
from collections.abc import Callable
from pathlib import Path

import pytest
from benchhand_contracts import Finding
from benchhand_core.project.delete import Deleted, delete_version
from benchhand_core.project.pause import PAUSE_AT, PAUSE_DIR, signal_file
from benchhand_core.project.ulid import new_ulid
from benchhand_core.release import approve as approve_module
from benchhand_core.release.approve import Approved, approve
from benchhand_core.release.pending import pending_ref
from benchhand_core.release.view import prepare
from benchhand_core.release.withdraw import Withdrawn, withdraw
from project.save_support import World, saved

from release.test_release import _approval, _code
from release.test_release_compose import built, composed, exports, no_signing_key, prepared, repo_of
from release.test_release_tag import _kill_compose_at

__all__ = ["no_signing_key"]

_WAIT_SECONDS = 60.0
_POLL_SECONDS = 0.01


@pytest.fixture
def lamp(tmp_path: Path) -> tuple[World, str]:
    """The lamp built and attached at its first version, then saved again with spec.md edited."""
    project, version = built(tmp_path)
    spec = project.folder / "spec.md"
    spec.write_text(spec.read_text() + "\nA second version.\n")
    saved(project.save("the lamp again"))
    return project, version


def _pending(project: World, version: str) -> bool:
    return repo_of(project).references.get(pending_ref(project.open().project_id, version)) is not None


def _tag(project: World, version: str) -> bool:
    return repo_of(project).references.get(f"refs/tags/v{version}") is not None


def _object(project: World, version: str) -> str:
    """The tag object of ``version``'s tag, as ``version.list`` gives it to a caller."""
    return str(repo_of(project).references[f"refs/tags/v{version}"].target)


class _Held:
    """``action`` run in a forked process that stops at the pause point ``point``, inside the project lock."""

    def __init__(self, project: World, point: str, action: Callable[[], object]) -> None:
        self.pauses = project.root.parent / f"pauses-{new_ulid()}"
        self.pauses.mkdir()
        self.point = point
        self.pid = os.fork()
        if self.pid == 0:  # the child: run, write what it returned, and leave without any of pytest's cleanup
            status = 0
            try:
                os.environ[PAUSE_DIR] = str(self.pauses)
                os.environ[PAUSE_AT] = point
                found = action()
                (self.pauses / "outcome").write_text(found.code if isinstance(found, Finding) else "done")
            except BaseException:
                (self.pauses / "outcome").write_text(traceback.format_exc())
                status = 1
            finally:
                os._exit(status)
        ready = signal_file(self.pauses, point, "ready")
        deadline = time.monotonic() + _WAIT_SECONDS
        while not ready.exists():
            assert os.waitpid(self.pid, os.WNOHANG)[0] == 0, "the child left before its pause point"
            assert time.monotonic() < deadline, f"the child never reached {point}"
            time.sleep(_POLL_SECONDS)

    def finish(self) -> str:
        """Let the child go on from its pause point; what it returned: ``done``, or its refusal's code."""
        signal_file(self.pauses, self.point, "go").write_bytes(b"")
        os.waitpid(self.pid, 0)
        outcome = (self.pauses / "outcome").read_text()
        shutil.rmtree(self.pauses)
        return outcome


def _racing(held: _Held, action: Callable[[], object]) -> tuple[str, object]:
    """Run ``action`` here while ``held`` holds the lock, then let ``held`` go on: what each returned."""
    found: list[object] = []
    other = threading.Thread(target=lambda: found.append(action()))
    other.start()
    first = held.finish()
    other.join()
    return first, found[0]


def test_a_delete_that_takes_the_lock_before_a_racing_approval_ends_with_only_the_delete_done(
    lamp: tuple[World, str],
) -> None:
    """The delete holds the lock after its tombstone while the approval waits: the delete finishes and the approval,
    which recomputes its view under the lock, is ``release.version_deleted``. Nothing is pending or released."""
    project, version = lamp
    approval = _approval(prepared(project, version))
    opened, tag_object = project.open(), _object(project, version)
    held = _Held(project, "delete.tombstoned", lambda: delete_version(opened, version, tag_object))

    first, second = _racing(held, lambda: approve(project.open(), approval))

    assert (first, _code(second)) == ("done", "release.version_deleted")
    assert (_tag(project, version), _pending(project, version)) == (False, False)
    assert _code(prepare(project.open(), version)) == "release.version_deleted"


def test_a_delete_racing_an_approval_that_takes_the_lock_first_is_delete_pending_until_the_compose_releases_it(
    lamp: tuple[World, str],
) -> None:
    """The approval holds the lock before its pending ref while the delete waits: the approval finishes and the delete
    is ``delete.pending``, naming the pending release. Once ``release.compose`` issues it, a delete is
    ``delete.released``, and the version and its release tag stay."""
    project, version = lamp
    approval = _approval(prepared(project, version))
    opened = project.open()
    held = _Held(project, "release.recorded", lambda: approve(opened, approval))

    tag_object = _object(project, version)
    first, second = _racing(held, lambda: delete_version(project.open(), version, tag_object))

    assert first == "done"
    assert isinstance(second, Finding), second
    assert (second.code, second.subject) == ("delete.pending", pending_ref(opened.project_id, version))
    composed(project, version)
    assert _code(delete_version(project.open(), version, _object(project, version))) == "delete.released"
    assert (_tag(project, version), _pending(project, version)) == (True, False)


def test_a_pending_release_is_delete_pending_until_release_withdraw_clears_it(
    lamp: tuple[World, str],
) -> None:
    """A version whose approval is pending is ``delete.pending``. ``release.withdraw`` deletes the pending ref, a second
    withdraw is ``release.not_pending``, and the delete then leaves the version's tombstone."""
    project, version = lamp
    found = approve(project.open(), _approval(prepared(project, version)))
    assert isinstance(found, Approved), found
    assert _code(delete_version(project.open(), version, _object(project, version))) == "delete.pending"

    withdrawn = withdraw(project.open(), version, found.commit)

    assert isinstance(withdrawn, Withdrawn), withdrawn
    assert (withdrawn.pending_commit, _pending(project, version)) == (found.commit, False)
    assert _code(withdraw(project.open(), version, found.commit)) == "release.not_pending"
    deleted = delete_version(project.open(), version, _object(project, version))
    assert isinstance(deleted, Deleted), deleted
    assert (deleted.version, _tag(project, version)) == (version, False)


def test_a_withdraw_retried_after_a_newer_approval_was_stored_leaves_that_approval_pending(
    lamp: tuple[World, str],
) -> None:
    """The review's P0: approval A is withdrawn and the reply lost; approval B is stored. The retry of the original
    request, bound to A's commit, is ``release.pending_moved``, and B stays pending."""
    project, version = lamp
    first = approve(project.open(), _approval(prepared(project, version)))
    assert isinstance(first, Approved), first
    withdrawn = withdraw(project.open(), version, first.commit)
    assert isinstance(withdrawn, Withdrawn), withdrawn
    second = approve(project.open(), _approval(prepared(project, version), quote="Yes, release it after all"))
    assert isinstance(second, Approved), second
    assert second.commit != first.commit

    again = withdraw(project.open(), version, first.commit)

    assert _code(again) == "release.pending_moved"
    assert (
        repo_of(project).references[pending_ref(project.open().project_id, version)].target == second.commit
    )


def test_a_withdraw_retried_after_an_identical_re_approval_in_the_same_second_leaves_it_pending(
    lamp: tuple[World, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The review's P0: with the approval's ``at`` and the commit's signature time frozen, approval A is withdrawn
    and the reply lost, and an approval with identical words, view and build is stored. Its commit is its own, so the
    retry of the original request, bound to A's commit, is ``release.pending_moved``, and the new approval stays
    pending."""
    project, version = lamp
    monkeypatch.setattr(approve_module, "_now", lambda: "2026-07-14T12:00:00Z")
    monkeypatch.setattr(approve_module, "_SIGNATURE", ("benchhand", "benchhand@localhost", 1_784_030_400, 0))
    approval = _approval(prepared(project, version))
    first = approve(project.open(), approval)
    assert isinstance(first, Approved), first
    withdrawn = withdraw(project.open(), version, first.commit)
    assert isinstance(withdrawn, Withdrawn), withdrawn
    second = approve(project.open(), approval)
    assert isinstance(second, Approved), second
    assert (second.approval, second.manifest_sha256) == (first.approval, first.manifest_sha256)

    again = withdraw(project.open(), version, first.commit)

    assert _code(again) == "release.pending_moved"
    assert repo_of(project).references[second.ref].target == second.commit
    assert _pending(project, version)


def test_a_withdraw_after_a_compose_killed_with_its_zip_linked_keeps_the_zip_byte_for_byte(
    lamp: tuple[World, str],
) -> None:
    """Compose is killed with its zip linked in ``exports/`` and no tag. A withdraw on a handle opened before the
    kill clears the pending ref and leaves the zip as it was."""
    project, version = lamp
    stored = approve(project.open(), _approval(prepared(project, version)))
    assert isinstance(stored, Approved), stored
    handle = project.open()
    _kill_compose_at(project, version, "release.zip_linked")
    left = exports(project)
    assert len(left) == 1

    withdrawn = withdraw(handle, version, stored.commit)

    assert isinstance(withdrawn, Withdrawn), withdrawn
    assert (exports(project), _pending(project, version)) == (left, False)


def test_a_withdraw_after_a_compose_killed_after_its_tag_is_release_released_and_leaves_all_for_the_open(
    lamp: tuple[World, str],
) -> None:
    """Compose is killed after the release tag's B2 and before the pending ref's delete. A withdraw on a handle
    opened before the kill, so no open settles it first, is ``release.released`` and leaves the tag, the zip and
    the pending ref for the open."""
    project, version = lamp
    stored = approve(project.open(), _approval(prepared(project, version)))
    assert isinstance(stored, Approved), stored
    handle = project.open()
    _kill_compose_at(project, version, "release.tagged")
    left = exports(project)
    release = [name for name in repo_of(project).references if name.startswith("refs/tags/release/")]
    assert len(left) == 1 and len(release) == 1

    refused = withdraw(handle, version, stored.commit)

    assert _code(refused) == "release.released"
    assert exports(project) == left
    assert repo_of(project).references.get(release[0]) is not None
    assert repo_of(project).references[stored.ref].target == stored.commit
