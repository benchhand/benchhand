# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Live-job pins, ``<C>/pins/<job-ulid>.json`` (design-v8.7 §§1, 9 Ownership; M5.2, bead bhn-dvcjf.2) [C-07].

A job that will point to files under ``<C>/large/`` names them in its pin (``store/live-job-pin``) with
:func:`pin_large`, and removes it with :func:`unpin_large` when it ends. The pin also names the job's owner
process, as a job directory's ``owner.json`` does, so a pin that a killed job left is judged by the same rules
(:func:`~benchhand_core.jobs.staging.judge_owner_record`): while its owner runs, or can't be judged here (another
host, no start identity), the pin is *live* and benchhand gc keeps every file it names, from any worktree, since
``<C>`` is in git's common dir. Once its owner is gone the pin is *stale*, and gc removes it.

A pin is written whole or not at all: a synced temporary file renamed over ``<job>.json``, then the folder synced,
under the project's store lock, once every file it names is checked to be there (:func:`pin_large`). benchhand gc
holds that lock from its reading of the pins through its last delete, so a pin is either read by a gc, which then
keeps what it names, or written after that gc ended, when what it names is checked again.
:func:`read_pins` reads every pin for gc, under the project's store lock; a pin that isn't a regular file of its
contract, or whose ``job`` isn't its file name, can't be read, and gc stops with ``gc.root_unreadable``. A dot
name is a writer's temporary file and is skipped."""

from __future__ import annotations

import contextlib
import errno
import os
import socket
import stat
from collections.abc import Collection, Iterator
from dataclasses import dataclass
from typing import Final

from benchhand_contracts.models.store.live_job_pin_schema import LiveJobPin
from pydantic import ValidationError

from benchhand_core.jobs.identity import process_identity
from benchhand_core.jobs.staging import StagingState, judge_owner_record
from benchhand_core.kernel.attach import LARGE_DIR, open_large_file
from benchhand_core.middleware.digest import canonical_json
from benchhand_core.project.store import Store, project_store_dir
from benchhand_core.project.ulid import is_ulid
from benchhand_core.storage.atomic import write_atomic_at
from benchhand_core.storage.inside import open_folder_below
from benchhand_core.storage.lock import hold_store_lock

__all__ = [
    "PIN_FORMAT",
    "PINS_DIR",
    "MissingLargeError",
    "PinUnreadableError",
    "Pins",
    "pin_large",
    "read_pins",
    "remove_stale_pins",
    "unpin_large",
]

PINS_DIR: Final = "pins"
PIN_FORMAT: Final = "benchhand.live-job-pin/1"
PIN_MAX_BYTES: Final = 1 << 20
"""The most bytes of a pin read: 10,000 names of 66 bytes, and its owner."""
_SUFFIX: Final = ".json"
_FILE: Final = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC


class PinUnreadableError(OSError):
    """A pin, or the pins folder, that can't be read: the name of the file or folder."""


class MissingLargeError(Exception):
    """A pin named files that aren't under ``<C>/large/``, perhaps removed by gc before the pin could be written:
    ``missing``, their sha256, sorted."""

    def __init__(self, missing: tuple[str, ...]) -> None:
        super().__init__(f"no file under large/ for {', '.join(missing)}")
        self.missing = missing


@dataclass(frozen=True)
class Pins:
    """What the pins name: ``live``, the sha256 of each file a live pin names; ``stale``, the file name of each pin
    whose owner is gone."""

    live: frozenset[str] = frozenset()
    stale: tuple[str, ...] = ()


@contextlib.contextmanager
def _pins_folder(store: Store, project_id: str, *, create: bool) -> Iterator[int | None]:
    relative = project_store_dir(store, project_id).relative_to(store.common_dir)
    fd = open_folder_below(store.common_dir, [*relative.parts, PINS_DIR], create=create)
    try:
        yield fd
    finally:
        if fd is not None:
            os.close(fd)


def pin_large(store: Store, project_id: str, job_id: str, large: Collection[str]) -> None:
    """Write the pin of the job ``job_id``, owned by this process, naming the sha256 of each file under
    ``<C>/large/`` in ``large``: a new pin, or one that replaces the job's earlier pin. It is written under the
    project's store lock, which benchhand gc holds from its reading of the pins through its last delete, and only
    once each file it names is a regular file under ``<C>/large/``: a file gc removed before the pin could be
    written is never reserved. ``MissingLargeError``, with nothing written, names each file that isn't there; the
    job installs those bytes again, then pins. ``ValueError`` for a job id that isn't a ULID or a name that isn't a
    sha256; ``LinkedFolderError`` when a folder on the way is a link; ``StorageBusyError`` when the lock isn't free
    in time. The caller doesn't hold the store lock."""
    if not is_ulid(job_id):
        raise ValueError("a pin is named by its job's ULID")
    pid = os.getpid()
    pin = LiveJobPin.model_validate(
        {
            "format": PIN_FORMAT,
            "job": job_id,
            "owner": {
                "format": "benchhand.job-owner/1",
                "pid": pid,
                "start_time": process_identity(pid) or "unknown",
                "host": socket.gethostname() or "unknown",
            },
            "large": sorted(set(large)),
        }
    )
    data = canonical_json(pin.model_dump(mode="json", by_alias=True))
    with hold_store_lock(store.common_dir, project_id):
        missing = _missing(store, project_id, pin.large)
        if missing:
            raise MissingLargeError(missing)
        with _pins_folder(store, project_id, create=True) as folder:
            assert folder is not None  # made when missing
            write_atomic_at(folder, f"{job_id}{_SUFFIX}", data)


