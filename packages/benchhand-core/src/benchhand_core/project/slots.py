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
name as ``goal-<ulid>/<path>`` beside the plan's slots (:func:`retained_goal`), the path's own folders made below
``goal-<ulid>/``, so :func:`retained_goals` reads back which path each kept goal is of: it holds no slot record,
since nothing at the path was displaced into it.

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
import stat
from collections.abc import Callable, Iterator, Mapping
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
from benchhand_core.storage.atomic import rename_new_at, sync_fd, sync_folder, write_new
from benchhand_core.storage.inside import LinkedFolderError, open_folder_below, read_regular

__all__ = [
    "CROSS_DEVICE",
    "PATH_OUTSIDE",
    "RECORD_INVALID",
    "RECOVERED_DIR",
    "SLOT_FORMAT",
    "KeptGoal",
    "Observed",
    "PathOutsideError",
    "Slot",
    "check",
    "contained",
    "cross_device",
    "displace",
    "discard_goal",
    "displace_record",
    "goal_folders",
    "is_regular",
    "observe",
    "observe_at",
    "path_outside",
    "plan_ids",
    "put_back_other",
    "read_record",
    "read_slots",
    "record_invalid",
    "remove_unfilled",
    "retained_goal",
    "retained_goals",
]

CROSS_DEVICE = "write.cross_device"
PATH_OUTSIDE = "write.path_outside"
RECORD_INVALID = "write.record_invalid"
RECOVERED_DIR = ".benchhand/recovered"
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
_GOAL_PREFIX = "goal-"
_RECOVERED_PARTS = tuple(PurePosixPath(RECOVERED_DIR).parts)
OTHER = "other"
"""What :func:`observe` reports for a name that holds no regular file, such as a folder or a link: it never equals
a sha256, so it classifies as an editor's change."""


@dataclass(frozen=True)
class Observed:
    """What a name holds: the sha256 of the regular file there, ``OTHER`` for anything else, or None when the name
    is absent; and the file's permission bits and identity, when it is a regular file."""

    sha256: str | None
    mode: int | None = None
    identity: tuple[int, int] | None = None


def observe(path: Path) -> Observed:
    """Hash the file at ``path``, following no link, and read its mode and identity from the descriptor it hashed."""
    return _observed(lambda: os.open(path, _READ))


def observe_at(folder_fd: int, name: str) -> Observed:
    """:func:`observe` of ``name`` in the open folder ``folder_fd``."""
    return _observed(lambda: os.open(name, _READ, dir_fd=folder_fd))


def _observed(opener: Callable[[], int]) -> Observed:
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
        digest = hashlib.sha256()
        while chunk := os.read(fd, _CHUNK):
            digest.update(chunk)
    finally:
        os.close(fd)
    return Observed(digest.hexdigest(), stat.S_IMODE(info.st_mode), (info.st_dev, info.st_ino))


@dataclass(frozen=True)
class Slot:
    """One slot of a plan in the project folder ``folder``: its record and, once it was checked, its check
    record."""

    folder: Path
    plan_id: str
    attempt_id: str
    record: SlotRecord
    check: SlotCheck | None = None

    @property
    def plan_dir(self) -> Path:
        return self.folder / RECOVERED_DIR / self.plan_id

    @property
    def record_path(self) -> Path:
        return self.plan_dir / f"{self.attempt_id}{_RECORD_SUFFIX}"

    @property
    def check_path(self) -> Path:
        return self.plan_dir / f"{self.attempt_id}{_CHECK_SUFFIX}"

    @property
    def parts(self) -> tuple[str, ...]:
        """The slot folder's names below the project folder, as :func:`contained` opens them."""
        return (*_RECOVERED_PARTS, self.plan_id, self.attempt_id)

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
    folder: Path, parts: tuple[str, ...], path: str, *, create: bool = False
) -> Iterator[int | None]:
    """The open folder ``folder/parts``, each folder of ``parts`` opened with no link followed, and made first with
    ``create``; None when one is missing. ``PathOutsideError`` for the project path ``path`` when one is a link or
    not a folder."""
    try:
        fd = open_folder_below(folder, parts, create=create)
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


def displace(folder: Path, path: str, *, plan_id: str, start: str, start_mode: int) -> Slot | Finding | None:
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
    return displace_record(folder, plan_id, record)


