# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Per-worktree state under git's own maintenance, and the sweep of gone worktrees (design-v8.7 §§3, 9; bead
bhn-gp6tx.1) [E13]: WB26 of the appendix, the unreadable root, the ``refs/worktree/`` control (E14), and the
``<C>`` resolver [C-07]."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

import benchhand_contracts
import pygit2
import pytest
from benchhand_contracts import Finding
from benchhand_core.project.pending_save import SAVE_FILE
from benchhand_core.project.plan_records import INTENT_FILE
from benchhand_core.project.refs import WORKTREE_REF_KINDS, WorktreeState, create_ref
from benchhand_core.project.store import (
    Store,
    create_location,
    ensure_worktree_id,
    find_store,
    new_ulid,
    project_store_dir,
    worktree_state,
)
from benchhand_core.project.sweep import Swept, sweep_gone_worktrees
from benchhand_core.storage.lock import hold_store_lock
from git_support import git, plain_git, repository

pytestmark = pytest.mark.usefixtures(plain_git.__name__)

_SIGNATURE = pygit2.Signature("Test", "test@example.invalid", 1767225600, 0)
_MONTH = 30 * 24 * 3600
# From each worktree in turn (WB26): git's collectors, its maintenance tasks, and a full repack.
_MAINTENANCE = (
    ("gc", "--quiet"),
    ("gc", "--quiet", "--prune=now"),
    ("worktree", "prune"),
    ("maintenance", "run"),
    ("maintenance", "run", "--task=gc"),
    ("maintenance", "run", "--task=loose-objects"),
    ("maintenance", "run", "--task=incremental-repack"),
    ("maintenance", "run", "--task=pack-refs"),
    ("prune", "--expire=now"),
    ("repack", "-a", "-d", "-q"),
)


@dataclass
class _Worktree:
    """One worktree of the test repository: its folder, its store, its id, and what its resolver wrote."""

    folder: Path
    store: Store
    worktree_id: str
    written: dict[str, pygit2.Oid] = field(default_factory=dict)
    objects: list[pygit2.Oid] = field(default_factory=list)


def _open(folder: Path) -> _Worktree:
    store = find_store(folder)
    assert isinstance(store, Store)
    worktree_id = ensure_worktree_id(store)
    assert isinstance(worktree_id, str)
    return _Worktree(folder, store, worktree_id)


def _linked(main: Path, folder: Path) -> _Worktree:
    git(main, "worktree", "add", "-q", "--detach", str(folder))
    return _open(folder)


def _commit(worktree: _Worktree, label: str, parents: list[pygit2.Oid]) -> pygit2.Oid:
    """A commit whose tree holds one blob of its own, so it names objects no other ref names."""
    repo = worktree.store.repo
    blob = repo.create_blob(f"{worktree.worktree_id} {label}\n".encode())
    builder = repo.TreeBuilder()
    builder.insert("record.json", blob, pygit2.enums.FileMode.BLOB)
    tree = builder.write()
    commit = repo.create_commit(None, _SIGNATURE, _SIGNATURE, label, tree, parents)
    worktree.objects += [blob, tree, commit]
    return commit


def _write_state(worktree: _Worktree, project_id: str) -> None:
    """Through the resolver, ``<W>/location``, ``<W>/head``, ``<W>/intent`` with parents D and T, and
    ``<W>/pending-save``."""
    state = worktree_state(worktree.store, project_id)
    assert isinstance(state, WorktreeState)
    create_location(worktree.store, state.ref("location"), f"hw/{worktree.worktree_id.lower()}")
    location = worktree.store.repo.references[state.ref("location")].target
    assert isinstance(location, pygit2.Oid)
    draft, other = _commit(worktree, "D", []), _commit(worktree, "T", [])
    targets = {
        "location": location,
        "head": _commit(worktree, "head", []),
        "intent": _commit(worktree, "intent", [draft, other]),
        "pending-save": _commit(worktree, "pending-save", []),
    }
    for kind in ("head", "intent", "pending-save"):
        create_ref(worktree.store, state.ref(kind), targets[kind])
    worktree.written = targets
    worktree.objects.append(location)


