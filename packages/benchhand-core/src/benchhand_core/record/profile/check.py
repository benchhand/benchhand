# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The profile check (spec 005, FR-008, FR-009, FR-047, FR-082 and FR-087; research R12).

`check_profile(root)` reads the record once, and its authored cases in the same pass, so all of one committed state
(FR-081), and returns findings only, each at the location of the offending value:

- the read errors of every file it reads: product.yaml, requirements.yaml, interfaces.yaml, design/policy.yaml,
  the parts folder and each part file, the cited decision and, while the profile turns FEA off, the listing of
  design/analysis/cases/, so a malformed input is a named finding, never a crash or a pass (FR-047);
- `record.work_limit`, in place of the reader's `record.too_large`, for a file past a byte, depth or alias bound or
  a case listing past its bound, and for a record with more part files than `PROFILE_PART_FILES` (FR-083);
- `profile.missing`, a product with no `flow.profile`;
- `profile.decision_missing`, a profile that cites no decision; a cited decision with no readable record is
  `decision.reference`, and one that doesn't approve `decision.not_approving` with the approvals reason, both by
  the rules validate uses (`rules.decisions.profile_citation`);
- `profile.decision_stale`, a cited approving decision whose subject is the profile but whose `subject_digest` isn't
  the current profile's (`model.approves_profile_answers`): the answers changed after it, and it approves none of
  them. A decision without the subject, recorded before record/decision 2.4.0, gets no finding, and its profile no
  setting credit;
- `profile.not_asked`, a question field that applies (`questions.applicable`, FR-004) and has no `asked` entry;
- `profile.default_changed`, a field marked `asked-accepted-default` whose value isn't its schema default;
- `profile.storage_superseded` (warning), a product that holds `storage.results_in_git` or
  `flow.profile.storage_results_in_git` and no `storage.sealed_binaries` (FR-087);
- `profile.conflict`, each conflict between the profile and the record (`conflicts`, FR-009).

The storage question's `asked` entry is `storage/sealed_binaries`, and a legacy `storage_results_in_git` entry
doesn't stand in for it: the legacy answer was a yes or no, not the three-value choice, so a product that holds
only the legacy answer is `profile.not_asked` as well as `profile.storage_superseded`.

It holds no stage table and isn't part of `validate()`: from which stage a finding blocks is spec 001's (005-M10).
A finding names fields by pointer, codes and safe labels (a PN, a requirement, interface or decision id), never a
record string (FR-082)."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

from benchhand_core.record import documents
from benchhand_core.record.errors import RecordMissingError, RecordTransactionError, RecordWorkLimitError
from benchhand_core.record.finding import Finding, error, pointer, warning
from benchhand_core.record.model import approves_profile_answers, as_json, binds_profile
from benchhand_core.record.profile.cases import authored_cases
from benchhand_core.record.profile.conflicts import PROFILE, Record, at, conflicts
from benchhand_core.record.profile.questions import Field, applicable
from benchhand_core.record.rules.decisions import profile_citation
from benchhand_core.record.store import PROFILE_PART_FILES, RecordRead, read_consistent, read_pass

TOO_LARGE = "record.too_large"
WORK_LIMIT = "record.work_limit"
MISSING = "profile.missing"
DECISION_MISSING = "profile.decision_missing"
DECISION_STALE = "profile.decision_stale"
NOT_ASKED = "profile.not_asked"
DEFAULT_CHANGED = "profile.default_changed"
STORAGE_SUPERSEDED = "profile.storage_superseded"
ACCEPTED = "asked-accepted-default"
SEALED_BINARIES = ("storage", "sealed_binaries")
LEGACY_STORAGE = (("storage", "results_in_git"), (*PROFILE, "storage_results_in_git"))
INPUTS = frozenset({documents.PRODUCT.path, documents.REQUIREMENTS.path, documents.INTERFACES.path})


