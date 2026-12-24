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
- :func:`store` writes a part's verified kernel results to a temporary folder ``.store-<ulid>`` in ``part-cache/``,
  each file synced, then renames it into place under the project's store lock, never over anything there, and
  syncs ``part-cache/``. The temporary folder is made under the lock and holds the store's ``flock`` until the
  store ends, so :func:`evict` tells a crashed store's folder, which no process holds, from a live one. An entry
  already in place that reads back sound is kept. With the same output digests and ``measurements_sha256``, the
  store is dropped and reports nothing; with others, the kept entry is marked ``reusable: false`` and the store
  reports ``conflict`` [C-41], so later builds of that key build the part. An entry marked not reusable is kept. A
  damaged one is renamed aside, replaced and removed. The caller stores only a part whose kernel outputs it
  verified; a failed kernel run is never stored.
- :func:`evict` keeps the 5 newest entries of each part number by ``at``, and removes the rest and every damaged
  entry, under the store lock. Over the whole cache it also removes a temporary folder a crashed store left. A
  lookup that loses its entry meanwhile fails its check and misses.

The pause points ``cache.reading(<pn>)``, ``cache.entry_written(<pn>)`` and ``cache.renamed(<pn>)`` serve the
fault tests (design-v8.7 §14, WB27, WB28 and WB30).

