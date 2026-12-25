# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The two-path write-plan fixture and the child process of its kill and race tests (design-v8.7 §14, Kill tests).

The fixture is WB1's: D holds Ea and Eb, T holds Ta and Tb, at ``parts/a.toml`` (a) and ``b.toml`` (b), and
``<W>/head`` names D. A child is a real process, forked from the test, that runs a plan step with the named pause
points armed (``benchhand_core.project.pause``). The test waits for a point, acts there, then releases the child
or stops it with ``SIGKILL``, which runs no cleanup. A copy of the project folder, git dir included, is a fresh
project that a replay opens on its own."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import signal
import time
import traceback
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import pygit2
from benchhand_contracts import Finding
from benchhand_contracts.models.store.intent_schema import PlanKind
from benchhand_core.project.open import Opened, inspect_project, open_project
from benchhand_core.project.pause import PAUSE_AT, PAUSE_DIR, signal_file
from benchhand_core.project.plan import Plan, PlanStep, Replayed, begin_plan
from benchhand_core.project.plan_records import PlanSite, result_ref
from benchhand_core.project.refs import WorktreeState, create_ref
from benchhand_core.project.slots import Slot, plan_ids, read_slots
from benchhand_core.project.store import Store, find_store, new_ulid
from git_support import repository

A = "parts/a.toml"
B = "b.toml"
EA, EB = b'name = "Ea"\n', b'name = "Eb"\n'
TA, TB = b'name = "Ta"\n', b'name = "Tb"\n'
MODE = 0o644
_WAIT_SECONDS = 20.0
_POLL_SECONDS = 0.002


@dataclass(frozen=True)
class TwoPaths:
    """The two-path project: its folder, the commits D and T, and the plan from D to T."""

    folder: Path
    d: pygit2.Oid
    t: pygit2.Oid
    plan: Plan


def site_at(folder: Path) -> PlanSite:
    """The plan site of the project in ``folder``, opened before, read without writing."""
    opened = inspect_project(folder)
    assert isinstance(opened, Opened), opened
    store = find_store(opened.folder)
    assert isinstance(store, Store)
    return PlanSite(
        store, WorktreeState(opened.project_id, opened.worktree_id), opened.folder, opened.project_path
    )


def as_rc8(folder: Path, op_id: str) -> str:
    """Move the result of ``op_id`` that the worktree of ``folder`` stored to the name the rc.8 tag gave it,
    ``<P>/results/<name>/<op_id>``: ``<name>`` is ``main`` for the main worktree and git's folder name of a linked
    one. The store is then as rc.8 left it, upgraded in place. Gives the name."""
    site = site_at(folder)
    references = site.store.repo.references
    stored = references[result_ref(site, op_id)]
    store = site.store
    name = "main" if store.git_dir == store.common_dir else store.git_dir.name
    legacy = f"refs/benchhand/{site.project_id}/results/{name}/{op_id}"
    references.create(legacy, stored.target)
    stored.delete()
    return legacy


def _commit(repo: pygit2.Repository, files: dict[str, bytes]) -> pygit2.Oid:
    index = pygit2.Index()
    for path, data in files.items():
        index.add(pygit2.IndexEntry(path, repo.create_blob(data), pygit2.enums.FileMode.BLOB))
    tree = index.write_tree(repo)
    signature = pygit2.Signature("Test", "test@example.invalid", 1767225600, 0)
    return repo.create_commit(None, signature, signature, "draft", tree, [])


def blob(data: bytes) -> pygit2.Oid:
    return pygit2.hash(data)


def sha256(data: bytes) -> str:
    """The sha256 a slot record names its start bytes by."""
    return hashlib.sha256(data).hexdigest()


def two_paths(root: Path) -> TwoPaths:
    """The two-path project at ``root/project``, with Ea and Eb on disk."""
    folder = repository(root / "project")
    opened = open_project(folder, init=True)
    assert isinstance(opened, Opened), opened
    (folder / "parts").mkdir()
    (folder / A).write_bytes(EA)
    (folder / B).write_bytes(EB)
    for path in (A, B):
        os.chmod(folder / path, MODE)
    site = site_at(folder)
    repo = site.store.repo
    d = _commit(repo, {A: EA, B: EB})
    t = _commit(repo, {A: TA, B: TB})
    create_ref(site.store, site.state.ref("head"), d)
    steps = [PlanStep(A, blob(EA), blob(TA), MODE, MODE), PlanStep(B, blob(EB), blob(TB), MODE, MODE)]
    return TwoPaths(folder, d, t, Plan(PlanKind.restore, new_ulid(), d, t, steps))


def begin(fixture: TwoPaths) -> Callable[[PlanSite], Replayed | Finding]:
    return lambda site: begin_plan(site, fixture.plan)


def copy(folder: Path, name: str) -> Path:
    """A copy of the project folder, its git dir included, beside it (:func:`copy_linked`)."""
    target = folder.parent / name
    copy_linked(folder, target)
    return target


