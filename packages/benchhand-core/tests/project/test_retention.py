# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Draft retention on real git (design-v8.7 §9; ADR-0032 decision 42; M5.1, bead bhn-dvcjf.1).

The prune cases take real drafts through :func:`~benchhand_core.project.drafts.take_draft`, and find the bucket a
worktree drafts into from the ref that draft created. The other drafts are seeded as packed refs in that bucket,
with no barrier, since 200 synced creates would only slow the test; a seeded draft names a commit no ref names,
and its ULID holds a time before the real draft's, so it sorts before it."""

from __future__ import annotations

import json
import secrets
import time
from collections.abc import Iterator
from pathlib import Path

import pygit2
import pytest
from benchhand_contracts import Finding
from benchhand_core.project import drafts, retention
from benchhand_core.project.drafts import Drafted, take_draft
from benchhand_core.project.open import Opened, open_project
from benchhand_core.project.refs import WorktreeState
from benchhand_core.project.retention import (
    DRAFT_LIMIT,
    PRUNE_BATCH,
    RESULT_MAX_AGE_DAYS,
    Pruned,
    prune_drafts,
    prune_results,
    results_bucket,
)
from benchhand_core.project.store import Store, find_store
from benchhand_core.project.ulid import new_ulid, ulid_ms
from benchhand_core.storage.lock import hold_store_lock
from git_support import git, plain_git, refs, repository

from .plan_support import killed_at, site_at, two_paths

__all__ = ["plain_git"]  # the autouse fixture, imported so pytest finds it

_CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_DAY_MS = 86_400_000
_FIFTEEN_DAYS_MS = 15 * _DAY_MS


def _ulid_at(ms: int) -> str:
    """A ULID whose time is ``ms``, as :func:`~benchhand_core.project.ulid.new_ulid` writes one."""
    value = ms << 80 | secrets.randbits(80)
    return "".join(_CROCKFORD[(value >> shift) & 31] for shift in range(125, -1, -5))


def _now_ms() -> int:
    return time.time_ns() // 1_000_000


def _project(tmp_path: Path) -> tuple[Opened, Store]:
    folder = repository(tmp_path / "project")
    opened = open_project(folder, init=True)
    assert isinstance(opened, Opened), opened
    store = find_store(folder)
    assert isinstance(store, Store)
    return opened, store


def _all_drafts(store: Store, project_id: str) -> list[str]:
    prefix = f"refs/benchhand/{project_id}/drafts/"
    return sorted(name for name in store.repo.references if name.startswith(prefix))


def _bucket(name: str) -> str:
    """The bucket of the draft ref ``name``: its name up to the ULID."""
    return f"{name.rsplit('/', 1)[0]}/"


def _in(store: Store, prefix: str) -> list[str]:
    return sorted(name for name in store.repo.references if name.startswith(prefix))


def _loose_commit(store: Store) -> pygit2.Oid:
    """A commit that no ref names, for seeded drafts to name."""
    tree = pygit2.Index().write_tree(store.repo)
    signature = pygit2.Signature("Test", "test@example.invalid", 1767225600, 0)
    return store.repo.create_commit(None, signature, signature, "seed", tree, [])


def _seed(store: Store, prefix: str, times: list[int], target: pygit2.Oid | None = None) -> list[str]:
    """A draft in the bucket ``prefix`` at each time of ``times``, oldest first, naming ``target`` or a commit no
    ref names. They are written as git's ``pack-refs`` leaves them, one ``packed-refs`` file."""
    named = _loose_commit(store) if target is None else target
    names = sorted(f"{prefix}{_ulid_at(ms)}" for ms in times)
    packed = store.common_dir / "packed-refs"
    assert not packed.exists()
    packed.write_text(
        "# pack-refs with: peeled fully-peeled sorted \n" + "".join(f"{named} {n}\n" for n in names)
    )
    return names


def _drafted(opened: Opened) -> Drafted:
    drafted = take_draft(opened)
    assert isinstance(drafted, Drafted), drafted
    return drafted


