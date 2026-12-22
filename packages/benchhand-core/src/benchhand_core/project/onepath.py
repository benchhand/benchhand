# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The one-path write and its recovery (design-v8.7 §5, One-path writes; bead bhn-gp6tx.3) [V7-1, FI-1, C-17].

A one-path write replaces one file that the user can have open in an editor, such as ``benchhand.toml``. It takes
the sha256 of the bytes the caller read (start, or absent for a file it creates) and the new bytes (goal), and runs
under the project's store lock, which its caller holds:

1. Write ``plan.json`` (the ``store/one-path-plan`` contract) and the goal's bytes into a new
   ``.benchhand/tmp/write-<ulid>/``, and sync them.
2. Classify by the bytes X at the path: X = goal succeeds at once, as a retry whose edit already landed does; X other
   than start is ``write.conflict``, and nothing moves; X = start, or nothing at the path, displaces the file into a
   slot (:mod:`~benchhand_core.project.slots`), checks it, and installs the goal with ``link()``, which never
   replaces a name an editor recreated.
3. Complete: the slot stays where it is. A slot whose bytes differ from start means an editor wrote through a
   descriptor it opened before the write, and the reply names it as ``write.recovered``. Then the
   ``tmp/write-<ulid>/`` folder, which holds only benchhand's own files, is removed.

:func:`recover_one_path_writes` runs on open, under the same lock, for each ``plan.json`` that a kill left. The
caller never got a reply, so an incomplete edit is rolled back: a displaced file is linked back to its path and its
slot keeps its name. No step deletes a slot or a slot record [V7-1, FI-1]."""

from __future__ import annotations

import contextlib
import errno
import hashlib
import json
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import pydantic
from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.store.one_path_plan_schema import OnePathPlan
from benchhand_contracts.models.store.slot_check_schema import PutBack
from benchhand_contracts.validation import violations

from benchhand_core.middleware.digest import canonical_json
from benchhand_core.project.faults import fault_point
from benchhand_core.project.formats import dispatch
from benchhand_core.project.slots import (
    Observed,
    Slot,
    check,
    cross_device,
    displace,
    observe,
    read_slots,
    record_invalid,
    remove_unfilled,
)
from benchhand_core.project.ulid import is_ulid, new_ulid
from benchhand_core.storage.atomic import make_dirs, sync_fd, sync_folder, write_new
from benchhand_core.storage.inside import read_regular

__all__ = [
    "ABSENT",
    "CONFLICT",
    "RECOVERED",
    "OnePathResult",
    "OnePathWrite",
    "pending_paths",
    "recover_one_path_writes",
    "sha256_of",
    "write_one_path",
]

CONFLICT = "write.conflict"
RECOVERED = "write.recovered"
ABSENT = "absent"
TMP_DIR = ".benchhand/tmp"
WRITE_PREFIX = "write-"
PLAN_NAME = "plan.json"
GOAL_NAME = "goal"
PLAN_FORMAT = "benchhand.plan/1"
PLAN_SCHEMA = "https://benchhand.dev/contracts/store/one-path-plan.schema.json"
_PLAN_CAP = 64 * 1024  # bytes of a plan.json read; one holds a path and two hashes
_NEW_FILE_MODE = 0o644  # a file the write creates, narrowed by the umask (design-v8.7 §5, Write plans)
_CREATE = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC


@dataclass(frozen=True)
class OnePathWrite:
    """One write: ``path`` relative to the project folder, the sha256 of the bytes the caller read there or None
    for a file the write creates, the new bytes, the call's ``op_id``, and an id the write allocated [C-17]."""

    path: str
    start: str | None
    goal: bytes
    op_id: str | None = None
    allocated: str | None = None


@dataclass(frozen=True)
class OnePathResult:
    """What a write did: ``written`` when the path holds the goal, installed now or found there; ``findings`` holds
    a refusal (``write.conflict``, ``write.cross_device``) or the ``write.recovered`` warnings of its slots."""

    written: bool
    findings: tuple[Finding, ...] = ()


def sha256_of(data: bytes) -> str:
    """The sha256 of ``data``, in lowercase hex, as a write's start and goal name bytes."""
    return hashlib.sha256(data).hexdigest()


def write_one_path(folder: Path, write: OnePathWrite) -> OnePathResult:
    """Replace ``write.path`` in the project folder ``folder`` with ``write.goal``, from the bytes whose sha256 is
    ``write.start``. The caller holds the project's store lock. An error raised partway leaves ``plan.json``, so
    the next open finishes or rolls back the write."""
    plan_id = new_ulid()
    tmp = folder / TMP_DIR / f"{WRITE_PREFIX}{plan_id}"
    plan = OnePathPlan(
        format=PLAN_FORMAT,
        kind="single",
        path=write.path,
        start=write.start or ABSENT,
        goal=sha256_of(write.goal),
        op_id=write.op_id or new_ulid(),
        allocated=write.allocated,
    )
    _write_plan(tmp, plan, write.goal, observe(folder / write.path).mode)
    fault_point("plan.synced")
    result = _apply(folder, plan, plan_id, tmp / GOAL_NAME)
    _finish(tmp)
    return result


