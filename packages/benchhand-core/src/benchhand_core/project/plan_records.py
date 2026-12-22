# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The records of a write plan, read and written through their contracts (design-v8.7 §§3, 5 Write plans; bead
bhn-gp6tx.2).

- **The intent**, ``store/intent``: ``intent.json`` in the commit that ``<W>/intent`` names, whose parents are the
  plan's ``from`` and ``to``, so both stay reachable while it runs.
- **Slot and check records**, ``store/slot`` and ``store/slot-check``:
  ``.benchhand/recovered/<plan-ulid>/<attempt-ulid>.json`` and ``<attempt-ulid>.check.json``, each created with
  ``write_new`` and synced. The slot folder ``<attempt-ulid>/`` beside them holds the displaced file under its own
  base name.
- **The result**, ``store/result``: the blob that ``<P>/results/<wt>/<op_id>`` names, created only, where ``<wt>``
  is the worktree's name, ``main`` for the main worktree (design-v8.7 §3).

Every reader goes through the format dispatch rule first [C-40]: a record that declares a format this benchhand
doesn't read gives ``store.format_unknown`` before anything else of it is read, and nothing changes. A record that
declares a known format and breaks its schema gives ``store.record_invalid``."""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pydantic
import pygit2
from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.store.intent_schema import IntentRecord
from benchhand_contracts.models.store.result_schema import ResultRecord
from benchhand_contracts.models.store.slot_check_schema import SlotCheckRecord
from benchhand_contracts.models.store.slot_schema import SlotRecord
from benchhand_contracts.validation import violations

from benchhand_core.middleware.digest import canonical_json
from benchhand_core.project.formats import dispatch
from benchhand_core.project.refs import REF_ROOT, WorktreeState, create_ref
from benchhand_core.project.store import Store
from benchhand_core.project.ulid import is_ulid
from benchhand_core.storage.atomic import make_dirs, write_new
from benchhand_core.storage.inside import read_regular

__all__ = [
    "INTENT_FILE",
    "RECORD_INVALID",
    "RECOVERED_FOLDER",
    "PlanSite",
    "SlotEntry",
    "read_intent",
    "read_result",
    "read_slots",
    "result_ref",
    "utc_now",
    "write_check",
    "write_intent",
    "write_result",
    "write_slot_record",
]

RECORD_INVALID = "store.record_invalid"
INTENT_FILE = "intent.json"
RECOVERED_FOLDER = ".benchhand/recovered"
CHECK_SUFFIX = ".check.json"
RECORD_SUFFIX = ".json"
MAIN_WORKTREE = "main"

_INTENT = "benchhand.intent/1"
_SLOT = "benchhand.slot/1"
_CHECK = "benchhand.slot-check/1"
_RESULT = "benchhand.result/1"
_SCHEMA = "https://benchhand.dev/contracts/store/{}.schema.json"
_RECORD_CAP = 64 * 1024  # bytes of a slot, check or result record read; each holds a few ids
_INTENT_CAP = 16 * 1024 * 1024  # bytes of an intent read; it lists every path of the plan
_SIGNATURE = ("benchhand", "benchhand@localhost")


@dataclass(frozen=True)
class PlanSite:
    """Where a write plan runs: the store, this worktree's ``<W>`` resolver, the project folder, resolved, and its
    path relative to the worktree root."""

    store: Store
    state: WorktreeState
    folder: Path
    project_path: str

    @property
    def project_id(self) -> str:
        return self.state.project_id

    @property
    def recovered(self) -> Path:
        """``.benchhand/recovered/`` of the project folder."""
        return self.folder / RECOVERED_FOLDER


@dataclass(frozen=True)
class SlotEntry:
    """One slot record of a plan: its plan and attempt ids, the record, and its check record, or None while the
    slot is unchecked. ``file`` is where the slot holds the displaced file."""

    plan_id: str
    attempt: str
    record: SlotRecord
    check: SlotCheckRecord | None
    folder: Path

    @property
    def record_path(self) -> Path:
        return self.folder / f"{self.attempt}{RECORD_SUFFIX}"

    @property
    def check_path(self) -> Path:
        return self.folder / f"{self.attempt}{CHECK_SUFFIX}"

    @property
    def slot_folder(self) -> Path:
        return self.folder / self.attempt

    @property
    def file(self) -> Path:
        return self.slot_folder / Path(self.record.path).name


def utc_now() -> str:
    """The time now in UTC to the second, as the records write it."""
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _invalid(record: str, detail: str) -> Finding:
    message = (
        f"{record} breaks its record's shape ({detail}), so nothing was changed; it is benchhand's own file"
    )
    return Finding(code=RECORD_INVALID, severity=Severity.error, subject=record, message=message)


def _parse[Model: pydantic.BaseModel](
    record: str, data: bytes, form: str, schema: str, model: type[Model]
) -> Model | Finding:
    """The record ``data`` named ``record`` read as ``model``, after the format dispatch rule and its schema."""
    try:
        document = json.loads(data)
    except ValueError:
        document = None

    def read(found: Mapping[str, Any]) -> Model | Finding:
        problems = violations(_SCHEMA.format(schema), dict(found))
        if problems:
            return _invalid(record, problems[0].message)
        return model.model_validate(found)

    return dispatch(record, document, {form: read})


def _dump(model: pydantic.BaseModel) -> bytes:
    return canonical_json(model.model_dump(mode="json", by_alias=True))


def _signature() -> pygit2.Signature:
    return pygit2.Signature(*_SIGNATURE)


# The intent


def write_intent(site: PlanSite, intent: IntentRecord) -> pygit2.Oid:
    """Create ``<W>/intent``, create-only, naming a new commit whose tree holds ``intent.json`` and whose parents
    are the plan's ``from`` and ``to``; returns the commit. An intent that is there raises
    ``pygit2.AlreadyExistsError``."""
    repo = site.store.repo
    blob = repo.create_blob(_dump(intent))
    builder = repo.TreeBuilder()
    builder.insert(INTENT_FILE, blob, pygit2.enums.FileMode.BLOB)
    tree = builder.write()
    parents = [pygit2.Oid(hex=intent.from_), pygit2.Oid(hex=intent.to)]
    message = f"benchhand: {intent.kind.value} intent {intent.op_id}\n"
    commit = repo.create_commit(None, _signature(), _signature(), message, tree, parents)
    create_ref(site.store, site.state.ref("intent"), commit, written=[blob, tree])
    return commit


def read_intent(site: PlanSite) -> tuple[pygit2.Oid, IntentRecord] | Finding | None:
    """The commit that ``<W>/intent`` names and its record, or None when no plan runs. An intent whose format this
    benchhand doesn't read gives ``store.format_unknown``."""
    name = site.state.ref("intent")
    reference = site.store.repo.references.get(name)
    if reference is None:
        return None
    commit = site.store.repo.get(reference.target)
    entry = None
    if isinstance(commit, pygit2.Commit) and INTENT_FILE in commit.tree:
        entry = site.store.repo.get(commit.tree[INTENT_FILE].id)
    if (
        not isinstance(commit, pygit2.Commit)
        or not isinstance(entry, pygit2.Blob)
        or entry.size > _INTENT_CAP
    ):
        return _invalid(name, f"its commit holds no {INTENT_FILE}")
    parsed = _parse(name, entry.data, _INTENT, "intent", IntentRecord)
    return parsed if isinstance(parsed, Finding) else (commit.id, parsed)


