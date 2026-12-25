# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Slots: where a write moves the file it replaces (design-v8.7 §5, Write plans steps 2 and 3; bead bhn-gp6tx.3)
[FI-1, FI-2].

A slot lives under ``.benchhand/recovered/<plan-ulid>/``: the slot record ``<attempt-ulid>.json``, the slot
folder ``<attempt-ulid>/``, which holds the displaced file under its own base name, and the check record
``<attempt-ulid>.check.json``. :func:`displace` writes the record, synced, before it makes the folder and renames
the path into it, so no slot is ever reused and a kill between the rename and the hash is seen on the next replay.
:func:`check` hashes the displaced file; when it differs from start, an editor saved in between, and the file is
linked back to its path. The slot keeps its name either way, so an editor's later writes through a descriptor it
opened before land in a named file [E4, E10].

A displaced entry that isn't a regular file, such as a folder a checkout put at the path between the classification
and the rename, is put back by :func:`put_back_other` and never replaced by the goal.

A write on a file system without a no-replace rename installs its goal by a hard link, and keeps the goal's other
name as ``kept-<ulid>/<path>`` beside the plan's slots (:func:`retained_goal`), the path's own folders made below
``kept-<ulid>/``, so :func:`retained_goals` reads back which path each kept goal is of: it holds no slot record,
since nothing at the path was displaced into it. A one-path write before bead bhn-gp6tx.2 kept it as
``goal-<ulid>/<base name>``, which names no folder of its path; :func:`retained_goals` reads both, and takes the
legacy one's path from the plan's records when they name it. Each goal folder holds one expected name, a regular
file at most :data:`GOAL_DEPTH` folders down; anything else there is skipped with ``recovered.goal_skipped``, so
neither ``recovered list`` nor ``clear`` stops at it, and ``clear`` leaves it.

The folders a write keeps its plans and its slots in follow a :class:`Layout`: :data:`PROJECT` for a project
folder, and :data:`LIBRARY` for the machine library, whose writes are one-path writes.

Every rename and link here goes through folder descriptors, each folder opened from the one above it with no link
followed (:func:`~benchhand_core.storage.inside.open_folder_below`): a folder on the way to the path, or
``.benchhand/recovered/`` and the plan's folder in it, that is a link or not a folder is ``write.path_outside``, and
nothing moves, even when a checkout swapped the link in after the caller looked.

A one-path write's slots have ``plan_kind`` single; a multi-file write plan's (:mod:`~benchhand_core.project.plan`,
bead bhn-gp6tx.2) name its operation and direction, and the commit that holds start.