def _draft_of(opened: Opened, store: Store, data: bytes) -> tuple[str, Drafted]:
    """Write ``data`` to the project's ``spec.md`` and take a draft of it; its ref and the outcome."""
    before = set(_all_drafts(store, opened.project_id))
    (opened.folder / "spec.md").write_bytes(data)
    drafted = _drafted(opened)
    (name,) = set(_all_drafts(store, opened.project_id)) - before
    return name, drafted


def _prune(store: Store, opened: Opened, now: int) -> tuple[str, ...] | Finding:
    """Prune the worktree's drafts as of ``now``: the refs deleted, or the finding that stopped the pass."""
    with hold_store_lock(store.common_dir, opened.project_id):
        pruned = prune_drafts(store, opened.project_id, opened.worktree_id, now_ms=now)
    return pruned.names if pruned.finding is None else pruned.finding


def test_201_drafts_prune_to_200(tmp_path: Path) -> None:
    opened, store = _project(tmp_path)
    first, _ = _draft_of(opened, store, b"# one\n")
    prefix = _bucket(first)
    start = _now_ms() - 60_000
    seeded = _seed(store, prefix, [start + step for step in range(DRAFT_LIMIT - 1)])
    second, drafted = _draft_of(opened, store, b"# two\n")
    assert drafted.draft is not None
    assert drafted.pruned == (seeded[0],)
    remaining = _in(store, prefix)
    assert len(remaining) == DRAFT_LIMIT
    assert seeded[0] not in remaining
    assert first in remaining
    assert store.repo.references[second].target == drafted.draft


def test_a_head_s_target_is_never_pruned(tmp_path: Path) -> None:
    """Fifteen days on, both drafts are past the 14-day age; the one ``<W>/head`` names stays."""
    opened, store = _project(tmp_path)
    head_draft, drafted = _draft_of(opened, store, b"# one\n")
    prefix = _bucket(head_draft)
    (other,) = _seed(store, prefix, [_now_ms() - 1])
    assert _prune(store, opened, ulid_ms(head_draft[len(prefix) :]) + _FIFTEEN_DAYS_MS) == (other,)
    assert _in(store, prefix) == [head_draft]
    reference = store.repo.references[WorktreeState(opened.project_id, opened.worktree_id).ref("head")]
    assert reference.target == drafted.draft


def test_the_from_and_to_of_an_intent_are_never_pruned(tmp_path: Path) -> None:
    fixture = two_paths(tmp_path)
    killed_at(fixture, "intent.created")
    site = site_at(fixture.folder)
    store = site.store
    prefix = f"refs/benchhand/{site.project_id}/drafts/{site.state.worktree_id}/"
    names = {target: f"{prefix}{new_ulid()}" for target in (fixture.d, fixture.t)}
    for target, name in names.items():
        store.repo.references.create(name, target)
    (other,) = _seed(store, prefix, [_now_ms() - 1])
    now = ulid_ms(other[len(prefix) :]) + _FIFTEEN_DAYS_MS
    with hold_store_lock(store.common_dir, site.project_id):
        pruned = prune_drafts(store, site.project_id, site.state.worktree_id, now_ms=now)
    assert pruned == Pruned((other,))
    assert _in(store, prefix) == sorted(names.values())


def _increasing_ulids(start: int) -> Iterator[str]:
    step = 0
    while True:
        yield _ulid_at(start + step)
        step += 1