def copy_linked(source: Path, target: Path) -> None:
    """A copy of the folder ``source`` at ``target``, links copied as links, and each file with two names in the
    folder still one file of two names, as a plan's witness of a file it created is (``plan_created``)."""
    copied: dict[tuple[int, int], str] = {}

    def copy_file(source: str, destination: str) -> str:
        info = os.stat(source, follow_symlinks=False)
        key = (info.st_dev, info.st_ino)
        if info.st_nlink > 1 and key in copied:
            os.link(copied[key], destination)
            return destination
        shutil.copy2(source, destination, follow_symlinks=False)
        copied[key] = destination
        return destination

    shutil.copytree(source, target, symlinks=True, copy_function=copy_file)


def files(folder: Path) -> dict[str, bytes | None]:
    return {path: (folder / path).read_bytes() if (folder / path).exists() else None for path in (A, B)}


def head(folder: Path) -> str | None:
    site = site_at(folder)
    reference = site.store.repo.references.get(site.state.ref("head"))
    return None if reference is None else str(reference.target)


def intent_exists(folder: Path) -> bool:
    site = site_at(folder)
    return site.store.repo.references.get(site.state.ref("intent")) is not None


def slots(folder: Path) -> list[Slot]:
    """Every slot of every plan in ``folder``, in plan and attempt order."""
    plans = plan_ids(folder)
    assert not isinstance(plans, Finding), plans
    found: list[Slot] = []
    for plan in plans:
        read = read_slots(folder, plan)
        assert not isinstance(read, Finding), read
        found.extend(read)
    return found


def slot_bytes(folder: Path) -> list[tuple[str, bytes]]:
    """Each slot's path and the bytes its file holds, in record order."""
    return [(entry.record.path, entry.file.read_bytes()) for entry in slots(folder)]


def git_locks(folder: Path) -> list[str]:
    """The git lock files left in the worktree's git dir."""
    return [name for name in ("HEAD.lock", "index.lock") if (folder / ".git" / name).exists()]


def codes(outcome: Replayed | Finding) -> list[tuple[str, str | None]]:
    """The code and path of each finding of an outcome, or of the refusal."""
    if isinstance(outcome, Finding):
        return [(outcome.code, outcome.path)]
    return [(finding.code, finding.path) for finding in outcome.findings]


def editor_save(path: Path, data: bytes) -> None:
    """An editor's save: a temporary file renamed over the path."""
    temporary = path.with_name(f".{path.name}.editor")
    temporary.write_bytes(data)
    os.replace(temporary, path)


class Child:
    """A forked process that runs ``action`` on the project in ``folder`` with the pause points ``points`` armed.
    Its outcome, the codes of :func:`codes` and whether it finished, is read back from a file it writes."""

    def __init__(
        self, folder: Path, action: Callable[[PlanSite], Replayed | Finding], points: list[str]
    ) -> None:
        self.pauses = folder.parent / f"pauses-{new_ulid()}"
        self.pauses.mkdir()
        self._outcome = self.pauses / "outcome.json"
        pid = os.fork()
        if pid == 0:  # the child: run, write the outcome, and leave without any of pytest's cleanup
            status = 0
            try:
                os.environ[PAUSE_DIR] = str(self.pauses)
                os.environ[PAUSE_AT] = ",".join(points)
                outcome = action(site_at(folder))
                finished = isinstance(outcome, Replayed) and outcome.finished
                self._outcome.write_text(json.dumps({"codes": codes(outcome), "finished": finished}))
            except BaseException:
                self._outcome.write_text(json.dumps({"error": traceback.format_exc()}))
                status = 1
            finally:
                os._exit(status)
        self.pid = pid

    def wait_for(self, point: str) -> None:
        """Block until the child reaches ``point``; a child that leaves first fails the test."""
        ready = signal_file(self.pauses, point, "ready")
        deadline = time.monotonic() + _WAIT_SECONDS
        while not ready.exists():
            done, _ = os.waitpid(self.pid, os.WNOHANG)
            if done:
                raise AssertionError(f"the child left before {point}: {self._read()}")
            if time.monotonic() > deadline:
                raise AssertionError(f"the child never reached {point}")
            time.sleep(_POLL_SECONDS)

    def release(self, point: str) -> None:
        signal_file(self.pauses, point, "go").write_bytes(b"")

    def kill(self) -> None:
        os.kill(self.pid, signal.SIGKILL)
        os.waitpid(self.pid, 0)
        shutil.rmtree(self.pauses)

    def finish(self) -> dict[str, object]:
        """Wait for the child to leave and give its outcome."""
        os.waitpid(self.pid, 0)
        outcome = self._read()
        shutil.rmtree(self.pauses)
        assert "error" not in outcome, outcome["error"]
        return outcome

    def _read(self) -> dict[str, object]:
        return json.loads(self._outcome.read_text()) if self._outcome.exists() else {}


def killed_at(fixture: TwoPaths, point: str) -> None:
    """Run the plan in a child and kill it at ``point``."""
    child = Child(fixture.folder, begin(fixture), [point])
    child.wait_for(point)
    child.kill()