Nothing here unlinks a name that holds a user's bytes. The only names removed are benchhand's own: a slot record
whose rename never happened, and an empty slot folder. ``benchhand recovered clear`` is the only remover of a
slot or a kept goal."""

from __future__ import annotations

import contextlib
import errno
import hashlib
import json
import os
import re
import stat
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any

import pydantic
from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.store.slot_check_schema import PutBack, SlotCheck
from benchhand_contracts.models.store.slot_schema import Direction, SlotPlanKind, SlotRecord
from benchhand_contracts.validation import violations

from benchhand_core.middleware.digest import canonical_json
from benchhand_core.project.faults import fault_point
from benchhand_core.project.formats import dispatch
from benchhand_core.project.ulid import is_ulid, new_ulid
from benchhand_core.storage.atomic import kept_names_in, rename_new_at, sync_fd, sync_folder, write_new
from benchhand_core.storage.inside import LinkedFolderError, open_folder_at, open_folder_below, read_regular

__all__ = [
    "CROSS_DEVICE",
    "GOAL_DEPTH",
    "GOAL_SKIPPED",
    "LIBRARY",
    "OTHER",
    "OVERSIZE",
    "PATH_OUTSIDE",
    "PROJECT",
    "RECORD_INVALID",
    "RECOVERED_DIR",
    "SLOT_FORMAT",
    "TMP_DIR",
    "Goals",
    "KeptGoal",
    "Layout",
    "Observed",
    "PathOutsideError",
    "PlanRef",
    "Slot",
    "check",
    "contained",
    "cross_device",
    "discard_goal",
    "displace",
    "displace_record",
    "is_regular",
    "observe",
    "observe_at",
    "observe_below",
    "path_outside",
    "plan_ids",
    "put_back_other",
    "move_back",
    "read_goals",
    "read_record",
    "read_slots",
    "record_invalid",
    "remove_unfilled",
    "retained_goal",
    "retained_goals",
    "slots_named",
    "sync_displaced",
    "sync_nearest",
]

CROSS_DEVICE = "write.cross_device"
GOAL_SKIPPED = "recovered.goal_skipped"
PATH_OUTSIDE = "write.path_outside"
RECORD_INVALID = "write.record_invalid"
RECOVERED_DIR = ".benchhand/recovered"
TMP_DIR = ".benchhand/tmp"
SLOT_FORMAT = "benchhand.slot/1"
CHECK_FORMAT = "benchhand.slot-check/1"
SLOT_SCHEMA = "https://benchhand.dev/contracts/store/slot.schema.json"
CHECK_SCHEMA = "https://benchhand.dev/contracts/store/slot-check.schema.json"
NO_COMMIT = "none"
_RECORD_SUFFIX = ".json"
_CHECK_SUFFIX = ".check.json"
_RECORD_CAP = 64 * 1024  # bytes of a slot or check record read; one holds a path and a few hashes
_CHUNK = 1024 * 1024
# A FIFO opens at once instead of waiting for a writer, and the fstat of the descriptor refuses it.
_READ = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
_GOAL_PREFIX = "goal-"  # a one-path write's before bead bhn-gp6tx.2: goal-<ulid>/<base name>
_KEPT_PREFIX = "kept-"  # kept-<ulid>/<path>
GOAL_DEPTH = 32
"""How many folders down a goal folder's one kept name may be, its path's own folders: a path deeper than this is
not a project path a plan writes."""
_CONTROL = re.compile("[\x00-\x1f\x7f]")
OTHER = "other"
"""What :func:`observe` reports for a name that holds no regular file, such as a folder or a link: it never equals
a sha256, so it classifies as an editor's change."""
OVERSIZE = "oversize"
"""What :func:`observe` reports for a regular file past the read's ``limit``, which it stops reading: it never
equals a sha256 either."""


@dataclass(frozen=True)
class Layout:
    """Where a write keeps its plan folders and its slots, relative to the folder it writes in: ``tmp`` holds
    ``write-<ulid>/``, and ``recovered`` the slots (design-v8.7 §5, One-path writes)."""

    tmp: str
    recovered: str

    @property
    def recovered_parts(self) -> tuple[str, ...]:
        """The names of ``recovered`` below the folder, as :func:`contained` opens them."""
        return tuple(PurePosixPath(self.recovered).parts)


PROJECT = Layout(TMP_DIR, RECOVERED_DIR)
"""A project folder: ``.benchhand/tmp/`` and ``.benchhand/recovered/``."""
LIBRARY = Layout(".tmp", "recovered")
"""The machine library's folder, ``~/.config/benchhand/``: ``.tmp/`` and ``recovered/``."""


@dataclass(frozen=True)
class PlanRef:
    """A plan by its ULID and the layout its folders follow."""

    plan_id: str
    layout: Layout = PROJECT

    @property
    def parts(self) -> tuple[str, ...]:
        """The plan's folder of slots below the folder it writes in."""
        return (*self.layout.recovered_parts, self.plan_id)

    def plan_dir(self, folder: Path) -> Path:
        return folder / self.layout.recovered / self.plan_id


@dataclass(frozen=True)
class Observed:
    """What a name holds: the sha256 of the regular file there, ``OTHER`` for anything else, or None when the name
    is absent; and the file's permission bits and identity, when it is a regular file."""

    sha256: str | None
    mode: int | None = None
    identity: tuple[int, int] | None = None


def observe(path: Path, limit: int | None = None) -> Observed:
    """Hash the file at ``path``, following no link, and read its mode and identity from the descriptor it hashed.
    With ``limit``, it reads at most ``limit`` bytes and one more: a longer file is ``OVERSIZE``, with its mode and
    identity."""
    return _observed(lambda: os.open(path, _READ), limit)


def observe_at(folder_fd: int, name: str, limit: int | None = None) -> Observed:
    """:func:`observe` of ``name`` in the open folder ``folder_fd``."""
    return _observed(lambda: os.open(name, _READ, dir_fd=folder_fd), limit)