def _missing(store: Store, project_id: str, large: Collection[str]) -> tuple[str, ...]:
    """Each name of ``large`` that is no regular file under ``<C>/large/``, no link followed."""
    if not large:
        return ()
    relative = project_store_dir(store, project_id).relative_to(store.common_dir)
    folder = open_folder_below(store.common_dir, [*relative.parts, LARGE_DIR])
    if folder is None:
        return tuple(sorted(large))
    try:
        return tuple(name for name in sorted(large) if not _regular_at(folder, name))
    finally:
        os.close(folder)


def _regular_at(folder: int, name: str) -> bool:
    """Whether ``name`` is a regular file in ``folder``, ``<C>/large/``, or in the quarantine gc moved it to, where
    a reader still finds it and the next gc puts it back once this pin names it."""
    try:
        fd = open_large_file(folder, name)
    except FileNotFoundError:
        return False
    except OSError as failure:
        if failure.errno == errno.ELOOP:  # a link, which no reader follows
            return False
        raise
    try:
        return stat.S_ISREG(os.fstat(fd).st_mode)
    finally:
        os.close(fd)


def unpin_large(store: Store, project_id: str, job_id: str) -> None:
    """Remove the pin of the job ``job_id``, when there is one, and sync the folder. No lock is taken: a removal
    only takes a root away, and a gc that read the pin before keeps what it names in that pass. ``ValueError`` for
    a job id that isn't a ULID."""
    if not is_ulid(job_id):
        raise ValueError("a pin is named by its job's ULID")
    with _pins_folder(store, project_id, create=False) as folder:
        if folder is None:
            return
        try:
            os.unlink(f"{job_id}{_SUFFIX}", dir_fd=folder)
        except FileNotFoundError:
            return
        os.fsync(folder)


def read_pins(store: Store, project_id: str) -> Pins:
    """Every pin of the project, judged by its owner: :class:`Pins`. ``PinUnreadableError`` when the folder or a
    pin can't be read."""
    try:
        with _pins_folder(store, project_id, create=False) as folder:
            if folder is None:
                return Pins()
            names = sorted(name for name in os.listdir(folder) if not name.startswith("."))
            live: set[str] = set()
            stale: list[str] = []
            for name in names:
                pin = _pin(folder, name)
                if judge_owner_record(pin.owner.model_dump(mode="json")).state is StagingState.stale:
                    stale.append(name)
                else:
                    live.update(pin.large)
    except PinUnreadableError:
        raise
    except OSError as failure:
        raise PinUnreadableError(PINS_DIR) from failure
    return Pins(frozenset(live), tuple(stale))


def _pin(folder: int, name: str) -> LiveJobPin:
    """The pin ``name`` of the open pins ``folder``, held to its contract and its file name."""
    try:
        fd = os.open(name, _FILE, dir_fd=folder)
    except OSError as failure:
        raise PinUnreadableError(name) from failure
    try:
        found = os.fstat(fd)
        if not stat.S_ISREG(found.st_mode) or found.st_size > PIN_MAX_BYTES:
            raise PinUnreadableError(name)
        data = os.read(fd, PIN_MAX_BYTES + 1)
    finally:
        os.close(fd)
    try:
        pin = LiveJobPin.model_validate_json(data, strict=True)
    except ValidationError:
        raise PinUnreadableError(name) from None
    if name != f"{pin.job}{_SUFFIX}":
        raise PinUnreadableError(name)
    return pin


def remove_stale_pins(
    store: Store, project_id: str, names: Collection[str], removed: list[str] | None = None
) -> tuple[str, ...]:
    """Remove each pin of ``names`` that :func:`read_pins` found stale, under the store lock the caller holds: the
    names this call removed, in order, each appended to ``removed`` too as it goes; the folder synced after. A pin
    already gone is skipped; any other failure, of a removal or the sync, raises ``OSError`` with ``removed``
    holding the pins removed before it."""
    done = [] if removed is None else removed
    start = len(done)
    with _pins_folder(store, project_id, create=False) as folder:
        if folder is None:
            return ()
        for name in sorted(names):
            try:
                os.unlink(name, dir_fd=folder)
            except FileNotFoundError:
                continue
            done.append(name)
        if len(done) > start:
            os.fsync(folder)
    return tuple(done[start:])
