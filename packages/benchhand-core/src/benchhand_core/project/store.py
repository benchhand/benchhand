# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The project's place in its git repository (design-v8.7 §§1, 3; bead bhn-yxm1r.6): the repository that holds the
folder, the worktree id and the location ref.

- **The repository.** :func:`find_store` asks ``pygit2.discover_repository`` for the repository that holds the
  folder and opens it. A bare repository, and one libgit2 can't open, such as one with reftable refs
  (``unsupported extension name extensions.refstorage``), give ``git.unsupported_repo``. :func:`create_store` runs
  ``init_repository(folder, initial_head="main")``, so ``main`` stays unborn until the first named save.
- **The worktree id.** ``<gitdir>/benchhand/worktree-id``, where ``<gitdir>`` is the worktree's own git dir:
  ``.git/`` for the main worktree and ``.git/worktrees/<wt>/`` for a linked one. The first open writes a random id
  there, create-only (a synced temporary file, then ``link()``), so two first opens agree on one id.
- **The location ref.** ``<W>/location`` = ``refs/benchhand/<project-id>/wt/<wtid>/location``, in git's common dir
  and never under ``refs/worktree/``, so every worktree's ``git gc`` sees it as a root [E13]. It names a blob, the
  ``store/location`` contract's ``WorktreeLocation``: the project folder's path relative to the worktree root.
  It is created once, create-only, through :func:`~benchhand_core.project.refs.create_ref` and so with B1 and B2;
  only :func:`move_location`, for ``project.open(relocate=true)``, moves it, by matching update. A blob is checked
  against the contract's JSON
  Schema both ways, because the generated model drops the schema's ``not``, which refuses a ``.`` or ``..`` segment.
- **The ``<C>`` resolver.** :func:`project_store_dir` names ``<git-common-dir>/benchhand/<project-id>/``, the
  project's local store, one folder for every worktree [C-07]; :func:`worktree_state` is the ``<W>`` resolver for
  this worktree (``refs.WorktreeState``).
- **Sparse checkout.** libgit2 doesn't apply it, so :func:`sparse_hidden` lists the folder's tracked paths that it
  keeps out of the worktree, which Open refuses as ``git.sparse_checkout`` (design-v8.7 §1, RI-13). A path is
  hidden when its index entry has the skip-worktree bit that ``git sparse-checkout`` sets, so a tracked file the user
  deleted isn't taken for one. pygit2's ``IndexEntry`` doesn't expose the entry's flags, so they are read through
  pygit2's own cffi binding of ``git_index_get_byindex``.
