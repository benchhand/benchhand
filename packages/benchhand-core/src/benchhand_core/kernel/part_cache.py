# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The part cache's store, lookup and verification (design-v8.7 §9 Part cache; M3.9a, bead bhn-ni4ib.39).

The cache is one folder per key, ``<C>/part-cache/<key>/``, in the project's local store in git's common dir
(:func:`~benchhand_core.project.store.project_store_dir`), so every worktree of the repository reads the same
entries and no ref names them. An entry holds ``entry.json`` (``store/part-cache-entry``), ``measurements.json``,
each kernel output under ``outputs/`` and, for a part a process plugin served, ``process.json``
(``store/part-cache-process``), the measurements the kernel gave the plugin, whose sha256 ``entry.json`` records. It
holds kernel results, never check results.

``part-cache/`` is opened from the common dir with no link followed below it
(:func:`~benchhand_core.storage.inside.open_folder_below`), and every lookup, publication and removal goes through
that folder's descriptor, so nothing is read, renamed or removed through a link. A folder of the path that is a
link, or isn't a folder, gives a lookup a miss with ``cache.entry_damaged`` and a store
``LinkedFolderError``, with nothing written.

- :func:`lookup` takes the lock-free path: it reads the entry of the key document's key and checks it. Its
  ``entry.json`` must be strict JSON that the ``store/part-cache-entry`` schema accepts and strict validation reads
  with no coercion; its ``key_document`` must give the key just computed, ``reusable`` be true, the read-back be
  valid with the declared solids, its outputs be exactly the roles the key document lists, each once, and every
  output, ``measurements.json`` and the ``process.json`` it records be a regular file of the entry, checked by type
  and recorded size before it is opened (with ``O_NONBLOCK``, so a FIFO can't stall it) and read with no link
  followed, with its recorded size and sha256; ``process.json`` must also be strict JSON of the
  ``store/part-cache-process`` schema, of the entry's part and of a plugin its key document names. A key with no
  entry is a plain miss. Any other failure is a miss with ``cache.entry_damaged``
  (info), never credit and never an exception: an entry removed or rewritten while it is read fails the check. An
  entry that holds a pending conflict record (``.conflict.json``) is a plain miss. Once its files verify, the key
  must still name the folder read, with the same ``entry.json``, then still no pending record, and then still the
  ``entry.json`` file it read again (inode, size and mtime), else it is a plain miss: a store that marks it not
  reusable while it is read, or is killed once its record is synced, leaves no hit. A hit gives exactly the bytes it
  hashed, so the caller copies those bytes and no others.
- :func:`store` writes a part's verified kernel results to a temporary folder ``.store-<ulid>`` in ``part-cache/``,
  each file synced, then renames it into place under the project's store lock, never over anything there, and
  syncs ``part-cache/``. The temporary folder is made under the lock and holds the store's ``flock`` until the
  store ends, so :func:`evict` tells a crashed store's folder, which no process holds, from a live one. An entry
  already in place that reads back sound is kept. With the same output digests and ``measurements_sha256``, the
  store is dropped and reports nothing; with others, the store first writes the pending conflict record, synced,
  then marks the kept entry ``reusable: false`` and removes the record, and reports ``conflict`` [C-41], so later
  builds of that key build the part. A store killed between the two leaves the record, so the entry is a miss, and
  the next store of the key finishes the mark. An entry marked not reusable is kept, with its files. A
  damaged one is renamed aside, replaced and removed. The caller stores only a part whose kernel outputs it
  verified; a failed kernel run is never stored.
- :func:`evict` keeps the 5 newest entries of each part number by ``at``, and removes the rest and every damaged
  entry, under the store lock: one whose files don't verify, reusable or not, or whose ``at`` names no instant.
  Each is first renamed to ``.evict-<ulid>``, out of the key namespace, then removed, so a killed eviction leaves
  a plain miss and a folder a later eviction sweeps. Over the whole cache it also removes a temporary folder a
  crashed store left. It counts an entry once it left its key, and reports each folder it couldn't remove whole.
  A lookup that loses its entry before its files verify misses; one that verified them first keeps the bytes it
  read, which are the entry's.

The pause points ``cache.reading(<pn>)``, ``cache.verifying(<pn>)``, ``cache.rechecking(<pn>)``,
``cache.rechecked(<pn>)``, ``cache.entry_written(<pn>)``, ``cache.conflict_pending(<pn>)`` and
``cache.renamed(<pn>)`` serve the fault tests (design-v8.7 §14, WB27, WB28 and WB30).

Not here: large outputs in ``<C>/large/``, which only an attached build tree uses so far
(:mod:`~benchhand_core.kernel.attach`), so every output of an entry is held in the entry, and
the ``benchhand gc`` command that runs :func:`evict` over the whole cache."""

from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import os
import shutil
import stat
from collections.abc import Callable, Collection, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

from benchhand_contracts import Finding, violations
from benchhand_contracts.models.solver.analysis_schema import AnalysisReport
from benchhand_contracts.models.store.part_cache_entry_schema import PartCacheEntry, PartCacheOutput
from benchhand_contracts.models.store.part_cache_process_schema import PartCacheProcess
from benchhand_contracts.models.store.part_key_schema import PartKeyDocument
from benchhand_contracts.schema_ids import contract_id
from pydantic import ValidationError

from benchhand_core.kernel.part_key import part_key
from benchhand_core.middleware.parse import ArgumentBounds, ArgumentsRefused, parse_arguments
from benchhand_core.project.faults import fault_point
from benchhand_core.project.pause import pause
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
    "KEEP",
    "MEASUREMENTS_FILE",
    "PROCESS_FILE",
    "PROCESS_FORMAT",
    "CachedOutput",
    "Evicted",
    "Eviction",
    "Hit",
    "KernelResult",
    "Miss",
    "PartCache",
    "Stored",
    "evict",
    "evict_held",
    "lookup",
    "store",
]

CACHE_DIR: Final = "part-cache"
ENTRY_FILE: Final = "entry.json"
MEASUREMENTS_FILE: Final = "measurements.json"
PROCESS_FILE: Final = "process.json"
"""The measurements the build that stored the entry ran for the part's process plugin (``store/part-cache-process``),
whose sha256 ``entry.json`` records as ``process_sha256``."""
PROCESS_FORMAT: Final = "benchhand.part-cache-process/1"
PROCESS_SCHEMA: Final = contract_id("store/part-cache-process.schema.json")
OUTPUTS_DIR: Final = "outputs"
ENTRY_FORMAT: Final = "benchhand.part-cache-entry/1"
ENTRY_SCHEMA: Final = contract_id("store/part-cache-entry.schema.json")
ENTRY_DAMAGED: Final = "cache.entry_damaged"
KEEP: Final = 5
"""The entries of one part number eviction keeps, the newest by ``at`` (design-v8.7 §9 Eviction) [E]."""
STORE_PREFIX: Final = ".store-"
DISPLACED_PREFIX: Final = ".displaced-"
EVICT_PREFIX: Final = ".evict-"
"""The name an evicted entry's folder is renamed to, out of the key namespace, before it is removed."""
CONFLICT_FILE: Final = ".conflict.json"
"""The pending conflict record in an entry's folder: the other store's entry, marked not reusable, written and
synced before the entry's ``entry.json`` is marked and removed once it is. While it is there the entry is a miss."""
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
    process: PartCacheProcess | None = None
    """The measurements the build ran for the part's process plugin, for a part a plugin served, stored as
    ``process.json``."""


@dataclass(frozen=True)
class Hit:
    """A verified entry: the entry and exactly the bytes the lookup hashed, each output with its row, and its
    process plugin's measurements, read from the ``process.json`` whose sha256 it records, None when it records
    none."""

    entry: PartCacheEntry
    outputs: tuple[tuple[PartCacheOutput, bytes], ...]
    measurements: bytes
    process: PartCacheProcess | None = None


@dataclass(frozen=True)
class Miss:
    """No entry stands in: none for the key, or ``cache.entry_damaged`` saying why the one there doesn't."""

    finding: Finding | None = None


@dataclass(frozen=True)
class Stored:
    """What a store did: ``stored`` a new entry, ``replaced`` a damaged one, ``kept`` the one already there, which
    holds the same outputs and measurements or was already marked not reusable, or ``conflict``: kept the one
    there, which holds other outputs or measurements, and marked it not reusable."""

    key: str
    outcome: str


@dataclass(frozen=True)
class Evicted:
    """What an eviction did: ``entries``, the key of each entry, damaged or past its part number's newest
    :data:`KEEP`, that left the key namespace; ``swept``, the name of each folder left by a crashed store or
    eviction that it removed; and ``failed``, each folder it couldn't remove whole: an evicted entry's under its
    :data:`EVICT_PREFIX` name, one it found left, either swept by a later eviction, or an entry it couldn't move
    out, under its key and not evicted."""

    entries: tuple[str, ...] = ()
    swept: tuple[str, ...] = ()
    failed: tuple[str, ...] = ()

    @property
    def count(self) -> int:
        """How many entries were evicted, as the reply of ``benchhand gc`` names it."""
        return len(self.entries)


class _Damaged(Exception):
    """Why an entry doesn't stand in for its key."""


def _cross(point: str) -> None:
    """Cross the fault and pause point ``point`` (:mod:`~benchhand_core.project.faults`,
    :mod:`~benchhand_core.project.pause`)."""
    fault_point(point)
    pause(point)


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
        return _lookup_in(root, key, document, crossing=True)
    finally:
        os.close(root)


def _lookup_in(root: int, key: str, document: PartKeyDocument, *, crossing: bool = False) -> Hit | Miss:
    """The verified entry of ``key`` in the open ``root``. With ``crossing``, the points ``cache.reading(<pn>)``,
    once its folder is open, and ``cache.verifying(<pn>)``, once its ``entry.json`` reads reusable, are crossed."""
    try:
        folder = os.open(key, _FOLDER, dir_fd=root)
    except FileNotFoundError:
        return Miss()
    except OSError as failure:
        return _damaged(document.pn, key, f"its folder can't be opened ({failure.strerror})")
    try:
        if crossing:
            _cross(f"cache.reading({document.pn})")
        return _verified(root, folder, key, document, crossing=crossing)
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


def _verified(root: int, folder: int, key: str, document: PartKeyDocument, *, crossing: bool) -> Hit | Miss:
    """The entry of the open ``folder``, ``key``'s in the open ``root``, when it reads reusable with no pending
    conflict record, its files verify, and then ``key`` still names that folder with the same ``entry.json``, read
    again before the record is checked again, and still no pending record: a store that marks it not reusable
    meanwhile, or an eviction that moves it, gives a miss. A plain miss when it isn't reusable, else ``_Damaged``
    or an ``OSError``."""
    data, entry = _entry_in(folder, key, document)
    if not entry.reusable or _pending(folder):
        return Miss()
    if crossing:
        _cross(f"cache.verifying({document.pn})")
    hit = _payloads(folder, entry)
    if not _still_published(root, folder, key, data, document.pn if crossing else None):
        return Miss()
    return hit


def _entry_in(folder: int, key: str, document: PartKeyDocument) -> tuple[bytes, PartCacheEntry]:
    """The bytes of the open entry ``folder``'s ``entry.json`` and the entry they hold, checked as ``document``'s
    entry of ``key``, reusable or not, else ``_Damaged``."""
    data = _read(folder, ENTRY_FILE, None, ENTRY_CAP)
    entry = _entry_of(data)
    _check_entry(entry, key, document)
    return data, entry


def _payloads(folder: int, entry: PartCacheEntry) -> Hit:
    """``entry``'s outputs, ``measurements.json`` and the ``process.json`` it records in the open ``folder``, each
    its recorded size and sha256, else ``_Damaged``. Reusable or not: eviction checks an entry's files whatever its
    ``reusable``."""
    measurements = _read_as(folder, MEASUREMENTS_FILE, entry.measurements_sha256, None)
    outputs = tuple((row, _read_as(folder, row.path, row.sha256, row.size)) for row in entry.outputs)
    process = None
    if entry.process_sha256 is not None:
        process = _process_of(entry, _read_as(folder, PROCESS_FILE, entry.process_sha256, None, ENTRY_CAP))
    return Hit(entry, outputs, measurements, process)


def _process_of(entry: PartCacheEntry, data: bytes) -> PartCacheProcess:
    """The process measurements ``data`` holds: strict JSON the contract's schema accepts, of the entry's part and
    of a process plugin its key document names, else ``_Damaged``."""
    try:
        value = parse_arguments(data, _ENTRY_BOUNDS)
    except ArgumentsRefused as refused:
        raise _Damaged(f"its {PROCESS_FILE} isn't strict JSON") from refused
    if violations(PROCESS_SCHEMA, value):
        raise _Damaged(f"its {PROCESS_FILE} isn't a store/part-cache-process record")
    found = PartCacheProcess.model_validate_json(data, strict=True)
    if found.pn != entry.pn or found.plugin not in (entry.key_document.processes or {}):
        raise _Damaged(f"its {PROCESS_FILE} isn't of its part and its part's process plugin")
    keys = [each.key for each in found.measurements]
    if len(set(keys)) != len(keys):
        raise _Damaged(f"its {PROCESS_FILE} holds two measurements of one key")
    return found


def _pending(folder: int) -> bool:
    """Whether the open entry ``folder`` holds a pending conflict record, which a store writes before it marks the
    entry not reusable; anything at its name, or a name that can't be checked, counts, so it fails closed."""
    try:
        os.stat(CONFLICT_FILE, dir_fd=folder, follow_symlinks=False)
    except FileNotFoundError:
        return False
    except OSError:
        return True
    return True


def _still_published(root: int, folder: int, key: str, data: bytes, pn: str | None) -> bool:
    """Whether ``key`` in the open ``root`` still names the open ``folder`` and its ``entry.json`` still holds
    ``data``, then it holds no pending conflict record, and then its ``entry.json`` is still the file read: a record
    synced before the reread, or a mark finished during it, gives ``False``. With ``pn``, the points
    ``cache.rechecking(<pn>)``, before the reread, and ``cache.rechecked(<pn>)``, after it, are crossed. A file that
    can't be read raises as the lookup's other reads do."""
    try:
        published = os.open(key, _FOLDER, dir_fd=root)
    except FileNotFoundError:
        return False
    try:
        first, now = os.fstat(folder), os.fstat(published)
        if (first.st_dev, first.st_ino) != (now.st_dev, now.st_ino):
            return False
        if pn is not None:
            _cross(f"cache.rechecking({pn})")
        reread, read = _read_stat(published, ENTRY_FILE, None, ENTRY_CAP)
        if pn is not None:
            _cross(f"cache.rechecked({pn})")
        if reread != data or _pending(published):
            return False
        return _generation(os.stat(ENTRY_FILE, dir_fd=published, follow_symlinks=False)) == _generation(read)
    finally:
        os.close(published)


def _generation(found: os.stat_result) -> tuple[int, int, int, int]:
    """What tells one ``entry.json`` from the file a store renames over it: its inode, size and modification time."""
    return found.st_dev, found.st_ino, found.st_size, found.st_mtime_ns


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
    """The bytes of ``relative`` below the open ``folder``, as :func:`_read_stat` reads them."""
    return _read_stat(folder, relative, size, cap)[0]


def _read_stat(folder: int, relative: str, size: int | None, cap: int) -> tuple[bytes, os.stat_result]:
    """The bytes of ``relative`` below the open ``folder`` and the status of the file they were read from, each
    component opened with no link followed: a regular file of its recorded ``size``, when there is one, and of at
    most ``cap`` bytes, checked before it is opened and again once it is open, else ``_Damaged``."""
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
    return data, found


def _check_file(found: os.stat_result, relative: str, size: int | None, cap: int) -> None:
    if not stat.S_ISREG(found.st_mode):
        raise _Damaged(f"{relative} isn't a regular file")
    if size is not None and found.st_size != size:
        raise _Damaged(f"{relative} is {found.st_size} bytes, not its recorded {size}")
    if found.st_size > cap:
        raise _Damaged(f"{relative} is over {cap} bytes")


def _read_as(folder: int, relative: str, sha256: str, size: int | None, cap: int = OUTPUT_CAP) -> bytes:
    """The bytes of ``relative`` in the open ``folder``, at most ``cap`` of them, else ``_Damaged`` when they aren't
    the ``sha256`` (and the ``size``, when given) its entry records."""
    data = _read(folder, relative, size, cap)
    if hashlib.sha256(data).hexdigest() != sha256:
        raise _Damaged(f"{relative} isn't the bytes its entry records")
    return data


def store(cache: PartCache, result: KernelResult, *, commit: Callable[[], bool] | None = None) -> Stored:
    """Store ``result`` as the entry of its key. ``ValueError`` for a result no entry can hold, such as an empty
    output, two outputs of one name or role, or outputs other than the roles its key document lists: the caller's
    bug. ``LinkedFolderError`` when a folder on the way to ``part-cache/`` is a link or not a folder, and
    ``StorageBusyError`` when the store lock isn't free in time, each with nothing written. A failure leaves no
    partial entry under the key. ``commit``, when given, is asked under the store lock once the entry is written
    aside, just before it is placed: False places nothing, and the outcome is ``refused``."""
    key = part_key(result.document)
    entry = _entry(key, result)
    root = cache.open(create=True)
    if root is None:  # create makes each missing folder, so only a folder removed meanwhile gives none
        raise FileNotFoundError(cache.folder)
    temporary = f"{STORE_PREFIX}{new_ulid()}"
    try:
        folder = _claim(cache, root, temporary)
        try:
            _write_entry(folder, cache.folder / temporary, entry, result)
            _cross(f"cache.entry_written({entry.pn})")
            with hold_store_lock(cache.common_dir, cache.project_id):
                if commit is not None and not commit():
                    return Stored(key, "refused")
                outcome = _place(root, temporary, entry, result.document)
            sync_fd(root)
            _cross(f"cache.renamed({entry.pn})")
            return Stored(key, outcome)
        finally:
            # under the folder's flock, so no eviction takes it for a crashed store's
            _remove_at(root, temporary)
            os.close(folder)
    finally:
        _remove_at(root, temporary)  # a claim that failed after its mkdir holds no flock
        os.close(root)


def _claim(cache: PartCache, root: int, name: str) -> int:
    """Make the temporary folder ``name`` in the open ``root`` and take its ``flock``, under the store lock, so
    :func:`evict`, which sweeps under that lock, never finds it unheld while its store runs. The descriptor holds
    the ``flock``; the caller closes it. The kernel drops the ``flock`` when the process dies."""
    with hold_store_lock(cache.common_dir, cache.project_id):
        os.mkdir(name, dir_fd=root)
        folder = os.open(name, _FOLDER, dir_fd=root)
        try:
            fcntl.flock(folder, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BaseException:
            os.close(folder)
            raise
    return folder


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
        "at": _now(),
    }
    if result.analyses:
        value["analyses"] = [each.model_dump(mode="json", exclude_none=True) for each in result.analyses]
    if result.process is not None:
        value["process_sha256"] = hashlib.sha256(_process_bytes(result.process)).hexdigest()
    try:
        return PartCacheEntry.model_validate(value)
    except ValidationError as failure:
        raise ValueError(f"no part-cache entry holds this result: {failure.errors()[0]['msg']}") from failure


def _now() -> str:
    """The UTC time now, to the millisecond, as ``at`` records it: eviction orders one part number's entries by it."""
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _entry_bytes(entry: PartCacheEntry | PartCacheProcess) -> bytes:
    """``entry.json``'s bytes, or ``process.json``'s: JSON that keeps each number's type and sign, ``3.0`` and
    ``-0.0`` as written, so the key document it holds reads back with the key it was stored under. RFC 8785 would
    write them ``3`` and ``0``."""
    document = entry.model_dump(mode="json", by_alias=True, exclude_none=True)
    text = json.dumps(document, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"))
    return text.encode()


def _process_bytes(process: PartCacheProcess) -> bytes:
    return _entry_bytes(process)


def _write_entry(folder: int, temporary: Path, entry: PartCacheEntry, result: KernelResult) -> None:
    """The entry's files in the open, new, temporary ``folder``, each synced, then the folders. ``temporary`` is
    the folder's path, for names only."""
    os.mkdir(OUTPUTS_DIR, dir_fd=folder)
    outputs = os.open(OUTPUTS_DIR, _FOLDER, dir_fd=folder)
    try:
        for each in result.outputs:
            write_new_at(outputs, temporary / OUTPUTS_DIR / each.name, each.data)
    finally:
        os.close(outputs)
    write_new_at(folder, temporary / MEASUREMENTS_FILE, result.measurements)
    if result.process is not None:
        write_new_at(folder, temporary / PROCESS_FILE, _process_bytes(result.process))
    write_new_at(folder, temporary / ENTRY_FILE, _entry_bytes(entry))


def _place(root: int, temporary: str, entry: PartCacheEntry, document: PartKeyDocument) -> str:
    """Rename ``temporary`` to the folder of ``entry``'s key in the open ``root``, under the store lock, never over
    anything there. A sound entry there is kept: as it is when it holds ``entry``'s output digests, measurements
    and process results, else marked not reusable (``conflict``). An unreusable one is kept, and a damaged one replaced."""
    key = entry.key
    if _published(root, temporary, key):
        return "stored"
    if _finished_pending(root, key, document):
        return "kept"
    found = _lookup_in(root, key, document)
    if isinstance(found, Hit):
        if _results(found.entry) == _results(entry):
            return "kept"
        _mark_unreusable(root, found.entry, entry)
        return "conflict"
    if found.finding is None:
        return "kept"
    displaced = f"{DISPLACED_PREFIX}{new_ulid()}"
    os.rename(key, displaced, src_dir_fd=root, dst_dir_fd=root)
    os.rename(temporary, key, src_dir_fd=root, dst_dir_fd=root)
    _remove_at(root, displaced)
    return "replaced"


def _results(entry: PartCacheEntry) -> tuple[dict[str, str], str, str | None]:
    """What two builds of one key must share for either's entry to stand in for the other's: the sha256 of each
    output, by role, of the measurements, and of ``process.json``, the process checks' results."""
    return {row.role: row.sha256 for row in entry.outputs}, entry.measurements_sha256, entry.process_sha256


def _mark_unreusable(root: int, entry: PartCacheEntry, other: PartCacheEntry) -> None:
    """Mark the entry of ``entry``'s folder in the open ``root`` not reusable, ``other`` being the store's own entry
    with other results: first the pending conflict record, ``other`` marked not reusable, synced with the folder, so
    from then on the entry is a miss whatever stops the store; then :func:`_finish`. A store killed between the two
    leaves the record, and the next store of the key finishes the mark."""
    folder = os.open(entry.key, _FOLDER, dir_fd=root)
    try:
        if not _pending(folder):
            write_new_at(
                folder, Path(CONFLICT_FILE), _entry_bytes(other.model_copy(update={"reusable": False}))
            )
        _cross(f"cache.conflict_pending({entry.pn})")
        _finish(folder, entry)
    finally:
        os.close(folder)


def _finish(folder: int, entry: PartCacheEntry) -> None:
    """Replace the ``entry.json`` of the open ``folder`` with ``entry`` marked ``reusable: false``, a synced new
    file renamed over it and the folder synced, so a reader finds the old or the new one whole; then remove the
    pending conflict record and sync the folder again."""
    temporary = f".{ENTRY_FILE}.{new_ulid()}"
    write_new_at(folder, Path(temporary), _entry_bytes(entry.model_copy(update={"reusable": False})))
    os.replace(temporary, ENTRY_FILE, src_dir_fd=folder, dst_dir_fd=folder)
    sync_fd(folder)
    with contextlib.suppress(FileNotFoundError):
        os.unlink(CONFLICT_FILE, dir_fd=folder)
    sync_fd(folder)


def _finished_pending(root: int, key: str, document: PartKeyDocument) -> bool:
    """Whether the entry of ``key`` in the open ``root`` holds a pending conflict record, which a killed store
    left: then the mark is finished when its ``entry.json`` reads, and left pending, still a miss, when it doesn't.
    Under the store lock."""
    try:
        folder = os.open(key, _FOLDER, dir_fd=root)
    except OSError:
        return False  # the lookup that follows tells what is there
    try:
        if not _pending(folder):
            return False
        try:
            _, entry = _entry_in(folder, key, document)
        except (_Damaged, ValidationError, OSError):
            return True
        _finish(folder, entry)
        return True
    finally:
        os.close(folder)


@dataclass(frozen=True)
class _Surveyed:
    """An entry folder as eviction finds it: damaged, or its part number and the order of its age."""

    name: str
    pn: str | None = None
    at: tuple[datetime, str] | None = None


def evict(cache: PartCache, pns: Collection[str] | None = None, keep: int = KEEP) -> Evicted:
    """Evict entries, under the store lock: of each part number of ``pns``, or of every one when None, each damaged
    entry whatever its age and each past the ``keep`` newest by ``at``, then by the job that made it. An entry
    folder whose ``entry.json`` doesn't read, or whose ``at`` names no instant, is damaged and removed whatever its
    part number; an entry's files are checked whatever its ``reusable``. Each evicted entry is first renamed to an
    :data:`EVICT_PREFIX` name, out of the key namespace, and the root synced, then removed, so an eviction killed
    while it removes leaves a miss, never a partial entry at its key. Every eviction also removes each
    :data:`EVICT_PREFIX` folder an earlier one left, and over the whole cache each temporary folder of a store that
    no process holds, which a crash left. Nothing is removed when ``part-cache/`` doesn't exist.
    ``LinkedFolderError`` when a folder on the way to it is a link, ``StorageBusyError`` when the store lock isn't
    free in time. A caller that holds the store lock already runs :func:`evict_held`."""
    root = cache.open(create=False)
    if root is None:
        return Evicted()
    try:
        progress = Eviction()
        with hold_store_lock(cache.common_dir, cache.project_id):
            evict_held(root, progress, pns, keep)
        return progress.done()
    finally:
        os.close(root)


@dataclass
class Eviction:
    """What an eviction has done so far, as :class:`Evicted` names it; a caller of :func:`evict_held` keeps it when
    a failure stops the eviction. Only what this eviction did is in it: a folder already gone when it came to remove
    it, such as a store's temporary folder that its store removed, is in no list."""

    entries: list[str] = field(default_factory=list)
    swept: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)

    def done(self) -> Evicted:
        return Evicted(tuple(self.entries), tuple(self.swept), tuple(self.failed))


def evict_held(root: int, progress: Eviction, pns: Collection[str] | None = None, keep: int = KEEP) -> None:
    """Evict as :func:`evict` does, for a caller that holds the project's store lock, in ``root``, the open
    ``part-cache/`` folder (:meth:`PartCache.open`), recording in ``progress`` what it did. An ``OSError`` that stops
    it, such as a failed listing or sync, leaves ``progress`` holding what was done before."""
    _evict_in(root, progress, pns, keep)
    if progress.entries or progress.swept or progress.failed:
        sync_fd(root)


def _evict_in(root: int, progress: Eviction, pns: Collection[str] | None, keep: int) -> None:
    names = sorted(os.listdir(root))
    left = [
        name for name in names if name.startswith(EVICT_PREFIX) or (pns is None and _abandoned(root, name))
    ]
    damaged: list[str] = []
    ages: dict[str, list[tuple[tuple[datetime, str], str]]] = {}
    for surveyed in _surveys(root, names, pns):
        if surveyed.pn is None or surveyed.at is None:
            damaged.append(surveyed.name)
        else:
            ages.setdefault(surveyed.pn, []).append((surveyed.at, surveyed.name))
    past = [name for rows in ages.values() for _, name in sorted(rows, reverse=True)[keep:]]
    _cross("cache.evict_selected")
    moved = _moved_out(root, sorted({*damaged, *past}), progress)
    for name in left:
        removed = _remove_at(root, name)
        if removed is not None:
            (progress.swept if removed else progress.failed).append(name)
    progress.failed.extend(hidden for hidden in moved if _remove_at(root, hidden) is False)


def _moved_out(root: int, keys: Sequence[str], progress: Eviction) -> list[str]:
    """Rename each entry folder of ``keys`` in the open ``root`` to a new :data:`EVICT_PREFIX` name, then sync
    ``root``: the new names. Each key renamed joins ``progress.entries``, and each that couldn't be renamed, which
    stays and isn't evicted, ``progress.failed``."""
    moved: list[str] = []
    for key in keys:
        hidden = f"{EVICT_PREFIX}{new_ulid()}"
        try:
            os.rename(key, hidden, src_dir_fd=root, dst_dir_fd=root)
        except FileNotFoundError:
            continue
        except OSError:
            progress.failed.append(key)
            continue
        progress.entries.append(key)
        moved.append(hidden)
    if moved:
        sync_fd(root)
    return moved


def _surveys(root: int, names: Sequence[str], pns: Collection[str] | None) -> Iterator[_Surveyed]:
    for name in names:
        if not name.startswith("."):
            surveyed = _survey(root, name, pns)
            if surveyed is not None:
                yield surveyed


def _survey(root: int, name: str, pns: Collection[str] | None) -> _Surveyed | None:
    """The entry folder ``name`` of the open ``root``: damaged when its ``entry.json`` doesn't read or, for a part
    number eviction covers, the entry isn't its own key document's or its files don't verify, whatever its
    ``reusable``, or its ``at`` names no instant; None for another part number's entry."""
    try:
        folder = os.open(name, _FOLDER, dir_fd=root)
    except FileNotFoundError:
        return None
    except OSError:
        return _Surveyed(name)
    try:
        entry = _entry_of(_read(folder, ENTRY_FILE, None, ENTRY_CAP))
        if pns is not None and entry.pn not in pns:
            return None
        _check_entry(entry, name, entry.key_document)
        _payloads(folder, entry)
        at = datetime.fromisoformat(entry.at)  # the schema takes a :60 second and a 30 February
    except (_Damaged, ValueError, OSError):  # ValidationError is a ValueError
        return _Surveyed(name)
    finally:
        os.close(folder)
    return _Surveyed(name, entry.pn, (at, entry.made_by.job))


def _abandoned(root: int, name: str) -> bool:
    """Whether ``name`` in the open ``root`` is a temporary folder that a crashed store left: named as one, and
    held by no process's ``flock``. Called under the store lock, which every store takes to make and claim one."""
    if not name.startswith((STORE_PREFIX, DISPLACED_PREFIX)):
        return False
    try:
        folder = os.open(name, _FOLDER, dir_fd=root)
    except FileNotFoundError:
        return False
    except OSError:
        return True  # a link or a file under a temporary name is nothing a store holds
    try:
        fcntl.flock(folder, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    finally:
        os.close(folder)
    return True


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


def _remove_at(root: int, name: str) -> bool | None:
    """Remove ``name`` in the open ``root``: a folder and what it holds, never through a link, or anything else
    by its own name. True when this call removed it, None when nothing was there to remove, and False when its
    removal failed, in part or whole."""
    try:
        mode = os.stat(name, dir_fd=root, follow_symlinks=False).st_mode
    except FileNotFoundError:
        return None
    except OSError:
        return False
    failures: list[BaseException] = []

    def failed(_function: object, _path: object, failure: BaseException) -> None:
        if not isinstance(failure, FileNotFoundError):
            failures.append(failure)

    try:
        if stat.S_ISDIR(mode):
            shutil.rmtree(name, dir_fd=root, onexc=failed)
        else:
            os.unlink(name, dir_fd=root)
    except FileNotFoundError:
        pass
    except OSError as failure:
        failures.append(failure)
    return not failures
