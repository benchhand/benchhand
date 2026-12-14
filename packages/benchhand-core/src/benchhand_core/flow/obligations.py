# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Gate obligations, judged from the evidence assessment (spec 001, FR-019 to FR-023; research R12).

``judge`` reads each obligation from ``record.evidence.assess``'s ``EvidenceAssessment``, which has already applied
the approved and scoped dispositions, and never from the raw packet outcomes (FR-019). Each status gets one result of
four, ordered fail, unknown, not_assessed, pass (FR-021):

- fail is a fail, a waived obligation is settled and doesn't block, and an approved waiver is the assessment's, never
  this module's;
- unknown, stale and planned all read unknown, and an unknown never passes. The one exception is an unknown that the
  assessment's ``accepted_not_verified`` rows let through (FR-071): it still reads unknown, shows as accepted, not
  verified, and blocks no gate. A row that covers an obligation that doesn't read unknown, a fail above all, is refused
  with a finding and counts for nothing;
- not_assessed is open and visible and blocks nothing, but it never counts as pass, so an aggregate of passes and
  not_assessed results reads not_assessed;
- evidence that rests on a concept overlay never counts as record geometry (FR-023, RULE-47). An overlay's bundle is
  stamped by its kind, ``concept``, so a status with a source under that kind can't read pass or waived: it reads
  unknown, and a fail stays a fail.

An obligation the gate doesn't judge always gets an information finding that names it: one that isn't due at the
gate's stage, or that is out of scope for the service class (FR-020). Its result isn't rewritten.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from enum import Enum

from benchhand_contracts import EvidenceAssessment
from benchhand_contracts.models.record.bundle_manifest_schema import BundleKind
from benchhand_contracts.models.record.common_schema import Obligation, Stage
from benchhand_contracts.models.record.evidence_assessment_schema import ObligationStatus

from benchhand_core.flow.findings import (
    OBLIGATION_ACCEPTANCE_REFUSED,
    OBLIGATION_ACCEPTED_NOT_VERIFIED,
    OBLIGATION_CONCEPT_OVERLAY,
    OBLIGATION_FAILED,
    OBLIGATION_NOT_ASSESSED,
    OBLIGATION_NOT_DUE,
    OBLIGATION_OUT_OF_SCOPE,
    OBLIGATION_UNRESOLVED,
)
from benchhand_core.flow.gates import STAGES
from benchhand_core.flow.invariant import SEALED_VERSIONS
from benchhand_core.record.finding import Finding, error, info

__all__ = [
    "ORDER",
    "GateJudgement",
    "ObligationOutcome",
    "aggregate",
    "in_scope",
    "judge",
]

FAIL = "fail"
UNKNOWN = "unknown"
NOT_ASSESSED = "not_assessed"
PASS = "pass"
# The four results of a gate, worst first (FR-021).
ORDER = (FAIL, UNKNOWN, NOT_ASSESSED, PASS)
# The assessment's results that settle an obligation, and that read as pass for a gate without being one.
_SETTLED = frozenset({"pass", "waived", "not_applicable"})
# Where a concept overlay's bundle sits: its kind's directory under the sealed folder (FR-023).
_CONCEPT_OVERLAY = f".benchhand/sealed/{BundleKind.concept.value}/"

_MESSAGES = {
    OBLIGATION_FAILED: "an obligation failed, and no approved waiver settles it",
    OBLIGATION_UNRESOLVED: "an obligation is unknown, stale or planned, and an unknown never passes",
    OBLIGATION_NOT_ASSESSED: "an obligation is not assessed: it is open, it blocks nothing, and it isn't a pass",
    OBLIGATION_ACCEPTED_NOT_VERIFIED: "an unknown obligation is accepted, not verified: it still reads unknown",
    OBLIGATION_NOT_DUE: "an obligation isn't due at this stage, so this gate doesn't judge it",
    OBLIGATION_CONCEPT_OVERLAY: "an obligation rests on a concept overlay, which never counts as record geometry",
    OBLIGATION_ACCEPTANCE_REFUSED: "an accepted-not-verified row covers an obligation that doesn't read unknown",
}


@dataclass(frozen=True)
class ObligationOutcome:
    """One judged obligation: the assessment's own ``status``, the gate's ``result`` of the four, whether an accepted
    row lets its unknown through, and whether it ``blocks`` the gate."""

    obligation: str
    status: str
    result: str
    accepted_not_verified: bool
    blocks: bool


@dataclass(frozen=True)
class GateJudgement:
    """What a gate judged: each obligation it judged, a finding for every obligation it judged but didn't pass and for
    every one it didn't judge, and the aggregate result of the judged ones."""

    outcomes: tuple[ObligationOutcome, ...]
    findings: tuple[Finding, ...]

    @property
    def result(self) -> str:
        return aggregate(outcome.result for outcome in self.outcomes)

    @property
    def blocks(self) -> bool:
        return any(outcome.blocks for outcome in self.outcomes)