def observe_below(folder: Path, path: str, limit: int | None = None) -> Observed:
    """:func:`observe` of the project path ``path`` below ``folder``, through its folder's descriptor, each folder
    opened with no link followed: nothing when a folder above it is missing, and ``PathOutsideError`` when one is a
    link or not a folder, so a read never follows a folder swapped for a link."""
    parts = PurePosixPath(path).parts
    with contained(folder, parts[:-1], path) as fd:
        return Observed(None) if fd is None else observe_at(fd, parts[-1], limit)


def _observed(opener: Callable[[], int], limit: int | None = None) -> Observed:
    try:
        fd = opener()
    except FileNotFoundError:
        return Observed(None)
    except OSError as failed:
        if failed.errno == errno.ELOOP:
            return Observed(OTHER)
        raise
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            return Observed(OTHER)
        hashed = _hash(fd, limit)
    finally:
        os.close(fd)
    return Observed(hashed, stat.S_IMODE(info.st_mode), (info.st_dev, info.st_ino))


def _hash(fd: int, limit: int | None) -> str:
    """The sha256 of what ``fd`` holds, or ``OVERSIZE`` once it gave more than ``limit`` bytes."""
    digest = hashlib.sha256()
    taken = 0
    while chunk := os.read(fd, _CHUNK if limit is None else min(_CHUNK, limit + 1 - taken)):
        taken += len(chunk)
        if limit is not None and taken > limit:
            return OVERSIZE
        digest.update(chunk)
    return digest.hexdigest()


@dataclass(frozen=True)
class Slot:
    """One slot of a plan in the folder ``folder``, a project's or the machine library's: its record and, once it
    was checked, its check record."""

    folder: Path
    plan_id: str
    attempt_id: str
    record: SlotRecord
    check: SlotCheck | None = None
    layout: Layout = PROJECT

    @property
    def plan_dir(self) -> Path:
        return self.folder / self.layout.recovered / self.plan_id

    @property
    def record_path(self) -> Path:
        return self.plan_dir / f"{self.attempt_id}{_RECORD_SUFFIX}"

    @property
    def check_path(self) -> Path:
        return self.plan_dir / f"{self.attempt_id}{_CHECK_SUFFIX}"

    @property
    def parts(self) -> tuple[str, ...]:
        """The slot folder's names below the project folder, as :func:`contained` opens them."""
        return (*self.layout.recovered_parts, self.plan_id, self.attempt_id)

    @property
    def slot_dir(self) -> Path:
        return self.plan_dir / self.attempt_id

    @property
    def file(self) -> Path:
        """The displaced file's name in the slot folder: the path's own base name."""
        return self.slot_dir / Path(self.record.path).name

    @property
    def shown(self) -> str:
        """The displaced file's name relative to the project folder, as a finding names it."""
        return self.file.relative_to(self.folder).as_posix()

    def filled(self) -> bool:
        """Whether the rename into the slot happened: the displaced entry is in the slot folder. A slot folder that
        is empty comes from a kill between its ``mkdir`` and the rename."""
        return os.path.lexists(self.file)


def is_regular(path: Path) -> bool:
    """Whether ``path`` names a regular file, following no link."""
    try:
        return stat.S_ISREG(os.lstat(path).st_mode)
    except FileNotFoundError:
        return False


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class PathOutsideError(Exception):
    """A folder on the way to the project path ``path``, or to its slot, is a link or not a folder, so a step there
    could leave the project folder."""

    def __init__(self, path: str) -> None:
        super().__init__(path)
        self.path = path


@contextlib.contextmanager
def contained(
    folder: Path, parts: tuple[str, ...], path: str, *, create: bool = False, sync_above: bool = False
) -> Iterator[int | None]:
    """The open folder ``folder/parts``, each folder of ``parts`` opened with no link followed, and made first with
    ``create``; None when one is missing. With ``sync_above``, each folder that holds the next is synced on the way,
    the barrier an install keeps before it puts a file in the last one, since a folder an earlier run made may still
    wait for the sync of the folder above it. ``PathOutsideError`` for the project path ``path`` when one is a link or
    not a folder."""
    try:
        fd = open_folder_below(folder, parts, create=create, sync_above=sync_above)
    except LinkedFolderError as failed:
        raise PathOutsideError(path) from failed
    try:
        yield fd
    finally:
        if fd is not None:
            os.close(fd)


