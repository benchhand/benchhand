# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The stage a flow move set, and the warning of a stage edited by hand (design-v8.7 §5 Flow graph; bead bhn-b6st8).

``[flow] stage`` in ``benchhand.toml`` is the project's stage, and ``flow.advance`` moves it along a transition,
evaluating the transition's conditions. In the owner's rc.11 walkthrough the agent rewrote the whole file and kept
the stage at ``specify`` through every save and build: nothing showed that the stage hadn't come through a move.

``.benchhand/flow-stage.json`` (``store/flow-stage``) records the stage each move set: ``flow.advance`` and
``flow.loop_back`` write it after the move, under the store lock; nothing else writes it. :func:`edited_stage` compares it with the stage ``benchhand.toml`` holds now: a stage that
differs is ``project.stage_edited``, a warning that names both and the way back, and a record that is absent or can't
be read gives none, since nothing shows which stage a move set.

The record lives below the project folder, in its local state, with no link followed (``open_folder_below``), and
is replaced whole (``write_atomic_at``), so a crash leaves the old record or the new one. A write that fails leaves
the move done and adds a warning; the next check of the stage then reads the record before it."""

from __future__ import annotations

import json
import os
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

__all__ = ["RECORD", "STAGE_EDITED", "STAGE_UNRECORDED", "edited_stage", "read_stage", "record_stage"]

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


def record_stage(folder: Path, stage: str) -> Finding | None:
    """Record ``stage`` as the one a move set in the project ``folder``; a warning when it couldn't be written."""
    try:
        record = FlowStageRecord(format=FORMAT, stage=stage)
    except pydantic.ValidationError:
        return _unrecorded(stage, "its id isn't one the stage record holds")
    data = canonical_json(record.model_dump(mode="json"))
    try:
        fd = open_folder_below(folder, [FOLDER], create=True, sync_above=True)
        assert fd is not None  # made when missing
        try:
            write_atomic_at(fd, NAME, data)
        finally:
            os.close(fd)
    except OSError as failed:  # LinkedFolderError among them
        return _unrecorded(stage, failed.strerror or type(failed).__name__)
    return None


def _unrecorded(stage: str, why: str) -> Finding:
    message = (
        f"the stage {stage[:_MOST_STAGE]} is set, and {RECORD} couldn't record it ({why}), so a later edit of [flow] "
        "stage by hand can't be told from this move"
    )
    return warning(STAGE_UNRECORDED, RECORD, message[:2000])


def read_stage(folder: Path) -> str | None:
    """The stage the last move set in the project ``folder``, or None when no record is there or it can't be
    read as ``store/flow-stage`` holds one."""
    try:
        data = read_regular_below(folder, [FOLDER, NAME], MOST_BYTES)
        document = json.loads(data)
    except (OSError, ValueError, FileOverCapError):
        return None
    if violations(SCHEMA, document):
        return None
    return FlowStageRecord.model_validate(document).stage


def edited_stage(folder: Path, stage: str) -> Finding | None:
    """``project.stage_edited`` when ``stage``, the one ``benchhand.toml`` holds now (or the flow's first stage when it
    holds none), isn't the stage the last move set; None when it is, or when no record shows one."""
    recorded = read_stage(folder)
    if recorded is None or recorded == stage:
        return None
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
