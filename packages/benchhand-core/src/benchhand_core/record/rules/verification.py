# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""verification.csv against requirements.yaml: one row per requirement, no row for an unknown one, and no
requirement id given twice, which would let one row stand for two requirements.

The matrix is read by header name (`store.matrix_from_text`). A column the header lacks or names twice leaves the
checks that need it nothing to judge, so each such check is skipped and named once, with `record.check_skipped`.
Only a contract-valid row counts toward coverage, a not_applicable row with its reason or decision among them. A
not_applicable or waived row's decision id is checked against the record's decisions, and a not_applicable row on
its decision alone needs one that approves, by the rules the evidence assessment shares."""

from __future__ import annotations

from collections.abc import Collection, Mapping

from benchhand_core.record import contracts, documents
from benchhand_core.record.finding import Finding, error, info, pointer
from benchhand_core.record.model import Decision, Requirements
from benchhand_core.record.rules.decisions import DECIDED_RESULTS, unapproved_basis, unknown_decision
from benchhand_core.record.store import MatrixRow, VerificationMatrix

VERIFICATION = documents.VERIFICATION.path
REQUIREMENTS = documents.REQUIREMENTS.path
REQUIRED_COLUMNS = tuple(contracts.schema(documents.VERIFICATION.contract)["required"])

COVERAGE = "verification coverage"  # needs every required column: only a contract-valid row counts
REQUIREMENT_IDS = "verification requirement ids"  # the unknown and duplicate requirement checks
ROW_CONTRACT = "verification row contract"  # a row's contract check, which needs every column it judges
DECISION_REFERENCES = "verification decision references"  # a not_applicable or waived row's decision id


def _unusable(matrix: VerificationMatrix) -> dict[str, str]:
    """Each column the header lacks or names twice, with why."""
    return dict.fromkeys(matrix.missing, "missing") | dict.fromkeys(matrix.duplicated, "named more than once")


def _skipped(check: str, column: str, why: str) -> Finding:
    message = f"the {check} check is skipped: the column {column} is {why}"
    return info("record.check_skipped", VERIFICATION, message, line=1, subject=column)


def contract_skips(matrix: VerificationMatrix) -> list[Finding]:
    """The row contract can't judge a column the header lacks or names twice, nor a rule that reads it, such as
    a waived row's reason: one skip for each such column."""
    return [_skipped(ROW_CONTRACT, column, why) for column, why in _unusable(matrix).items()]


def _duplicate_requirements(requirements: Requirements) -> list[Finding]:
    findings: list[Finding] = []
    first: dict[str, int] = {}
    for index, requirement in enumerate(requirements.requirements):
        if requirement.id in first:
            message = f"{requirement.id} is also the id of requirements/{first[requirement.id]}"
            at = pointer("requirements", index, "id")
            findings.append(
                error("requirements.duplicate", REQUIREMENTS, message, pointer=at, subject=requirement.id)
            )
        first.setdefault(requirement.id, index)
    return findings


def _stated_requirement(row: MatrixRow) -> str | None:
    """The row's requirement id. The matrix keeps a cell only when it meets the row contract, so the id meets
    its pattern and is safe to quote."""
    requirement = row.cells.get("requirement")
    return requirement if isinstance(requirement, str) else None


def _row_requirements(rows: tuple[MatrixRow, ...], known: dict[str, None]) -> list[Finding]:
    findings = []
    seen: set[str] = set()
    for row in rows:
        requirement = _stated_requirement(row)
        if requirement is None:
            continue
        where = pointer(row.index, "requirement")
        if requirement in seen:
            message = f"{requirement} has more than one verification row"
            findings.append(error("verification.duplicate", VERIFICATION, message, pointer=where))
        elif requirement not in known:
            message = f"{requirement} is not a requirement in {REQUIREMENTS}"
            findings.append(error("verification.unknown_requirement", VERIFICATION, message, pointer=where))
        seen.add(requirement)
    return findings


