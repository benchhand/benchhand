# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A restore's write plan over ``part.toml``, and the kill that interrupts it, for the tests of ``write.replay`` on
the command line and over MCP (design-v8.7 §5 Write plans; bead bhn-y0fx9).

``planned_at`` opens a folder as a new project and plans a restore of ``part.toml`` from OLD to NEW; ``killed_at``
runs that plan in a forked child and stops it with ``SIGKILL`` at a pause point, so the folder is what a real kill
leaves."""

from __future__ import annotations

import os
import signal
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

import pygit2
from benchhand_contracts.models.store.intent_schema import PlanKind
from benchhand_core.project.open import Opened, open_project
from benchhand_core.project.pause import PAUSE_AT, PAUSE_DIR, signal_file
from benchhand_core.project.plan import Plan, PlanStep, begin_plan
from benchhand_core.project.plan_records import PlanSite
from benchhand_core.project.refs import WorktreeState, create_ref
from benchhand_core.project.store import Store, find_store, new_ulid
from pause_support import wait_until_ready

OLD, NEW = b"old = 1\n", b"new = 2\n"
PART = "part.toml"


@dataclass(frozen=True)
class Planned:
    """A project whose restore plan from ``start`` to ``goal`` has not run yet."""

    site: PlanSite
    plan: Plan
    start: str
    goal: str

    @property
    def folder(self) -> Path:
        return self.site.folder

    def head(self) -> str | None:
        reference = self.site.store.repo.references.get(self.site.state.ref("head"))
        return None if reference is None else str(reference.target)

    def intent_exists(self) -> bool:
        return self.site.store.repo.references.get(self.site.state.ref("intent")) is not None


def _commit(repo: pygit2.Repository, data: bytes) -> pygit2.Oid:
    index = pygit2.Index()
    index.add(pygit2.IndexEntry(PART, repo.create_blob(data), pygit2.enums.FileMode.BLOB))
    signature = pygit2.Signature("Test", "test@example.invalid", 1767225600, 0)
    return repo.create_commit(None, signature, signature, "draft", index.write_tree(repo), [])


def planned_at(folder: Path) -> Planned:
    """Open ``folder`` as a new project, put ``part.toml`` there with OLD and plan its restore to NEW."""
    opened = open_project(folder, init=True)
    assert isinstance(opened, Opened)
    store = find_store(opened.folder)
    assert isinstance(store, Store)
    site = PlanSite(
        store, WorktreeState(opened.project_id, opened.worktree_id), opened.folder, opened.project_path
    )
    (opened.folder / PART).write_bytes(OLD)
    start, goal = _commit(store.repo, OLD), _commit(store.repo, NEW)
    create_ref(store, site.state.ref("head"), start)
    step = PlanStep(PART, pygit2.hash(OLD), pygit2.hash(NEW), 0o644, 0o644)
    plan = Plan(PlanKind.restore, new_ulid(), start, goal, [step])
    return Planned(site, plan, str(start), str(goal))


def killed_at(planned: Planned, point: str) -> None:
    """Run the plan in a forked child, stop the child with SIGKILL when it reaches the pause point ``point``."""
    killed_in(planned.folder.parent / "pauses", point, lambda: begin_plan(planned.site, planned.plan))


def killed_in(pauses: Path, point: str, run: Callable[[], object]) -> None:
    """Call ``run`` in a forked child, stop the child with SIGKILL when it reaches the pause point ``point``."""
    pauses.mkdir()
    pid = os.fork()
    if pid == 0:
        try:
            os.environ[PAUSE_DIR], os.environ[PAUSE_AT] = str(pauses), point
            run()
        finally:
            os._exit(1)
    left: list[int] = []

    def ended() -> bool:
        done, status = os.waitpid(pid, os.WNOHANG)
        if done:
            left.append(status)
        return bool(done)

    # No deadline of its own (bead bhn-thd1c): the runner's watchdog ends a hang, and the child is killed and reaped on
    # every way out, so an interrupted wait leaves none behind.
    try:
        wait_until_ready(
            signal_file(pauses, point, "ready"), ended, lambda: f"the child left before {point}: {left}"
        )
    finally:
        if not left:  # still ours: a child that wrote the marker, or one the wait never saw leave
            with suppress(ProcessLookupError):
                os.kill(pid, signal.SIGKILL)
            left.append(os.waitpid(pid, 0)[1])
    status = left[0]  # a child that left on its own after the marker wasn't stopped at the point: not SIGKILL
    assert os.WIFSIGNALED(status) and os.WTERMSIG(status) == signal.SIGKILL, status
