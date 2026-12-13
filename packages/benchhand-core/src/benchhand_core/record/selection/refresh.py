# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The selection refresh (spec 013 FR-002 to FR-005, FR-055, FR-069; research R3): at a stage advance it records
an assessment of the current inputs, or says why it records none.

`plan` compares `input_digest` with the recorded digest first, and runs the assessment only when they differ:

- `unchanged`: the recorded digest is the current one; no write and no assessment.
- `assessed`: `status: assessed` and a new `assessment` (digest, method, date) are to be written.
- `reopened`: the choice is `confirmed` and its inputs changed. It is never restamped: no write, and
  `selection.assessment_stale` is the finding.
- `absent`: there is no `selection.yaml`, or it holds no candidate to assess (the contract allows `assessed` only
  with one). No write and no placeholder.
- `refused`: the record can't be read or the write was refused; the findings say why and nothing was written. The
  recorded assessment stays as it was, so `is_current` is computed as usual, and absent only when the record fails
  its schema and the current digest can't be computed (FR-069).

`apply` writes only `assessment` and `status`, through `record.store`, while it holds the project lock, and it
writes only the plan it was given: when `selection.yaml` or the inputs changed since the plan, it refuses. `refresh`
holds the lock from its read of the record through the write, so a second writer is serialised by it (FR-055). The
date comes from an injected clock. The refresh runs after the advance is committed, so a refusal never undoes the
advance.
"""

from __future__ import annotations

import datetime
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any

from benchhand_core.record import documents
from benchhand_core.record.errors import RecordError
from benchhand_core.record.finding import Finding, error
from benchhand_core.record.formats import ordered_like, parse_yaml, render_yaml
from benchhand_core.record.model import Record, as_json
from benchhand_core.record.selection.assess import assess_record
from benchhand_core.record.selection.digest import assessment_stale, input_digest
from benchhand_core.record.selection.reader import read_typed
from benchhand_core.record.store import RecordTransaction, check_document, read_text, record_lock
from benchhand_core.storage.lock import ProjectLock

SELECTION = documents.manufacturing("selection")
METHOD = "benchhand selection assessment"
CONFLICT = "selection.refresh_conflict"
ASSESSED = "assessed"
CONFIRMED = "confirmed"

Clock = Callable[[], datetime.date]


class RefreshKind(StrEnum):
    UNCHANGED = "unchanged"
    ASSESSED = "assessed"
    REOPENED = "reopened"
    ABSENT = "absent"
    REFUSED = "refused"


@dataclass(frozen=True)
class RefreshPlan:
    """What a refresh does and the findings it carries. `status` and `assessment` are what `apply` writes, and
    are set for `assessed` only. `before` is the `selection.yaml` the plan was made from, and `input_sha256` the
    digest of the inputs it read."""

    kind: RefreshKind
    findings: tuple[Finding, ...] = ()
    status: str | None = None
    assessment: dict[str, str] | None = None
    before: dict[str, Any] | None = None
    input_sha256: str | None = None


def _refused(findings: tuple[Finding, ...] | list[Finding]) -> RefreshPlan:
    return RefreshPlan(RefreshKind.REFUSED, tuple(findings))


def _selection_data(record: Record) -> dict[str, Any] | None:
    document = record.manufacturing.get("selection")
    return None if document is None else as_json(document)


class SelectionRefresh:
    """The refresh of the selection assessment of the project at `root`, dated by `clock`."""

    def __init__(self, root: Path, clock: Clock) -> None:
        self.root = root
        self._clock = clock

    def plan(self, record: Record) -> RefreshPlan:
        """What the refresh does on `record`. It reads and writes no file, and runs the assessment only when the
        recorded digest differs from the current one."""
        data = _selection_data(record)
        if data is None or not data["candidates"]:
            return RefreshPlan(RefreshKind.ABSENT)
        current = input_digest(record)
        recorded = (data.get("assessment") or {}).get("input_sha256")
        if recorded == current:
            return RefreshPlan(RefreshKind.UNCHANGED)
        if data["status"] == CONFIRMED:
            stale = assessment_stale(record)
            return RefreshPlan(RefreshKind.REOPENED, (stale,) if stale is not None else ())
        report = assess_record(record)
        assessment = {
            "input_sha256": report.input_sha256,
            "method": METHOD,
            "date": self._clock().isoformat(),
        }
        return RefreshPlan(RefreshKind.ASSESSED, (), ASSESSED, assessment, data, report.input_sha256)

    def apply(self, plan: RefreshPlan, lock: ProjectLock | None = None) -> RefreshPlan:
        """Write `plan` and give it back, or give the refused plan that says why nothing was written. Only an
        `assessed` plan writes, and only `assessment` and `status`. The write happens while the project lock is
        held: `lock` when the caller holds it, else taken here."""
        if plan.kind is not RefreshKind.ASSESSED:
            return plan
        try:
            with self._held(lock) as held:
                found = self._found_unchanged(plan)
                return self._write(plan, held) if found is None else found
        except RecordError as refusal:
            return _refused(refusal.findings())

    def refresh(self, lock: ProjectLock | None = None) -> RefreshPlan:
        """Read the record, plan and apply, holding the project lock from the read of `selection.yaml` through
        the write (FR-055), and give the plan, or the refused plan with its findings."""
        try:
            with self._held(lock) as held:
                read = read_typed(self.root)
                if read.record is None:
                    return _refused(read.findings[:1])
                plan = self.plan(read.record)
                return self._write(plan, held) if plan.kind is RefreshKind.ASSESSED else plan
        except RecordError as refusal:
            return _refused(refusal.findings())

    @contextmanager
    def _held(self, lock: ProjectLock | None) -> Iterator[ProjectLock]:
        if lock is None:
            with record_lock(self.root) as taken:
                yield taken
        else:
            lock.check(self.root)
            yield lock

    def _found_unchanged(self, plan: RefreshPlan) -> RefreshPlan | None:
        """None when the record, read under the lock, is as `plan` read it, else the refused plan."""
        read = read_typed(self.root)
        if read.record is None:
            return _refused(read.findings[:1])
        if _selection_data(read.record) != plan.before or input_digest(read.record) != plan.input_sha256:
            return _refused([_conflict()])
        return None

    def _write(self, plan: RefreshPlan, lock: ProjectLock) -> RefreshPlan:
        """Write `plan`, which was made from the record as read while `lock` is held."""
        text = read_text(self.root, SELECTION.path)
        data = parse_yaml(text)
        written = {**data, "status": plan.status, "assessment": plan.assessment}
        check_document(SELECTION, written)
        with RecordTransaction(self.root, lock=lock) as transaction:
            transaction.write(SELECTION.path, render_yaml(ordered_like(written, data)))
        return plan


def _conflict() -> Finding:
    return error(
        CONFLICT,
        SELECTION.path,
        "the selection or its inputs changed since the refresh was planned, so nothing was written",
        action="run the refresh again",
    )
