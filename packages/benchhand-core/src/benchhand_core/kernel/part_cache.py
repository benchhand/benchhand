# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The part cache's store, lookup and verification (design-v8.7 §9 Part cache; M3.9a, bead bhn-ni4ib.39).

The cache is one folder per key, ``<C>/part-cache/<key>/``, in the project's local store in git's common dir
(:func:`~benchhand_core.project.store.project_store_dir`), so every worktree of the repository reads the same
entries and no ref names them. An entry holds ``entry.json`` (``store/part-cache-entry``), ``measurements.json`` and
each kernel output under ``outputs/``. It holds kernel results, never check results.

- :func:`lookup` takes the lock-free path: it reads the entry of the key document's key and checks it. Its
  ``key_document`` must equal the one just computed, ``reusable`` be true, the read-back be valid with the declared
  solids, and every output and ``measurements.json`` be a regular file of the entry, read with no link followed,
  with its recorded size and sha256. A key with no entry is a plain miss. Any other failure is a miss with
  ``cache.entry_damaged`` (info), never credit: an entry removed or rewritten while it is read fails the check. A
  hit gives exactly the bytes it hashed, so the caller copies those bytes and no others.
- :func:`store` writes a part's verified kernel results to a temporary folder below ``part-cache/``, each file
  synced, then renames it into place under the project's store lock and syncs ``part-cache/``. An entry already in
  place that reads back sound, or is marked not reusable, is kept, and this store is dropped. A damaged one is
  replaced. The caller stores only a part whose kernel outputs it verified; a failed kernel run is never stored.

Not here: large outputs in ``<C>/large/`` (decision 42 isn't on main, so every output is held in the entry), the
store conflict and ``reusable: false`` marking, and eviction (M3.10), and the build job's use of the cache (M3.9)."""

from __future__ import annotations

import hashlib
import os
import shutil
import stat
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

from benchhand_contracts import Finding
from benchhand_contracts.models.store.part_cache_entry_schema import PartCacheEntry, PartCacheOutput
from benchhand_contracts.models.store.part_key_schema import PartKeyDocument
from pydantic import ValidationError

from benchhand_core.kernel.part_key import part_key
from benchhand_core.middleware.digest import canonical_json
from benchhand_core.project.store import Store, project_store_dir
from benchhand_core.project.ulid import new_ulid
from benchhand_core.providers.kernel_reply import MAX_FILE_BYTES
from benchhand_core.record.finding import info
from benchhand_core.storage.atomic import make_dirs, sync_folder, write_new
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
ENTRY_DAMAGED: Final = "cache.entry_damaged"
ENTRY_CAP: Final = 64 << 20
"""The most bytes of an ``entry.json`` read: 64 MiB, room for a key document of 100,000 files."""
OUTPUT_CAP: Final = MAX_FILE_BYTES
"""The most bytes of one output or ``measurements.json`` read: 1 GiB, the kernel's bound of one file."""
_FOLDER = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)
_FILE = os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)


@dataclass(frozen=True)
class PartCache:
    """The part cache of one project: ``<common_dir>/benchhand/<project_id>/part-cache/``, and the project's store
    lock, which every store takes."""

    common_dir: Path
    project_id: str
    folder: Path

    @classmethod
    def of(cls, store: Store, project_id: str) -> PartCache:
        return cls(store.common_dir, project_id, project_store_dir(store, project_id) / CACHE_DIR)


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
    """The verified entry of ``document``'s key, or a miss. Takes no lock."""
    key = part_key(document)
    try:
        folder = os.open(cache.folder / key, _FOLDER)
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
    entry = PartCacheEntry.model_validate_json(_read(folder, ENTRY_FILE, ENTRY_CAP))
    _check_entry(entry, key, document)
    if not entry.reusable:
        return Miss()
    measurements = _read_as(folder, MEASUREMENTS_FILE, entry.measurements_sha256, None)
    outputs = tuple((row, _read_as(folder, row.path, row.sha256, row.size)) for row in entry.outputs)
    return Hit(entry, outputs, measurements)


def _check_entry(entry: PartCacheEntry, key: str, document: PartKeyDocument) -> None:
    if entry.key != key or entry.pn != document.pn:
        raise _Damaged(f"its {ENTRY_FILE} is another key's entry")
    if _canonical(entry.key_document) != _canonical(document):
        raise _Damaged("its key document isn't the part's")
    if not (entry.readback.valid and entry.readback.solids_match):
        raise _Damaged("its read-back isn't valid with the declared solids")


