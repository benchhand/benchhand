# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The selection assessment (spec 013 FR-006, FR-008, FR-018, FR-050, FR-064; research R4): the payload of
`selection.assess`, composed from the selection rules over the typed record.

The use case decides whether any recommendation can be final (FR-008): spec 007's use-case assessment reads
it, and while it isn't ready every recommendation is conditional and each missing fact names its question.
The report is sorted by decision, candidate and requirement (FR-018), and `report_sha256` is
`fingerprints.digest` of the payload with that field left out, attached after hashing (FR-050). The
assessment reads the record and writes nothing (FR-006); a record that fails its contract or has an
unsupported version gives the loader's findings and no report (FR-014, FR-064)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from benchhand_contracts.models.record import selection_assessment_schema as assessment

from benchhand_core.envelope.order import order_findings
from benchhand_core.record.evidence.fingerprints import digest
from benchhand_core.record.evidence.use_case import assess_use_case, choice_questions, unknown_facts
from benchhand_core.record.evidence.view import JsonMap, items, view
from benchhand_core.record.finding import Finding
from benchhand_core.record.model import Record
from benchhand_core.record.selection.digest import assessment_stale, input_digest, is_current
from benchhand_core.record.selection.reader import read_typed
from benchhand_core.record.selection.rules.context import SelectionDocument, context
from benchhand_core.record.selection.rules.decisions import judge

SelectionAssessment = assessment.BenchhandSelectionAssessmentSelectionAssessPayloadProvisional
MissingFact = assessment.MissingFact1 | assessment.MissingFact2

_UNHASHED = "0" * 64  # the draft's report_sha256, replaced once the payload without it is hashed


@dataclass(frozen=True)
class SelectionRun:
    """The assessment of a project, or the findings that keep its record from being read: never a raise."""

    report: SelectionAssessment | None
    findings: tuple[Finding, ...] = ()


def _recorded(record: Record) -> assessment.RecordedSelection:
    document = record.manufacturing.get("selection")
    if not isinstance(document, SelectionDocument):
        return assessment.RecordedSelection(status=assessment.Status.absent, current=False)
    recorded = document.assessment
    return assessment.RecordedSelection(
        status=assessment.Status(document.status.value),
        input_sha256=recorded.input_sha256 if recorded is not None else None,
        decision=recorded.decision if recorded is not None else None,
        current=is_current(record) is True,
    )


def _missing_fact(name: str, fact: JsonMap, questions: dict[str, JsonMap]) -> MissingFact:
    """One unknown use-case fact with the question that tracks it and that question's flags. A question id
    that names no question could change anything, so both flags are set (fail closed)."""
    ident = fact.get("question")
    if not ident:
        # STUB(bhn-299p8): the contract can't say that a fact no question tracks could change the choice or
        # safety; `ready` is false for it all the same, so every recommendation stays conditional.
        return assessment.MissingFact2(fact=name, material_to_choice=False, safety_relevant=False)
    question = questions.get(str(ident))
    material, safety = (
        (True, True)
        if question is None
        else (bool(question.get("material_to_choice")), bool(question.get("safety_relevant")))
    )
    return assessment.MissingFact1(
        fact=name, question=str(ident), material_to_choice=material, safety_relevant=safety
    )


def use_case_readiness(record: Record) -> assessment.UseCaseReadiness:
    """Whether the use case supports a final choice (FR-008, FR-066), its unknown facts with their questions,
    and the open questions material to the choice or to safety."""
    seen = view(record)
    questions = {str(q.get("id")): q for q in items(seen.requirements_document.get("open_questions"))}
    return assessment.UseCaseReadiness(
        ready=assess_use_case(seen).final_ready,
        missing=[_missing_fact(name, fact, questions) for name, fact in unknown_facts(seen).items()],
        open_questions=choice_questions(seen),
    )


def report_digest(report: SelectionAssessment) -> str:
    """`fingerprints.digest` of `report` as its payload states it, with `report_sha256` left out (FR-050)."""
    return digest(report.model_dump(mode="json", by_alias=True, exclude_none=True, exclude={"report_sha256"}))


def assess_record(record: Record) -> SelectionAssessment:
    """The selection assessment of `record`, a typed record that read without error."""
    readiness = use_case_readiness(record)
    judged = judge(context(record), ready=readiness.ready)
    stale = assessment_stale(record)
    draft = SelectionAssessment(
        input_sha256=input_digest(record),
        report_sha256=_UNHASHED,
        recorded=_recorded(record),
        use_case=readiness,
        decisions=judged.decisions,
        findings=order_findings([*judged.findings, *([stale] if stale is not None else [])]),
    )
    return draft.model_copy(update={"report_sha256": report_digest(draft)})


def assess(root: Path) -> SelectionRun:
    """The selection assessment of the project at `root`, or the loader's first finding, in the loader's own
    order, when its record fails its contract or has an unsupported version: a malformed document is one
    finding, however many violations it holds. It takes no lock and writes nothing."""
    read = read_typed(root)
    if read.record is None:
        return SelectionRun(None, read.findings[:1])
    return SelectionRun(assess_record(read.record))
