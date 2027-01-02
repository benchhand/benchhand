# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The stage a flow move set, and the warning of a stage edited by hand (design-v8.7 §5 Flow graph; bead bhn-b6st8).

``[flow] stage`` in ``benchhand.toml`` is the project's stage, and ``flow.advance`` moves it along a transition,
evaluating the transition's conditions. In the owner's rc.11 walkthrough the agent rewrote the whole file and kept
the stage at ``specify`` through every save and build: nothing showed that the stage hadn't come through a move.

``.benchhand/flow-stage.json`` (``store/flow-stage``) records the stage each move set: ``flow.advance`` and
``flow.loop_back`` write ``moving_to`` before the move writes ``benchhand.toml`` and the stage after it, under the
store lock, and put the record back as it found it, byte for byte, when the move is refused; a move's start keeps the
stage the record names when the current one is an edit by hand, so no refusal or kill before the install records
that edit as a move's, and the next open's recovery of a move a kill stopped before its install forgets the
``moving_to`` it had begun (PR #1867 review r1); a replay of a finished move, which changes no file,
writes nothing; nothing else writes it. :func:`edited_stage` compares it with the stage ``benchhand.toml`` holds now:
the recorded stage, or ``moving_to`` of a move a crash stopped before it recorded its end, is a move's, and any other
is ``project.stage_edited``, a warning that names it and the way back. A record that is absent or can't be read gives
none, since nothing shows which stage a move set: a project's first hand edit before any move is not told (PR #1810
review r1).

The record lives below the project folder, in its local state, with no link followed (``open_folder_below``), and
is replaced whole (``write_atomic_at``), so a crash leaves the old record or the new one. A write that fails leaves
the move done and adds a warning; the next check of the stage then reads the record before it."""

from __future__ import annotations

import contextlib
import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import pydantic
from benchhand_contracts import Finding, violations
from benchhand_contracts.models.store.flow_stage_schema import FlowStageRecord
from benchhand_contracts.schema_ids import contract_id

from benchhand_core.middleware.digest import canonical_json
from benchhand_core.project.settings import CONFIG_FILE
from benchhand_core.record.finding import warning
from benchhand_core.storage.atomic import write_atomic_at
from benchhand_core.storage.inside import FileOverCapError, open_folder_below, read_regular_below

__all__ = [
    "RECORD",
    "STAGE_EDITED",
    "STAGE_UNRECORDED",
    "Held",
    "begin_move",
    "edited_stage",
    "held_record",
    "most_unrecorded",
    "put_back",
    "read_stage",
    "record_stage",
    "stopped_move",
]

FOLDER: Final = ".benchhand"
NAME: Final = "flow-stage.json"
RECORD: Final = f"{FOLDER}/{NAME}"
SCHEMA: Final = contract_id("store/flow-stage.schema.json")
FORMAT: Final = "benchhand.flow-stage/1"
STAGE_EDITED: Final = "project.stage_edited"
STAGE_UNRECORDED: Final = "project.stage_unrecorded"
MOST_BYTES: Final = 4096
"""The most bytes of a record the check reads: a stage id is at most 1,024 characters."""
_MOST_STAGE: Final = 1024


def record_stage(folder: Path, stage: str, moving_to: str | None = None) -> Finding | None:
    """Record ``stage`` as the one a move set in the project ``folder``, with ``moving_to`` the stage a move now
    begins to set; a warning when it couldn't be written."""
    try:
        record = FlowStageRecord(format=FORMAT, stage=stage, moving_to=moving_to)
    except pydantic.ValidationError:
        return _unrecorded(stage, "its id isn't one the stage record holds")
    why = _write(folder, canonical_json(record.model_dump(mode="json", exclude_none=True)))
    return None if why is None else _unrecorded(stage, why)


def _write(folder: Path, data: bytes | None) -> str | None:
    """Replace the record with ``data``, or remove it for None; why it failed, or None."""
    try:
        fd = open_folder_below(folder, [FOLDER], create=True, sync_above=True)
        assert fd is not None  # made when missing
        try:
            if data is None:
                with contextlib.suppress(FileNotFoundError):
                    os.unlink(NAME, dir_fd=fd)
                os.fsync(fd)
            else:
                write_atomic_at(fd, NAME, data)
        finally:
            os.close(fd)
    except OSError as failed:  # LinkedFolderError among them
        return failed.strerror or type(failed).__name__
    return None


@dataclass(frozen=True)
class Held:
    """The stage record as a move found it before it began (PR #1867 review r1): ``data``, its bytes, or None when
    there was none; ``exact`` is false when it couldn't be read back byte for byte (not a regular file, or past
    :data:`MOST_BYTES`), a record that judges no stage."""

    data: bytes | None
    exact: bool

    def record(self) -> FlowStageRecord | None:
        return None if self.data is None or not self.exact else _parsed(self.data)


