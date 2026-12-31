# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The version store's ref writes, its durability barriers and its tag objects (design-v8.7 §3; bead bhn-gp6tx.1).

- **The ``<W>`` resolver.** ``<W>`` = ``refs/benchhand/<project-id>/wt/<wtid>``, one worktree's state, in git's common
  dir so that every worktree's ``git gc`` sees it as a root [E13]. :class:`WorktreeState` is the only maker of a
  ``<W>`` ref name, a :class:`WorktreeRef`, and the ref helpers below refuse a ``<W>`` name made any other way, so
  every write of worktree state goes through the resolver.
- **Create-only, matching update and matching delete.** :func:`create_ref` creates a ref that isn't there; one that is
  raises pygit2's ``AlreadyExistsError``. :func:`update_ref` and :func:`delete_ref` act only while the ref still names
  the target the caller read, and raise :class:`RefMovedError` when anything moved it: the helper compares it, and
  libgit2 compares it again under the ref's lock ("old reference value does not match"), so an ordinary
  ``git commit`` or ``git update-ref`` between the caller's read and the write keeps its commit.
- **B1, objects** (:func:`sync_objects`): libgit2's own fsync is on (``Store``'s opening turns it on), and before a
  ref names a step's objects, benchhand syncs each of their loose-object folders and ``objects/``. On macOS each sync
  is an ``F_FULLFSYNC`` (``storage/atomic.py``), which flushes the drive's cache that libgit2's plain ``fsync``
  leaves.
- **B2, refs**, before the helper returns: for a create or a move, the loose ref file, its folder and each folder
  libgit2 made for it, up to the first one that was there; for a delete, the folder that held the loose file (or
  the nearest one left, when libgit2 removed empty ones), then ``packed-refs`` and the common dir, because libgit2
  rewrites ``packed-refs`` when the ref was packed. A failed sync raises :class:`RefSyncError`, whose ``published``
  says whether the ref is a user-visible commit point that is already in place. :func:`sync_ref` runs B2 again on
  a ref in place, for a recovery that finds a ref a dead or failed run wrote and must not take it as durable
  unsynced; it opens each folder and file from the resolved common dir with no link followed.
- **Tag objects** (:func:`write_tag`): the annotated tag object is written to the object database, with no ref, so
  a create of ``refs/tags/<name>`` after B1 publishes it. A tag object past the cap its reader reads, its tagger
  line included, is never written, so a save refuses a tag its reader would ignore.
- **libgit2's own failures.** pygit2 raises a write libgit2 fails in the OS, such as a folder or lock file it can't
  make or a full disk, as an ``OSError`` with no errno, and any other generic failure, such as a ``packed-refs`` it
  can't parse when a ref's delete rewrites it, as ``GitError``. Each native write here, and each one a caller runs in
  :func:`native_write`, raises that ``GitError`` as :class:`GitWriteError`, an ``OSError``, so a caller that maps a
  failed write to its outcome maps both. A refusal libgit2 types, such as a ref that is there
  (``AlreadyExistsError``) or one that moved (:class:`RefMovedError`), keeps its own type.

