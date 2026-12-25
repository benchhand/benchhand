# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The project lock (spec 003, FR-069; spec 005, FR-081; ADR-0026 decision 2): one exclusive flock on
`.benchhand/lock`, a bounded wait refused with `storage.busy`, nothing left to clear after a crash, and a held
lock passed down so a flow write that nests a record transaction never waits for itself. v8's store lock on
`<git-common-dir>/benchhand/<project-id>.lock` keeps the bound, the crash and the containment rules (design-v8.7
§5, The project lock; M1.6).

A second holder is a real child process that says `held` and waits for its input to close. Every wait on it is
bounded by WAIT, so a hang fails the test."""

from __future__ import annotations

import contextlib
import select
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest
from benchhand_core.flow.boundary import WriteBoundary
from benchhand_core.flow.decisions import RecordStoreDecisionWriter
from benchhand_core.record import documents, store
from benchhand_core.storage import lock as lock_module
from benchhand_core.storage.inside import PathOutsideRootError
from benchhand_core.storage.lock import (
    LOCK_PATH,
    ProjectLock,
    StorageBusyError,
    hold_existing_store_lock,
    hold_folder_lock,
    hold_store_lock,
)
from record_support import convert
from repo_support import CHECKOUT

WAIT = 60  # seconds: the most any step waits for the child
SHORT_WAIT = 0.5  # the lock's bound in this process, so a wait that runs out does so quickly
LAMP_ARM_HW = CHECKOUT / "reference" / "examples" / "lamp-arm" / "hw"

_HOLDER = """
import sys
from pathlib import Path

from benchhand_core.storage.lock import ProjectLock, hold_store_lock

held = hold_store_lock(Path(sys.argv[1]), sys.argv[2]) if len(sys.argv) > 2 else ProjectLock.hold(Path(sys.argv[1]))
with held:
    print("held", flush=True)
    sys.stdin.read()
"""
"""Another benchhand process: it holds the project lock, says so, and waits for its input to close."""


@contextlib.contextmanager
def holder(root: Path, project_id: str | None = None) -> Iterator[subprocess.Popen[str]]:
    """A child process that holds the project lock of `root` once this yields, or with `project_id` the store lock
    of that project in the common dir `root`; killed on the way out."""
    command = [sys.executable, "-c", _HOLDER, str(root), *([project_id] if project_id else [])]
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as process:
        try:
            assert process.stdout is not None
            ready, _, _ = select.select([process.stdout], [], [], WAIT)
            assert ready and process.stdout.readline() == "held\n"
            yield process
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(WAIT)


@pytest.fixture
def short_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(lock_module, "LOCK_WAIT_SECONDS", SHORT_WAIT)


@pytest.mark.usefixtures("short_wait")
def test_a_wait_past_the_bound_is_refused_with_storage_busy(tmp_path: Path) -> None:
    with holder(tmp_path):
        with pytest.raises(StorageBusyError) as caught, ProjectLock.hold(tmp_path):
            pass

    finding = caught.value.finding()
    assert (finding.code, finding.path) == ("storage.busy", LOCK_PATH)
    assert str(tmp_path) not in finding.message


@pytest.mark.usefixtures("short_wait")
def test_the_lock_is_taken_once_its_holder_releases_it_within_the_bound(tmp_path: Path) -> None:
    with holder(tmp_path) as process:
        assert process.stdin is not None
        process.stdin.close()  # the holder releases the lock and exits while this process waits
        with ProjectLock.hold(tmp_path) as lock:
            assert lock.root == tmp_path.resolve()
        assert process.wait(WAIT) == 0


@pytest.mark.usefixtures("short_wait")
def test_a_release_after_the_deadline_is_still_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #226 review r1: the waiter's clock is a fake one, which each sleep advances. The holder releases the lock
    once a sleep reaches the deadline, before the waiter's next attempt; the waiter refuses all the same, and no
    sleep runs past the deadline."""
    now = [0.0]
    slept: list[float] = []
    with holder(tmp_path) as process:
        assert process.stdin is not None

        def sleep(seconds: float) -> None:
            slept.append(seconds)
            now[0] += seconds
            if now[0] >= SHORT_WAIT and process.poll() is None:
                process.stdin.close()  # type: ignore[union-attr]
                assert process.wait(WAIT) == 0

        monkeypatch.setattr(lock_module, "time", SimpleNamespace(monotonic=lambda: now[0], sleep=sleep))
        with pytest.raises(StorageBusyError), ProjectLock.hold(tmp_path):
            pass

    assert process.returncode == 0  # it released before the refusal
    assert now[0] == pytest.approx(SHORT_WAIT)  # the last sleep stopped at the deadline
    assert max(slept) <= lock_module._POLL_SECONDS


