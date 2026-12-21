# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The bodies of the three profile tools: ``project.questions``, ``project.record_profile`` and
``project.check_profile`` (spec 005, FR-077, FR-078, FR-082; bead ``bhn-6bia``).

Each body calls spec 005's profile function (``applicable``, ``record_profile``, ``check_profile``) on the call's
project and reports every file the call read to the chain (``reads.reporting``, spec 011, FR-051): the product,
each part file, the cited decision, the requirements, the interfaces and the FEA case files. ``record_profile`` reads
the product's bytes before it rewrites them, and the report names those earlier bytes.

``project.questions`` lists every project-start question, with whether it and each field applies to the project
and, when it doesn't, why. A product or a part that doesn't read is an ``error`` with its findings, never a list
that claims a question doesn't apply for a part it couldn't read.

``project.record_profile`` turns the validated input into a ``Recording``. A refusal of the recorder is an ``error``
whose findings are the recorder's, the skipped option first. The input holds no free text, so the chain's input
validation refuses a string where a field takes none before this body runs (FR-082).

``project.check_profile`` takes no argument. The result is ``ok`` with the verdict ``fail`` when a finding is an
error and ``pass`` otherwise. The payload holds the findings in spec 008's order (FR-077), and the envelope carries
the same findings, so its guidance and the audit line's finding codes name them, as every other check tool's do
(spec 011, FR-043; spec 008, FR-036)."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

from benchhand_contracts import Finding
from benchhand_contracts.base import ContractModel
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus, Verdict
from benchhand_contracts.models.project.profile_schema import (
    ProfileCheck,
    ProfileField,
    ProfileNotApplicable,
    ProfileQuestion,
    ProfileQuestionField,
    ProfileQuestions,
    ProfileVerdict,
    RecordedProfile,
    RecordProfileInput,
)

from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.envelope.order import order_findings
from benchhand_core.flow.findings import NO_PROJECT
from benchhand_core.middleware import CallState, Envelope, ToolBody
from benchhand_core.record import documents
from benchhand_core.record.errors import RecordMissingError
from benchhand_core.record.finding import Severity, error
from benchhand_core.record.model import as_json
from benchhand_core.record.profile.check import check_profile
from benchhand_core.record.profile.questions import QUESTIONS, Field, Question, applicable
from benchhand_core.record.profile.recorder import Recording, hides_profile_input, record_profile
from benchhand_core.record.store import RecordRead, read_record
from benchhand_core.tools.reads import reporting

__all__ = [
    "CHECK_PROFILE",
    "QUESTIONS_TOOL",
    "RECORD_PROFILE",
    "project_check_profile_body",
    "project_questions_body",
    "project_record_profile_body",
]

QUESTIONS_TOOL = "project.questions"
RECORD_PROFILE = "project.record_profile"
CHECK_PROFILE = "project.check_profile"

_NO_PROJECT = "the call names no project, so there is no profile to ask about, record or check"
_LEAVES = ("value", "accepted_default")
_FLOW_PROFILE = "/flow/profile"
_STORAGE = "/storage"


def _no_project() -> Envelope:
    finding = error(NO_PROJECT, documents.PRODUCT.path, _NO_PROJECT)
    return build(ResultParts(status=EnvelopeStatus.error, findings=[finding]))


def _failed(findings: list[Finding]) -> Envelope:
    return build(ResultParts(status=EnvelopeStatus.error, findings=findings))


# --- project.questions -----------------------------------------------------------------------------------


def _unreadable(read: RecordRead) -> list[Finding]:
    """The findings of a product or a part that doesn't read (a part may hide an FDM process), else none."""
    broken = [failure for failure in read.errors if hides_profile_input(failure)]
    if read.product is None and not broken:
        broken = [RecordMissingError(documents.PRODUCT.path)]
    return [finding for failure in broken for finding in failure.findings()]


def _field_reason(item: Field, question_applies: bool, held: set[str]) -> ProfileNotApplicable | None:
    """Why `item` doesn't apply, None when it does: its question doesn't (no FDM planned), or the profile doesn't
    offer print-in-place."""
    if not question_applies:
        return ProfileNotApplicable.fdm_not_planned
    if item.pointer in held:
        return None
    return ProfileNotApplicable.print_in_place_not_offered


def _question(question: Question, held_fields: set[str], applying: set[int]) -> ProfileQuestion:
    applies = question.number in applying
    fields = []
    for item in question.fields:
        reason = _field_reason(item, applies, held_fields)
        fields.append(
            ProfileQuestionField(
                field=ProfileField(item.asked_key),
                default=item.default,
                applies=reason is None,
                reason=reason,
            )
        )
    return ProfileQuestion(
        number=question.number,
        wording=question.text,
        applies=applies,
        reason=None if applies else ProfileNotApplicable.fdm_not_planned,
        fields=fields,
    )