The helpers write refs in git's common dir only: ``refs/heads``, ``refs/tags`` and ``refs/benchhand``. A per-worktree
ref (``refs/worktree/``, ``refs/bisect/``, ``refs/rewritten/``) and a pseudo-ref such as ``HEAD`` are refused."""

from __future__ import annotations

import contextlib
import errno
import os
import re
import stat
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, NoReturn

import pygit2
from pygit2.enums import ObjectType

from benchhand_core.project.faults import fault_point
from benchhand_core.project.ulid import is_project_id, is_ulid
from benchhand_core.storage.atomic import sync_fd, sync_file, sync_folder
from benchhand_core.storage.inside import open_folder_below

if TYPE_CHECKING:
    from benchhand_core.project.store import Store

__all__ = [
    "REF_ROOT",
    "TAG_MESSAGE_CAP",
    "TAG_OBJECT_CAP",
    "RELEASE_TAG_MESSAGE_CAP",
    "WORKTREE_REF_KINDS",
    "GitWriteError",
    "RefMovedError",
    "RefSyncError",
    "TagTooLarge",
    "WorktreeRef",
    "WorktreeState",
    "create_ref",
    "delete_ref",
    "native_write",
    "sync_deleted",
    "sync_objects",
    "sync_ref",
    "tombstone_ref",
    "tombstone_refs",
    "update_ref",
    "write_release_tag",
    "write_tag",
]

REF_ROOT = "refs/benchhand/"
WORKTREE_REF_KINDS = ("location", "head", "intent", "pending-save")
"""The refs of one worktree's state (design-v8.7 §3): its project's folder, its last target, a running write plan
and a running named save."""

_WORKTREE_NAME = re.compile(r"^refs/benchhand/[^/]+/wt/")
_PER_WORKTREE = ("refs/worktree/", "refs/bisect/", "refs/rewritten/")
_MOVED = "old reference value does not match"  # libgit2's refusal of a ref that moved since it was read
_PACKED_REFS = "packed-refs"
# The common dir is opened as it is resolved, since a linked worktree's may be anywhere; a ref file below it never
# through a link, and non-blocking, so a FIFO at its name can't hang the barrier.
_COMMON_DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC
_REF_FILE = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC
TAG_MESSAGE_CAP = 64 * 1024
"""Bytes of a tag object's message read, and written; a version tag's message holds four short fields."""
TAG_OBJECT_CAP = TAG_MESSAGE_CAP + 4 * 1024
"""Bytes of a whole tag object read, and written: its message and its own lines (object, type, tag, tagger)."""
RELEASE_TAG_MESSAGE_CAP = 64 * 1024 * 1024
"""Bytes of a release tag object's message read, and written: it holds the approval with every payload entry and
waiver (design-v8.7 §5 Release, step 4; bead bhn-hdcaj.6)."""


class WorktreeRef(str):
    """The name of a ``<W>`` ref, as :meth:`WorktreeState.ref` makes it; the ref helpers take a ``<W>`` name only
    in this type."""

    __slots__ = ()


@dataclass(frozen=True)
class WorktreeState:
    """The ``<W>`` resolver: the state refs of the worktree ``worktree_id`` in the project ``project_id``. The
    project id is one the ``config/benchhand`` contract takes, and the worktree id a ULID as benchhand writes one;
    anything else raises ``ValueError``, so no name of another worktree's state can be made from them."""

    project_id: str
    worktree_id: str

    def __post_init__(self) -> None:
        if not (is_project_id(self.project_id) and is_ulid(self.worktree_id)):
            raise ValueError("a worktree's state is keyed by a project id and a worktree id, a ULID")

    @property
    def prefix(self) -> str:
        """``<W>/``: the folder of refs that holds this worktree's state."""
        return f"{worktree_states(self.project_id)}{self.worktree_id}/"

    def ref(self, kind: str) -> WorktreeRef:
        """The name of the ``<W>/<kind>`` ref; ``kind`` is one of :data:`WORKTREE_REF_KINDS`."""
        if kind not in WORKTREE_REF_KINDS:
            raise ValueError(f"{kind!r} names no ref of a worktree's state")
        return WorktreeRef(f"{self.prefix}{kind}")

    @classmethod
    def of(cls, name: str, project_id: str) -> tuple[WorktreeState, str] | None:
        """The worktree state and the kind that the ref ``name`` of the project ``project_id`` names, or None when
        ``name`` is no ``<W>`` ref of that project."""
        prefix = worktree_states(project_id)
        if not name.startswith(prefix):
            return None
        worktree_id, _, kind = name[len(prefix) :].partition("/")
        if not is_ulid(worktree_id) or kind not in WORKTREE_REF_KINDS:
            return None
        return cls(project_id, worktree_id), kind


def worktree_states(project_id: str) -> str:
    """The folder of refs that holds every worktree's state of the project ``project_id``: ``<P>/wt/``."""
    return f"{REF_ROOT}{project_id}/wt/"


def tombstone_refs(project_id: str) -> str:
    """``<P>/deleted/``: the folder of refs that holds the project's tombstones (design-v8.7 §3)."""
    return f"{REF_ROOT}{project_id}/deleted/"


def tombstone_ref(project_id: str, tag_object: pygit2.Oid | str) -> str:
    """``<P>/deleted/<tag-object-oid>``: the tombstone of the version whose tag named ``tag_object``."""
    return f"{tombstone_refs(project_id)}{tag_object}"


