# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The selection refresh (spec 013 FR-002 to FR-005, FR-055, FR-069; research R3): at a stage advance it records
an assessment of the current inputs, or says why it records none.

`plan` compares `input_digest` with the recorded digest first, and runs the assessment only when they differ:

- `unchanged`: the recorded digest is the current one; no write and no assessment. It still carries
  `selection.choice_eliminated` (FR-054) when the eligibility rules eliminate the recorded final choice.
- `assessed`: `status: assessed` and a new `assessment` (digest, method, date) are to be written.
- `reopened`: the choice is `confirmed` and its inputs changed. It is never restamped: no write, and
  `selection.assessment_stale` is the finding, with `selection.choice_eliminated` (FR-054) when the recorded
  final choice is now eliminated. An `assessed` plan carries that finding too.
- `absent`: there is no `selection.yaml`, or it holds no candidate to assess (the contract allows `assessed` only
  with one). No write and no placeholder.
- `refused`: the record can't be read or the write was refused; the findings say why and nothing was written. The
  recorded assessment stays as it was, so `is_current` is computed as usual, and absent only when the record fails
  its schema and the current digest can't be computed (FR-069).

`apply` writes only `assessment` and `status`, through `record.store`, while it holds the project lock, and it
writes only the plan it was given: for every outcome, when the text of `selection.yaml`, its parsed data or the
inputs changed since the plan, it refuses and writes nothing. A `record.commit_unconfirmed` raised after the bytes
are installed is not a refusal: the plan comes back `assessed` with that finding attached. `refresh`
holds the lock from its read of the record through the write, so a second writer is serialised by it (FR-055). The
date comes from an injected clock. The refresh runs after the advance is committed, so a refusal never undoes the
advance.

`SelectionRefresh.confirm` validates a confirmation made in chat as a design decision that approves (FR-046, FR-049
to FR-051, FR-054, FR-068; spec 013, FR-043): one that isn't accepted, or a recheck record, is `decision.not_approving`. It runs while the project lock is held, `lock` when the caller (spec 001's write boundary) holds
it, and re-runs the assessment on the record as it is. It writes nothing. It gives the findings
`selection.confirm_stale` when the new `report_sha256` isn't the reviewed one, or `selection.confirm_ineligible`
unless the named candidate is `final` under the named part and that part's recommendation isn't conditional;
otherwise it gives the decision, carrying the id the boundary will allocate, and the one effect, the text of
`selection.yaml` as `confirmed` (the assessment with its input digest, method, date and `decision`, and a final
recommendation of the candidate). Every final role of that recommendation (the new `primary` and a kept
`end_use`) must be `final` under every part's decision that lists it, else `selection.confirm_ineligible`
(FR-009): a candidate eliminated or conditional on any part is never a final choice. The recorded reasons are
kept only for the candidate they were recorded for; for another, the reason cites the confirming decision.
`selection.choice_eliminated` (FR-054), when the report carries it, rides on the confirmation's findings,
refused or not; the replacement of an eliminated recorded choice is not blocked by it. The caller passes the
decision and the effect to `WriteSession.commit` with `expect_id=decision.id` while it still holds the lock, so
the decision and the selection write publish in one record transaction, or neither does, and an id the
transaction allocates other than the one the effect cites is refused.
"""

from __future__ import annotations

import dataclasses
import datetime
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any

from benchhand_contracts.models.record.decision_schema import DesignDecision

from benchhand_core.record import documents
from benchhand_core.record.errors import RecordError, RecordMissingError
from benchhand_core.record.finding import Finding, error, pointer
from benchhand_core.record.formats import ordered_like, parse_yaml, render_yaml
from benchhand_core.record.model import Decision, Record, as_json
from benchhand_core.record.selection.assess import SelectionAssessment, assess_record
from benchhand_core.record.selection.digest import assessment_stale, input_digest
from benchhand_core.record.selection.reader import read_typed
from benchhand_core.record.selection.rules.context import context
from benchhand_core.record.selection.rules.decisions import judge
from benchhand_core.record.selection.rules.eligibility import CHOICE_ELIMINATED
from benchhand_core.record.store import (
    COMMIT_UNCONFIRMED,
    RecordTransaction,
    check_document,
    next_decision_id,
    read_text,
    record_lock,
)
from benchhand_core.storage.lock import ProjectLock

SELECTION = documents.manufacturing("selection")
METHOD = "benchhand selection assessment"
CONFLICT = "selection.refresh_conflict"
ASSESSED = "assessed"
CONFIRMED = "confirmed"
CONFIRM_STALE = "selection.confirm_stale"
CONFIRM_INELIGIBLE = "selection.confirm_ineligible"

_UNRECORDED = "not recorded: see the confirming decision"
# the recommendation's text about the choice it was recorded for; the other roles are kept
_OF_A_CHOICE = ("reasons", "limits", "what_would_change")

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
    digest of the inputs it read; `raw` is the text of `selection.yaml` it read (None when there is none)."""

    kind: RefreshKind
    findings: tuple[Finding, ...] = ()
    status: str | None = None
    assessment: dict[str, str] | None = None
    before: dict[str, Any] | None = None
    input_sha256: str | None = None
    raw: str | None = None