@pytest.mark.usefixtures("short_wait")
def test_a_holder_killed_leaves_nothing_to_clear(tmp_path: Path) -> None:
    """The kernel drops the flock with its process, so a crash never leaves a stale lock behind."""
    with holder(tmp_path) as process:
        process.kill()
        process.wait(WAIT)
        with ProjectLock.hold(tmp_path):
            pass

    assert (tmp_path / LOCK_PATH).read_bytes() == b""  # the lock file names no owner


def test_the_lock_makes_the_machine_folder_but_never_the_project_folder(tmp_path: Path) -> None:
    with ProjectLock.hold(tmp_path):
        assert (tmp_path / LOCK_PATH).is_file()

    absent = tmp_path / "absent"
    with pytest.raises(FileNotFoundError), ProjectLock.hold(absent):
        pass
    assert not absent.exists()


@pytest.mark.parametrize("link", [".benchhand", ".benchhand/lock"])
def test_a_lock_path_that_resolves_outside_the_project_is_refused_creating_nothing(
    tmp_path: Path, link: str
) -> None:
    """Spec 003 FR-063: `.benchhand`, or its lock file, is a link that resolves outside the project. Taking the
    lock refuses before it creates or opens anything, there or in the project."""
    root, outside = tmp_path / "project", tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    if link == ".benchhand/lock":
        (root / ".benchhand").mkdir()
    (root / link).symlink_to(outside / "target")
    before = sorted(path.relative_to(tmp_path) for path in tmp_path.rglob("*"))

    with pytest.raises(PathOutsideRootError), ProjectLock.hold(root):
        pass

    assert sorted(path.relative_to(tmp_path) for path in tmp_path.rglob("*")) == before
    assert list(outside.iterdir()) == []


def test_a_machine_folder_linked_inside_the_project_is_followed(tmp_path: Path) -> None:
    """A link that resolves inside the project stays allowed (ADR-0026): the lock file is made where it leads."""
    (tmp_path / "machine").mkdir()
    (tmp_path / ".benchhand").symlink_to(tmp_path / "machine")

    with ProjectLock.hold(tmp_path):
        assert (tmp_path / "machine" / "lock").is_file()


def test_a_lock_is_passed_down_only_while_it_is_held_and_only_to_its_own_project(tmp_path: Path) -> None:
    other = tmp_path / "other"
    other.mkdir()
    with ProjectLock.hold(tmp_path) as lock:
        lock.check(tmp_path)
        with pytest.raises(ValueError, match="its own project"):
            lock.check(other)
    with pytest.raises(ValueError, match="while its holder holds it"):
        lock.check(tmp_path)


@pytest.mark.usefixtures("short_wait")
def test_a_flow_write_that_nests_a_record_transaction_does_not_wait_for_itself(tmp_path: Path) -> None:
    """A write session holds the project lock. A record transaction inside it, given the session's lock, takes no
    lock of its own: it writes at once instead of waiting out the bound on a second open of the same file, and the
    session then commits its own decision and effect."""
    root = tmp_path / "lamp-arm"
    convert(LAMP_ARM_HW, root)
    product, requirements = documents.PRODUCT.path, documents.REQUIREMENTS.path
    requirements_text = (root / requirements).read_text(encoding="utf-8") + "# nested\n"
    product_text = (root / product).read_text(encoding="utf-8") + "# flow\n"
    decision = store.read_decision(root, sorted((root / documents.DECISIONS_DIR).iterdir())[0].name)

    with WriteBoundary(root, RecordStoreDecisionWriter()).write([product]) as session:
        with store.RecordTransaction(root, lock=session.lock) as transaction:
            transaction.write(requirements, requirements_text)
        outcome = session.commit(decision, {product: product_text})

    assert outcome.written, outcome.findings
    assert (root / requirements).read_text(encoding="utf-8") == requirements_text
    assert (root / product).read_text(encoding="utf-8") == product_text
    assert store.read_record(root).errors == []