# Slot and check records


def plan_folder(site: PlanSite, plan_id: str) -> Path:
    """``.benchhand/recovered/<plan-ulid>/``."""
    return site.recovered / plan_id


def write_slot_record(folder: Path, attempt: str, record: SlotRecord) -> None:
    """Create the slot record ``<attempt>.json`` in the plan folder ``folder``, synced, with the folders above it."""
    make_dirs(folder)
    write_new(folder / f"{attempt}{RECORD_SUFFIX}", _dump(record))


def write_check(entry: SlotEntry, check: SlotCheckRecord) -> None:
    """Create the check record of ``entry``, synced."""
    write_new(entry.check_path, _dump(check))


def _read_record[Model: pydantic.BaseModel](
    path: Path, form: str, schema: str, model: type[Model]
) -> Model | Finding:
    try:
        data = read_regular(path, _RECORD_CAP)
    except OSError as failed:
        return _invalid(str(path), f"it can't be read: {failed.strerror or failed}")
    return _parse(str(path), data, form, schema, model)


def read_slots(site: PlanSite, plan_id: str | None = None) -> list[SlotEntry] | Finding:
    """Every slot record under ``.benchhand/recovered/``, or only the plan ``plan_id``'s, in plan and attempt order,
    each with its check record when it has one. The first record whose format this benchhand doesn't read stops
    the read with ``store.format_unknown``."""
    plans = [plan_id] if plan_id is not None else _ulid_names(site.recovered, folders=True)
    entries: list[SlotEntry] = []
    for plan in plans:
        folder = plan_folder(site, plan)
        for attempt in _ulid_names(folder, folders=False):
            entry = _read_entry(folder, plan, attempt)
            if isinstance(entry, Finding):
                return entry
            entries.append(entry)
    return entries