def aggregate(results: Iterable[str]) -> str:
    """The worst of ``results`` in the order fail, unknown, not_assessed, pass. Nothing assessed reads not_assessed,
    so an aggregate of passes and not_assessed results, or of none, never reads pass (FR-021)."""
    found = set(results)
    return next((result for result in ORDER if result in found), NOT_ASSESSED) if found else NOT_ASSESSED


# STUB(bhn-bwew): spec 007's `scope.in_scope()` over its service-class table replaces this body (research R12;
# 007, FR-032 and FR-033). Until then every obligation is in scope, which can block a fit-only prototype wrongly and
# never passes an unproved one. The gates keep no class list of their own.
def in_scope(obligation: Obligation, service_class: str | None) -> bool:
    """Whether a gate of a design of ``service_class`` must resolve ``obligation``; None when the design has none."""
    return True


def _value(member: object) -> str:
    return str(member.value) if isinstance(member, Enum) else str(member)


def _path(assessment: EvidenceAssessment) -> str:
    return f"{SEALED_VERSIONS}/{assessment.version}/manifest.json"


def _out_of_scope(path: str, obligation: Obligation, service_class: str | None) -> Finding:
    known = service_class or "unknown"
    return info(
        OBLIGATION_OUT_OF_SCOPE,
        path,
        f"an obligation is out of scope for the service class {known}, so it blocks no gate",
        subject=obligation.id,
    )


def _result(status: ObligationStatus) -> tuple[str, str]:
    """The status's own result, and its result of the four. An unrecognised result reads unknown."""
    shown = _value(status.result)
    if shown == FAIL:
        return shown, FAIL
    if shown in _SETTLED:
        return shown, PASS
    return shown, NOT_ASSESSED if shown == NOT_ASSESSED else UNKNOWN


def _on_overlay(status: ObligationStatus) -> bool:
    return any(source.startswith(_CONCEPT_OVERLAY) for source in status.sources)


def _accepted_rows(assessment: EvidenceAssessment) -> set[str]:
    return {row.obligation for row in assessment.accepted_not_verified or ()}


def _verdict(result: str, blocks: bool, path: str, ident: str) -> Finding | None:
    """The finding of an obligation's result: an error when it blocks, else information; None for a result with no
    finding (a pass, a waiver)."""
    if (result, blocks) == (FAIL, True):
        return error(OBLIGATION_FAILED, path, _MESSAGES[OBLIGATION_FAILED], subject=ident)
    if (result, blocks) == (UNKNOWN, True):
        return error(OBLIGATION_UNRESOLVED, path, _MESSAGES[OBLIGATION_UNRESOLVED], subject=ident)
    if (result, blocks) == (UNKNOWN, False):
        message = _MESSAGES[OBLIGATION_ACCEPTED_NOT_VERIFIED]
        return info(OBLIGATION_ACCEPTED_NOT_VERIFIED, path, message, subject=ident)
    if (result, blocks) == (NOT_ASSESSED, False):
        return info(OBLIGATION_NOT_ASSESSED, path, _MESSAGES[OBLIGATION_NOT_ASSESSED], subject=ident)
    return None


def _judge_one(
    path: str, status: ObligationStatus, accepted: set[str]
) -> tuple[ObligationOutcome, list[Finding]]:
    ident = status.obligation.id
    shown, result = _result(status)
    found: list[Finding] = []
    if result == PASS and _on_overlay(status):
        result = UNKNOWN
        found.append(
            error(OBLIGATION_CONCEPT_OVERLAY, path, _MESSAGES[OBLIGATION_CONCEPT_OVERLAY], subject=ident)
        )
    covered = ident in accepted and shown == UNKNOWN
    if ident in accepted and not covered:
        refused = _MESSAGES[OBLIGATION_ACCEPTANCE_REFUSED]
        found.append(error(OBLIGATION_ACCEPTANCE_REFUSED, path, refused, subject=ident))
    blocks = result == FAIL or (result == UNKNOWN and not covered)
    verdict = _verdict(result, blocks, path, ident)
    if verdict is not None:
        found.append(verdict)
    return ObligationOutcome(ident, shown, result, covered, blocks), found


def judge(assessment: EvidenceAssessment, stage: Stage, service_class: str | None = None) -> GateJudgement:
    """The gate at ``stage`` over ``assessment``, for a design of ``service_class``; None when it has none.

    An obligation due after ``stage``, or out of scope for the class, is not judged and gets an information finding
    that names it. Every other obligation is judged and is in ``outcomes``."""
    path = _path(assessment)
    accepted = _accepted_rows(assessment)
    outcomes: list[ObligationOutcome] = []
    findings: list[Finding] = []
    for status in assessment.statuses:
        obligation = status.obligation
        if STAGES.index(obligation.stage) > STAGES.index(stage):
            findings.append(
                info(OBLIGATION_NOT_DUE, path, _MESSAGES[OBLIGATION_NOT_DUE], subject=obligation.id)
            )
        elif not in_scope(obligation, service_class):
            findings.append(_out_of_scope(path, obligation, service_class))
        else:
            outcome, found = _judge_one(path, status, accepted)
            outcomes.append(outcome)
            findings.extend(found)
    return GateJudgement(tuple(outcomes), tuple(findings))