# --- the store lock, <git-common-dir>/benchhand/<project-id>.lock (design-v8.7 §5) ---------------------------------

PROJECT = "01KDFZ8Q3M6V0R5T2N7XWJ4C9B"
OTHER = "01KDFZ8Q3M6V0R5T2N7XWJ4C9C"


def test_a_store_lock_wait_past_the_bound_is_storage_busy_naming_its_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """flock blocks across two open handles in one process, so this process is the holder."""
    monkeypatch.setattr(lock_module, "LOCK_WAIT_SECONDS", 0.05)
    with hold_store_lock(tmp_path, PROJECT) as held:
        with pytest.raises(StorageBusyError) as caught, hold_store_lock(tmp_path, PROJECT):
            pass

    finding = caught.value.finding()
    assert (finding.code, finding.host_path, finding.path) == ("storage.busy", str(held), None)
    assert held == tmp_path / "benchhand" / f"{PROJECT}.lock"
    assert str(tmp_path) not in finding.message


def test_two_projects_in_one_repository_hold_their_store_locks_at_once(tmp_path: Path) -> None:
    with hold_store_lock(tmp_path, PROJECT), hold_store_lock(tmp_path, OTHER):
        assert sorted(path.name for path in (tmp_path / "benchhand").iterdir()) == [
            f"{PROJECT}.lock",
            f"{OTHER}.lock",
        ]


@pytest.mark.usefixtures("short_wait")
def test_a_store_lock_holder_killed_leaves_nothing_to_clear(tmp_path: Path) -> None:
    with holder(tmp_path, PROJECT) as process:
        process.kill()
        process.wait(WAIT)
        with hold_store_lock(tmp_path, PROJECT) as held:
            pass

    assert held.read_bytes() == b""  # the lock file names no owner


def test_the_store_lock_makes_its_folder_but_never_the_common_dir(tmp_path: Path) -> None:
    absent = tmp_path / "absent"
    with pytest.raises(FileNotFoundError), hold_store_lock(absent, PROJECT):
        pass
    assert not absent.exists()


def test_the_existing_store_lock_creates_nothing_when_its_file_is_absent(tmp_path: Path) -> None:
    """A step that only refuses takes the store lock only when its file exists (bead bhn-yxm1r.6)."""
    with hold_existing_store_lock(tmp_path, PROJECT) as held:
        assert held is None
    assert list(tmp_path.iterdir()) == []


def test_the_existing_store_lock_waits_for_its_holder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(lock_module, "LOCK_WAIT_SECONDS", 0.05)
    with hold_store_lock(tmp_path, PROJECT) as held:
        with pytest.raises(StorageBusyError) as caught, hold_existing_store_lock(tmp_path, PROJECT):
            pass

    assert caught.value.host_path == held


def test_the_folder_lock_is_shared_by_every_path_to_the_folder_and_writes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Open's discovery and first init run under it before a project has an id or a repository (bead
    bhn-yxm1r.6). flock blocks across two open handles in one process, so this process is the holder."""
    monkeypatch.setattr(lock_module, "LOCK_WAIT_SECONDS", 0.05)
    folder = tmp_path / "lamp"
    folder.mkdir()
    (tmp_path / "link").symlink_to(folder)
    with hold_folder_lock(folder):
        with pytest.raises(StorageBusyError) as caught, hold_folder_lock(tmp_path / "link"):
            pass

    assert caught.value.host_path == tmp_path / "link"
    assert list(folder.iterdir()) == []