Not here: large outputs in ``<C>/large/`` (decision 42 isn't on main, so every output is held in the entry), and
the ``benchhand gc`` command that runs :func:`evict` over the whole cache."""

from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import os
import shutil
import stat
from collections.abc import Collection, Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

from benchhand_contracts import Finding, violations
from benchhand_contracts.models.store.part_cache_entry_schema import PartCacheEntry, PartCacheOutput
from benchhand_contracts.models.store.part_key_schema import PartKeyDocument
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
    "CachedOutput",
    "Evicted",
    "Hit",
    "KernelResult",
    "Miss",
    "PartCache",
    "Stored",
    "evict",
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
KEEP: Final = 5
"""The entries of one part number eviction keeps, the newest by ``at`` (design-v8.7 §9 Eviction) [E]."""
STORE_PREFIX: Final = ".store-"
DISPLACED_PREFIX: Final = ".displaced-"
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
    """What a store did: ``stored`` a new entry, ``replaced`` a damaged one, ``kept`` the one already there, which
    holds the same outputs and measurements or was already marked not reusable, or ``conflict``: kept the one
    there, which holds other outputs or measurements, and marked it not reusable."""

    key: str
    outcome: str


@dataclass(frozen=True)
class Evicted:
    """What an eviction removed: the key of each entry, damaged or past its part number's newest :data:`KEEP`, and
    the name of each temporary folder a crashed store left."""

    entries: tuple[str, ...] = ()
    swept: tuple[str, ...] = ()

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
        return _lookup_in(root, key, document, reading=f"cache.reading({document.pn})")
    finally:
        os.close(root)


def _lookup_in(root: int, key: str, document: PartKeyDocument, *, reading: str | None = None) -> Hit | Miss:
    """The verified entry of ``key`` in the open ``root``; ``reading`` names the point crossed once its folder is
    open, before it is checked."""
    try:
        folder = os.open(key, _FOLDER, dir_fd=root)
    except FileNotFoundError:
        return Miss()
    except OSError as failure:
        return _damaged(document.pn, key, f"its folder can't be opened ({failure.strerror})")
    try:
        if reading is not None:
            _cross(reading)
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
    temporary = f"{STORE_PREFIX}{new_ulid()}"
    try:
        folder = _claim(cache, root, temporary)
        try:
            _write_entry(folder, cache.folder / temporary, entry, result)
            _cross(f"cache.entry_written({entry.pn})")
            with hold_store_lock(cache.common_dir, cache.project_id):
                outcome = _place(root, temporary, entry, result.document)
            sync_fd(root)
            _cross(f"cache.renamed({entry.pn})")
            return Stored(key, outcome)
        finally:
            os.close(folder)
    finally:
        _remove_at(root, temporary)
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
    try:
        return PartCacheEntry.model_validate(value)
    except ValidationError as failure:
        raise ValueError(f"no part-cache entry holds this result: {failure.errors()[0]['msg']}") from failure


def _now() -> str:
    """The UTC time now, to the millisecond, as ``at`` records it: eviction orders one part number's entries by it."""
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _entry_bytes(entry: PartCacheEntry) -> bytes:
    """``entry.json``'s bytes: JSON that keeps each number's type and sign, ``3.0`` and ``-0.0`` as written, so
    the key document it holds reads back with the key it was stored under. RFC 8785 would write them ``3`` and
    ``0``."""
    document = entry.model_dump(mode="json", by_alias=True, exclude_none=True)
    text = json.dumps(document, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"))
    return text.encode()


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
    write_new_at(folder, temporary / ENTRY_FILE, _entry_bytes(entry))


def _place(root: int, temporary: str, entry: PartCacheEntry, document: PartKeyDocument) -> str:
    """Rename ``temporary`` to the folder of ``entry``'s key in the open ``root``, under the store lock, never over
    anything there. A sound entry there is kept: as it is when it holds ``entry``'s output digests and
    measurements, else marked not reusable (``conflict``). An unreusable one is kept, and a damaged one replaced."""
    key = entry.key
    if _published(root, temporary, key):
        return "stored"
    found = _lookup_in(root, key, document)
    if isinstance(found, Hit):
        if _results(found.entry) == _results(entry):
            return "kept"
        _mark_unreusable(root, found.entry)
        return "conflict"
    if found.finding is None:
        return "kept"
    displaced = f"{DISPLACED_PREFIX}{new_ulid()}"
    os.rename(key, displaced, src_dir_fd=root, dst_dir_fd=root)
    os.rename(temporary, key, src_dir_fd=root, dst_dir_fd=root)
    _remove_at(root, displaced)
    return "replaced"


def _results(entry: PartCacheEntry) -> tuple[dict[str, str], str]:
    """What two builds of one key must share for either's entry to stand in for the other's: the sha256 of each
    output, by role, and of the measurements."""
    return {row.role: row.sha256 for row in entry.outputs}, entry.measurements_sha256


def _mark_unreusable(root: int, entry: PartCacheEntry) -> None:
    """Replace the ``entry.json`` of ``entry``'s folder in the open ``root`` with one marked ``reusable: false``: a
    synced new file renamed over it, then the folder synced, so a reader finds the old or the new one whole."""
    folder = os.open(entry.key, _FOLDER, dir_fd=root)
    try:
        temporary = f".{ENTRY_FILE}.{new_ulid()}"
        write_new_at(folder, Path(temporary), _entry_bytes(entry.model_copy(update={"reusable": False})))
        os.replace(temporary, ENTRY_FILE, src_dir_fd=folder, dst_dir_fd=folder)
        sync_fd(folder)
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
    folder whose ``entry.json`` doesn't read is damaged and removed whatever its part number. Over the whole cache,
    each temporary folder of a store that no process holds, which a crash left, is removed too. Nothing is removed
    when ``part-cache/`` doesn't exist. ``LinkedFolderError`` when a folder on the way to it is a link,
    ``StorageBusyError`` when the store lock isn't free in time."""
    root = cache.open(create=False)
    if root is None:
        return Evicted()
    try:
        with hold_store_lock(cache.common_dir, cache.project_id):
            found = _evict_in(root, pns, keep)
        if found.entries or found.swept:
            sync_fd(root)
        return found
    finally:
        os.close(root)


def _evict_in(root: int, pns: Collection[str] | None, keep: int) -> Evicted:
    names = sorted(os.listdir(root))
    swept = tuple(name for name in names if pns is None and _abandoned(root, name))
    damaged: list[str] = []
    ages: dict[str, list[tuple[tuple[datetime, str], str]]] = {}
    for surveyed in _surveys(root, names, pns):
        if surveyed.pn is None or surveyed.at is None:
            damaged.append(surveyed.name)
        else:
            ages.setdefault(surveyed.pn, []).append((surveyed.at, surveyed.name))
    past = [name for rows in ages.values() for _, name in sorted(rows, reverse=True)[keep:]]
    entries = tuple(sorted({*damaged, *past}))
    for name in (*swept, *entries):
        _remove_at(root, name)
    return Evicted(entries, swept)


def _surveys(root: int, names: Sequence[str], pns: Collection[str] | None) -> Iterator[_Surveyed]:
    for name in names:
        if not name.startswith("."):
            surveyed = _survey(root, name, pns)
            if surveyed is not None:
                yield surveyed


def _survey(root: int, name: str, pns: Collection[str] | None) -> _Surveyed | None:
    """The entry folder ``name`` of the open ``root``: damaged when its ``entry.json`` doesn't read or, for a part
    number eviction covers, the entry fails the lookup check against its own key document; None for another part
    number's entry."""
    try:
        folder = os.open(name, _FOLDER, dir_fd=root)
    except FileNotFoundError:
        return None
    except OSError:
        return _Surveyed(name)
    try:
        entry = _entry_of(_read(folder, ENTRY_FILE, None, ENTRY_CAP))
    except (_Damaged, ValidationError, OSError):
        return _Surveyed(name)
    finally:
        os.close(folder)
    if pns is not None and entry.pn not in pns:
        return None
    checked = _lookup_in(root, name, entry.key_document)
    if isinstance(checked, Miss) and checked.finding is not None:
        return _Surveyed(name)
    return _Surveyed(name, entry.pn, (datetime.fromisoformat(entry.at), entry.made_by.job))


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