class RefMovedError(Exception):
    """A matching update or delete was refused: the ref no longer names the target the caller read. Nothing was
    written."""

    def __init__(self, ref: str, expected: pygit2.Oid, found: object) -> None:
        super().__init__(f"the ref {ref} moved: it was {expected}, and it is {found or 'gone'}")
        self.ref = ref
        self.expected = expected
        self.found = found


class RefSyncError(OSError):
    """B2 failed after the ref ``ref`` was written. ``published`` is true when that ref is the user-visible commit
    point, so the change is in place though it may not be on disk (design-v8.7 §3, What ``published`` means)."""

    def __init__(self, ref: str, published: bool, error: OSError) -> None:
        super().__init__(error.errno, f"the sync after the write of {ref} failed: {error.strerror or error}")
        self.ref = ref
        self.published = published


class GitWriteError(OSError):
    """libgit2 failed the write of ``what`` with a generic error that isn't the OS's, which pygit2 raises as
    ``GitError``, such as a ``packed-refs`` it can't parse. Raised as an ``OSError`` with no errno, as pygit2 raises
    the OS's own, so a write's caller maps it as it maps any other failed write."""

    def __init__(self, what: str, failed: pygit2.GitError) -> None:
        super().__init__(f"git couldn't write {what}: {failed}")
        self.what = what


def _raise_native(what: str, failed: pygit2.GitError) -> NoReturn:
    """Raise ``failed`` as a :class:`GitWriteError` when it is libgit2's generic error, else as it is: a refusal
    libgit2 types, such as ``AlreadyExistsError``, keeps its type and its outcome."""
    if type(failed) is pygit2.GitError:
        raise GitWriteError(what, failed) from failed
    raise failed


@contextlib.contextmanager
def native_write(what: str) -> Iterator[None]:
    """Run the block's libgit2 write of ``what``, such as ``Repository.create_blob``, raising its generic failure as
    a :class:`GitWriteError`."""
    try:
        yield
    except pygit2.GitError as failed:
        _raise_native(what, failed)


def sync_objects(store: Store, oids: Iterable[pygit2.Oid]) -> None:
    """B1: sync the loose-object folder of each of ``oids`` that is a loose object, then ``objects/``, so a ref
    written next never names an object that isn't on disk."""
    objects = store.common_dir / "objects"
    folders = {objects / str(oid)[:2] for oid in oids if (objects / str(oid)[:2] / str(oid)[2:]).is_file()}
    for folder in sorted(folders):
        sync_folder(folder)
    sync_folder(objects)


def create_ref(
    store: Store,
    name: str,
    target: pygit2.Oid,
    *,
    written: Iterable[pygit2.Oid] = (),
    publishes: bool = False,
) -> None:
    """Create the ref ``name`` naming ``target``, create-only: B1 over ``target`` and the other objects ``written``
    in this step, the create, then B2. A ref that is there raises ``pygit2.AlreadyExistsError`` and is left as it
    was. ``publishes`` marks the ref as the user-visible commit point, for :class:`RefSyncError`."""
    path = _loose_path(name)
    sync_objects(store, [target, *written])
    folders = _folders_to_sync(store.common_dir, path)
    with native_write(name):
        store.repo.references.create(name, target, force=False)
    fault_point("ref.created")  # the ref is in place and B2 hasn't run: a kill test's point
    _sync_written(store, name, path, folders, published=publishes)


def update_ref(
    store: Store,
    name: str,
    old: pygit2.Oid,
    new: pygit2.Oid,
    *,
    written: Iterable[pygit2.Oid] = (),
) -> None:
    """Move the ref ``name`` from ``old`` to ``new`` by matching update: B1, the move, then B2. A ref that is gone
    or names anything but ``old`` raises :class:`RefMovedError`, and the ref keeps what it names."""
    path = _loose_path(name)
    reference = _matching(store, name, old)
    sync_objects(store, [new, *written])
    folders = _folders_to_sync(store.common_dir, path)
    try:
        reference.set_target(new)
    except pygit2.GitError as refused:
        if _MOVED in str(refused):
            raise RefMovedError(name, old, _target(store, name)) from refused
        _raise_native(name, refused)
    _sync_written(store, name, path, folders, published=False)


