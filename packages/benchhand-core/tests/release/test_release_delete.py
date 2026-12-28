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
from benchhand_core.release.approve import Approved, approve
from benchhand_core.release.pending import pending_ref
from benchhand_core.release.view import prepare
from benchhand_core.release.withdraw import Withdrawn, withdraw
from project.save_support import World, saved

from release.test_release import _approval, _code
from release.test_release_compose import built, composed, no_signing_key, prepared, repo_of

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
    opened = project.open()
    held = _Held(project, "delete.tombstoned", lambda: delete_version(opened, version))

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

    first, second = _racing(held, lambda: delete_version(project.open(), version))

    assert first == "done"
    assert isinstance(second, Finding), second
    assert (second.code, second.subject) == ("delete.pending", pending_ref(opened.project_id, version))
    composed(project, version)
    assert _code(delete_version(project.open(), version)) == "delete.released"
    assert (_tag(project, version), _pending(project, version)) == (True, False)


def test_a_pending_release_is_delete_pending_until_release_withdraw_clears_it(
    lamp: tuple[World, str],
) -> None:
    """A version whose approval is pending is ``delete.pending``. ``release.withdraw`` deletes the pending ref, a second
    withdraw is ``release.not_pending``, and the delete then leaves the version's tombstone."""
    project, version = lamp
    found = approve(project.open(), _approval(prepared(project, version)))
    assert isinstance(found, Approved), found
    assert _code(delete_version(project.open(), version)) == "delete.pending"

    withdrawn = withdraw(project.open(), version)

    assert isinstance(withdrawn, Withdrawn), withdrawn
    assert (withdrawn.pending_commit, _pending(project, version)) == (found.commit, False)
    assert _code(withdraw(project.open(), version)) == "release.not_pending"
    deleted = delete_version(project.open(), version)
    assert isinstance(deleted, Deleted), deleted
    assert (deleted.version, _tag(project, version)) == (version, False)