def path_outside(path: str) -> Finding:
    """``write.path_outside`` for the project path ``path``: nothing moved there."""
    message = (
        f"a folder on the way to {path}, or .benchhand/recovered/, is a link or not a folder, so the write could "
        "leave the project there, and nothing moved; make it a real folder again, then retry"
    )
    return Finding(code=PATH_OUTSIDE, severity=Severity.error, path=path, message=message)


def displace(folder: Path, path: str, plan: PlanRef, *, start: str, start_mode: int) -> Slot | Finding | None:
    """A one-path write's :func:`displace_record`: ``plan_kind`` single, direction resume and ``start_held_by``
    none."""
    record = SlotRecord(
        format=SLOT_FORMAT,
        path=path,
        plan_kind=SlotPlanKind.single,
        direction=Direction.resume,
        start=start,
        start_mode=start_mode,
        start_held_by=NO_COMMIT,
        at=_now(),
    )
    return displace_record(folder, plan, record)


def displace_record(folder: Path, plan: PlanRef, record: SlotRecord) -> Slot | Finding | None:
    """Move the file at ``record.path``, relative to ``folder``, into a fresh slot of plan ``plan``: write the
    slot record, synced, then make the slot folder and rename the path into it, then sync the slot folder, which
    holds the file's new name, before the path's folder, which loses its old one. None when the path, or a folder
    above it, was gone by the rename, which leaves no slot; ``write.cross_device`` when the path is on another file
    system than ``.benchhand/``, and ``write.path_outside`` when a folder on the way to the path or to the slot is a
    link or not a folder; either way nothing moves."""
    slot = Slot(folder, plan.plan_id, new_ulid(), record, layout=plan.layout)
    path = record.path
    try:
        with contained(folder, slot.parts[:-1], path, create=True) as plan_fd:
            assert plan_fd is not None  # each missing folder was made
            write_new(slot.record_path, canonical_json(record.model_dump(mode="json")))
            os.mkdir(slot.attempt_id, dir_fd=plan_fd)
            sync_fd(plan_fd)
    except PathOutsideError:
        return path_outside(path)
    fault_point("slot.made")
    try:
        return _fill(slot)
    except PathOutsideError:
        remove_unfilled(slot, empty_folder=True)
        return path_outside(path)


def _fill(slot: Slot) -> Slot | Finding | None:
    """The rename of the path into the slot folder, each side through its folder's descriptor."""
    parts = PurePosixPath(slot.record.path).parts
    folder = slot.folder
    with (
        contained(folder, slot.parts, slot.record.path) as slot_fd,
        contained(folder, parts[:-1], slot.record.path) as source_fd,
    ):
        if slot_fd is None or source_fd is None:
            remove_unfilled(slot, empty_folder=slot_fd is not None)
            return None
        try:
            os.rename(parts[-1], parts[-1], src_dir_fd=source_fd, dst_dir_fd=slot_fd)
        except OSError as failed:
            if failed.errno not in (errno.ENOENT, errno.EXDEV):
                raise
            remove_unfilled(slot, empty_folder=True)
            return None if failed.errno == errno.ENOENT else cross_device(slot.record.path)
        sync_fd(slot_fd)
        sync_fd(source_fd)
    fault_point("displaced")
    return slot


def sync_displaced(slot: Slot) -> None:
    """Sync both folders of a filled slot's rename again, the slot folder first, then the nearest folder of its path
    that exists: a run that renamed the path into the slot and then failed either sync leaves the move in memory
    only, and its replay, which settles the slot and may retire the intent, must not leave a power loss to take the
    displaced file's only name. ``PathOutsideError`` when a folder on either way is a link or not a folder."""
    with contained(slot.folder, slot.parts, slot.record.path) as slot_fd:
        if slot_fd is not None:
            sync_fd(slot_fd)
    sync_nearest(slot.folder, slot.record.path)


def sync_nearest(folder: Path, path: str) -> None:
    """Sync the nearest folder of the project path ``path`` below ``folder`` that exists, each folder opened with no
    link followed. ``PathOutsideError`` when one on the way is a link or not a folder."""
    parts = PurePosixPath(path).parts[:-1]
    for depth in range(len(parts), -1, -1):
        with contained(folder, parts[:depth], path) as fd:
            if fd is not None:
                sync_fd(fd)
                return