def delete_ref(store: Store, name: str, old: pygit2.Oid) -> None:
    """Delete the ref ``name`` by matching delete, then B2. A ref that is gone or names anything but ``old`` raises
    :class:`RefMovedError`, and the ref keeps what it names."""
    _loose_path(name)  # a name the helpers don't write raises before anything is deleted
    reference = _matching(store, name, old)
    try:
        reference.delete()
    except pygit2.GitError as refused:
        if _MOVED in str(refused):
            raise RefMovedError(name, old, _target(store, name)) from refused
        _raise_native(name, refused)
    sync_deleted(store, name)


def sync_deleted(store: Store, name: str) -> None:
    """B2 of a delete of the ref ``name``: the folder that held its loose file (or the nearest one left), then
    ``packed-refs`` and the common dir. :func:`delete_ref` runs it, and a recovery runs it again for a ref it finds
    gone, since the run that deleted it may have died, or failed, before this barrier. A failed sync raises
    :class:`RefSyncError`."""
    path = _loose_path(name)
    try:
        sync_folder(_nearest_folder(store.common_dir, path.parent))
        packed = store.common_dir / _PACKED_REFS
        if packed.is_file():
            sync_file(packed)
            sync_folder(store.common_dir)
    except OSError as failed:
        raise RefSyncError(name, False, failed) from failed


def sync_ref(store: Store, name: str, *, published: bool = False) -> None:
    """B2 again for the ref ``name`` that is in place: its loose file and each folder from the common dir down to its
    own, or, for a packed ref, ``packed-refs`` and the common dir. A recovery runs it before it takes a ref it finds in
    place as done, since the run that wrote the ref may have died, or failed, before its own B2. Each is opened from
    the resolved common dir with no link followed, so a link below it fails the barrier rather than syncing a file
    elsewhere. A failed sync, or a link, raises :class:`RefSyncError`."""
    path = _loose_path(name)
    try:
        if not _synced_loose(store.common_dir, path):
            _synced_packed(store.common_dir)
    except OSError as failed:
        raise RefSyncError(name, published, failed) from failed


def _synced_loose(common_dir: Path, path: Path) -> bool:
    """Sync the loose ref file ``path`` and each folder from ``common_dir`` down to its own, in one walk; False when
    no loose file is there, its folder included."""
    folder = open_folder_below(common_dir, path.parent.parts, sync_above=True)
    if folder is None:
        return False
    try:
        if not _synced_entry(folder, path.name, common_dir / path):
            return False
        sync_fd(folder)
    finally:
        os.close(folder)
    return True


def _synced_packed(common_dir: Path) -> None:
    """Sync ``packed-refs`` and ``common_dir``; ``FileNotFoundError`` when there is no ``packed-refs``."""
    common = os.open(common_dir, _COMMON_DIR)
    try:
        packed = common_dir / _PACKED_REFS
        if not _synced_entry(common, _PACKED_REFS, packed):
            raise FileNotFoundError(errno.ENOENT, "no loose file nor packed-refs holds the ref", str(packed))
        sync_fd(common)
    finally:
        os.close(common)


def _synced_entry(folder_fd: int, name: str, path: Path) -> bool:
    """Sync the regular file ``name`` in the open folder ``folder_fd``, the file ``path``, opened with no link
    followed: a link is an ``OSError`` (ELOOP), and False when ``name`` is missing or isn't a regular file."""
    try:
        fd = os.open(name, _REF_FILE, dir_fd=folder_fd)
    except FileNotFoundError:
        return False
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return False
        _sync_ref_file(fd, path)
    finally:
        os.close(fd)
    return True


def _sync_ref_file(fd: int, path: Path) -> None:
    """Sync the open ref file ``fd``, at ``path``: the one place a test fails a found ref's B2."""
    sync_fd(fd)


def write_tag(
    store: Store, *, name: str, target: pygit2.Oid, tagger: pygit2.Signature, message: str
) -> pygit2.Oid:
    """Write the annotated tag object ``name`` for the object ``target`` to the object database and return its id.
    No ref names it: :func:`create_ref` of ``refs/tags/<name>``, after B1, publishes it. A name git refuses, and a
    tagger whose name or email holds ``<``, ``>`` or a line break, raise ``ValueError``; a whole tag object past
    :data:`TAG_OBJECT_CAP`, its tagger line included, or a message past :data:`TAG_MESSAGE_CAP`, raises
    :class:`TagTooLarge`, and nothing is written."""
    return _write_tag(store, (name, target), tagger, message, TAG_MESSAGE_CAP)


