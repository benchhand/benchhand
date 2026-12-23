# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Automatic drafts and their retention on real git (design-v8.7 §§5 Open and Write plans, 9; M5.1, bead
bhn-dvcjf.1).

Retention runs in :func:`~benchhand_core.project.drafts.take_draft`, so the prune cases take a real draft. The
other drafts are seeded as packed refs under ``<P>/drafts/<wt>/``, with no barrier, since 200 synced creates would
only slow the test; a seeded draft names the repository's first commit, which no head or intent names. The
autosaver case runs the real :class:`~benchhand_core.project.autosave.Autosaver` thread over an intent that a
killed write plan left."""

from __future__ import annotations

import queue
from pathlib import Path

import pygit2
from benchhand_contracts import Finding
from benchhand_core.project.autosave import Autosaver
from benchhand_core.project.drafts import Drafted, draft_refs, prune_drafts, take_draft, worktree_name
from benchhand_core.project.open import Opened, open_project
from benchhand_core.project.plan import Replayed, replay
from benchhand_core.project.refs import WorktreeState
from benchhand_core.project.store import Store, find_store
from benchhand_core.project.ulid import new_ulid, ulid_ms
from benchhand_core.storage.lock import hold_store_lock
from git_support import plain_git, repository

from .plan_support import killed_at, site_at, two_paths

__all__ = ["plain_git"]  # the autouse fixture, imported so pytest finds it

_FIFTEEN_DAYS_MS = 15 * 86_400_000
_PASS_WAIT_SECONDS = 20.0  # a liveness bound on each pass the test waits for, never a timing assertion


def _project(tmp_path: Path) -> tuple[Opened, Store]:
    folder = repository(tmp_path / "project")
    opened = open_project(folder, init=True)
    assert isinstance(opened, Opened), opened
    store = find_store(folder)
    assert isinstance(store, Store)
    return opened, store


def _prefix(opened: Opened, store: Store) -> str:
    return draft_refs(opened.project_id, worktree_name(store))


def _drafts(store: Store, prefix: str) -> list[str]:
    return sorted(name for name in store.repo.references if name.startswith(prefix))


def _seed(store: Store, prefix: str, count: int) -> list[str]:
    """``count`` drafts, each naming the repository's first commit, oldest first. They are written as git's
    ``pack-refs`` leaves them, one ``packed-refs`` file, so seeding costs no sync per ref."""
    first = store.repo.head.peel(pygit2.Commit).id
    names = sorted(f"{prefix}{new_ulid()}" for _ in range(count))
    packed = store.common_dir / "packed-refs"
    assert not packed.exists()
    packed.write_text(
        "# pack-refs with: peeled fully-peeled sorted \n" + "".join(f"{first} {n}\n" for n in names)
    )
    return names


def _drafted(opened: Opened) -> Drafted:
    drafted = take_draft(opened)
    assert isinstance(drafted, Drafted), drafted
    return drafted


def _head(store: Store, opened: Opened) -> pygit2.Oid:
    target = store.repo.references[WorktreeState(opened.project_id, opened.worktree_id).ref("head")].target
    assert isinstance(target, pygit2.Oid)
    return target


def test_201_drafts_prune_to_200(tmp_path: Path) -> None:
    opened, store = _project(tmp_path)
    prefix = _prefix(opened, store)
    seeded = _seed(store, prefix, 200)
    drafted = _drafted(opened)
    assert drafted.draft is not None
    assert drafted.pruned == (seeded[0],)
    remaining = _drafts(store, prefix)
    assert len(remaining) == 200
    assert seeded[0] not in remaining
    assert store.repo.references[remaining[-1]].target == drafted.draft


def test_a_head_s_target_is_never_pruned(tmp_path: Path) -> None:
    """Fifteen days on, both drafts are past the 14-day age; the one ``<W>/head`` names stays."""
    opened, store = _project(tmp_path)
    prefix = _prefix(opened, store)
    drafted = _drafted(opened)
    (head_draft,) = _drafts(store, prefix)
    (other,) = _seed(store, prefix, 1)
    now = ulid_ms(other[len(prefix) :]) + _FIFTEEN_DAYS_MS
    with hold_store_lock(store.common_dir, opened.project_id):
        pruned = prune_drafts(store, opened.project_id, worktree_name(store), now_ms=now)
    assert pruned == (other,)
    assert _drafts(store, prefix) == [head_draft]
    assert _head(store, opened) == drafted.draft


def test_the_from_and_to_of_an_intent_are_never_pruned(tmp_path: Path) -> None:
    fixture = two_paths(tmp_path)
    killed_at(fixture, "intent.created")
    site = site_at(fixture.folder)
    store = site.store
    prefix = draft_refs(site.project_id, worktree_name(store))
    names = {target: f"{prefix}{new_ulid()}" for target in (fixture.d, fixture.t)}
    for target, name in names.items():
        store.repo.references.create(name, target)
    (other,) = _seed(store, prefix, 1)
    now = ulid_ms(other[len(prefix) :]) + _FIFTEEN_DAYS_MS
    with hold_store_lock(store.common_dir, site.project_id):
        pruned = prune_drafts(store, site.project_id, worktree_name(store), now_ms=now)
    assert pruned == (other,)
    assert _drafts(store, prefix) == sorted(names.values())


def _next(outcomes: queue.Queue[Drafted | Finding]) -> Drafted | Finding:
    return outcomes.get(timeout=_PASS_WAIT_SECONDS)


def test_the_autosaver_waits_while_an_intent_exists(tmp_path: Path) -> None:
    """Three passes over an interrupted restore each give ``write.interrupted`` and write no draft; once the plan
    is aborted and the source changes, the next pass drafts it."""
    fixture = two_paths(tmp_path)
    killed_at(fixture, "intent.created")
    opened = open_project(fixture.folder)
    assert isinstance(opened, Opened), opened
    site = site_at(fixture.folder)
    prefix = draft_refs(site.project_id, worktree_name(site.store))
    outcomes: queue.Queue[Drafted | Finding] = queue.Queue()
    autosaver = Autosaver(opened, interval=0.001, on_pass=outcomes.put)
    autosaver.start()
    try:
        waiting = [_next(outcomes) for _ in range(3)]
        drafts_while_waiting = _drafts(site.store, prefix)
        aborted = replay(site, "abort")
        assert isinstance(aborted, Replayed), aborted
        assert aborted.finished
        (fixture.folder / "lib").mkdir()
        (fixture.folder / "lib" / "util.py").write_bytes(b"VALUE = 1\n")
        drafted = _next(outcomes)
        while not (isinstance(drafted, Drafted) and drafted.draft is not None):
            drafted = _next(outcomes)
    finally:
        autosaver.stop()
    assert [outcome.code for outcome in waiting if isinstance(outcome, Finding)] == ["write.interrupted"] * 3
    assert drafts_while_waiting == []
    (draft,) = _drafts(site.store, prefix)
    assert site.store.repo.references[draft].target == drafted.draft
    assert site.store.repo.references[site.state.ref("head")].target == drafted.draft