def _resolved(worktree: _Worktree, project_id: str) -> dict[str, pygit2.Oid]:
    """What this worktree's resolver finds: each of its state refs that exists, with its target."""
    store = find_store(worktree.folder)
    assert isinstance(store, Store)
    state = worktree_state(store, project_id)
    assert isinstance(state, WorktreeState)
    found: dict[str, pygit2.Oid] = {}
    for kind in WORKTREE_REF_KINDS:
        reference = store.repo.references.get(state.ref(kind))
        if reference is not None:
            assert isinstance(reference.target, pygit2.Oid)
            found[kind] = reference.target
    return found


def _backdate_loose_objects(common_dir: Path) -> None:
    month_ago = time.time() - _MONTH
    for folder in (common_dir / "objects").iterdir():
        if len(folder.name) == 2 and folder.is_dir():
            for loose in folder.iterdir():
                os.utime(loose, (month_ago, month_ago))


def _all_present(folder: Path, objects: list[pygit2.Oid]) -> bool:
    for oid in objects:
        if subprocess.run(["git", "-C", str(folder), "cat-file", "-e", str(oid)], check=False).returncode:
            return False
    return True


def _state_refs(folder: Path, project_id: str) -> list[str]:
    return git(folder, "for-each-ref", "--format=%(refname)", f"refs/benchhand/{project_id}/wt/").splitlines()


def _sweep(worktree: _Worktree, project_id: str) -> Swept | Finding:
    with hold_store_lock(worktree.store.common_dir, project_id):
        return sweep_gone_worktrees(worktree.store, project_id)


def test_wb26_worktree_state_survives_git_maintenance_from_every_worktree_and_the_sweep_clears_only_gone_ones(
    tmp_path: Path,
) -> None:
    """PR-justified: E13, the per-worktree state layout that every save, restore and open of M2 relies on; a
    layout that git prunes loses a pending save in a linked worktree, so it must not merge."""
    project_id = new_ulid()
    main = _open(repository(tmp_path / "main"))
    a, b, e = (_linked(main.folder, tmp_path / name) for name in ("a", "b", "e"))
    worktrees = [main, a, b, e]
    for worktree in worktrees:
        _write_state(worktree, project_id)
    _backdate_loose_objects(main.store.common_dir)

    for worktree in worktrees:
        for command in _MAINTENANCE:
            git(worktree.folder, *command)  # each exits 0, or this raises

    every_object = [oid for worktree in worktrees for oid in worktree.objects]
    assert _all_present(main.folder, every_object)
    git(main.folder, "fsck", "--full")
    for worktree in worktrees:
        assert _resolved(worktree, project_id) == worktree.written

    head_lock = b.store.git_dir / "HEAD.lock"
    head_lock.write_text(f"benchhand {project_id} {new_ulid()}\n")
    (main.store.common_dir / "info").mkdir(exist_ok=True)
    (main.store.common_dir / "info" / "exclude").write_text(".benchhand/\n")
    slot = b.folder / ".benchhand" / "recovered" / "01KD-slot"
    slot.mkdir(parents=True)
    (slot / "part.toml").write_text("displaced\n")
    git(main.folder, "worktree", "remove", str(b.folder))
    shutil.rmtree(e.folder)
    git(main.folder, "gc", "--quiet", "--prune=now")
    git(main.folder, "worktree", "prune")
    for worktree in (main, a):
        git(worktree.folder, "gc", "--quiet", "--prune=now")
    assert _all_present(main.folder, b.objects + e.objects)

    again = _linked(main.folder, b.folder)
    swept = _sweep(main, project_id)

    assert isinstance(swept, Swept)
    assert [entry.worktree_id for entry in swept.cleared] == sorted([b.worktree_id, e.worktree_id])
    for entry in swept.cleared:
        state = WorktreeState(project_id, entry.worktree_id)
        assert entry.refs == tuple(sorted(state.ref(kind) for kind in WORKTREE_REF_KINDS))
    assert [finding.code for finding in swept.findings] == ["worktree.gone_cleared"] * 2
    assert sorted(_state_refs(main.folder, project_id)) == sorted(
        WorktreeState(project_id, worktree.worktree_id).ref(kind)
        for worktree in (main, a)
        for kind in WORKTREE_REF_KINDS
    )
    for worktree in (main, a, again):
        git(worktree.folder, "gc", "--quiet")
    for worktree in (main, a):
        assert _resolved(worktree, project_id) == worktree.written
        assert _all_present(worktree.folder, worktree.objects)
    assert again.worktree_id != b.worktree_id
    assert _resolved(again, project_id) == {}


