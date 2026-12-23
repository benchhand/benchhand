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
name as ``goal-<ulid>/<base name>`` beside the plan's slots (:func:`retained_goal`): it holds no slot record, since
nothing at the path was displaced into it.

Nothing here unlinks a name that holds a user's bytes. The only names removed are benchhand's own: a slot record
whose rename never happened, and an empty slot folder. ``benchhand recovered clear`` is the only remover of a
slot."""

from __future__ import annotations

import errno
import hashlib
import json
import os
import stat
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pydantic
from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.store.slot_check_schema import PutBack, SlotCheck
from benchhand_contracts.models.store.slot_schema import Direction, SlotRecord
from benchhand_contracts.validation import violations

from benchhand_core.middleware.digest import canonical_json
from benchhand_core.project.faults import fault_point
from benchhand_core.project.formats import dispatch
from benchhand_core.project.noreplace import rename_new
from benchhand_core.project.ulid import is_ulid, new_ulid
from benchhand_core.storage.atomic import make_dirs, sync_folder, write_new
from benchhand_core.storage.inside import read_regular

__all__ = [
    "CROSS_DEVICE",
    "LIBRARY",
    "OTHER",
    "OVERSIZE",
    "PROJECT",
    "RECORD_INVALID",
    "RECOVERED_DIR",
    "Layout",
    "Observed",
    "PlanRef",
    "Slot",
    "check",
    "cross_device",
    "displace",
    "is_regular",
    "observe",
    "put_back_other",
    "read_record",
    "read_slots",
    "record_invalid",
    "remove_unfilled",
    "retained_goal",
    "retained_goals",
]

CROSS_DEVICE = "write.cross_device"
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
_GOAL_PREFIX = "goal-"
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


PROJECT = Layout(TMP_DIR, RECOVERED_DIR)
"""A project folder: ``.benchhand/tmp/`` and ``.benchhand/recovered/``."""
LIBRARY = Layout(".tmp", "recovered")
"""The machine library's folder, ``~/.config/benchhand/``: ``.tmp/`` and ``recovered/``."""


@dataclass(frozen=True)
class PlanRef:
    """A plan by its ULID and the layout its folders follow."""

    plan_id: str
    layout: Layout = PROJECT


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
    try:
        fd = os.open(path, _READ)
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
    """One slot of a plan in the project folder ``folder``: its record and, once it was checked, its check
    record."""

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