def held_record(folder: Path) -> Held:
    """The stage record of the project ``folder`` as it is now, for :func:`begin_move` and :func:`put_back`."""
    try:
        return Held(read_regular_below(folder, [FOLDER, NAME], MOST_BYTES), True)
    except FileNotFoundError:
        return Held(None, True)
    except (OSError, FileOverCapError):
        return Held(None, False)


def begin_move(folder: Path, held: Held, current: str, to: str) -> Finding | None:
    """Record that a move from ``current`` to ``to`` begins, before it writes ``benchhand.toml``. The record keeps
    the stage ``held`` names when ``current`` is none of its moves' stages, so a stage set by hand stays one until
    a move installs a stage: a refusal, or a kill before the install, never records it as a move's. With no record
    that judges a stage, ``current`` is the stage, as a project's first move records it. A warning when it couldn't
    be written, naming ``current``."""
    record = held.record()
    edited = record is not None and current not in (record.stage, record.moving_to)
    stage = record.stage if record is not None and edited else current
    try:
        begun = FlowStageRecord(format=FORMAT, stage=stage, moving_to=to)
    except pydantic.ValidationError:
        return _unrecorded(current, "its id isn't one the stage record holds")
    why = _write(folder, canonical_json(begun.model_dump(mode="json", exclude_none=True)))
    return None if why is None else _unrecorded(current, why)


def put_back(folder: Path, held: Held, current: str) -> Finding | None:
    """Put the record back as ``held`` found it, for a move that set no stage: its bytes, or no record where there was
    none. One that couldn't be read back exactly judged no stage, and ``current`` is recorded in its place. A warning
    when it couldn't be written."""
    if not held.exact:
        return record_stage(folder, current)
    why = _write(folder, held.data)
    return None if why is None else _unrecorded(current, why)


def stopped_move(folder: Path, to: str) -> None:
    """Forget the move to ``to`` a kill stopped before it installed a stage, as the next open's recovery found it:
    the record's ``moving_to`` goes, so a later edit of ``[flow] stage`` by hand to ``to`` is named. A record that
    names another move, or none, is left; a write that fails leaves it, as the move's own put-back would."""
    record = read_stage(folder)
    if record is not None and record.moving_to == to:
        _write(
            folder, canonical_json(record.model_dump(mode="json", exclude={"moving_to"}, exclude_none=True))
        )


def _unrecorded(stage: str, why: str) -> Finding:
    why = "".join(each if " " <= each <= "~" else "?" for each in why)  # printable ASCII: see most_unrecorded
    message = (
        f"the stage {stage[:_MOST_STAGE]} is set, and {RECORD} couldn't record it ({why}), so a later edit of [flow] "
        "stage by hand can't be told from this move"
    )
    return warning(STAGE_UNRECORDED, RECORD, message[:2000])


def most_unrecorded() -> Finding:
    """A stand-in for the ``project.stage_unrecorded`` warning of a move's start, at least as long in any JSON a
    record holds it in as the warning :func:`begin_move` can give: its message is 2,000 characters, the most any
    gets, each of which RFC 8785 writes in two bytes, the most a printable ASCII character takes. A move checks its
    reply's size with it before it writes the record, so no refusal comes after that write (PR #1867 review r1)."""
    return warning(STAGE_UNRECORDED, RECORD, '"' * 2000)


def read_stage(folder: Path) -> FlowStageRecord | None:
    """The record of the stage the last move set in the project ``folder``, or None when no record is there or it
    can't be read as ``store/flow-stage`` holds one."""
    try:
        data = read_regular_below(folder, [FOLDER, NAME], MOST_BYTES)
    except (OSError, FileOverCapError):
        return None
    return _parsed(data)


def _parsed(data: bytes) -> FlowStageRecord | None:
    try:
        document = json.loads(data)
    except ValueError:
        return None
    if violations(SCHEMA, document):
        return None
    return FlowStageRecord.model_validate(document)


def edited_stage(folder: Path, stage: str) -> Finding | None:
    """``project.stage_edited`` when ``stage``, the one ``benchhand.toml`` holds now (or the flow's first stage when it
    holds none), is neither the stage the last move set nor the one a stopped move began to set; None when it is
    one of them, or when no record shows one."""
    record = read_stage(folder)
    if record is None or stage in (record.stage, record.moving_to):
        return None
    recorded = record.stage
    message = (
        f"[flow] stage is {stage[:_MOST_STAGE]}, and the last flow move set {recorded}: the stage was edited by hand, "
        "so the conditions of the stages between were never evaluated"
    )
    action = (
        f"Set [flow] stage in {CONFIG_FILE} back to {recorded}, then move it with flow.advance, which evaluates "
        "each transition's conditions; to go back, use flow.loop_back"
    )
    return warning(
        STAGE_EDITED, CONFIG_FILE, message[:2000], pointer="/flow/stage", subject=stage[:200], action=action
    )