def cross_device(path: str) -> Finding:
    message = (
        f"{path} is on another file system than .benchhand/, so benchhand can't move it aside and replace it; it "
        "was left as it was"
    )
    return Finding(code=CROSS_DEVICE, severity=Severity.error, path=path, message=message)


def remove_unfilled(slot: Slot, *, empty_folder: bool = False) -> None:
    """Remove the record of a slot whose rename never happened, and with ``empty_folder`` its empty folder: both
    are benchhand's own and name no user bytes. A folder that holds anything keeps both."""
    if empty_folder:
        try:
            slot.slot_dir.rmdir()
        except OSError as failed:
            if failed.errno != errno.ENOENT:
                return
    slot.record_path.unlink()
    sync_folder(slot.plan_dir)


def put_back_other(slot: Slot, *, create: bool = True) -> bool:
    """Put a displaced entry that isn't a regular file back at its path, never over anything there: a folder is
    moved back by the no-replace rename, which leaves its slot folder empty, and anything else is linked back, so its
    slot keeps a name. False when the path is taken, or a folder has no no-replace rename on this file system, and
    the entry stays in its slot; and without ``create``, a write's that only replaces a file that exists, when a
    folder of the path is gone, which it doesn't make again. ``PathOutsideError`` when a folder on the way is a link
    or not a folder."""
    parts = PurePosixPath(slot.record.path).parts
    with (
        contained(slot.folder, slot.parts, slot.record.path) as slot_fd,
        contained(slot.folder, parts[:-1], slot.record.path, create=create, sync_above=True) as target_fd,
    ):
        if slot_fd is None or target_fd is None:
            return False
        name = parts[-1]
        try:
            if stat.S_ISDIR(os.stat(name, dir_fd=slot_fd, follow_symlinks=False).st_mode):
                fault_point("putback.renaming")
                if not rename_new_at(slot_fd, name, target_fd, name):
                    return False
            else:
                os.link(name, name, src_dir_fd=slot_fd, dst_dir_fd=target_fd, follow_symlinks=False)
        except FileNotFoundError:
            return False
        except OSError as failed:
            if failed.errno in (errno.EEXIST, errno.ENOTEMPTY, errno.ENOTDIR, errno.EISDIR):
                return False
            raise
        sync_fd(target_fd)
        sync_fd(slot_fd)
    return True


def move_back(slot: Slot) -> bool:
    """Move a displaced entry back to its path by the no-replace rename, never over anything there, which leaves its
    slot folder empty: the entry at the path is the very one displaced, its inode and mode kept. False when the path
    is taken, the entry is gone, or this file system has no no-replace rename, and nothing moved.
    ``PathOutsideError`` when a folder on the way is a link or not a folder."""
    parts = PurePosixPath(slot.record.path).parts
    with (
        contained(slot.folder, slot.parts, slot.record.path) as slot_fd,
        contained(slot.folder, parts[:-1], slot.record.path, create=True, sync_above=True) as target_fd,
    ):
        if slot_fd is None or target_fd is None:
            return False
        try:
            if not rename_new_at(slot_fd, parts[-1], target_fd, parts[-1]):
                return False
        except (FileNotFoundError, FileExistsError):
            return False
        sync_fd(target_fd)
        sync_fd(slot_fd)
    return True


def retained_goal(folder: Path, plan: PlanRef, path: str) -> Path:
    """A new name beside plan ``plan``'s slots for a goal that a link installs: ``kept-<ulid>/<path>``, its
    folders made and synced. ``PathOutsideError`` when the recovered folder or the plan's folder is a link or not a
    folder."""
    name = f"{_KEPT_PREFIX}{new_ulid()}"
    parts = PurePosixPath(path).parts
    with contained(folder, (*plan.parts, name, *parts[:-1]), path, create=True):
        pass  # made, and synced into the plan's folder
    return plan.plan_dir(folder) / name / path


def discard_goal(kept: Path, path: str) -> Path:
    """Remove the empty folders of the goal name ``kept`` of ``path``, made by :func:`retained_goal`, once the goal
    was never installed and its name is gone: the path's folders below ``kept-<ulid>/``, then that one. Returns the
    plan's folder, which held it."""
    goal_dir = kept.parents[len(PurePosixPath(path).parts) - 1]
    for empty in (*kept.parents[: len(PurePosixPath(path).parts) - 1], goal_dir):
        empty.rmdir()
    return goal_dir.parent