"""

from __future__ import annotations

import contextlib
import json
import os
from dataclasses import dataclass
from pathlib import Path

import pydantic
import pygit2
from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.store.location_schema import WorktreeLocation
from benchhand_contracts.validation import violations
from pygit2.ffi import C, ffi

from benchhand_core.middleware.digest import canonical_json
from benchhand_core.project.refs import REF_ROOT, WorktreeRef, WorktreeState, create_ref, update_ref
from benchhand_core.project.ulid import is_project_id, is_ulid, new_ulid
from benchhand_core.storage.atomic import write_new
from benchhand_core.storage.inside import read_regular

__all__ = [
    "LOCATION_INVALID",
    "UNSUPPORTED_REPO",
    "WORKTREE_ID_INVALID",
    "Store",
    "create_store",
    "create_location",
    "check_location",
    "ensure_worktree_id",
    "find_locations",
    "find_store",
    "location_ref",
    "move_location",
    "new_ulid",
    "project_store_dir",
    "read_location",
    "read_worktree_id",
    "read_worktree_id_in",
    "sparse_hidden",
    "worktree_state",
]

UNSUPPORTED_REPO = "git.unsupported_repo"
LOCATION_INVALID = "project.location_invalid"
WORKTREE_ID_INVALID = "project.worktree_id_invalid"

INITIAL_BRANCH = "main"
WORKTREE_ID_FOLDER = "benchhand"
WORKTREE_ID_NAME = "worktree-id"
_LOCATION_SUFFIX = "location"
_SEED_SUFFIX = ".seed"  # an unfinished init's record, beside the worktree-id file
_ID_CAP = 64  # bytes of a worktree-id file read; an id is 26
_BLOB_CAP = 64 * 1024  # bytes of a location blob read; one holds a path
LOCATION_SCHEMA = "https://benchhand.dev/contracts/store/location.schema.json"
_SKIP_WORKTREE = 1 << 14  # GIT_INDEX_ENTRY_SKIP_WORKTREE, in an index entry's extended flags


@dataclass(frozen=True)
class Store:
    """An open repository that holds a project folder: the worktree's own git dir, git's common dir, which every
    worktree shares, and the worktree root. Each path is resolved."""

    repo: pygit2.Repository
    git_dir: Path
    common_dir: Path
    workdir: Path


def _unsupported(message: str) -> Finding:
    return Finding(code=UNSUPPORTED_REPO, severity=Severity.error, subject="repository", message=message)


def find_store(folder: Path) -> Store | Finding | None:
    """The repository that holds ``folder``, or None when none does. A repository libgit2 can't open, and a bare
    one, give ``git.unsupported_repo``; nothing is written either way."""
    found = pygit2.discover_repository(str(folder))
    if found is None:
        return None
    try:
        repo = pygit2.Repository(found)
    except pygit2.GitError as failed:
        return _unsupported(f"benchhand can't open the git repository that holds this folder: {failed}")
    if repo.is_bare or repo.workdir is None:
        return _unsupported(
            "the git repository that holds this folder is bare, so it has no worktree to open"
        )
    return _store(repo)


def create_store(folder: Path) -> Store:
    """A new repository at ``folder`` whose ``HEAD`` names the unborn ``main``."""
    return _store(pygit2.init_repository(str(folder), initial_head=INITIAL_BRANCH))


def _store(repo: pygit2.Repository) -> Store:
    pygit2.settings.enable_fsync_gitdir(True)  # B1 and B2 rest on libgit2's own fsync (design-v8.7 §3)
    git_dir = Path(os.path.realpath(repo.path))
    return Store(repo, git_dir, _common_dir(git_dir), Path(os.path.realpath(repo.workdir)))


def _common_dir(git_dir: Path) -> Path:
    """Git's common dir: the folder that a linked worktree's ``commondir`` file names, relative to its git dir,
    or the git dir itself for the main worktree."""
    try:
        named = read_regular(git_dir / "commondir", _BLOB_CAP).decode().strip()
    except FileNotFoundError:
        return git_dir
    return Path(os.path.realpath(git_dir / named))


def _id_file(store: Store) -> Path:
    return store.git_dir / WORKTREE_ID_FOLDER / WORKTREE_ID_NAME


def read_worktree_id(store: Store) -> str | Finding | None:
    """This worktree's id, or None before its first open; a file that holds no id gives
    ``project.worktree_id_invalid``."""
    return read_worktree_id_in(store.git_dir)


def read_worktree_id_in(git_dir: Path) -> str | Finding | None:
    """The id of the worktree whose own git dir is ``git_dir``, or None before its first open; a file that holds no
    id gives ``project.worktree_id_invalid``. A file that can't be read raises its ``OSError``."""
    path = git_dir / WORKTREE_ID_FOLDER / WORKTREE_ID_NAME
    try:
        text = read_regular(path, _ID_CAP).decode("ascii", errors="replace").strip()
    except FileNotFoundError:
        return None
    if not is_ulid(text):
        message = "this worktree's id file holds no worktree id; it is benchhand's, and isn't edited by hand"
        return Finding(
            code=WORKTREE_ID_INVALID,
            severity=Severity.error,
            subject="repository",
            host_path=str(path),
            message=message,
        )
    return text