def _canonical(document: PartKeyDocument) -> bytes:
    return canonical_json(document.model_dump(mode="json", by_alias=True, exclude_none=True))


def _read(folder: int, relative: str, cap: int) -> bytes:
    """The bytes of ``relative`` below the open ``folder``, each component opened with no link followed: a regular
    file of at most ``cap`` bytes, else ``_Damaged``."""
    *parents, name = relative.split("/")
    opened = [folder]
    try:
        for part in parents:
            opened.append(os.open(part, _FOLDER, dir_fd=opened[-1]))
        descriptor = os.open(name, _FILE, dir_fd=opened[-1])
    finally:
        for each in opened[1:]:
            os.close(each)
    with os.fdopen(descriptor, "rb") as file:
        if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):
            raise _Damaged(f"{relative} isn't a regular file")
        data = file.read(cap + 1)
    if len(data) > cap:
        raise _Damaged(f"{relative} is over {cap} bytes")
    return data


def _read_as(folder: int, relative: str, sha256: str, size: int | None) -> bytes:
    data = _read(folder, relative, OUTPUT_CAP)
    if size is not None and len(data) != size:
        raise _Damaged(f"{relative} is {len(data)} bytes, not its recorded {size}")
    if hashlib.sha256(data).hexdigest() != sha256:
        raise _Damaged(f"{relative} isn't the bytes its entry records")
    return data


def store(cache: PartCache, result: KernelResult) -> Stored:
    """Store ``result`` as the entry of its key. ``ValueError`` for a result no entry can hold, such as an empty
    output or two outputs of one name: the caller's bug. ``StorageBusyError`` when the store lock isn't free in
    time. A failure leaves no partial entry under the key."""
    key = part_key(result.document)
    entry = _entry(key, result)
    make_dirs(cache.folder)
    temporary = cache.folder / f".store-{new_ulid()}"
    try:
        _write_entry(temporary, entry, result)
        with hold_store_lock(cache.common_dir, cache.project_id):
            outcome = _place(cache, key, temporary, result.document)
        sync_folder(cache.folder)
        return Stored(key, outcome)
    finally:
        shutil.rmtree(temporary, ignore_errors=True)


def _entry(key: str, result: KernelResult) -> PartCacheEntry:
    names = [each.name for each in result.outputs]
    if len(set(names)) != len(names):
        raise ValueError("two outputs of one part-cache entry share a file name")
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
    try:
        return PartCacheEntry.model_validate(value)
    except ValidationError as failure:
        raise ValueError(f"no part-cache entry holds this result: {failure.errors()[0]['msg']}") from failure


def _write_entry(temporary: Path, entry: PartCacheEntry, result: KernelResult) -> None:
    """The entry's files in the new folder ``temporary``, each synced, then the folders."""
    (temporary / OUTPUTS_DIR).mkdir(parents=True)
    for each in result.outputs:
        write_new(temporary / OUTPUTS_DIR / each.name, each.data)
    write_new(temporary / MEASUREMENTS_FILE, result.measurements)
    document = entry.model_dump(mode="json", by_alias=True, exclude_none=True)
    write_new(temporary / ENTRY_FILE, canonical_json(document))
    sync_folder(temporary / OUTPUTS_DIR)
    sync_folder(temporary)


def _place(cache: PartCache, key: str, temporary: Path, document: PartKeyDocument) -> str:
    """Rename ``temporary`` to the key's folder, under the store lock: kept when a sound or unreusable entry is
    there, replaced when a damaged one is."""
    target = cache.folder / key
    if not os.path.lexists(target):
        os.rename(temporary, target)
        return "stored"
    found = lookup(cache, document)
    if isinstance(found, Hit) or found.finding is None:
        return "kept"
    displaced = cache.folder / f".displaced-{new_ulid()}"
    os.rename(target, displaced)
    os.rename(temporary, target)
    _remove(displaced)
    return "replaced"


def _remove(path: Path) -> None:
    if os.path.islink(path) or not path.is_dir():
        path.unlink(missing_ok=True)
    else:
        shutil.rmtree(path, ignore_errors=True)