def _questions_payload(product: ContractModel, read: RecordRead) -> dict[str, Any]:
    """Every question in order, with whether it and each field applies, by the one applicability function."""
    parts = {pn: as_json(part) for pn, part in read.parts.items()}
    holding = applicable(as_json(product), parts)
    applying = {question.number for question in holding}
    held_fields = {item.pointer for question in holding for item in question.fields}
    questions = [_question(question, held_fields, applying) for question in QUESTIONS]
    payload = ProfileQuestions(questions=questions)
    return payload.model_dump(mode="json", exclude_none=True)


def project_questions_body() -> ToolBody:
    """The body of ``project.questions``."""

    def body(call: CallState) -> Envelope:
        root = call.context.project_root
        if root is None:
            return _no_project()
        with reporting(call):
            read = read_record(root)
        broken = _unreadable(read)
        if broken or read.product is None:
            return _failed(broken)
        payload = _questions_payload(read.product, read)
        return build(ResultParts(status=EnvelopeStatus.ok, payload=payload))

    return body


# --- project.record_profile ------------------------------------------------------------------------------


def _leaves(node: Mapping[str, Any], pointer: str) -> Iterator[tuple[str, Mapping[str, Any]]]:
    """Each answer of `node`, the nested answers of the input, with the JSON pointer from the product's root of the
    field it fills. An answer is the mapping that holds ``value`` or ``accepted_default``; a group of answers
    holds neither."""
    for name, child in node.items():
        if any(leaf in child for leaf in _LEAVES):
            yield f"{pointer}/{name}", child
        else:
            yield from _leaves(child, f"{pointer}/{name}")


def _recording(arguments: RecordProfileInput) -> Recording:
    """The recorder's input: the answers the call set, by pointer, and the pointers whose default it accepts. Only
    what the call set is read, never a default of the generated model."""
    sent = arguments.answers.model_dump(mode="json", exclude_unset=True)
    storage = sent.pop("storage", {})
    answers: dict[str, Any] = {}
    accepted: list[str] = []
    for pointer, answer in (*_leaves(sent, _FLOW_PROFILE), *_leaves(storage, _STORAGE)):
        if "value" in answer:
            answers[pointer] = answer["value"]
        if answer.get("accepted_default") is True:
            accepted.append(pointer)
    return Recording(answers=answers, accepted=accepted, decision=arguments.decision)


def _recorded_payload(decision: str, asked: Mapping[str, str]) -> dict[str, Any]:
    payload = RecordedProfile.model_validate({"decision": decision, "asked": dict(asked)})
    return payload.model_dump(mode="json", exclude_none=True)


def project_record_profile_body() -> ToolBody:
    """The body of ``project.record_profile``."""

    def body(call: CallState) -> Envelope:
        arguments = call.input
        if not isinstance(arguments, RecordProfileInput):
            raise TypeError("project.record_profile runs only on its validated arguments")
        root = call.context.project_root
        if root is None:
            return _no_project()
        with reporting(call):
            recorded = record_profile(root, _recording(arguments))
        if recorded.decision is None:
            return _failed(recorded.findings)
        payload = _recorded_payload(recorded.decision, recorded.asked)
        return build(ResultParts(status=EnvelopeStatus.ok, payload=payload, findings=recorded.findings))

    return body


# --- project.check_profile -------------------------------------------------------------------------------


def _check(root: Path) -> tuple[ProfileVerdict, list[Finding]]:
    findings = order_findings(check_profile(root))
    failing = any(finding.severity is Severity.error for finding in findings)
    return (ProfileVerdict.fail if failing else ProfileVerdict.pass_), findings


def project_check_profile_body() -> ToolBody:
    """The body of ``project.check_profile``."""

    def body(call: CallState) -> Envelope:
        root = call.context.project_root
        if root is None:
            return _no_project()
        with reporting(call):
            verdict, findings = _check(root)
        shown = [found.model_dump(mode="json", exclude_none=True) for found in findings]
        payload = ProfileCheck.model_validate({"verdict": verdict.value, "findings": shown}).model_dump(
            mode="json", exclude_none=True
        )
        wire = Verdict.fail if verdict is ProfileVerdict.fail else Verdict.pass_
        return build(ResultParts(status=EnvelopeStatus.ok, findings=findings, payload=payload, check=[wire]))

    return body