@dataclass(frozen=True)
class Confirmation:
    """What `SelectionRefresh.confirm` gives: the findings that refused it, with nothing to write, or the
    `decision` to write, with the `effects` that go with it, by project path. A confirmed one may still carry
    findings (`selection.choice_eliminated`): they don't refuse it."""

    findings: tuple[Finding, ...] = ()
    decision: Decision | None = None
    effects: Mapping[str, str] = field(default_factory=dict)

    @property
    def confirmed(self) -> bool:
        return self.decision is not None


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
        """What the refresh does on `record`. It writes no file, and runs the assessment only when the recorded
        digest differs from the current one. It reads the text of `selection.yaml` for `apply` to compare."""
        try:
            return self._plan(record, _raw(self.root))
        except RecordError as refusal:
            return _refused(refusal.findings())

    def _plan(self, record: Record, raw: str | None) -> RefreshPlan:
        data = _selection_data(record)
        current = input_digest(record)
        if data is None or not data["candidates"]:
            return RefreshPlan(RefreshKind.ABSENT, before=data, input_sha256=current, raw=raw)
        base = RefreshPlan(RefreshKind.UNCHANGED, before=data, input_sha256=current, raw=raw)
        if (data.get("assessment") or {}).get("input_sha256") == current:
            return dataclasses.replace(base, findings=_eliminated_choice(record))
        report = assess_record(record)
        blocking = tuple(f for f in report.findings if f.code == CHOICE_ELIMINATED)
        if data["status"] == CONFIRMED:
            stale = assessment_stale(record)
            findings = ((stale,) if stale is not None else ()) + blocking
            return dataclasses.replace(base, kind=RefreshKind.REOPENED, findings=findings)
        assessment = {
            "input_sha256": report.input_sha256,
            "method": METHOD,
            "date": self._clock().isoformat(),
        }
        return dataclasses.replace(
            base, kind=RefreshKind.ASSESSED, findings=blocking, status=ASSESSED, assessment=assessment
        )

    def apply(self, plan: RefreshPlan, lock: ProjectLock | None = None) -> RefreshPlan:
        """Write `plan` and give it back, or give the refused plan that says why nothing was written. Only an
        `assessed` plan writes, and only `assessment` and `status`. Every other plan is checked the same way
        and given back. This happens while the project lock is held: `lock` when the caller holds it, else taken
        here."""
        if plan.kind is RefreshKind.REFUSED:
            return plan
        try:
            with self._held(lock) as held:
                found = self._found_unchanged(plan)
                if found is not None:
                    return found
                return self._write(plan, held) if plan.kind is RefreshKind.ASSESSED else plan
        except RecordError as refusal:
            return _refused(refusal.findings())

    def refresh(self, lock: ProjectLock | None = None) -> RefreshPlan:
        """Read the record, plan and apply, holding the project lock from the read of `selection.yaml` through
        the write (FR-055), and give the plan, or the refused plan with its findings."""
        try:
            with self._held(lock) as held:
                raw = _raw(self.root)
                read = read_typed(self.root)
                if read.record is None:
                    return _refused(read.findings[:1])
                plan = self._plan(read.record, raw)
                return self._write(plan, held) if plan.kind is RefreshKind.ASSESSED else plan
        except RecordError as refusal:
            return _refused(refusal.findings())

    def confirm(
        self,
        decision: Decision,
        reviewed_sha256: str,
        *,
        part: str,
        candidate: str,
        lock: ProjectLock | None = None,
    ) -> Confirmation:
        """Validate the confirmation of `candidate` under `part`'s decision by the design `decision`, which the
        user made after reviewing the report whose `report_sha256` is `reviewed_sha256`, and give the write to
        publish with it, or the findings that refuse it. Nothing is written here. A caller that publishes the
        write holds the project lock from this call until its commit, and passes it as `lock`; else the lock is
        held for this call only. A decision that isn't a design decision is a caller error (ValueError); one that
        doesn't approve (`Decision.approves`: not accepted, or a recheck record) is refused with
        `decision.not_approving` before the record is read, since the confirmed selection cites it as gate credit."""
        if not isinstance(decision.front, DesignDecision):
            raise ValueError("a selection is confirmed by a design decision")
        refused = _not_approving(decision)
        if refused is not None:
            return Confirmation((refused,))
        try:
            with self._held(lock):
                return self._confirm(decision, reviewed_sha256, part, candidate)
        except RecordError as refusal:
            return Confirmation(tuple(refusal.findings()))

    def _confirm(self, decision: Decision, reviewed_sha256: str, part: str, candidate: str) -> Confirmation:
        read = read_typed(self.root)
        if read.record is None:
            return Confirmation(read.findings[:1])
        report = assess_record(read.record)
        carried = tuple(
            Finding.model_validate(f.model_dump(mode="json", exclude_none=True))
            for f in report.findings
            if f.code == CHOICE_ELIMINATED
        )
        # the stale and named-candidate refusals come before the reread of selection.yaml, which may be gone
        refused = _stale(report, reviewed_sha256) or _ineligible(report, part, candidate)
        if refused is not None:
            return Confirmation((refused, *carried))
        data = parse_yaml(read_text(self.root, SELECTION.path))
        refused = _roles_ineligible(report, data, candidate)
        if refused is not None:
            return Confirmation((refused, *carried))
        # the id the write boundary allocates next, under the lock this call holds; the commit refuses another
        key = next_decision_id(self.root)
        named = dataclasses.replace(decision, front=decision.front.model_copy(update={"id": key}))
        text = self._confirmed_text(report, data, part, candidate, key)
        return Confirmation(carried, named, {SELECTION.path: text})

    def _confirmed_text(
        self, report: SelectionAssessment, data: dict[str, Any], part: str, candidate: str, decision_id: str
    ) -> str:
        """`selection.yaml` as it is, confirmed: the recommendation (reasons, limits and what would change) with
        the chosen candidate as its final primary. The recorded one is kept for the candidate it was recorded for;
        else the reasons are the assessment's, when the candidate is its ranked primary, or cite the decision."""
        written = {
            **data,
            "status": CONFIRMED,
            "assessment": {
                "input_sha256": report.input_sha256,
                "method": METHOD,
                "date": self._clock().isoformat(),
                "decision": decision_id,
            },
            "recommendation": {
                **_recorded_for(report, data, part, candidate, decision_id),
                "status": "final",
                "primary": candidate,
            },
        }
        check_document(SELECTION, written)
        return render_yaml(ordered_like(written, data))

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
        raw = _raw(self.root)
        read = read_typed(self.root)
        if read.record is None:
            return _refused(read.findings[:1])
        same = (
            raw == plan.raw
            and _selection_data(read.record) == plan.before
            and input_digest(read.record) == plan.input_sha256
        )
        return None if same else _refused([_conflict()])

    def _write(self, plan: RefreshPlan, lock: ProjectLock) -> RefreshPlan:
        """Write `plan`, which was made from the record as read while `lock` is held."""
        text = read_text(self.root, SELECTION.path)
        if text != plan.raw:
            return _refused([_conflict()])
        data = parse_yaml(text)
        written = {**data, "status": plan.status, "assessment": plan.assessment}
        check_document(SELECTION, written)
        try:
            with RecordTransaction(self.root, lock=lock) as transaction:
                transaction.write(SELECTION.path, render_yaml(ordered_like(written, data)))
        except RecordError as refusal:
            if refusal.code != COMMIT_UNCONFIRMED:
                raise
            # The bytes are installed; only their durability is unknown.
            return dataclasses.replace(plan, findings=(*plan.findings, *refusal.findings()))
        return plan