@pytest.mark.parametrize("made", ["no-permission", "not-a-file", "no-id"])
def test_a_live_worktree_s_unreadable_id_file_stops_the_sweep_with_root_unreadable_and_deletes_nothing(
    tmp_path: Path, made: str
) -> None:
    if made == "no-permission" and os.geteuid() == 0:
        pytest.skip("root reads a file whatever its mode")
    project_id = new_ulid()
    main = _open(repository(tmp_path / "main"))
    a, e = _linked(main.folder, tmp_path / "a"), _linked(main.folder, tmp_path / "e")
    for worktree in (main, a, e):
        _write_state(worktree, project_id)
    git(main.folder, "worktree", "remove", str(e.folder))  # e's state is gone, and would be cleared
    before = _state_refs(main.folder, project_id)
    id_file = a.store.git_dir / "benchhand" / "worktree-id"
    if made == "no-permission":
        id_file.chmod(0)
    elif made == "not-a-file":
        id_file.unlink()
        id_file.mkdir()
    else:
        id_file.write_text("not an id\n")

    try:
        refused = _sweep(main, project_id)
    finally:
        if made == "no-permission":
            id_file.chmod(0o644)

    assert isinstance(refused, Finding)
    assert refused.code == "gc.root_unreadable"
    assert refused.host_path == str(a.store.git_dir)
    assert _state_refs(main.folder, project_id) == before


@pytest.mark.parametrize("whose", ["live", "gone"])
def test_a_state_ref_naming_a_missing_object_stops_the_sweep_before_a_separate_gone_worktree_is_cleared(
    tmp_path: Path, whose: str
) -> None:
    """The sweep reads every <W> ref of the project before its first delete, a live worktree's too, so a ref whose
    object was lost stops it with root_unreadable and the state of the other gone worktree stays."""
    project_id = new_ulid()
    main = _open(repository(tmp_path / "main"))
    a, e = _linked(main.folder, tmp_path / "a"), _linked(main.folder, tmp_path / "e")
    for worktree in (main, a, e):
        _write_state(worktree, project_id)
    git(main.folder, "worktree", "remove", str(e.folder))  # e's state is gone, and would be cleared
    if whose == "gone":
        git(main.folder, "worktree", "remove", str(a.folder))
    lost = str(a.written["head"])
    (main.store.common_dir / "objects" / lost[:2] / lost[2:]).unlink()
    before = _state_refs(main.folder, project_id)

    refused = _sweep(_open(main.folder), project_id)

    assert isinstance(refused, Finding)
    assert refused.code == "gc.root_unreadable"
    assert str(WorktreeState(project_id, a.worktree_id).ref("head")) in refused.message
    assert _state_refs(main.folder, project_id) == before
    assert {WorktreeState(project_id, e.worktree_id).ref(kind) for kind in WORKTREE_REF_KINDS} <= set(before)


def test_a_sweep_with_every_worktree_live_clears_nothing(tmp_path: Path) -> None:
    """A worktree whose folder was deleted by hand stays live until ``git worktree prune``, and so does one that
    has no id yet."""
    project_id = new_ulid()
    main = _open(repository(tmp_path / "main"))
    a = _linked(main.folder, tmp_path / "a")
    for worktree in (main, a):
        _write_state(worktree, project_id)
    git(main.folder, "worktree", "add", "-q", "--detach", str(tmp_path / "unopened"))
    shutil.rmtree(a.folder)
    before = _state_refs(main.folder, project_id)

    assert _sweep(main, project_id) == Swept(())
    assert _state_refs(main.folder, project_id) == before