@dataclass(frozen=True)
class KeptGoal:
    """A goal name that a link install of plan ``plan_id`` kept: ``file``, the one name below the goal folder
    ``name`` in the plan's folder, of the project path ``path``, or None for a legacy one whose plan's records no
    longer name its path. ``identity`` and ``links`` are the file's device and inode and its link count, and
    ``size`` its size, as they were when it was read."""

    plan_id: str
    name: str
    path: str | None
    file: Path
    identity: tuple[int, int]
    links: int
    size: int


@dataclass(frozen=True)
class Goals:
    """A plan's goal folders: ``kept`` holds each kept goal, ``empty`` each goal folder that holds no file, as a
    kill before its link leaves, which is benchhand's own, and ``skipped`` a ``recovered.goal_skipped`` for each
    one that holds anything else, which nothing deletes."""

    kept: list[KeptGoal]
    empty: list[str]
    skipped: list[Finding]


def _goal_folder(name: str) -> bool:
    prefix = next((each for each in (_KEPT_PREFIX, _GOAL_PREFIX) if name.startswith(each)), None)
    return prefix is not None and is_ulid(name.removeprefix(prefix))


def read_goals(
    folder: Path, plan: PlanRef, plan_fd: int, names: Sequence[str], known: Sequence[str] = ()
) -> Goals:
    """The goal folders among ``names``, the names in plan ``plan``'s folder, open as ``plan_fd``, in the order
    the plan made them. Each is walked from ``plan_fd`` with no link followed, to its one expected name: for a
    ``kept-<ulid>/`` folder a regular file at most :data:`GOAL_DEPTH` folders down, whose folders below the goal
    folder spell its path, and for a legacy ``goal-<ulid>/`` one a regular file in it, whose path is the one of
    ``known``, the paths the plan's records name, with its base name, when exactly one has it."""
    goals = Goals([], [], [])
    for name in sorted(names):
        if not _goal_folder(name):
            continue
        walked = _walk(plan_fd, name)
        if walked is None:
            goals.empty.append(name)
        elif isinstance(walked, str):
            goals.skipped.append(_goal_skipped(folder, plan, name, walked))
        else:
            parts, info = walked
            goals.kept.append(
                KeptGoal(
                    plan.plan_id,
                    name,
                    _goal_path(name, parts, known),
                    plan.plan_dir(folder) / name / "/".join(parts),
                    (info.st_dev, info.st_ino),
                    info.st_nlink,
                    info.st_size,
                )
            )
    return goals


def _goal_path(name: str, parts: Sequence[str], known: Sequence[str]) -> str | None:
    if name.startswith(_KEPT_PREFIX):
        return "/".join(parts)
    same = {path for path in known if PurePosixPath(path).name == parts[0]}
    return same.pop() if len(same) == 1 else None


_GONE = "gone"


def _walk(plan_fd: int, name: str) -> tuple[list[str], os.stat_result] | str | None:
    """The names below the goal folder ``name`` down to its one regular file, with that file's status; None when
    it holds no file, or is gone; otherwise why it is skipped."""
    legacy = name.startswith(_GOAL_PREFIX)
    parts: list[str] = []
    try:
        fd = open_folder_at(plan_fd, name)
    except LinkedFolderError:
        return "is a link or not a folder"
    while fd is not None:
        try:
            step = _step(fd, parts, legacy=legacy)
        finally:
            os.close(fd)
        if not isinstance(step, int):
            return None if step == _GONE else step
        fd = step
    return None


def _step(fd: int, parts: list[str], *, legacy: bool) -> tuple[list[str], os.stat_result] | str | int:
    """One folder of a goal folder's walk: its one entry, the file at the end, or the next folder's descriptor."""
    with os.scandir(fd) as entries:
        first = [entry.name for _, entry in zip(range(2), entries, strict=False)]
    if not first:
        return _GONE
    if len(first) > 1:
        return "holds more than the one name benchhand kept there"
    (child,) = first
    if _CONTROL.search(child) or len(parts) >= GOAL_DEPTH:
        return f"holds a name that is no project path, or one more than {GOAL_DEPTH} folders down"
    try:
        info = os.stat(child, dir_fd=fd, follow_symlinks=False)
    except FileNotFoundError:
        return _GONE
    parts.append(child)
    if stat.S_ISREG(info.st_mode):
        return parts, info
    if not stat.S_ISDIR(info.st_mode) or legacy:
        return "holds a link, a special file or a folder where its one file belongs"
    try:
        below = open_folder_at(fd, child)
    except LinkedFolderError:
        return "holds a link, a special file or a folder where its one file belongs"
    return _GONE if below is None else below


