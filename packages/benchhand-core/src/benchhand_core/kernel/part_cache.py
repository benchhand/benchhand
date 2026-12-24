# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The part cache's store, lookup and verification (design-v8.7 §9 Part cache; M3.9a, bead bhn-ni4ib.39).

The cache is one folder per key, ``<C>/part-cache/<key>/``, in the project's local store in git's common dir
(:func:`~benchhand_core.project.store.project_store_dir`), so every worktree of the repository reads the same
entries and no ref names them. An entry holds ``entry.json`` (``store/part-cache-entry``), ``measurements.json`` and
each kernel output under ``outputs/``. It holds kernel results, never check results.

``part-cache/`` is opened from the common dir with no link followed below it
(:func:`~benchhand_core.storage.inside.open_folder_below`), and every lookup, publication and removal goes through
that folder's descriptor, so nothing is read, renamed or removed through a link. A folder of the path that is a
link, or isn't a folder, gives a lookup a miss with ``cache.entry_damaged`` and a store
``LinkedFolderError``, with nothing written.

- :func:`lookup` takes the lock-free path: it reads the entry of the key document's key and checks it. Its
  ``entry.json`` must be strict JSON that the ``store/part-cache-entry`` schema accepts and strict validation reads
  with no coercion; its ``key_document`` must give the key just computed, ``reusable`` be true, the read-back be
  valid with the declared solids, its outputs be exactly the roles the key document lists, each once, and every
  output and ``measurements.json`` be a regular file of the entry, checked by type and recorded size before it is
  opened (with ``O_NONBLOCK``, so a FIFO can't stall it) and read with no link followed, with its recorded size
  and sha256. A key with no entry is a plain miss. Any other failure is a miss with ``cache.entry_damaged``
  (info), never credit and never an exception: an entry removed or rewritten while it is read fails the check. A
  hit gives exactly the bytes it hashed, so the caller copies those bytes and no others.
- :func:`store` writes a part's verified kernel results to a temporary folder in ``part-cache/``, each file synced,
  then renames it into place under the project's store lock, never over anything there, and syncs
  ``part-cache/``. An entry already in place that reads back sound, or is marked not reusable, is kept, and this
  store is dropped. A damaged one is renamed aside, replaced and removed. The caller stores only a part whose
  kernel outputs it verified; a failed kernel run is never stored.

Not here: large outputs in ``<C>/large/`` (decision 42 isn't on main, so every output is held in the entry), the
store conflict and ``reusable: false`` marking, and eviction (M3.10), and the build job's use of the cache (M3.9)."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import shutil
import stat
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

from benchhand_contracts import Finding, violations
from benchhand_contracts.models.solver.analysis_schema import AnalysisReport
from benchhand_contracts.models.store.part_cache_entry_schema import PartCacheEntry, PartCacheOutput
from benchhand_contracts.models.store.part_key_schema import PartKeyDocument
from pydantic import ValidationError

from benchhand_core.kernel.part_key import part_key
from benchhand_core.middleware.parse import ArgumentBounds, ArgumentsRefused, parse_arguments
from benchhand_core.project.store import Store, project_store_dir
from benchhand_core.project.ulid import new_ulid
from benchhand_core.providers.kernel_reply import MAX_FILE_BYTES
from benchhand_core.record.finding import info
from benchhand_core.storage.atomic import rename_new_at, sync_fd, write_new_at
from benchhand_core.storage.inside import LinkedFolderError, open_folder_below
from benchhand_core.storage.lock import hold_store_lock

__all__ = [
    "CACHE_DIR",
    "ENTRY_DAMAGED",
    "ENTRY_FILE",
    "MEASUREMENTS_FILE",
    "CachedOutput",
    "Hit",
    "KernelResult",
    "Miss",
    "PartCache",
    "Stored",
    "lookup",
    "store",
]

CACHE_DIR: Final = "part-cache"
ENTRY_FILE: Final = "entry.json"
MEASUREMENTS_FILE: Final = "measurements.json"
OUTPUTS_DIR: Final = "outputs"
ENTRY_FORMAT: Final = "benchhand.part-cache-entry/1"
ENTRY_SCHEMA: Final = "https://benchhand.dev/contracts/store/part-cache-entry.schema.json"
ENTRY_DAMAGED: Final = "cache.entry_damaged"
ENTRY_CAP: Final = 64 << 20
"""The most bytes of an ``entry.json`` read: 64 MiB, room for a key document of 100,000 files."""
ENTRY_DEPTH: Final = 64
"""The deepest an ``entry.json`` nests, the entry object counting as one; a deeper one is damaged."""
OUTPUT_CAP: Final = MAX_FILE_BYTES
"""The most bytes of one output or ``measurements.json`` read: 1 GiB, the kernel's bound of one file."""
_ENTRY_BOUNDS: Final = ArgumentBounds(max_bytes=ENTRY_CAP, max_depth=ENTRY_DEPTH)
_CLOEXEC: Final = getattr(os, "O_CLOEXEC", 0)
_FOLDER: Final = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_NONBLOCK | _CLOEXEC
_FILE: Final = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | _CLOEXEC


@dataclass(frozen=True)
class PartCache:
    """The part cache of one project: ``<common_dir>/benchhand/<project_id>/part-cache/``, and the project's store
    lock, which every store takes. ``folder`` is below ``common_dir``."""

    common_dir: Path
    project_id: str
    folder: Path

    @classmethod
    def of(cls, store: Store, project_id: str) -> PartCache:
        return cls(store.common_dir, project_id, project_store_dir(store, project_id) / CACHE_DIR)

    def open(self, *, create: bool) -> int | None:
        """A descriptor of ``folder``, which the caller closes, each folder below ``common_dir`` opened with no link
        followed and, with ``create``, made when missing; None when one is missing. ``LinkedFolderError`` when one
        is a link or not a folder."""
        return open_folder_below(
            self.common_dir, self.folder.relative_to(self.common_dir).parts, create=create
        )


@dataclass(frozen=True)
class CachedOutput:
    """One verified kernel output of a part: its role, its file name in the entry's ``outputs/`` and its bytes."""

    role: str
    name: str
    data: bytes


@dataclass(frozen=True)
class KernelResult:
    """What a build stores for a part that missed: its key document, its verified outputs, its measurements and
    features document, the kernel's read-back and findings, and the version commit and job that built it."""

    document: PartKeyDocument
    outputs: Sequence[CachedOutput]
    measurements: bytes
    readback_valid: bool
    solids_match: bool
    version_commit: str
    job: str
    findings: Sequence[Finding] = ()
    analyses: Sequence[AnalysisReport] = ()
    """The solver report of each load case, for a part whose key document holds the solver's key."""


@dataclass(frozen=True)
class Hit:
    """A verified entry: the entry and exactly the bytes the lookup hashed, each output with its row."""

    entry: PartCacheEntry
    outputs: tuple[tuple[PartCacheOutput, bytes], ...]
    measurements: bytes


@dataclass(frozen=True)
class Miss:
    """No entry stands in: none for the key, or ``cache.entry_damaged`` saying why the one there doesn't."""

    finding: Finding | None = None


@dataclass(frozen=True)
class Stored:
    """What a store did: ``stored`` a new entry, ``replaced`` a damaged one, or ``kept`` the one already there."""

    key: str
    outcome: str


class _Damaged(Exception):
    """Why an entry doesn't stand in for its key."""


def lookup(cache: PartCache, document: PartKeyDocument) -> Hit | Miss:
    """The verified entry of ``document``'s key, or a miss. Takes no lock, and raises nothing for what it finds."""
    try:
        key = part_key(document)
    except ValueError:
        return Miss()  # no key, so no entry of it
    try:
        root = cache.open(create=False)
    except LinkedFolderError:
        return _damaged(document.pn, key, f"a folder on the way to {CACHE_DIR}/ is a link or not a folder")
    except OSError as failure:
        return _damaged(document.pn, key, f"{CACHE_DIR}/ can't be opened ({failure.strerror})")
    if root is None:
        return Miss()
    try:
        return _lookup_in(root, key, document)
    finally:
        os.close(root)


def _lookup_in(root: int, key: str, document: PartKeyDocument) -> Hit | Miss:
    try:
        folder = os.open(key, _FOLDER, dir_fd=root)
    except FileNotFoundError:
        return Miss()
    except OSError as failure:
        return _damaged(document.pn, key, f"its folder can't be opened ({failure.strerror})")
    try:
        return _verified(folder, key, document)
    except FileNotFoundError as failure:
        return _damaged(document.pn, key, f"{failure.filename or 'a file'} is missing")
    except (_Damaged, ValidationError, OSError) as failure:
        return _damaged(document.pn, key, _why(failure))
    finally:
        os.close(folder)


def _why(failure: Exception) -> str:
    if isinstance(failure, ValidationError):
        return f"its {ENTRY_FILE} isn't a store/part-cache-entry record"
    if isinstance(failure, OSError):
        return f"a file can't be read ({failure.strerror})"
    return str(failure)


def _damaged(pn: str, key: str, why: str) -> Miss:
    message = (
        f"{pn}: the part-cache entry {key} doesn't stand in for the part: {why}, so the part is built again"
    )
    return Miss(info(ENTRY_DAMAGED, f"{CACHE_DIR}/{key}", message, subject=pn))


def _verified(folder: int, key: str, document: PartKeyDocument) -> Hit | Miss:
    entry = _entry_of(_read(folder, ENTRY_FILE, None, ENTRY_CAP))
    _check_entry(entry, key, document)
    if not entry.reusable:
        return Miss()
    measurements = _read_as(folder, MEASUREMENTS_FILE, entry.measurements_sha256, None)
    outputs = tuple((row, _read_as(folder, row.path, row.sha256, row.size)) for row in entry.outputs)
    return Hit(entry, outputs, measurements)


def _entry_of(data: bytes) -> PartCacheEntry:
    """The entry ``data`` holds: strict JSON the contract's schema accepts, read with no coercion, else
    ``_Damaged``. An explicit null where a field may only be absent, or a value of another type, is damage."""
    try:
        value = parse_arguments(data, _ENTRY_BOUNDS)
    except ArgumentsRefused as refused:
        raise _Damaged(f"its {ENTRY_FILE} isn't strict JSON") from refused
    if violations(ENTRY_SCHEMA, value):
        raise _Damaged(f"its {ENTRY_FILE} isn't a store/part-cache-entry record")
    return PartCacheEntry.model_validate_json(data, strict=True)


def _check_entry(entry: PartCacheEntry, key: str, document: PartKeyDocument) -> None:
    if entry.key != key or entry.pn != document.pn:
        raise _Damaged(f"its {ENTRY_FILE} is another key's entry")
    try:
        recorded = part_key(entry.key_document)
    except ValueError as failure:
        raise _Damaged("its key document has no key") from failure
    if recorded != key:
        raise _Damaged("its key document isn't the part's")
    if not (entry.readback.valid and entry.readback.solids_match):
        raise _Damaged("its read-back isn't valid with the declared solids")
    roles = [row.role for row in entry.outputs]
    if sorted(roles) != list(document.outputs):
        raise _Damaged(f"its outputs are {', '.join(roles)}, not the part's {', '.join(document.outputs)}")
    if len({row.path for row in entry.outputs}) != len(entry.outputs):
        raise _Damaged("two of its outputs share a file")


def _read(folder: int, relative: str, size: int | None, cap: int) -> bytes:
    """The bytes of ``relative`` below the open ``folder``, each component opened with no link followed: a regular
    file of its recorded ``size``, when there is one, and of at most ``cap`` bytes, checked before it is opened and
    again once it is open, else ``_Damaged``."""
    *parents, name = relative.split("/")
    opened = [folder]
    try:
        for part in parents:
            opened.append(os.open(part, _FOLDER, dir_fd=opened[-1]))
        _check_file(os.stat(name, dir_fd=opened[-1], follow_symlinks=False), relative, size, cap)
        descriptor = os.open(name, _FILE, dir_fd=opened[-1])
    finally:
        for each in opened[1:]:
            os.close(each)
    with os.fdopen(descriptor, "rb") as file:
        found = os.fstat(file.fileno())
        _check_file(found, relative, size, cap)
        data = file.read(found.st_size + 1)
    if len(data) != found.st_size:
        raise _Damaged(f"{relative} changed while it was read")
    return data


def _check_file(found: os.stat_result, relative: str, size: int | None, cap: int) -> None:
    if not stat.S_ISREG(found.st_mode):
        raise _Damaged(f"{relative} isn't a regular file")
    if size is not None and found.st_size != size:
        raise _Damaged(f"{relative} is {found.st_size} bytes, not its recorded {size}")
    if found.st_size > cap:
        raise _Damaged(f"{relative} is over {cap} bytes")


def _read_as(folder: int, relative: str, sha256: str, size: int | None) -> bytes:
    data = _read(folder, relative, size, OUTPUT_CAP)
    if hashlib.sha256(data).hexdigest() != sha256:
        raise _Damaged(f"{relative} isn't the bytes its entry records")
    return data


def store(cache: PartCache, result: KernelResult) -> Stored:
    """Store ``result`` as the entry of its key. ``ValueError`` for a result no entry can hold, such as an empty
    output, two outputs of one name or role, or outputs other than the roles its key document lists: the caller's
    bug. ``LinkedFolderError`` when a folder on the way to ``part-cache/`` is a link or not a folder, and
    ``StorageBusyError`` when the store lock isn't free in time, each with nothing written. A failure leaves no
    partial entry under the key."""
    key = part_key(result.document)
    entry = _entry(key, result)
    root = cache.open(create=True)
    if root is None:  # create makes each missing folder, so only a folder removed meanwhile gives none
        raise FileNotFoundError(cache.folder)
    temporary = f".store-{new_ulid()}"
    try:
        _write_entry(root, cache.folder / temporary, entry, result)
        with hold_store_lock(cache.common_dir, cache.project_id):
            outcome = _place(root, key, temporary, result.document)
        sync_fd(root)
        return Stored(key, outcome)
    finally:
        _remove_at(root, temporary)
        os.close(root)


def _entry(key: str, result: KernelResult) -> PartCacheEntry:
    names = [each.name for each in result.outputs]
    if len(set(names)) != len(names):
        raise ValueError("two outputs of one part-cache entry share a file name")
    roles = [each.role for each in result.outputs]
    if sorted(roles) != list(result.document.outputs):
        raise ValueError(
            f"a part-cache entry holds the roles {', '.join(result.document.outputs)}, each once"
        )
    value = {
        "format": ENTRY_FORMAT,
        "key": key,
        "key_document": result.document.model_dump(mode="json", by_alias=True, exclude_none=True),
        "pn": result.document.pn,
        "outputs": [
            {
                "role": each.role,
                "path": f"{OUTPUTS_DIR}/{each.name}",
                "sha256": hashlib.sha256(each.data).hexdigest(),
                "size": len(each.data),
            }
            for each in result.outputs
        ],
        "measurements_sha256": hashlib.sha256(result.measurements).hexdigest(),
        "reusable": True,
        "readback": {"valid": result.readback_valid, "solids_match": result.solids_match},
        "findings": [each.model_dump(mode="json", exclude_none=True) for each in result.findings],
        "made_by": {"version_commit": result.version_commit, "job": result.job},
        "at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    if result.analyses:
        value["analyses"] = [each.model_dump(mode="json", exclude_none=True) for each in result.analyses]
    try:
        return PartCacheEntry.model_validate(value)
    except ValidationError as failure:
        raise ValueError(f"no part-cache entry holds this result: {failure.errors()[0]['msg']}") from failure


def _entry_bytes(entry: PartCacheEntry) -> bytes:
    """``entry.json``'s bytes: JSON that keeps each number's type and sign, ``3.0`` and ``-0.0`` as written, so
    the key document it holds reads back with the key it was stored under. RFC 8785 would write them ``3`` and
    ``0``."""
    document = entry.model_dump(mode="json", by_alias=True, exclude_none=True)
    text = json.dumps(document, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"))
    return text.encode()


def _write_entry(root: int, temporary: Path, entry: PartCacheEntry, result: KernelResult) -> None:
    """The entry's files in the new folder ``temporary.name`` of the open ``root``, each synced, then the
    folders. ``temporary`` is the folder's path, for names only."""
    os.mkdir(temporary.name, dir_fd=root)
    folder = os.open(temporary.name, _FOLDER, dir_fd=root)
    try:
        os.mkdir(OUTPUTS_DIR, dir_fd=folder)
        outputs = os.open(OUTPUTS_DIR, _FOLDER, dir_fd=folder)
        try:
            for each in result.outputs:
                write_new_at(outputs, temporary / OUTPUTS_DIR / each.name, each.data)
        finally:
            os.close(outputs)
        write_new_at(folder, temporary / MEASUREMENTS_FILE, result.measurements)
        write_new_at(folder, temporary / ENTRY_FILE, _entry_bytes(entry))
    finally:
        os.close(folder)


def _place(root: int, key: str, temporary: str, document: PartKeyDocument) -> str:
    """Rename ``temporary`` to the key's folder in the open ``root``, under the store lock, never over anything
    there: kept when a sound or unreusable entry is there, replaced when a damaged one is."""
    if _published(root, temporary, key):
        return "stored"
    found = _lookup_in(root, key, document)
    if isinstance(found, Hit) or found.finding is None:
        return "kept"
    displaced = f".displaced-{new_ulid()}"
    os.rename(key, displaced, src_dir_fd=root, dst_dir_fd=root)
    os.rename(temporary, key, src_dir_fd=root, dst_dir_fd=root)
    _remove_at(root, displaced)
    return "replaced"


def _published(root: int, temporary: str, key: str) -> bool:
    """Whether ``temporary`` was renamed to ``key`` in the open ``root``: False when anything is at ``key``. Where
    there is no no-replace rename, the check and the rename both run under the store lock."""
    try:
        if rename_new_at(root, temporary, root, key):
            return True
    except FileExistsError:
        return False
    try:
        os.stat(key, dir_fd=root, follow_symlinks=False)
    except FileNotFoundError:
        os.rename(temporary, key, src_dir_fd=root, dst_dir_fd=root)
        return True
    return False


def _remove_at(root: int, name: str) -> None:
    """Remove ``name`` in the open ``root``: a folder and what it holds, never through a link, or anything else
    by its own name; gone is fine."""
    try:
        mode = os.stat(name, dir_fd=root, follow_symlinks=False).st_mode
    except FileNotFoundError:
        return
    if stat.S_ISDIR(mode):
        shutil.rmtree(name, dir_fd=root, ignore_errors=True)
    else:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(name, dir_fd=root)