def _coverage(rows: tuple[MatrixRow, ...], known: dict[str, None]) -> list[Finding]:
    covered = {row.model.requirement for row in rows if row.model is not None}
    stated = {_stated_requirement(row) for row in rows}
    findings = []
    for requirement in known:
        if requirement in covered:
            continue
        message = f"requirement {requirement} has no verification row"
        if requirement in stated:
            message += " that meets its contract"
        findings.append(error("verification.missing", VERIFICATION, message, subject=requirement))
    return findings


def check(matrix: VerificationMatrix, requirements: Requirements) -> list[Finding]:
    known = dict.fromkeys(requirement.id for requirement in requirements.requirements)
    findings = _duplicate_requirements(requirements)
    unusable = _unusable(matrix)
    if "requirement" in unusable:
        findings.append(_skipped(REQUIREMENT_IDS, "requirement", unusable["requirement"]))
    else:
        findings.extend(_row_requirements(matrix.rows, known))
    lacking = [column for column in unusable if column in REQUIRED_COLUMNS]
    findings.extend(_skipped(COVERAGE, column, unusable[column]) for column in lacking)
    if not lacking:
        findings.extend(_coverage(matrix.rows, known))
    return findings


def _result_unread(row: MatrixRow) -> bool:
    """Whether the row's result is unknown: its column is missing or ambiguous, or its cell breaks the contract."""
    return "result" not in row.cells


def _decision_ambiguous(matrix: VerificationMatrix) -> list[Finding]:
    """A decision column named twice hides every row's decision: one skip, when a row may need its decision."""
    touched = any(_result_unread(row) or row.cells["result"] in DECIDED_RESULTS for row in matrix.rows)
    return [_skipped(DECISION_REFERENCES, "decision", "named more than once")] if touched else []


def _result_skip(matrix: VerificationMatrix) -> Finding:
    why = _unusable(matrix).get("result")
    if why is not None:
        return _skipped(DECISION_REFERENCES, "result", why)
    message = (
        f"the {DECISION_REFERENCES} check is skipped for a row whose result cell breaks the row contract"
    )
    return info("record.check_skipped", VERIFICATION, message, subject="result")


def _unreadable_skip(decision: str) -> Finding:
    message = f"the {DECISION_REFERENCES} check is skipped for {decision}: its decision record does not read"
    return info("record.check_skipped", VERIFICATION, message, subject=decision)


def decision_references(
    matrix: VerificationMatrix, decisions: Mapping[str, Decision], unreadable: Collection[str]
) -> list[Finding]:
    """Each not_applicable or waived row whose decision id names none of the record's readable `decisions`
    (FR-008), and each not_applicable row without a reason whose decision doesn't approve (`unapproved_basis`). The
    decision column is optional, so a header without it leaves nothing to check. A decision cell that breaks the
    row contract is the reader's finding. What the check can't judge is named once (FR-027): a decision column
    named twice, a row whose result is unknown, and each `unreadable` decision a row cites, whose record keeps its
    reader error instead of a second finding."""
    if "decision" in matrix.duplicated:
        return _decision_ambiguous(matrix)
    findings: list[Finding] = []
    skipped: dict[str, Finding] = {}
    for row in matrix.rows:
        decision = row.cells.get("decision")
        if not isinstance(decision, str):
            continue
        if _result_unread(row):
            if decision not in decisions:
                skipped.setdefault("result", _result_skip(matrix))
        elif decision in unreadable and decision not in decisions:
            if row.cells["result"] in DECIDED_RESULTS:
                skipped.setdefault(decision, _unreadable_skip(decision))
        elif (finding := _row_decision(row, decision, decisions)) is not None:
            findings.append(finding)
    return findings + list(skipped.values())


def _row_decision(row: MatrixRow, decision: str, decisions: Mapping[str, Decision]) -> Finding | None:
    """The finding of `row`'s decision, by the rules the evidence assessment shares: an unknown decision, or a
    not_applicable row on a decision that doesn't approve alone."""
    result = row.cells["result"]
    return unknown_decision(result, decision, decisions, row.index) or unapproved_basis(
        result, row.cells.get("reason"), decision, decisions, row.index
    )