def _goal_skipped(folder: Path, plan: PlanRef, name: str, why: str) -> Finding:
    shown = (plan.plan_dir(folder) / name).relative_to(folder).as_posix()
    message = f"{shown} {why}, so benchhand neither lists nor deletes anything in it; look at it, and remove it by hand"
    return Finding(code=GOAL_SKIPPED, severity=Severity.warning, path=shown, message=message)


def retained_goals(folder: Path, plan_id: str, layout: Layout = PROJECT, known: Sequence[str] = ()) -> Goals:
    """:func:`read_goals` of plan ``plan_id``'s folder, opened with no link followed: none when it is gone, and
    ``write.path_outside`` among ``skipped`` when it, or the recovered folder, is a link or not a folder."""
    plan = PlanRef(plan_id, layout)
    try:
        with contained(folder, plan.parts, layout.recovered) as plan_fd:
            if plan_fd is None:
                return Goals([], [], [])
            return read_goals(folder, plan, plan_fd, os.listdir(plan_fd), known)
    except PathOutsideError:
        return Goals([], [], [path_outside(layout.recovered)])


def check(slot: Slot, limit: int | None = None, *, create: bool = True) -> SlotCheck | None:
    """Step 3 of a plan: hash the displaced file and, when it differs from start, link it back to its path, which
    never replaces a file there; then write the check record, synced. With ``limit``, the write's bound, a file
    past it is read no further: it differs from start, and the record names it ``oversize``. Without ``create``, a
    write's that only replaces a file that exists, a folder of the path that is gone isn't made again, and the file
    stays in its slot, ``put_back`` none. None, with no record written, when the slot holds no regular file any
    more, which only a hand edit of ``recovered/`` makes.
    ``PathOutsideError`` when a folder on the way to the path or to the slot is a link or not a folder, and nothing
    is linked."""
    parts = PurePosixPath(slot.record.path).parts
    with contained(slot.folder, slot.parts, slot.record.path) as slot_fd:
        held = Observed(None) if slot_fd is None else observe_at(slot_fd, parts[-1], limit)
        if slot_fd is None or held.sha256 is None or held.sha256 == OTHER:
            return None
        equal = held.sha256 == slot.record.start
        put_back = PutBack.none if equal else _link_back(slot, slot_fd, parts, create=create)
    checked = SlotCheck(format=CHECK_FORMAT, sha256=held.sha256, equals_start=equal, put_back=put_back)
    write_new(slot.check_path, canonical_json(checked.model_dump(mode="json")))
    fault_point("checked")
    return checked


def _link_back(slot: Slot, slot_fd: int, parts: tuple[str, ...], *, create: bool) -> PutBack:
    """Link the slot's file back to its path, making each missing folder above it with ``create``, never over a
    file there; ``none`` when a folder of the path is gone and ``create`` is off."""
    with contained(slot.folder, parts[:-1], slot.record.path, create=create, sync_above=True) as target_fd:
        if target_fd is None:
            return PutBack.none
        try:
            os.link(parts[-1], parts[-1], src_dir_fd=slot_fd, dst_dir_fd=target_fd, follow_symlinks=False)
        except FileExistsError:
            return PutBack.path_taken
        sync_fd(target_fd)
    fault_point("putback.linked")
    return PutBack.linked


def plan_ids(folder: Path, layout: Layout = PROJECT) -> list[str] | Finding:
    """The id of each plan with a folder under the recovered folder, in plan order, or ``write.path_outside``
    when the recovered folder is a link or not a folder. A folder that ``recovered clear`` removed after its name
    was listed is left out."""
    try:
        with contained(folder, layout.recovered_parts, layout.recovered) as fd:
            if fd is None:
                return []
            names = os.listdir(fd)
            fault_point("plans.listed")
            return sorted(name for name in names if is_ulid(name) and _is_folder_at(fd, name))
    except PathOutsideError:
        return path_outside(layout.recovered)