def _read_entry(folder: Path, plan_id: str, attempt: str) -> SlotEntry | Finding:
    record = _read_record(folder / f"{attempt}{RECORD_SUFFIX}", _SLOT, "slot", SlotRecord)
    if isinstance(record, Finding):
        return record
    check_path = folder / f"{attempt}{CHECK_SUFFIX}"
    check = None
    if os.path.lexists(check_path):
        check = _read_record(check_path, _CHECK, "slot-check", SlotCheckRecord)
        if isinstance(check, Finding):
            return check
    return SlotEntry(plan_id, attempt, record, check, folder)


def _ulid_names(folder: Path, *, folders: bool) -> list[str]:
    """The ULID-named plan folders in ``folder``, or the attempt ids of its slot records, sorted."""
    try:
        names = os.listdir(folder)
    except FileNotFoundError:
        return []
    if folders:
        return sorted(name for name in names if is_ulid(name) and (folder / name).is_dir())
    found = (name.removesuffix(RECORD_SUFFIX) for name in names if name.endswith(RECORD_SUFFIX))
    return sorted(name for name in found if is_ulid(name))


# The result


def worktree_name(store: Store) -> str:
    """``<wt>``: ``main`` for the main worktree, else the name git keeps the linked worktree under."""
    return MAIN_WORKTREE if store.git_dir == store.common_dir else store.git_dir.name


def result_ref(site: PlanSite, op_id: str) -> str:
    """``<P>/results/<wt>/<op_id>``."""
    return f"{REF_ROOT}{site.project_id}/results/{worktree_name(site.store)}/{op_id}"


def read_result(site: PlanSite, op_id: str) -> ResultRecord | Finding | None:
    """The stored result of ``op_id``, or None when there is none."""
    name = result_ref(site, op_id)
    reference = site.store.repo.references.get(name)
    if reference is None:
        return None
    blob = site.store.repo.get(reference.target)
    if not isinstance(blob, pygit2.Blob) or blob.size > _RECORD_CAP:
        return _invalid(name, "it names no result blob")
    return _parse(name, blob.data, _RESULT, "result", ResultRecord)


def write_result(site: PlanSite, result: ResultRecord) -> ResultRecord | Finding:
    """Create the result of ``result.op_id``, create-only, with B1 and B2, and return the stored one: when one is
    there already, that one."""
    blob = site.store.repo.create_blob(_dump(result))
    try:
        create_ref(site.store, result_ref(site, result.op_id), blob)
    except pygit2.AlreadyExistsError:
        pass
    stored = read_result(site, result.op_id)
    assert stored is not None  # the ref exists now, whoever created it
    return stored