def displace(folder: Path, path: str, plan: PlanRef, *, start: str, start_mode: int) -> Slot | Finding | None:
    """Move the file at ``path``, relative to ``folder``, into a fresh slot of plan ``plan``: write the slot
    record, synced, then make the slot folder and rename the path into it, then sync both folders. None when the
    path was gone by the rename, which leaves no slot; ``write.cross_device`` when the path is on another file system
    than ``.benchhand/``, and nothing moves. For a one-path write: ``plan_kind`` single, direction resume and
    ``start_held_by`` none."""
    record = SlotRecord(
        format=SLOT_FORMAT,
        path=path,
        plan_kind="single",
        direction=Direction.resume,
        start=start,
        start_mode=start_mode,
        start_held_by=NO_COMMIT,
        at=_now(),
    )
    slot = Slot(folder, plan.plan_id, new_ulid(), record, layout=plan.layout)
    make_dirs(slot.plan_dir)
    write_new(slot.record_path, canonical_json(record.model_dump(mode="json")))
    slot.slot_dir.mkdir()
    sync_folder(slot.plan_dir)
    fault_point("slot.made")
    source = folder / path
    try:
        os.rename(source, slot.file)
    except OSError as failed:
        if failed.errno not in (errno.ENOENT, errno.EXDEV):
            raise
        remove_unfilled(slot, empty_folder=True)
        if failed.errno == errno.ENOENT:
            return None
        return cross_device(path)
    sync_folder(source.parent)
    sync_folder(slot.slot_dir)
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
    the entry stays in its slot."""
    target = slot.folder / slot.record.path
    try:
        if stat.S_ISDIR(os.lstat(slot.file).st_mode):
            fault_point("putback.renaming")
            if not rename_new(slot.file, target):
                return False
        else:
            os.link(slot.file, target, follow_symlinks=False)
    except FileNotFoundError:
        return False
    except OSError as failed:
        if failed.errno in (errno.EEXIST, errno.ENOTEMPTY, errno.ENOTDIR, errno.EISDIR):
            return False
        raise
    sync_folder(target.parent)
    sync_folder(slot.slot_dir)
    return True


def retained_goal(folder: Path, plan: PlanRef, path: str) -> Path:
    """A new name beside plan ``plan_id``'s slots for a goal that a link installs: ``goal-<ulid>/<base name>``, its
    folder made and synced."""
    kept = folder / plan.layout.recovered / plan.plan_id / f"{_GOAL_PREFIX}{new_ulid()}" / Path(path).name
    make_dirs(kept.parent)
    sync_folder(kept.parent.parent)
    return kept


def retained_goals(folder: Path, plan_id: str, layout: Layout = PROJECT) -> list[Path]:
    """Each goal name that a link install of plan ``plan_id`` kept, in the order the plan made them."""
    plan_dir = folder / layout.recovered / plan_id
    return [
        plan_dir / name / entry
        for name in _names(plan_dir)
        if name.startswith(_GOAL_PREFIX) and is_ulid(name.removeprefix(_GOAL_PREFIX))
        for entry in _names(plan_dir / name)
    ]


def _names(folder: Path) -> list[str]:
    """The sorted names in ``folder``, none when it is gone."""
    try:
        return sorted(os.listdir(folder))
    except FileNotFoundError:
        return []


def check(slot: Slot) -> SlotCheck | None:
    """Step 3 of a plan: hash the displaced file and, when it differs from start, link it back to its path, which
    never replaces a file there; then write the check record, synced. None, with no record written, when the slot
    holds no regular file any more, which only a hand edit of ``recovered/`` makes."""
    held = observe(slot.file)
    if held.sha256 is None or held.sha256 == OTHER:
        return None
    equal = held.sha256 == slot.record.start
    put_back = PutBack.none
    if not equal:
        target = slot.folder / slot.record.path
        try:
            os.link(slot.file, target)
        except FileExistsError:
            put_back = PutBack.path_taken
        else:
            put_back = PutBack.linked
            sync_folder(target.parent)
            fault_point("putback.linked")
    checked = SlotCheck(format=CHECK_FORMAT, sha256=held.sha256, equals_start=equal, put_back=put_back)
    write_new(slot.check_path, canonical_json(checked.model_dump(mode="json")))
    fault_point("checked")
    return checked


def read_slots(folder: Path, plan_id: str, layout: Layout = PROJECT) -> list[Slot] | Finding:
    """Every slot of plan ``plan_id`` in ``folder``, in attempt order, each with its check record when it has one.
    A record of a format this benchhand doesn't read is ``store.format_unknown``, and one that breaks its contract
    ``write.record_invalid``; either way nothing was changed."""
    plan_dir = folder / layout.recovered / plan_id
    try:
        names = sorted(os.listdir(plan_dir))
    except FileNotFoundError:
        return []
    slots: list[Slot] = []
    for name in names:
        attempt = name.removesuffix(_RECORD_SUFFIX)
        if name.endswith(_CHECK_SUFFIX) or attempt == name or not is_ulid(attempt):
            continue
        slot = _read_slot(folder, plan_id, attempt, layout)
        if isinstance(slot, Finding):
            return slot
        slots.append(slot)
    return slots


def _read_slot(folder: Path, plan_id: str, attempt: str, layout: Layout) -> Slot | Finding:
    bare = Slot(folder, plan_id, attempt, SlotRecord.model_construct(), layout=layout)
    record = read_record(bare.record_path, folder, (SLOT_FORMAT, SLOT_SCHEMA, SlotRecord))
    if isinstance(record, Finding):
        return record
    if not os.path.lexists(bare.check_path):
        return Slot(folder, plan_id, attempt, record, layout=layout)
    checked = read_record(bare.check_path, folder, (CHECK_FORMAT, CHECK_SCHEMA, SlotCheck))
    if isinstance(checked, Finding):
        return checked
    return Slot(folder, plan_id, attempt, record, checked, layout)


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
