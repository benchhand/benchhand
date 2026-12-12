# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The project lock (spec 003, FR-069; spec 005, FR-081; ADR-0026 decision 2): one exclusive flock on
`.benchhand/lock`, a bounded wait refused with `storage.busy`, nothing left to clear after a crash, and a held
lock passed down so a flow write that nests a record transaction never waits for itself.

A second holder is a real child process that says `held` and waits for its input to close. Every wait on it is
bounded by WAIT, so a hang fails the test."""

from __future__ import annotations

import contextlib
import select
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest
from benchhand_core.flow.boundary import WriteBoundary
from benchhand_core.flow.decisions import RecordStoreDecisionWriter
from benchhand_core.record import documents, store
from benchhand_core.storage import lock as lock_module
from benchhand_core.storage.inside import PathOutsideRootError
from benchhand_core.storage.lock import LOCK_PATH, ProjectLock, StorageBusyError
from record_support import convert

WAIT = 60  # seconds: the most any step waits for the child
SHORT_WAIT = 0.5  # the lock's bound in this process, so a wait that runs out does so quickly
LAMP_ARM_HW = Path(__file__).resolve().parents[4] / "reference" / "examples" / "lamp-arm" / "hw"

_HOLDER = """
import sys
from pathlib import Path

from benchhand_core.storage.lock import ProjectLock

with ProjectLock.hold(Path(sys.argv[1])):
    print("held", flush=True)
    sys.stdin.read()
"""
"""Another benchhand process: it holds the project lock, says so, and waits for its input to close."""


@contextlib.contextmanager
def holder(root: Path) -> Iterator[subprocess.Popen[str]]:
    """A child process that holds the project lock of `root` once this yields; killed on the way out."""
    command = [sys.executable, "-c", _HOLDER, str(root)]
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
        started = time.monotonic()
        with pytest.raises(StorageBusyError) as caught, ProjectLock.hold(tmp_path):
            pass
        waited = time.monotonic() - started

    assert waited >= SHORT_WAIT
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