Cases = tuple[tuple[str | None, ...], list[Finding]]
"""The authored FEA cases the check read, and the findings of their listing and reads (`cases.authored_cases`)."""


def check_profile(root: Path) -> list[Finding]:
    """The profile findings of the project at `root`. A work bound of FR-083 that a document or the part count is past
    gives one `record.work_limit` for it, never a partial pass: past `PROFILE_PART_FILES`, counted from the listing
    the pass reads its parts from, that one finding alone, and no part or case is read."""
    read, cases = _read(root)
    refused = _parts_refused(read)
    if refused is not None:
        return refused.findings()
    return [_work_limit(finding) for finding in _check(read, cases)]


def _parts_refused(read: RecordRead) -> RecordWorkLimitError | None:
    """The refusal of a parts folder past `PROFILE_PART_FILES`, when the pass gave one."""
    for failure in read.errors:
        if isinstance(failure, RecordWorkLimitError) and failure.path == documents.PARTS_DIR:
            return failure
    return None


def _work_limit(finding: Finding) -> Finding:
    """`finding` as `record.work_limit` when it is a refusal at a work bound (`record.too_large`)."""
    return finding.model_copy(update={"code": WORK_LIMIT}) if finding.code == TOO_LARGE else finding


def _read(root: Path) -> tuple[RecordRead, Cases]:
    """The record and, while the profile turns FEA off, its authored cases, all of one committed state (FR-081):
    the cases are read in the same pass as the documents, and the pass is checked against the transaction state as
    a whole, so a commit between them reads both again."""

    def once() -> tuple[RecordRead, Cases]:
        read = read_pass(root, part_files=PROFILE_PART_FILES)
        product = None if read.product is None else as_json(read.product)
        fea_off = at(product, *PROFILE, "fea", "enabled") is False
        return read, authored_cases(root) if fea_off and _parts_refused(read) is None else ((), [])

    found = read_consistent(root, once)
    return (RecordRead(errors=[found]), ((), [])) if isinstance(found, RecordTransactionError) else found


def _check(read: RecordRead, found: Cases) -> list[Finding]:
    cases, listing = found
    product = None if read.product is None else as_json(read.product)
    cited = at(product, *PROFILE, "decision")
    findings = _read_errors(read, cited if isinstance(cited, str) else None)
    if product is None:
        return findings or RecordMissingError(documents.PRODUCT.path).findings()
    findings += _storage(product)
    profile = at(product, *PROFILE)
    if not isinstance(profile, Mapping):
        message = "the product records no flow.profile: the project-start questions are unanswered"
        return [*findings, error(MISSING, documents.PRODUCT.path, message, pointer=pointer(*PROFILE))]
    parts = {pn: as_json(part) for pn, part in read.parts.items()}
    findings += _citation(cited, read, product)
    findings += _asked(product, parts)
    findings += listing
    findings += conflicts(_record(read, product, parts, cases))
    return findings


def _record(
    read: RecordRead, product: Mapping[str, Any], parts: Mapping[str, Any], cases: tuple[str | None, ...]
) -> Record:
    policy = None if read.policy is None else as_json(read.policy)
    requirements = None if read.requirements is None else as_json(read.requirements)
    interfaces = None if read.interfaces is None else as_json(read.interfaces)
    return Record(product, requirements, interfaces, parts, policy, cases)


def _read_errors(read: RecordRead, cited: str | None) -> list[Finding]:
    """The findings of each read error of a file the check reads, or of the record as a whole (a transaction state
    that can't be read). An absent design/policy.yaml is no error: the rigor is then standard."""
    decision = f"{documents.DECISIONS_DIR}/{cited}-" if cited else None
    findings: list[Finding] = []
    for failure in read.errors:
        path = failure.path
        if (
            path in INPUTS
            or path == documents.POLICY.path
            or path == documents.PARTS_DIR
            or path.startswith(f"{documents.PARTS_DIR}/")
            or (decision is not None and path.startswith(decision))
            or not path.startswith(f"{documents.DESIGN}/")
        ):
            findings.extend(failure.findings())
    return findings