def _write_plan(tmp: Path, plan: OnePathPlan, goal: bytes, mode: int | None) -> None:
    """Step 1: the goal's bytes, with the mode the replaced file has (or a new file's), then ``plan.json``, each
    synced, in a new folder."""
    make_dirs(tmp)
    fd = os.open(tmp / GOAL_NAME, _CREATE, _NEW_FILE_MODE)
    try:
        if mode is not None:
            os.fchmod(fd, mode)
        view = memoryview(goal)
        while view:
            view = view[os.write(fd, view) :]
        sync_fd(fd)
    finally:
        os.close(fd)
    write_new(tmp / PLAN_NAME, canonical_json(plan.model_dump(mode="json", exclude_none=True)))


def _apply(folder: Path, plan: OnePathPlan, plan_id: str, goal: Path) -> OnePathResult:
    """Steps 2 and 3: classify, displace, check, install and complete."""
    target = folder / plan.path
    seen = observe(target)
    if seen.sha256 == plan.goal:
        return OnePathResult(True)
    if seen.sha256 is not None and seen.sha256 != plan.start:
        return OnePathResult(False, (conflict(plan.path, ()),))
    fault_point("classified")
    slot: Slot | None = None
    if seen.sha256 is not None:
        assert seen.mode is not None  # a regular file was hashed
        displaced = displace(folder, plan.path, plan_id=plan_id, start=plan.start, start_mode=seen.mode)
        if isinstance(displaced, Finding):
            return OnePathResult(False, (displaced,))
        slot = displaced
    if slot is not None and not _checked_equal(slot):
        return OnePathResult(False, (conflict(plan.path, (slot,)),))
    slots = () if slot is None else (slot,)
    if (refused := _install(goal, target, plan.path, slots)) is not None:
        return OnePathResult(False, (refused,))
    fault_point("installed")
    return OnePathResult(True, tuple(_recovered(slots)))


def _checked_equal(slot: Slot) -> bool:
    checked = check(slot)
    return checked is not None and checked.equals_start


def _install(goal: Path, target: Path, path: str, slots: Sequence[Slot]) -> Finding | None:
    """Link the goal's bytes to ``target``. ``write.conflict`` when an editor created the name meanwhile, which
    keeps it, and ``write.cross_device`` when the path is on another file system than ``.benchhand/``."""
    make_dirs(target.parent)
    try:
        os.link(goal, target)
    except FileExistsError:
        return conflict(path, slots)
    except OSError as failed:
        if failed.errno != errno.EXDEV:
            raise
        return cross_device(path)
    sync_folder(target.parent)
    return None


def _recovered(slots: Sequence[Slot], severity: Severity = Severity.warning) -> list[Finding]:
    """``write.recovered`` for each slot whose bytes now differ from its start: an editor wrote into it through a
    descriptor it opened before the write."""
    found: list[Finding] = []
    for slot in slots:
        if observe(slot.file).sha256 != slot.record.start:
            message = (
                f"an editor wrote to {slot.record.path} through a file it held open while benchhand replaced it; "
                f"those bytes are kept in {slot.shown}"
            )
            found.append(Finding(code=RECOVERED, severity=severity, path=slot.shown, message=message))
    return found


def conflict(path: str, slots: Sequence[Slot], severity: Severity = Severity.error) -> Finding:
    """``write.conflict`` on ``path``, naming the slots that hold other bytes of it."""
    kept = "" if not slots else f"; the other bytes are kept in {', '.join(slot.shown for slot in slots)}"
    message = (
        f"{path} changed since it was read, so benchhand left the bytes there in place{kept}; read it again and "
        "retry the edit"
    )
    return Finding(code=CONFLICT, severity=severity, path=path, message=message)


def _finish(tmp: Path) -> None:
    """Remove ``tmp/write-<ulid>/``, which holds only benchhand's own ``plan.json`` and goal bytes."""
    for name in (PLAN_NAME, GOAL_NAME):
        (tmp / name).unlink(missing_ok=True)
    with contextlib.suppress(OSError):  # a name benchhand didn't write keeps the folder; nothing reads it
        tmp.rmdir()
    sync_folder(tmp.parent)