def displace_record(folder: Path, plan_id: str, record: SlotRecord) -> Slot | Finding | None:
    """Move the file at ``record.path``, relative to ``folder``, into a fresh slot of plan ``plan_id``: write the
    slot record, synced, then make the slot folder and rename the path into it, then sync both folders. None when
    the path, or a folder above it, was gone by the rename, which leaves no slot; ``write.cross_device`` when the
    path is on another file system than ``.benchhand/``, and ``write.path_outside`` when a folder on the way to the
    path or to the slot is a link or not a folder; either way nothing moves."""
    slot = Slot(folder, plan_id, new_ulid(), record)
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
        sync_fd(source_fd)
        sync_fd(slot_fd)
    fault_point("displaced")
    return slot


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


def put_back_other(slot: Slot) -> bool:
    """Put a displaced entry that isn't a regular file back at its path, never over anything there: a folder is
    moved back by the no-replace rename, which leaves its slot folder empty, and anything else is linked back, so its
    slot keeps a name. False when the path is taken, or a folder has no no-replace rename on this file system, and
    the entry stays in its slot. ``PathOutsideError`` when a folder on the way is a link or not a folder."""
    parts = PurePosixPath(slot.record.path).parts
    with (
        contained(slot.folder, slot.parts, slot.record.path) as slot_fd,
        contained(slot.folder, parts[:-1], slot.record.path, create=True) as target_fd,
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


def retained_goal(folder: Path, plan_id: str, path: str) -> Path:
    """A new name beside plan ``plan_id``'s slots for a goal that a link installs: ``goal-<ulid>/<path>``, its
    folders made and synced. ``PathOutsideError`` when ``.benchhand/recovered/`` or the plan's folder is a link or not
    a folder."""
    name = f"{_GOAL_PREFIX}{new_ulid()}"
    parts = PurePosixPath(path).parts
    with contained(folder, (*_RECOVERED_PARTS, plan_id, name, *parts[:-1]), path, create=True):
        pass  # made, and synced into the plan's folder
    return folder / RECOVERED_DIR / plan_id / name / path


def discard_goal(kept: Path, path: str) -> Path:
    """Remove the empty folders of the goal name ``kept`` of ``path``, made by :func:`retained_goal`, once the goal
    was never installed and its name is gone: the path's folders below ``goal-<ulid>/``, then that one. Returns the
    plan's folder, which held it."""
    goal_dir = kept.parents[len(PurePosixPath(path).parts) - 1]
    for empty in (*kept.parents[: len(PurePosixPath(path).parts) - 1], goal_dir):
        empty.rmdir()
    return goal_dir.parent


@dataclass(frozen=True)
class KeptGoal:
    """A goal name that a link install of plan ``plan_id`` kept: ``file``, the name below ``goal_dir``, of the
    project path ``path``."""

    plan_id: str
    goal_dir: Path
    path: str
    file: Path


def goal_folders(folder: Path, plan_id: str) -> list[Path]:
    """Each ``goal-<ulid>/`` folder of plan ``plan_id``, in the order the plan made them, a kept goal in it or not."""
    plan_dir = folder / RECOVERED_DIR / plan_id
    try:
        names = sorted(os.listdir(plan_dir))
    except FileNotFoundError:
        return []
    return [
        plan_dir / name
        for name in names
        if name.startswith(_GOAL_PREFIX)
        and is_ulid(name.removeprefix(_GOAL_PREFIX))
        and stat.S_ISDIR(_lstat_mode(plan_dir / name))
    ]


def _lstat_mode(path: Path) -> int:
    try:
        return os.lstat(path).st_mode
    except FileNotFoundError:
        return 0


def retained_goals(folder: Path, plan_id: str) -> list[KeptGoal]:
    """Each goal name that a link install of plan ``plan_id`` kept, in the order the plan made them, with the path
    it is of. A ``goal-<ulid>/`` whose link never happened, or that ``recovered clear`` removed meanwhile, has none;
    no link below one is followed."""
    kept: list[KeptGoal] = []
    for goal_dir in goal_folders(folder, plan_id):
        for root, folders, names in os.walk(goal_dir):
            folders.sort()
            for name in sorted(names):
                file = Path(root) / name
                kept.append(KeptGoal(plan_id, goal_dir, file.relative_to(goal_dir).as_posix(), file))
    return kept


def check(slot: Slot) -> SlotCheck | None:
    """Step 3 of a plan: hash the displaced file and, when it differs from start, link it back to its path, which
    never replaces a file there; then write the check record, synced. None, with no record written, when the slot
    holds no regular file any more, which only a hand edit of ``recovered/`` makes. ``PathOutsideError`` when a
    folder on the way to the path or to the slot is a link or not a folder, and nothing is linked."""
    parts = PurePosixPath(slot.record.path).parts
    with contained(slot.folder, slot.parts, slot.record.path) as slot_fd:
        held = Observed(None) if slot_fd is None else observe_at(slot_fd, parts[-1])
        if slot_fd is None or held.sha256 is None or held.sha256 == OTHER:
            return None
        equal = held.sha256 == slot.record.start
        put_back = PutBack.none if equal else _link_back(slot, slot_fd, parts)
    checked = SlotCheck(format=CHECK_FORMAT, sha256=held.sha256, equals_start=equal, put_back=put_back)
    write_new(slot.check_path, canonical_json(checked.model_dump(mode="json")))
    fault_point("checked")
    return checked


def _link_back(slot: Slot, slot_fd: int, parts: tuple[str, ...]) -> PutBack:
    """Link the slot's file back to its path, making each missing folder above it, never over a file there."""
    with contained(slot.folder, parts[:-1], slot.record.path, create=True) as target_fd:
        assert target_fd is not None  # each missing folder was made
        try:
            os.link(parts[-1], parts[-1], src_dir_fd=slot_fd, dst_dir_fd=target_fd, follow_symlinks=False)
        except FileExistsError:
            return PutBack.path_taken
        sync_fd(target_fd)
    fault_point("putback.linked")
    return PutBack.linked


def plan_ids(folder: Path) -> list[str] | Finding:
    """The id of each plan with a folder under ``.benchhand/recovered/``, in plan order, or ``write.path_outside``
    when ``.benchhand/recovered/`` is a link or not a folder. A folder that ``recovered clear`` removed after its name
    was listed is left out."""
    try:
        with contained(folder, _RECOVERED_PARTS, RECOVERED_DIR) as fd:
            if fd is None:
                return []
            names = os.listdir(fd)
            fault_point("plans.listed")
            return sorted(name for name in names if is_ulid(name) and _is_folder_at(fd, name))
    except PathOutsideError:
        return path_outside(RECOVERED_DIR)


def _is_folder_at(fd: int, name: str) -> bool:
    """Whether ``name`` in the open folder ``fd`` is a folder, following no link; False once ``recovered clear``
    removed it after it was listed."""
    try:
        return stat.S_ISDIR(os.stat(name, dir_fd=fd, follow_symlinks=False).st_mode)
    except FileNotFoundError:
        return False


def read_slots(folder: Path, plan_id: str) -> list[Slot] | Finding:
    """Every slot of plan ``plan_id`` in ``folder``, in attempt order, each with its check record when it has one.
    A record of a format this benchhand doesn't read is ``store.format_unknown``, and one that breaks its contract
    ``write.record_invalid``, and ``.benchhand/recovered/`` or the plan's folder that is a link or not a folder
    ``write.path_outside``; either way nothing was changed. A record that ``recovered clear`` removed after its name
    was listed is left out."""
    try:
        with contained(folder, (*_RECOVERED_PARTS, plan_id), RECOVERED_DIR) as fd:
            names = [] if fd is None else sorted(os.listdir(fd))
    except PathOutsideError:
        return path_outside(RECOVERED_DIR)
    fault_point("slots.listed")
    slots: list[Slot] = []
    for name in names:
        attempt = name.removesuffix(_RECORD_SUFFIX)
        if name.endswith(_CHECK_SUFFIX) or attempt == name or not is_ulid(attempt):
            continue
        try:
            slot = _read_slot(folder, plan_id, attempt)
        except FileNotFoundError:
            continue
        if isinstance(slot, Finding):
            return slot
        slots.append(slot)
    return slots


def _read_slot(folder: Path, plan_id: str, attempt: str) -> Slot | Finding:
    bare = Slot(folder, plan_id, attempt, SlotRecord.model_construct())
    record = read_record(bare.record_path, folder, (SLOT_FORMAT, SLOT_SCHEMA, SlotRecord))
    if isinstance(record, Finding):
        return record
    try:
        checked = read_record(bare.check_path, folder, (CHECK_FORMAT, CHECK_SCHEMA, SlotCheck))
    except FileNotFoundError:
        return Slot(folder, plan_id, attempt, record)
    if isinstance(checked, Finding):
        return checked
    return Slot(folder, plan_id, attempt, record, checked)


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