def _citation(cited: object, read: RecordRead, product: Mapping[str, Any]) -> list[Finding]:
    if cited is None:
        message = "flow.profile cites no decision: the answers need the decision that holds them"
        return [
            error(DECISION_MISSING, documents.PRODUCT.path, message, pointer=pointer(*PROFILE, "decision"))
        ]
    if not isinstance(cited, str) or cited in read.refused_decisions or cited in read.unreadable_decisions:
        return []  # its read error is the finding
    found = profile_citation(cited, read)
    if found is not None:
        return [found]
    return _stale(cited, read, product)


def _stale(cited: str, read: RecordRead, product: Mapping[str, Any]) -> list[Finding]:
    """`profile.decision_stale` when the approving decision `cited` binds the profile but approved other answers."""
    decision = read.decisions.get(cited)
    if (
        decision is None
        or not binds_profile(decision.front)
        or approves_profile_answers(decision.front, product)
    ):
        return []
    message = (
        f"flow.profile no longer holds the answers {cited} approved: they changed after it, so it approves none of "
        "them"
    )
    action = "Record the profile again, which writes a decision that approves the answers it holds."
    return [
        error(
            DECISION_STALE,
            documents.PRODUCT.path,
            message,
            pointer=pointer(*PROFILE, "decision"),
            action=action,
        )
    ]


def _fields(product: Mapping[str, Any], parts: Mapping[str, Any]) -> Iterator[Field]:
    for question in applicable(product, parts):
        yield from question.fields


def _asked(product: Mapping[str, Any], parts: Mapping[str, Any]) -> list[Finding]:
    """One finding per applicable field with no `asked` entry, and per accepted default that isn't the default."""
    asked = at(product, *PROFILE, "asked")
    entries = asked if isinstance(asked, Mapping) else {}
    findings = []
    for item in _fields(product, parts):
        entry = entries.get(item.asked_key)
        if entry is None:
            message = f"{item.pointer} has no flow.profile.asked entry: its question was never asked"
            at_entry = pointer(*PROFILE, "asked", item.asked_key)
            findings.append(error(NOT_ASKED, documents.PRODUCT.path, message, pointer=at_entry))
        elif entry == ACCEPTED and _value(product, item) != item.default:
            message = (
                f"{item.pointer} is marked {ACCEPTED} but doesn't hold its default {_shown(item.default)}"
            )
            findings.append(error(DEFAULT_CHANGED, documents.PRODUCT.path, message, pointer=item.pointer))
    return findings


def _value(product: Mapping[str, Any], item: Field) -> Any:
    """The value of the field at `item.pointer`, or its default when the product leaves it out."""
    found = at(product, *item.pointer.split("/")[1:])
    return item.default if found is None else found


def _shown(value: Any) -> str:
    """A schema default as a message shows it: a word, a number or the FEA setting's fields."""
    if isinstance(value, Mapping):
        return "{" + ", ".join(f"{key}: {_shown(inner)}" for key, inner in value.items()) + "}"
    return str(value).lower() if isinstance(value, bool) else str(value)


def _storage(product: Mapping[str, Any]) -> list[Finding]:
    """`profile.storage_superseded` for a product that holds a legacy storage boolean and no sealed_binaries."""
    held = [where for where in LEGACY_STORAGE if isinstance(at(product, *where), bool)]
    if not held or at(product, *SEALED_BINARIES) is not None:
        return []
    named = " and ".join(".".join(where) for where in held)
    message = (
        f"the product holds {named} and no storage.sealed_binaries: spec 003's storage.sealed_binaries supersedes "
        "the yes or no, so absent it reads as ignored"
    )
    action = "Answer the storage question again, which records storage.sealed_binaries."
    return [
        warning(STORAGE_SUPERSEDED, documents.PRODUCT.path, message, pointer=pointer(*held[0]), action=action)
    ]