def ensure_worktree_id(store: Store) -> str | Finding:
    """This worktree's id, written create-only on its first open. When another open writes it first, its id is
    the one this returns."""
    existing = read_worktree_id(store)
    if existing is not None:
        return existing
    path = _id_file(store)
    path.parent.mkdir(exist_ok=True)
    try:
        write_new(path, f"{new_ulid()}\n".encode())
    except FileExistsError:
        pass
    written = read_worktree_id(store)
    assert written is not None  # the file exists now, whoever wrote it
    return written


def _seed_marker(store: Store, project_id: str) -> Path:
    return store.git_dir / WORKTREE_ID_FOLDER / f"{project_id}{_SEED_SUFFIX}"


def seed_pending(store: Store, project_id: str) -> bool:
    """Whether an init of ``project_id`` in this worktree began and hasn't yet found or written the project's
    ``flow.toml`` (:func:`mark_seed_pending`). It is kept apart from ``<W>/location``, which any open publishes."""
    return os.path.lexists(_seed_marker(store, project_id))


def mark_seed_pending(store: Store, project_id: str) -> None:
    """Record, create-only, that an init began and ``flow.toml`` isn't settled, before the init writes anything, so a
    kill between its writes leaves the record whatever opens the project next."""
    path = _seed_marker(store, project_id)
    path.parent.mkdir(exist_ok=True)
    with contextlib.suppress(FileExistsError):
        write_new(path, b"")


def clear_seed_pending(store: Store, project_id: str) -> None:
    """Drop the record of :func:`mark_seed_pending`, once the project's ``flow.toml`` is there."""
    _seed_marker(store, project_id).unlink(missing_ok=True)


def location_ref(project_id: str, worktree_id: str) -> WorktreeRef:
    """The name of ``<W>/location`` for this project and worktree, a ref in git's common dir."""
    return WorktreeState(project_id, worktree_id).ref("location")


def worktree_state(store: Store, project_id: str) -> WorktreeState | Finding | None:
    """The ``<W>`` resolver for this worktree: the state refs of ``project_id`` that this worktree's id file names,
    or None before the worktree's first open. A file that holds no id gives ``project.worktree_id_invalid``."""
    worktree_id = read_worktree_id(store)
    if worktree_id is None or isinstance(worktree_id, Finding):
        return worktree_id
    return WorktreeState(project_id, worktree_id)


def project_store_dir(store: Store, project_id: str) -> Path:
    """The ``<C>`` resolver: ``<git-common-dir>/benchhand/<project-id>/``, the project's local store of large files,
    live-job pins and part-cache entries, one folder that every worktree of the repository resolves alike
    (design-v8.7 §1) [C-07]. It names the folder and creates nothing. A project id that the ``config/benchhand``
    contract refuses raises ``ValueError``."""
    if not is_project_id(project_id):
        raise ValueError(
            "a project's local store is keyed by its id, as benchhand.toml's [project] id holds one"
        )
    return store.common_dir / WORKTREE_ID_FOLDER / project_id


def read_location(store: Store, ref: str) -> str | Finding | None:
    """The ``project_path`` that the location ref ``ref`` records, or None when the ref is absent. A ref that
    names no location blob gives ``project.location_invalid``."""
    reference = store.repo.references.get(ref)
    if reference is None:
        return None
    try:
        blob = store.repo[reference.target]
        if not isinstance(blob, pygit2.Blob) or blob.size > _BLOB_CAP:
            raise ValueError("not a location blob")
        recorded = json.loads(blob.data)
        if violations(LOCATION_SCHEMA, recorded):
            raise ValueError("not a location record")
        return WorktreeLocation.model_validate(recorded).project_path
    except (KeyError, ValueError, pydantic.ValidationError):
        message = f"the ref {ref} names no location record of the store/location contract"
        return Finding(code=LOCATION_INVALID, severity=Severity.error, subject="repository", message=message)