def test_a_linked_worktree_named_main_keeps_its_own_quota(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The primary worktree takes 101 drafts and a linked worktree whose folder is ``main`` takes 100, within one
    day; neither is over its 200, so every draft stays, and the oldest one's bytes stay reachable after a GC."""
    primary = repository(tmp_path / "project")
    opened = open_project(primary, init=True)
    assert isinstance(opened, Opened), opened
    git(primary, "add", "-A")
    git(primary, "commit", "-q", "-m", "project")
    linked = tmp_path / "linked" / "main"
    git(primary, "worktree", "add", "-q", "--detach", str(linked))
    other = open_project(linked)
    assert isinstance(other, Opened), other
    store = find_store(primary)
    assert isinstance(store, Store)
    ulids = _increasing_ulids(_now_ms() - 3_600_000)
    monkeypatch.setattr(drafts, "new_ulid", lambda: next(ulids))
    oldest = f"the oldest draft {secrets.token_hex(8)}\n".encode()
    for step, data in enumerate([oldest, *(f"primary {n}\n".encode() for n in range(100))]):
        (primary / "spec.md").write_bytes(data)
        assert _drafted(opened).pruned == (), step
    for n in range(100):
        (linked / "spec.md").write_bytes(f"linked {n}\n".encode())
        assert _drafted(other).pruned == (), n

    assert len(_all_drafts(store, opened.project_id)) == 201
    git(primary, "gc", "-q", "--prune=now")
    git(
        primary, "cat-file", "-e", str(pygit2.hash(oldest))
    )  # raises when GC removed the oldest draft's bytes


def test_a_symbolic_bookmark_of_a_draft_keeps_its_target(tmp_path: Path) -> None:
    """Fifteen days on, every draft is past the 14-day age: the one a symbolic bookmark names, the one a branch
    names and the head's stay, and the equally old one nothing names is pruned."""
    opened, store = _project(tmp_path)
    unique = f"bookmarked {secrets.token_hex(8)}\n".encode()
    bookmarked, first = _draft_of(opened, store, unique)
    branched, second = _draft_of(opened, store, b"# branched\n")
    unnamed, _ = _draft_of(opened, store, b"# unnamed\n")
    head, _ = _draft_of(opened, store, b"# head\n")
    git(opened.folder, "symbolic-ref", "refs/bookmarks/recovery", bookmarked)
    git(opened.folder, "branch", "keep", str(second.draft))
    prefix = _bucket(head)

    assert _prune(store, opened, ulid_ms(head[len(prefix) :]) + _FIFTEEN_DAYS_MS) == (unnamed,)

    assert _in(store, prefix) == sorted([bookmarked, branched, head])
    assert git(opened.folder, "rev-parse", "refs/bookmarks/recovery") == str(first.draft)


def _aged(tmp_path: Path) -> tuple[Opened, Store, str, int]:
    """A project whose head draft is fifteen days old by the returned time, and one seeded draft as old."""
    opened, store = _project(tmp_path)
    head, _ = _draft_of(opened, store, b"# head\n")
    prefix = _bucket(head)
    _seed(store, prefix, [_now_ms() - 1])
    return opened, store, prefix, ulid_ms(head[len(prefix) :]) + _FIFTEEN_DAYS_MS


def test_another_worktree_s_head_that_names_no_commit_stops_the_prune(tmp_path: Path) -> None:
    opened, store, prefix, now = _aged(tmp_path)
    before = _in(store, prefix)
    blob = store.repo.create_blob(b"not a commit\n")
    store.repo.references.create(WorktreeState(opened.project_id, new_ulid()).ref("head"), blob)

    pruned = _prune(store, opened, now)

    assert isinstance(pruned, Finding) and pruned.code == "gc.root_unreadable", pruned
    assert _in(store, prefix) == before


def test_a_worktree_ref_of_an_unknown_kind_stops_the_prune(tmp_path: Path) -> None:
    opened, store, prefix, now = _aged(tmp_path)
    before = _in(store, prefix)
    commit = _loose_commit(store)
    store.repo.references.create(f"refs/benchhand/{opened.project_id}/wt/{opened.worktree_id}/later", commit)

    pruned = _prune(store, opened, now)

    assert isinstance(pruned, Finding) and pruned.code == "gc.root_unreadable", pruned
    assert _in(store, prefix) == before


def _with_an_unknown_worktree_ref(store: Store, opened: Opened) -> None:
    store.repo.references.create(
        f"refs/benchhand/{opened.project_id}/wt/{opened.worktree_id}/later", _loose_commit(store)
    )


def test_a_root_retention_can_t_read_is_a_finding_of_the_draft(tmp_path: Path) -> None:
    opened, store = _project(tmp_path)
    head, _ = _draft_of(opened, store, b"# head\n")
    prefix = _bucket(head)
    old = _seed(store, prefix, [_now_ms() - _FIFTEEN_DAYS_MS])
    _with_an_unknown_worktree_ref(store, opened)

    _, drafted = _draft_of(opened, store, b"# changed\n")

    assert drafted.draft is not None
    assert [finding.code for finding in drafted.findings] == ["gc.root_unreadable"]
    assert drafted.pruned == ()
    assert set(old) <= set(_in(store, prefix))


def test_a_pass_with_no_draft_to_reclaim_reads_no_root(tmp_path: Path) -> None:
    """Every draft is within the quota and the age, so the root that can't be read is never read."""
    opened, store = _project(tmp_path)
    _draft_of(opened, store, b"# head\n")
    _with_an_unknown_worktree_ref(store, opened)

    _, drafted = _draft_of(opened, store, b"# changed\n")

    assert drafted.draft is not None
    assert drafted.findings == ()
    assert drafted.pruned == ()


def test_a_bookmark_made_during_a_pass_keeps_its_draft(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Three equally old drafts nothing names; as the pass deletes the first, a user bookmarks the second with a
    symbolic ref. The pass reads the roots again before the next delete, so it keeps the second and deletes the
    third."""
    opened, store = _project(tmp_path)
    head, _ = _draft_of(opened, store, b"# head\n")
    prefix = _bucket(head)
    seeded = _seed(store, prefix, [_now_ms() - 3, _now_ms() - 2, _now_ms() - 1])
    now = ulid_ms(head[len(prefix) :]) + _FIFTEEN_DAYS_MS
    real_delete = retention.delete_ref
    deletes: list[str] = []

    def bookmark_then_delete(at: Store, name: str, old: pygit2.Oid) -> None:
        if not deletes:
            git(opened.folder, "symbolic-ref", "refs/bookmarks/late", seeded[1])
        deletes.append(name)
        real_delete(at, name, old)

    monkeypatch.setattr(retention, "delete_ref", bookmark_then_delete)

    assert _prune(store, opened, now) == (seeded[0], seeded[2])
    assert _in(store, prefix) == sorted([head, seeded[1]])


def test_an_annotated_tag_of_a_draft_keeps_it(tmp_path: Path) -> None:
    opened, store = _project(tmp_path)
    tagged, first = _draft_of(opened, store, b"# tagged\n")
    head, _ = _draft_of(opened, store, b"# head\n")
    git(opened.folder, "tag", "-a", "-m", "keep this one", "keep", str(first.draft))
    prefix = _bucket(head)

    assert _prune(store, opened, ulid_ms(head[len(prefix) :]) + _FIFTEEN_DAYS_MS) == ()
    assert _in(store, prefix) == sorted([tagged, head])


def test_a_pending_save_that_names_a_tag_keeps_its_commit_s_parent(tmp_path: Path) -> None:
    """Another worktree's ``<W>/pending-save`` names an annotated tag of a version whose parent is a draft: that
    draft stays, and an equally old one nothing names is pruned."""
    opened, store = _project(tmp_path)
    parent, first = _draft_of(opened, store, b"# parent\n")
    unnamed, _ = _draft_of(opened, store, b"# unnamed\n")
    head, _ = _draft_of(opened, store, b"# head\n")
    assert first.draft is not None
    signature = pygit2.Signature("Test", "test@example.invalid", 1767225600, 0)
    tree = store.repo[first.draft].peel(pygit2.Tree).id
    version = store.repo.create_commit(None, signature, signature, "v1", tree, [first.draft])
    tag = store.repo.create_tag("v1", version, pygit2.enums.ObjectType.COMMIT, signature, "v1\n")
    store.repo.references.delete("refs/tags/v1")
    store.repo.references.create(WorktreeState(opened.project_id, new_ulid()).ref("pending-save"), tag)
    prefix = _bucket(head)

    assert _prune(store, opened, ulid_ms(head[len(prefix) :]) + _FIFTEEN_DAYS_MS) == (unnamed,)
    assert _in(store, prefix) == sorted([parent, head])


def test_a_ref_to_an_object_the_store_lacks_stops_the_prune(tmp_path: Path) -> None:
    opened, store, prefix, now = _aged(tmp_path)
    before = _in(store, prefix)
    (store.common_dir / "refs" / "heads" / "broken").write_text(f"{'1' * 40}\n")

    pruned = _prune(store, opened, now)

    assert isinstance(pruned, Finding) and pruned.code == "gc.root_unreadable", pruned
    assert _in(store, prefix) == before


def test_a_draft_ref_that_names_no_commit_is_kept(tmp_path: Path) -> None:
    opened, store = _project(tmp_path)
    head, _ = _draft_of(opened, store, b"# head\n")
    prefix = _bucket(head)
    blob = store.repo.create_blob(b"not a commit\n")
    (kept,) = _seed(store, prefix, [_now_ms() - 1], blob)

    assert _prune(store, opened, ulid_ms(head[len(prefix) :]) + _FIFTEEN_DAYS_MS) == ()
    assert _in(store, prefix) == sorted([kept, head])


def test_a_pass_deletes_at_most_a_batch_oldest_first(tmp_path: Path) -> None:
    opened, store = _project(tmp_path)
    head, _ = _draft_of(opened, store, b"# head\n")
    prefix = _bucket(head)
    start = _now_ms() - 60_000
    seeded = _seed(store, prefix, [start + step for step in range(PRUNE_BATCH + 3)])
    now = ulid_ms(head[len(prefix) :]) + _FIFTEEN_DAYS_MS

    first = _prune(store, opened, now)
    second = _prune(store, opened, now)

    assert first == tuple(seeded[:PRUNE_BATCH])
    assert second == tuple(seeded[PRUNE_BATCH:])
    assert _in(store, prefix) == [head]


def test_a_draft_while_an_intent_exists_writes_nothing(tmp_path: Path) -> None:
    fixture = two_paths(tmp_path)
    killed_at(fixture, "intent.created")
    opened = open_project(fixture.folder)
    assert isinstance(opened, Opened), opened
    before = refs(fixture.folder)
    (fixture.folder / "spec.md").write_bytes(b"# changed\n")

    refused = take_draft(opened)

    assert isinstance(refused, Finding) and refused.code == "write.interrupted", refused
    assert refs(fixture.folder) == before


def _stored(store: Store, name: str, record_format: str, kind: str) -> str:
    """A result ref ``name`` naming a blob of ``record_format`` and ``kind``: the fields retention reads."""
    data = json.dumps({"format": record_format, "kind": kind}).encode()
    store.repo.references.create(name, store.repo.create_blob(data))
    return name


def test_a_save_s_and_a_restore_s_result_past_30_days_are_pruned_and_every_other_is_kept(
    tmp_path: Path,
) -> None:
    """A draft prunes the worktree's results whose ``op_id`` is past 30 days and whose retry refuses an expired
    ``op_id``; a decision's, a flow move's or an exploration's is kept, so is a younger one, and so is every result
    rc.8 stored under a folder name."""
    opened, store = _project(tmp_path)
    bucket = results_bucket(opened.project_id, opened.worktree_id)
    old = _now_ms() - RESULT_MAX_AGE_DAYS * _DAY_MS - 60_000
    expired = [
        _stored(store, f"{bucket}{_ulid_at(old)}", "benchhand.save-result/1", "save"),
        _stored(store, f"{bucket}{_ulid_at(old + 1)}", "benchhand.result/1", "restore"),
    ]
    rc8 = f"refs/benchhand/{opened.project_id}/results/main/{_ulid_at(old)}"
    kept = [
        *(
            _stored(store, f"{bucket}{_ulid_at(old)}", "benchhand.result/1", k)
            for k in ("decision", "flow", "exploration")
        ),
        _stored(store, f"{bucket}{new_ulid()}", "benchhand.result/1", "restore"),
        _stored(store, rc8, "benchhand.result/1", "restore"),
    ]

    drafted = _drafted(opened)

    assert drafted.pruned_results == tuple(expired)
    results = f"refs/benchhand/{opened.project_id}/results/"
    assert _in(store, results) == sorted(kept)


def test_no_result_is_pruned_while_an_intent_exists(tmp_path: Path) -> None:
    fixture = two_paths(tmp_path)
    killed_at(fixture, "intent.created")
    site = site_at(fixture.folder)
    bucket = results_bucket(site.project_id, site.state.worktree_id)
    old = _now_ms() - RESULT_MAX_AGE_DAYS * _DAY_MS - 60_000
    name = _stored(site.store, f"{bucket}{_ulid_at(old)}", "benchhand.result/1", "restore")

    with hold_store_lock(site.store.common_dir, site.project_id):
        pruned = prune_results(site.store, site.project_id, site.state.worktree_id)

    assert pruned == ()
    assert site.store.repo.references.get(name) is not None