def test_the_e14_control_a_linked_worktree_s_refs_worktree_state_is_pruned_by_the_main_worktree_s_gc(
    tmp_path: Path,
) -> None:
    """The layout v8 had and v8.1 left: a ref under ``refs/worktree/`` is no root for another worktree's gc."""
    main = _open(repository(tmp_path / "main"))
    a = _linked(main.folder, tmp_path / "a")
    blob = a.store.repo.create_blob(b"state only a names\n")
    git(a.folder, "update-ref", "refs/worktree/benchhand/intent", str(blob))
    _backdate_loose_objects(main.store.common_dir)

    git(main.folder, "gc", "--quiet", "--prune=now")

    assert not _all_present(a.folder, [blob])


def test_the_main_worktree_and_two_linked_worktrees_resolve_c_to_one_folder_in_the_common_dir(
    tmp_path: Path,
) -> None:
    project_id = new_ulid()
    main = _open(repository(tmp_path / "main"))
    linked = [_linked(main.folder, tmp_path / name) for name in ("a", "b")]

    resolved = {project_store_dir(worktree.store, project_id) for worktree in (main, *linked)}

    assert resolved == {(tmp_path / "main" / ".git" / "benchhand" / project_id).resolve()}


def _example(name: str) -> dict[str, object]:
    path = Path(benchhand_contracts.__file__).parent / "examples" / "store" / f"{name}.examples.json"
    return json.loads(path.read_text(encoding="utf-8"))["cases"][0]["valid"][0]


def _record(
    worktree: _Worktree, file: str, record: dict[str, object], parents: list[pygit2.Oid]
) -> pygit2.Oid:
    repo = worktree.store.repo
    builder = repo.TreeBuilder()
    builder.insert(file, repo.create_blob(json.dumps(record).encode()), pygit2.enums.FileMode.BLOB)
    return repo.create_commit(None, _SIGNATURE, _SIGNATURE, file, builder.write(), parents)


@pytest.mark.parametrize("published", [True, False], ids=["tag-published", "tag-not-published"])
def test_a_cleared_worktree_names_the_version_its_pending_save_published_and_its_intent_s_from_draft(
    tmp_path: Path, published: bool
) -> None:
    """GR r1 P2 #5, §9: ``worktree.gone_cleared`` names, with the refs, the version tag a gone worktree's pending
    save published, or that it published nothing, and the draft its intent started from."""
    project_id = new_ulid()
    main = _open(repository(tmp_path / "main"))
    gone = _linked(main.folder, tmp_path / "gone")
    state = worktree_state(gone.store, project_id)
    assert isinstance(state, WorktreeState)
    draft, target = _commit(gone, "D", []), _commit(gone, "T", [])
    tag_object = _commit(gone, "the tag's object", [])
    save = {**_example("pending-save"), "tag": "lamp-v0.1.0", "tag_object": str(tag_object)}
    intent = {**_example("intent"), "from": str(draft), "to": str(target)}
    create_ref(gone.store, state.ref("pending-save"), _record(gone, SAVE_FILE, save, []))
    create_ref(gone.store, state.ref("intent"), _record(gone, INTENT_FILE, intent, [draft, target]))
    if published:
        git(main.folder, "update-ref", "refs/tags/lamp-v0.1.0", str(tag_object))
    git(main.folder, "worktree", "remove", "--force", str(gone.folder))

    swept = _sweep(main, project_id)

    assert isinstance(swept, Swept), swept
    (entry,) = swept.cleared
    assert (entry.save_tag, entry.save_published, entry.intent_from, entry.unread) == (
        "lamp-v0.1.0",
        published,
        str(draft),
        (),
    )
    (finding,) = swept.findings
    said = "published lamp-v0.1.0" if published else "of lamp-v0.1.0 had published nothing"
    assert said in finding.message and f"the draft {draft}" in finding.message