def create_location(store: Store, ref: str, project_path: str) -> str | Finding:
    """Create the location ref ``ref`` naming ``project_path``, create-only, and return the path it records: when
    another open created it first, the path that one recorded."""
    data = canonical_json(WorktreeLocation(project_path=project_path).model_dump(mode="json"))
    oid = store.repo.create_blob(data)
    try:
        create_ref(store, ref, oid)
    except pygit2.AlreadyExistsError:
        pass
    recorded = read_location(store, ref)
    assert recorded is not None  # the ref exists now, whoever created it
    return recorded


def move_location(store: Store, ref: str, project_path: str) -> None:
    """Move the location ref ``ref``, which exists, to name ``project_path``, by matching update from the blob it
    names now: a ref that another open moved meanwhile raises ``RefMovedError`` and keeps what it names."""
    reference = store.repo.references.get(ref)
    if reference is None:
        raise ValueError("only a location ref that exists is moved")
    old = reference.target
    assert isinstance(old, pygit2.Oid)  # a location ref names its blob
    data = canonical_json(WorktreeLocation(project_path=project_path).model_dump(mode="json"))
    update_ref(store, ref, old, store.repo.create_blob(data))


def find_locations(store: Store, worktree_id: str, project_path: str) -> list[str]:
    """The id of each project whose location ref of this worktree records ``project_path``, in id order (design-v8.7
    §1, A displaced benchhand.toml [C-14]). More than one is ambiguous: a branch switch can bring another project
    to the same folder, and each open of it records its own ref. A ref that names no location record names no
    folder."""
    suffix = f"/wt/{worktree_id}/{_LOCATION_SUFFIX}"
    found: list[str] = []
    for name in store.repo.references:
        if not (name.startswith(REF_ROOT) and name.endswith(suffix)):
            continue
        project_id = name[len(REF_ROOT) : -len(suffix)]
        if is_project_id(project_id) and read_location(store, name) == project_path:
            found.append(project_id)
    return sorted(found)


def check_location(project_path: str) -> Finding | None:
    """``project.location_invalid`` when the ``store/location`` contract can't record ``project_path``, so an open
    refuses it before it writes anything; None when it can."""
    if violations(LOCATION_SCHEMA, {"project_path": project_path}):
        message = "this folder's path in its worktree can't be recorded as a project location"
        return Finding(code=LOCATION_INVALID, severity=Severity.error, subject="repository", message=message)
    return None


def sparse_hidden(store: Store, project_path: str) -> list[str]:
    """The tracked paths of the folder ``project_path`` that sparse checkout keeps out of this worktree, in index
    order; empty when ``core.sparseCheckout`` is off (design-v8.7 §1). libgit2 doesn't apply sparse checkout, so a
    path is hidden when its index entry has the skip-worktree bit and nothing is at its place in the worktree; a
    tracked file deleted from the worktree has no such bit. In a sparse index, a folder outside the checkout is one
    entry, ending in ``/``, that can hold the project folder itself. The config and the index are read from disk at
    each call, through a repository opened for it."""
    fresh = pygit2.Repository(str(store.git_dir))  # the config and the index on disk now, never a cached read
    config = fresh.config
    if "core.sparseCheckout" not in config or not config.get_bool("core.sparseCheckout"):
        return []
    prefix = "" if project_path == "." else f"{project_path}/"
    return [
        path
        for path in _skipped(fresh.index)
        if (path.startswith(prefix) or (path.endswith("/") and prefix.startswith(path)))
        and not os.path.lexists(store.workdir / path)
    ]


def _skipped(index: pygit2.Index) -> list[str]:
    """The path of each entry of ``index`` that has the skip-worktree bit, in index order."""
    handle = index._index  # noqa: SLF001 - pygit2 exposes no entry flags; its own binding reads them
    skipped: list[str] = []
    for position in range(C.git_index_entrycount(handle)):
        entry = C.git_index_get_byindex(handle, position)
        if entry.flags_extended & _SKIP_WORKTREE:
            skipped.append(os.fsdecode(ffi.string(entry.path)))
    return skipped