def pending_paths(folder: Path) -> list[Path]:
    """The ``plan.json`` of each one-path write that a kill left in ``folder``, in write order."""
    root = folder / TMP_DIR
    try:
        names = sorted(os.listdir(root))
    except FileNotFoundError:
        return []
    return [
        root / name / PLAN_NAME
        for name in names
        if is_ulid(name.removeprefix(WRITE_PREFIX)) and os.path.lexists(root / name / PLAN_NAME)
    ]


def recover_one_path_writes(folder: Path) -> list[Finding] | Finding:
    """Recover each one-path write that a kill left in the project folder ``folder``, under the store lock that the
    caller holds: roll back an incomplete edit, keep every slot, and remove its ``tmp/write-<ulid>/``. Returns the
    open's warnings (``write.conflict`` where an editor's bytes hold the path, ``write.recovered`` for a slot an
    editor wrote into), or the refusal of a ``plan.json`` or slot record it can't read, ``store.format_unknown`` or
    ``write.record_invalid``, with nothing moved."""
    root = folder / TMP_DIR
    try:
        names = sorted(os.listdir(root))
    except FileNotFoundError:
        return []
    found: list[Finding] = []
    for name in names:
        plan_id = name.removeprefix(WRITE_PREFIX)
        if plan_id == name or not is_ulid(plan_id):
            continue
        recovered = _recover_plan(folder, plan_id, root / name)
        if isinstance(recovered, Finding):
            return recovered
        found.extend(recovered)
    return found


def _recover_plan(folder: Path, plan_id: str, tmp: Path) -> list[Finding] | Finding:
    plan = _read_plan(folder, tmp / PLAN_NAME)
    if isinstance(plan, Finding):
        return plan
    found: list[Finding] = []
    if plan is not None:
        slots = read_slots(folder, plan_id)
        if isinstance(slots, Finding):
            return slots
        found = _roll_back(folder, plan, slots)
    _finish(tmp)
    return found


def _read_plan(folder: Path, path: Path) -> OnePathPlan | Finding | None:
    """The plan at ``path`` read by its format, or None when a kill came before it was written."""
    shown = path.relative_to(folder).as_posix()
    try:
        document = json.loads(read_regular(path, _PLAN_CAP))
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        return record_invalid(shown)

    def read(found: Mapping[str, Any]) -> OnePathPlan | Finding:
        if violations(PLAN_SCHEMA, found):
            return record_invalid(shown)
        try:
            return OnePathPlan.model_validate(found)
        except pydantic.ValidationError:
            return record_invalid(shown)

    return dispatch(shown, document, {PLAN_FORMAT: read})


def _roll_back(folder: Path, plan: OnePathPlan, slots: Sequence[Slot]) -> list[Finding]:
    """The one-path recovery table: settle each slot, link a displaced file back to an empty path, then report.
    A put-back that found the path taken, now or in the killed run, is ``write.conflict``, as the uninterrupted run
    gives."""
    filled, taken = _settle(slots)
    target = folder / plan.path
    seen = observe(target)
    if seen.sha256 is None and filled:
        try:
            os.link(filled[-1].file, target)
        except FileExistsError:
            taken = True
        except FileNotFoundError:
            pass  # the slot holds nothing any more; the path stays empty
        else:
            sync_folder(target.parent)
            fault_point("rollback.linked")
        seen = observe(target)
    if taken:
        return [conflict(plan.path, filled, Severity.warning)]
    return _report(plan, filled, seen)


def _settle(slots: Sequence[Slot]) -> tuple[list[Slot], bool]:
    """Remove the record of each slot whose rename never happened, check each filled one that has no check record
    yet, and say whether any put-back, of the killed run or of this check, found the path taken."""
    filled: list[Slot] = []
    taken = False
    for slot in slots:
        if not slot.filled():
            remove_unfilled(slot)
            continue
        if slot.check is None:
            checked = check(slot)
            taken = taken or (checked is not None and checked.put_back == PutBack.path_taken)
            slot = replace(slot, check=checked)
        elif slot.check.put_back != PutBack.none:
            taken = True  # the killed run's own put-back: an editor saved, and its conflict stands
        filled.append(slot)
    return filled, taken


def _report(plan: OnePathPlan, filled: Sequence[Slot], seen: Observed) -> list[Finding]:
    """What the open reports once the path is settled: nothing when the path holds a slot's own file (rolled back)
    or nothing at all; ``write.recovered`` for a changed slot when the path holds goal or start; otherwise an
    editor's bytes hold the path, ``write.conflict``."""
    if seen.sha256 is None or seen.identity in {observe(slot.file).identity for slot in filled}:
        return []
    if seen.sha256 in (plan.goal, plan.start):
        return _recovered(filled)
    return [conflict(plan.path, filled, Severity.warning)]