def write_release_tag(
    store: Store, *, name: str, target: pygit2.Oid, tagger: pygit2.Signature, message: str
) -> pygit2.Oid:
    """:func:`write_tag` of a release tag object, whose message may hold up to :data:`RELEASE_TAG_MESSAGE_CAP`,
    because it carries the approval with every payload entry and waiver (design-v8.7 §5 Release, step 4)."""
    return _write_tag(store, (name, target), tagger, message, RELEASE_TAG_MESSAGE_CAP)


def _write_tag(
    store: Store, of: tuple[str, pygit2.Oid], tagger: pygit2.Signature, message: str, message_cap: int
) -> pygit2.Oid:
    name, target = of
    if not pygit2.reference_is_valid_name(f"refs/tags/{name}"):
        raise ValueError(f"{name!r} is no valid tag name")
    kind = store.repo[target].type_str
    body = message if message.endswith("\n") else f"{message}\n"
    data = f"object {target}\ntype {kind}\ntag {name}\ntagger {_signature_line(tagger)}\n\n{body}".encode()
    if len(body.encode()) > message_cap:
        raise TagTooLarge("tag message", len(body.encode()), message_cap)
    object_cap = message_cap + (TAG_OBJECT_CAP - TAG_MESSAGE_CAP)
    if len(data) > object_cap:
        raise TagTooLarge("tag object", len(data), object_cap)
    with native_write(f"the tag object {name}"):
        return store.repo.odb.write(ObjectType.TAG, data)


class TagTooLarge(ValueError):
    """A tag object :func:`write_tag` would write is past the cap its reader reads: nothing was written."""

    def __init__(self, what: str, size: int, cap: int) -> None:
        super().__init__(f"the {what} would be {size:,} bytes, past the {cap:,} its reader reads")
        self.what = what
        self.size = size
        self.cap = cap


def _signature_line(signature: pygit2.Signature) -> str:
    if any(mark in part for part in (signature.name, signature.email) for mark in "<>\n"):
        raise ValueError("a tagger's name and email hold no <, > or line break")
    sign = "-" if signature.offset < 0 else "+"
    hours, minutes = divmod(abs(signature.offset), 60)
    return f"{signature.name} <{signature.email}> {signature.time} {sign}{hours:02d}{minutes:02d}"


def _loose_path(name: str) -> Path:
    """Where the loose file of the common ref ``name`` lives, relative to the common dir; a name the helpers don't
    write raises ``ValueError``."""
    if _WORKTREE_NAME.match(name) and not isinstance(name, WorktreeRef):
        raise ValueError(f"{name} is a worktree's state, and only its resolver names it (WorktreeState.ref)")
    if not name.startswith("refs/") or name.startswith(_PER_WORKTREE):
        raise ValueError(f"{name} is no ref of git's common dir")
    if not pygit2.reference_is_valid_name(name):
        raise ValueError(f"{name!r} is no valid ref name")
    return Path(*name.split("/"))


def _matching(store: Store, name: str, old: pygit2.Oid) -> pygit2.Reference:
    reference = store.repo.references.get(name)
    if reference is None or reference.target != old:
        raise RefMovedError(name, old, None if reference is None else reference.target)
    return reference


def _target(store: Store, name: str) -> object:
    reference = store.repo.references.get(name)
    return None if reference is None else reference.target


def _folders_to_sync(common_dir: Path, path: Path) -> list[Path]:
    """The folders B2 syncs after a write of the loose ref ``path``: its folder, and each one above it up to the
    first that is there now, since the write may create the ones below that."""
    folders: list[Path] = []
    folder = common_dir / path.parent
    while True:
        folders.append(folder)
        if folder.is_dir() or folder == common_dir:
            return folders
        folder = folder.parent


def _nearest_folder(common_dir: Path, folder: Path) -> Path:
    """``common_dir / folder``, or the nearest folder above it that is left."""
    current = common_dir / folder
    while not current.is_dir() and current != common_dir:
        current = current.parent
    return current


def _sync_written(store: Store, name: str, path: Path, folders: list[Path], *, published: bool) -> None:
    try:
        sync_file(store.common_dir / path)
        for folder in folders:
            sync_folder(folder)
    except OSError as failed:
        raise RefSyncError(name, published, failed) from failed