def _is_folder_at(fd: int, name: str) -> bool:
    """Whether ``name`` in the open folder ``fd`` is a folder, following no link; False once ``recovered clear``
    removed it after it was listed."""
    try:
        return stat.S_ISDIR(os.stat(name, dir_fd=fd, follow_symlinks=False).st_mode)
    except FileNotFoundError:
        return False


def read_slots(folder: Path, plan_id: str, layout: Layout = PROJECT) -> list[Slot] | Finding:
    """Every slot of plan ``plan_id`` in ``folder``, in attempt order, each with its check record when it has one.
    A record of a format this benchhand doesn't read is ``store.format_unknown``, and one that breaks its contract
    ``write.record_invalid``, and the recovered folder or the plan's folder that is a link or not a folder
    ``write.path_outside``; either way nothing was changed. A record that ``recovered clear`` removed after its name
    was listed is left out."""
    plan = PlanRef(plan_id, layout)
    try:
        with contained(folder, plan.parts, layout.recovered) as fd:
            names = [] if fd is None else os.listdir(fd)
    except PathOutsideError:
        return path_outside(layout.recovered)
    return slots_named(folder, plan, names)


def slots_named(folder: Path, plan: PlanRef, names: Sequence[str]) -> list[Slot] | Finding:
    """:func:`read_slots` of the slot records among ``names``, the names listed in the plan's folder."""
    fault_point("slots.listed")
    slots: list[Slot] = []
    for name in sorted(names):
        attempt = name.removesuffix(_RECORD_SUFFIX)
        if name.endswith(_CHECK_SUFFIX) or attempt == name or not is_ulid(attempt):
            continue
        try:
            slot = _read_slot(folder, plan, attempt)
        except FileNotFoundError:
            continue
        if isinstance(slot, Finding):
            return slot
        slots.append(slot)
    return slots


def record_names(attempt: str, names: Sequence[str]) -> list[str]:
    """A slot's check record and slot record among ``names``, each with the second names ``write_new`` left beside
    it where it published by a link."""
    found: list[str] = []
    for record in (f"{attempt}{_CHECK_SUFFIX}", f"{attempt}{_RECORD_SUFFIX}"):
        found.extend([record, *kept_names_in(record, names)])
    return found


def _read_slot(folder: Path, plan: PlanRef, attempt: str) -> Slot | Finding:
    bare = Slot(folder, plan.plan_id, attempt, SlotRecord.model_construct(), layout=plan.layout)
    record = read_record(bare.record_path, folder, (SLOT_FORMAT, SLOT_SCHEMA, SlotRecord))
    if isinstance(record, Finding):
        return record
    try:
        checked = read_record(bare.check_path, folder, (CHECK_FORMAT, CHECK_SCHEMA, SlotCheck))
    except FileNotFoundError:
        return Slot(folder, plan.plan_id, attempt, record, layout=plan.layout)
    if isinstance(checked, Finding):
        return checked
    return Slot(folder, plan.plan_id, attempt, record, checked, plan.layout)


def read_record[Model: pydantic.BaseModel](
    path: Path, folder: Path, contract: tuple[str, str, type[Model]]
) -> Model | Finding:
    """Read the record at ``path``, at most 64 KiB, by its format, then check it against its contract, a format
    name, a schema id and a model. A record that can't be read, decoded or checked, nested too deeply for the
    decoder included, is ``write.record_invalid``; ``FileNotFoundError`` is raised for an absent one."""
    format_name, schema, model = contract
    shown = path.relative_to(folder).as_posix()
    try:
        document = json.loads(read_regular(path, _RECORD_CAP))
    except FileNotFoundError:
        raise
    except (OSError, ValueError, RecursionError):
        return record_invalid(shown)

    def read(found: Mapping[str, Any]) -> Model | Finding:
        try:
            if violations(schema, found):
                return record_invalid(shown)
            return model.model_validate(found)
        except (pydantic.ValidationError, RecursionError):
            return record_invalid(shown)

    return dispatch(shown, document, {format_name: read})


def record_invalid(shown: str) -> Finding:
    """``write.record_invalid`` for the record ``shown``, a project-relative path."""
    message = (
        f"{shown} is benchhand's record of a write that a kill interrupted, and it can't be read, so nothing was "
        "changed; it isn't edited by hand"
    )
    return Finding(code=RECORD_INVALID, severity=Severity.error, path=shown, message=message)