def _not_approving(decision: Decision) -> Finding | None:
    """`decision.not_approving` unless `decision` approves (`Decision.approves`): a confirmed selection cites its
    decision as gate credit (`record.selection.decision`), so a decision that isn't accepted, or a recheck record,
    never confirms one (spec 013, FR-043)."""
    if decision.approves:
        return None
    return error(
        "decision.not_approving",
        SELECTION.path,
        "a selection is confirmed only by a design decision that approves: one with status accepted that records "
        "no lowered recheck threshold",
        pointer=pointer("assessment", "decision"),
        action="write the confirmation as an accepted design decision without recheck",
    )


def _stale(report: SelectionAssessment, reviewed_sha256: str) -> Finding | None:
    """`selection.confirm_stale` when the new report isn't the one the user reviewed (FR-049, FR-069)."""
    if report.report_sha256 == reviewed_sha256:
        return None
    return error(
        CONFIRM_STALE,
        SELECTION.path,
        f"the reviewed report ({reviewed_sha256[:12]}) is not the report of the current record "
        f"({report.report_sha256[:12]})",
        action="run selection.assess, review its report, then confirm with that report's digest",
    )


def _ineligible(report: SelectionAssessment, part: str, candidate: str) -> Finding | None:
    """`selection.confirm_ineligible` unless `candidate` is final under `part`'s decision and that decision's
    recommendation isn't conditional (FR-054, FR-068)."""
    why = _why_ineligible(report, part, candidate)
    if why is None:
        return None
    return error(
        CONFIRM_INELIGIBLE,
        SELECTION.path,
        f"{candidate} can't be confirmed for {part}: {why}",
        action="choose a final candidate of that part once its recommendation is no longer conditional",
    )


def _why_ineligible(report: SelectionAssessment, part: str, candidate: str) -> str | None:
    decision = next((d for d in report.decisions if d.part == part), None)
    if decision is None:
        return "the report has no decision for that part"
    found = next((c for c in decision.candidates if c.id == candidate), None)
    if found is None:
        return "the report doesn't list it under that part"
    if found.status.value != "final":
        return f"its status is {found.status.value}, not final"
    if decision.recommendation.conditional:
        return f"the part's recommendation is conditional: {decision.recommendation.reason}"
    return None


def _recorded_for(
    report: SelectionAssessment, data: dict[str, Any], part: str, candidate: str, decision_id: str
) -> dict[str, Any]:
    """The recommendation `candidate` is confirmed with: the recorded one when it was recorded for `candidate`
    (its primary, else the part's ranked primary), else reasons for `candidate` alone."""
    recorded = data.get("recommendation") or {}
    ranked = next(d.recommendation for d in report.decisions if d.part == part)
    if recorded and (recorded.get("primary") or ranked.primary) == candidate:
        return recorded
    if not recorded and ranked.primary == candidate:
        reason = ranked.reason
    else:
        reason = f"{candidate} was chosen by the user in {decision_id}, after reviewing the assessment report"
    kept = {k: v for k, v in recorded.items() if k not in _OF_A_CHOICE}
    return {**kept, "reasons": [reason], "limits": [_UNRECORDED], "what_would_change": [_UNRECORDED]}


def _roles_ineligible(report: SelectionAssessment, data: dict[str, Any], candidate: str) -> Finding | None:
    """`selection.confirm_ineligible` unless every final role the confirmed recommendation holds, the new
    `primary` and a kept `end_use`, is `final` under every part's decision that lists it (FR-009)."""
    recorded = data.get("recommendation") or {}
    roles = {"primary": candidate, **{r: recorded[r] for r in ("end_use",) if recorded.get(r)}}
    for role, ident in roles.items():
        why = _why_not_final_anywhere(report, ident)
        if why is not None:
            return error(
                CONFIRM_INELIGIBLE,
                SELECTION.path,
                f"the final {role.replace('_', ' ')} {ident} can't be recorded: {why}",
                pointer=pointer("recommendation", role),
                subject=ident,
                action="choose candidates that are final under every part they are listed under",
            )
    return None


def _why_not_final_anywhere(report: SelectionAssessment, ident: str) -> str | None:
    for decision in report.decisions:
        for found in decision.candidates:
            if found.id == ident and found.status.value != "final":
                return f"its status under {decision.part} is {found.status.value}, not final"
    return None


def _eliminated_choice(record: Record) -> tuple[Finding, ...]:
    """`selection.choice_eliminated` (FR-054) for an unchanged selection. The recorded assessment holds only
    digest, method and date, so it cannot say this. The eligibility rules say it, read-only: no assessment
    report is built and nothing is written."""
    judged = judge(context(record), ready=False)
    return tuple(f for f in judged.findings if f.code == CHOICE_ELIMINATED)


def _raw(root: Path) -> str | None:
    """The text of `selection.yaml`, or None when there is none."""
    try:
        return read_text(root, SELECTION.path)
    except RecordMissingError:
        return None


def _conflict() -> Finding:
    return error(
        CONFLICT,
        SELECTION.path,
        "the selection or its inputs changed since the refresh was planned, so nothing was written",
        action="run the refresh again",
    )
