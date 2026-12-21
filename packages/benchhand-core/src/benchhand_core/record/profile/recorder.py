# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Recording the project profile: the answers to the start questions, and the decision that holds them, in one
record transaction (spec 005, FR-002 to FR-007, FR-081, FR-082 and FR-087; research R12).

`record_profile(root, recording)` takes, for each applicable field, an answer or an accepted default, and an
optional decision id. It writes `flow.profile` and `storage.sealed_binaries` of `design/product.yaml` as text, through
`migrate.yaml_edit`, so comments, key order and flow style stay and every string is quoted, and an accepted
design decision, `design/decisions/DR-###-flow-profile.md`, that lists every answer and who gave it. The decision
carries the subject `product.flow.profile` and the `subject_digest` of the profile as the new text reads back
(record/decision 2.4.0), so it approves those answers only. When the replaced profile cites an accepted decision
that binds the profile, that decision is marked superseded by the new one: its `status` is spliced and its
`superseded_by` added as text, so its comments and every other byte stay, and a front matter the editor can't change
so refuses the recording (`profile.supersede_unsupported`), for a hand edit. All the files, and the decision
index `design/decisions/index.md` (`flow.decision_index`, FR-006), are staged in one `RecordTransaction`, which
allocates the decision id under the project lock, so a failure in any write leaves them all as they were. The recorder never writes `flow.profile.storage_results_in_git` or
`storage.results_in_git` (FR-087). A second recording replaces `flow.profile` under its new decision (FR-005), field by
field (`yaml_edit.merge_entry`): only the values that change are spliced and a stale field is removed, so the
comments around them stay. A recording that would still drop a comment, such as one inside a stale field or inside a
mapping that a scalar replaces, is refused (`profile.layout_unsupported`), and nothing changes. So is one that would
change, replace or remove a YAML block scalar (`|` or `>`) inside the profile, and one whose edit would leave text
that doesn't parse; a block scalar that keeps its value stays as written. A recording reports the decision of the
profile it replaced, read under the lock (`Recorded.replaced`), so when two recordings overlap, the later one says
that it replaced the earlier one's profile. The
transaction replaces product.yaml only while it holds the bytes the new text was built from, so an editor's save
in between refuses the recording with `record.changed_on_disk` (`RecordTransaction.write`, `expect`).

A refusal is a list of findings, never an exception, and changes nothing. The first findings name a skipped option, an
answer to a question that doesn't apply (`profile.option_skipped`, FR-004); then, per question in order, one that is
neither answered nor accepted (`profile.answer_missing`) or is both (`profile.answer_conflict`); then each answer
that breaks its field's contract and a decision id that does (`record.schema`, at the pointer of the answer). An
answer is typed by its field, an enum, a boolean or a number, and the decision id by its `DR-###` pattern, so a
string where a field takes none, such as a pasted credential, is refused at its pointer. A refusal names fields and
codes only: it neither quotes nor writes a submitted value (FR-082).
"""

from __future__ import annotations

import copy
import datetime
import json
from collections.abc import Collection, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import benchhand_contracts
import yaml
from benchhand_contracts.models.record.decision_schema import DesignDecision, Status1

from benchhand_core.flow.decision_index import (
    INDEX_LINKED,
    INDEX_PATH,
    IndexLinkedError,
    decision_index,
    refuse_unplain_index,
)
from benchhand_core.flow.decision_writer import FlowDecisionWriter
from benchhand_core.flow.files import FlowFileError
from benchhand_core.flow.findings import CONFLICT
from benchhand_core.flow.records import safe_path
from benchhand_core.record import documents
from benchhand_core.record.errors import RecordError, RecordMissingError
from benchhand_core.record.finding import Finding, error
from benchhand_core.record.formats import FRONT_MATTER, FormatError
from benchhand_core.record.migrate.yaml_edit import (
    BlockScalarError,
    Document,
    LayoutError,
    comments,
    merge_entry,
)
from benchhand_core.record.model import PROFILE_SUBJECT, Decision, as_json, binds_profile, profile_digest
from benchhand_core.record.profile.questions import (
    PRODUCT_SCHEMA_ID,
    QUESTIONS,
    Field,
    Question,
    applicable,
    schema_default,
)
from benchhand_core.record.store import (
    RecordRead,
    RecordTransaction,
    decision_from_text,
    decoded_text,
    document_from_text,
    read_bytes,
    read_record,
)

OPTION_SKIPPED = "profile.option_skipped"
ANSWER_MISSING = "profile.answer_missing"
ANSWER_CONFLICT = "profile.answer_conflict"
SCHEMA = "record.schema"
LAYOUT = "profile.layout_unsupported"
SUPERSEDE = "profile.supersede_unsupported"
SUPERSEDE_FIX = (
    "Edit the front matter of {decision} by hand: write it in block style, one `key: value` per line, with no YAML"
    " anchor, alias or tag, then record again."
)
PARSE_FIX = "Write flow.profile in plain block style, one `key: value` per line, then record again."

USER = "user"
ACCEPTED = "asked-accepted-default"
PROFILE = "/flow/profile"
STORAGE = "/storage/sealed_binaries"
DECISION = f"{PROFILE}/decision"
SLUG = "flow-profile"
TITLE = "Flow profile"
PRINT_IN_PLACE = f"{PROFILE}/processes/fdm/print_in_place"


@dataclass(frozen=True)
class Recording:
    """What a user gives: `answers` maps a field's JSON pointer from the product's root (`Field.pointer`) to the
    value the user answered, and `accepted` holds the pointers whose default the user accepts. `decision` is the
    new decision's id; none has the transaction allocate the next free one. `date` is the decision's ISO date, today
    when none."""

    answers: Mapping[str, Any] = field(default_factory=dict)
    accepted: Collection[str] = ()
    decision: str | None = None
    date: str | None = None


_STALE_INDEX = "this decision file changed after the decision index was made from it"


@dataclass(frozen=True)
class Recorded:
    """The result of `record_profile`: the decision written and each field's `asked` entry, or the findings that
    refused the recording, in which case `decision` is None and nothing was written. `findings` holds what the
    transaction's start recovered, when it recorded. `replaced` is the decision that the profile this recording
    replaced cited, as read under the project lock: a caller that started from another state, such as one that
    asked the questions before an overlapping recording landed, sees which profile it replaced. It is None when the
    product held no profile, or one that cited no decision."""

    decision: str | None
    asked: Mapping[str, str]
    findings: list[Finding]
    replaced: str | None = None

    @property
    def refused(self) -> bool:
        return self.decision is None


class _RefusedError(Exception):
    """A recording that is refused: its findings, and nothing was staged."""

    def __init__(self, findings: list[Finding]) -> None:
        super().__init__(len(findings))
        self.findings = findings


def record_profile(root: Path, recording: Recording) -> Recorded:
    """Record the profile of the project at `root`, or refuse it with findings and change nothing."""
    try:
        with RecordTransaction(root) as transaction:
            written, asked, replaced = _stage(root, recording, transaction)
    except _RefusedError as refusal:
        return Recorded(None, {}, refusal.findings)
    except IndexLinkedError:  # a link at the index: the write would reach the file it points to
        return Recorded(None, {}, [error(CONFLICT, INDEX_PATH, INDEX_LINKED)])
    except RecordError as failure:
        return Recorded(None, {}, failure.findings())
    except FlowFileError as failure:  # a decision file that isn't a plain file, found while making the index
        return Recorded(None, {}, [failure.finding()])
    return Recorded(written, asked, transaction.recovered, replaced)


def _stage(
    root: Path, recording: Recording, transaction: RecordTransaction
) -> tuple[str, dict[str, str], str | None]:
    """Stage the product text and the decision file in `transaction`; the decision id, the `asked` entries and the
    decision the replaced profile cited. The product's bytes are read before the record, so a save that lands
    after them, the record read included, refuses the transaction (`record.changed_on_disk`)."""
    refuse_unplain_index(root)
    source = read_bytes(root, documents.PRODUCT.path)
    read = read_record(root)
    product = _product(read)
    questions = _applicable(product, read, recording)
    findings = [
        *_skipped(questions, recording),
        *_unsettled(questions, recording),
        *_not_typed(questions, recording),
    ]
    if recording.decision is not None:
        findings += _not_typed_decision(recording.decision)
    if findings:
        raise _RefusedError(findings)
    decision = _decision_id(transaction, recording)
    asked = _asked(questions, recording)
    profile = _profile(questions, recording, decision, asked)
    text, digest = _product_text(
        decoded_text(documents.PRODUCT.path, source), profile, _value(recording, STORAGE)
    )
    # The decision is AP-1's writer's rendering, staged in this transaction ahead of the product, so the
    # transaction journals all of them, the retired decision and the decision index included, and restores the
    # product, both decision files and the index when any write fails (FR-081).
    written = _decision(decision, recording, questions, asked, digest)
    path, rendered = FlowDecisionWriter().render(written)
    transaction.create(path, rendered)
    replaced = _cited(product)
    retired = _supersede(root, read, replaced, decision, transaction)
    transaction.write(documents.PRODUCT.path, text, expect=source)
    # Last, as the write boundary does: the index lists the new decision and the retired one's new status, made
    # from the texts this transaction stages (spec 005, FR-006; spec 012, FR-008).
    index = decision_index(root, written, (path,), retired)
    transaction.write(INDEX_PATH, index.text)
    # The checks run last, just before the transaction's exit snapshots its targets, as the write boundary does: a
    # link put at the index meanwhile, or a decision file saved, added or removed after the index read it, would
    # leave a stale index or write through the link, so the recording is refused.
    refuse_unplain_index(root)
    stale = list(dict.fromkeys(index.changed(root)))
    if stale:
        raise _RefusedError([error(CONFLICT, safe_path(name), _STALE_INDEX) for name in stale])
    return decision, asked, replaced


def _supersede(
    root: Path, read: RecordRead, replaced: str | None, decision: str, transaction: RecordTransaction
) -> dict[str, str]:
    """Stage the retirement of `replaced`, the decision the replaced profile cited, when it is an accepted design
    decision that binds the profile (`subject` `product.flow.profile`): its status becomes superseded, by `decision`,
    in the recording's own transaction, so no approval of the replaced answers stays accepted beside the new one,
    and a citation of it kept by a merge gives no credit. A decision recorded before record/decision 2.4.0 binds no
    profile, gives no credit and stays as written. It is parsed from the bytes the write expects, so a save between
    the record read and the commit refuses the recording (`record.changed_on_disk`). Only `status` and
    `superseded_by` of its front matter change, as text (`_retired_text`). The result maps the retired decision's
    path to its new text, empty when none is retired, for the decision index."""
    held = read.decisions.get(replaced) if replaced is not None else None
    if held is None:
        return {}
    at = documents.decision_path(held.file_name)
    source = read_bytes(root, at)
    text = decoded_text(at, source)
    current = decision_from_text(held.file_name, text)
    if not binds_profile(current.front) or not current.approves:
        return {}
    retired = _retired_text(held.file_name, text, current, decision)
    transaction.write(at, retired, expect=source)
    return {at: retired}


def _retired_text(file_name: str, text: str, current: Decision, decision: str) -> str:
    """The text `text` of the decision file `file_name`, which reads as `current`, with `status: superseded` spliced
    over its status and `superseded_by` naming `decision` added after it, through `migrate.yaml_edit`, so every other
    byte of the file, its comments, key order and body included, stays as written. The result must read back as
    `current` with those two fields changed and keep every comment; an edit the editor refuses, or one that doesn't
    read back so, refuses the recording (`profile.supersede_unsupported`) and nothing changes."""
    match = FRONT_MATTER.match(text)
    assert match is not None and match["front"] is not None  # `current` was read from it
    front = match["front"]
    expected = {**as_json(current.front), "status": Status1.superseded.value, "superseded_by": [decision]}
    try:
        edited = _retired_front(front, decision)
        retired = f"{text[: match.start('front')]}{edited}{text[match.end('front') :]}"
        read_back = as_json(decision_from_text(file_name, retired).front)
    except LayoutError as layout:
        raise _supersede_refusal(current.id, file_name, layout.message) from None
    except (RecordError, FormatError, yaml.YAMLError):
        raise _supersede_refusal(current.id, file_name, "the edit would leave no valid decision") from None
    if read_back != expected or comments(front) != comments(edited):
        raise _supersede_refusal(current.id, file_name, "the edit would change more than its status")
    return retired


def _retired_front(front: str, decision: str) -> str:
    """The front matter `front` with its status set to superseded and `superseded_by: [decision]` added after it."""
    document = Document.parse(front)
    target = document.root_target()
    if target is None:
        raise LayoutError((), "its front matter is no mapping", SUPERSEDE_FIX)
    document.replace_text(target, "status", Status1.superseded.value)
    newline = "\r\n" if "\r\n" in front else "\n"
    document.insert_after(target, "status", "superseded_by", json.dumps([decision]), newline)
    return document.result()


def _supersede_refusal(replaced: str, file_name: str, reason: str) -> _RefusedError:
    message = f"{replaced} can't be marked superseded as text: {reason}"
    path = documents.decision_path(file_name)
    action = SUPERSEDE_FIX.format(decision=replaced)
    return _RefusedError([error(SUPERSEDE, path, message, pointer="/status", action=action)])


def hides_profile_input(failure: RecordError) -> bool:
    """Whether `failure` leaves the product or the parts unjudged, so that no profile answer can rest on them: the
    product's own error, the parts folder's (when it is there but won't list) or one below it. Only a parts folder
    that is plainly absent holds no part, so it hides none."""
    if failure.path == documents.PRODUCT.path:
        return True
    if failure.path == documents.PARTS_DIR:
        return not isinstance(failure, RecordMissingError)
    return failure.path.startswith(f"{documents.PARTS_DIR}/")


def _product(read: RecordRead) -> Mapping[str, Any]:
    """The product as the record holds it. A product that can't be read, or a part record that can't (which may
    hide an FDM process), refuses the recording with that error."""
    broken = [failure for failure in read.errors if hides_profile_input(failure)]
    if read.product is None or broken:
        failure = broken[0] if broken else RecordMissingError(documents.PRODUCT.path)
        raise _RefusedError(failure.findings())
    return as_json(read.product)  # type: ignore[no-any-return]


def _cited(product: Mapping[str, Any]) -> str | None:
    """The decision the product's profile cites, or None when it holds no profile or one that cites none."""
    profile = product.get("flow", {}).get("profile")
    decision = profile.get("decision") if isinstance(profile, Mapping) else None
    return decision if isinstance(decision, str) else None


def _applicable(product: Mapping[str, Any], read: RecordRead, recording: Recording) -> tuple[Question, ...]:
    """The questions that apply with the print-in-place answer this recording gives, by the one applicability
    function (FR-004): the product on disk holds the earlier answer, which a new recording replaces."""
    offered = _value(recording, PRINT_IN_PLACE)
    prospective = {
        "manufacturing": product.get("manufacturing"),
        "flow": {"profile": {"processes": {"fdm": {"print_in_place": offered}}}},
    }
    return applicable(prospective, {pn: as_json(part) for pn, part in read.parts.items()})


def _fields(questions: tuple[Question, ...]) -> Iterator[tuple[Question, Field]]:
    for question in questions:
        for item in question.fields:
            yield question, item


def _skipped(questions: tuple[Question, ...], recording: Recording) -> list[Finding]:
    """One finding per answer or accepted default for a field that doesn't apply (FR-004). A name that is no
    question's field gets one finding with no pointer, since it names nothing that is safe to repeat."""
    applying = {item.pointer for _, item in _fields(questions)}
    known = {item.pointer: question for question in QUESTIONS for item in question.fields}
    given = [*recording.answers, *(name for name in recording.accepted if name not in recording.answers)]
    findings: list[Finding] = []
    unknown = False
    for name in dict.fromkeys(given):
        if name in applying:
            continue
        if name in known:
            message = f"question {known[name].number} doesn't apply to this product, so {name} is skipped"
            findings.append(error(OPTION_SKIPPED, documents.PRODUCT.path, message, pointer=name))
        else:
            unknown = True
    if unknown:
        message = "an answer names a field that no project-start question fills"
        findings.append(error(OPTION_SKIPPED, documents.PRODUCT.path, message))
    return findings


def _unsettled(questions: tuple[Question, ...], recording: Recording) -> list[Finding]:
    """One finding per applicable field that is neither answered nor accepted, or is both (FR-003)."""
    findings = []
    for question, item in _fields(questions):
        answered, accepted = item.pointer in recording.answers, item.pointer in recording.accepted
        where = f"question {question.number}: {item.pointer}"
        if answered and accepted:
            message = f"{where} is both answered and accepted as its default"
            findings.append(error(ANSWER_CONFLICT, documents.PRODUCT.path, message, pointer=item.pointer))
        elif not answered and not accepted:
            message = f"{where} is neither answered nor accepted as its default"
            findings.append(error(ANSWER_MISSING, documents.PRODUCT.path, message, pointer=item.pointer))
    return findings


def _not_typed(questions: tuple[Question, ...], recording: Recording) -> list[Finding]:
    """The answers that break their field's contract, one `record.schema` finding at each pointer, naming no value
    (FR-082). The answers are judged inside the profile the recording would write, the fields not answered taking
    their defaults, so a field is judged exactly as the product contract judges it."""
    profile = _profile(questions, recording, "DR-001", {})
    found = benchhand_contracts.violations(f"{PRODUCT_SCHEMA_ID}#/$defs/profile", profile)
    pointers = dict.fromkeys(f"{PROFILE}{violation.pointer}" for violation in found)
    storage = benchhand_contracts.violations(
        f"{PRODUCT_SCHEMA_ID}#/properties/storage/properties/sealed_binaries",
        _value(recording, STORAGE),
    )
    if storage:
        pointers[STORAGE] = None
    return [
        error(SCHEMA, documents.PRODUCT.path, f"the answer at {at} breaks its field's contract", pointer=at)
        for at in pointers
    ]


def _not_typed_decision(decision: Any) -> list[Finding]:
    found = benchhand_contracts.violations(
        f"{PRODUCT_SCHEMA_ID}#/$defs/profile/properties/decision", decision
    )
    if not found:
        return []
    message = f"the decision id at {DECISION} must be DR- and three digits"
    return [error(SCHEMA, documents.PRODUCT.path, message, pointer=DECISION)]


def _value(recording: Recording, pointer: str) -> Any:
    """The answer of the field at `pointer`, else its default."""
    if pointer in recording.answers:
        return recording.answers[pointer]
    return schema_default(pointer)


def _decision_id(transaction: RecordTransaction, recording: Recording) -> str:
    """The given decision id, claimed under the lock (a taken one is refused), else the next free one."""
    if recording.decision is None:
        return transaction.allocate_decision_id()
    transaction.claim_decision_id(recording.decision)
    return recording.decision


def _asked(questions: tuple[Question, ...], recording: Recording) -> dict[str, str]:
    """Who settled each applicable field: the user, or the accepted default."""
    return {
        item.asked_key: USER if item.pointer in recording.answers else ACCEPTED
        for _, item in _fields(questions)
    }


def _profile(
    questions: tuple[Question, ...],
    recording: Recording,
    decision: str,
    asked: Mapping[str, str],
) -> dict[str, Any]:
    """The `flow.profile` the recording writes: every applicable field at its answer or default, the other fields
    of a planned FDM profile at their defaults, and the motion sweep stated, not asked."""
    profile: dict[str, Any] = {"decision": decision}
    for name in ("fea", "stack_up", "critique"):
        profile[name] = _value(recording, f"{PROFILE}/{name}")
    profile["motion"] = schema_default(f"{PROFILE}/motion")
    profile["asked"] = dict(asked)
    profile["processes"] = {}
    if any(item.pointer.startswith(f"{PROFILE}/processes/fdm/") for _, item in _fields(questions)):
        profile["processes"]["fdm"] = _fdm(questions, recording)
    return profile


def _fdm(questions: tuple[Question, ...], recording: Recording) -> dict[str, Any]:
    """The `processes.fdm` mapping: every field the product contract requires of it, each at its answer, else its
    default, so a print-in-place clearance that doesn't apply holds its default."""
    fdm: dict[str, Any] = {}
    for question in QUESTIONS:
        for item in question.fields:
            if item.pointer.startswith(f"{PROFILE}/processes/fdm/"):
                _put(
                    fdm,
                    item.pointer.removeprefix(f"{PROFILE}/processes/fdm/"),
                    _value(recording, item.pointer),
                )
    return fdm


def _put(tree: dict[str, Any], path: str, value: Any) -> None:
    *folders, last = path.split("/")
    for name in folders:
        tree = tree.setdefault(name, {})
    tree[last] = copy.deepcopy(value)


def _product_text(source: str, profile: Mapping[str, Any], sealed_binaries: Any) -> tuple[str, str | None]:
    """The text `source` of product.yaml with `flow.profile` and `storage.sealed_binaries` set, field by field,
    keeping every comment, and checked against its contract, and the digest of the profile as that text reads back
    (`profile_digest`), the one the flow activation compares. A block scalar that would change, and a text that no
    longer parses, refuse the recording at the profile."""
    try:
        text = merge_entry(source, ("flow",), "profile", profile)
        text = merge_entry(text, ("storage",), "sealed_binaries", sealed_binaries, create=True)
        _keeps_comments(source, text)
    except LayoutError as layout:
        pointer = PROFILE if isinstance(layout, BlockScalarError) else layout.pointer or None
        raise _layout_refusal(layout.message, pointer, layout.fix) from None
    except (FormatError, yaml.YAMLError):
        message = "the edit of flow.profile would leave text that isn't valid YAML"
        raise _layout_refusal(message, PROFILE, PARSE_FIX) from None
    return text, profile_digest(as_json(document_from_text(documents.PRODUCT, text)))


def _layout_refusal(reason: str, pointer: str | None, fix: str) -> _RefusedError:
    message = f"product.yaml can't be edited as text: {reason}"
    return _RefusedError([error(LAYOUT, documents.PRODUCT.path, message, pointer=pointer, action=fix)])


def _keeps_comments(source: str, text: str) -> None:
    """Refuse an edit that drops or changes a comment of `source` (FR-007), at the profile."""
    if comments(source) != comments(text):
        raise LayoutError(
            ("flow", "profile"),
            "recording would drop a comment inside flow.profile",
            "Move the comment out of the field that changes, or remove it, then record again.",
        )


def _decision(
    decision: str,
    recording: Recording,
    questions: tuple[Question, ...],
    asked: Mapping[str, str],
    digest: str | None,
) -> Decision:
    """The accepted design decision that lists every answer and who gave it (FR-005), with the subject that binds it
    to `product.flow.profile` and the digest of the profile it approves."""
    day = recording.date or datetime.datetime.now(datetime.UTC).date().isoformat()
    front = DesignDecision(
        id=decision,
        kind="design",
        title=TITLE,
        date=day,
        status=Status1.accepted,
        subject=PROFILE_SUBJECT,
        subject_digest=digest,
    )
    rows = [
        f"| {item.asked_key} | {json.dumps(_value(recording, item.pointer))} | {asked[item.asked_key]} |"
        for _, item in _fields(questions)
    ]
    motion = json.dumps(schema_default(f"{PROFILE}/motion"))
    lines = [
        "The project profile: the answers to the project-start questions, and who gave each.",
        "",
        "| Field | Answer | Given by |",
        "| --- | --- | --- |",
        *rows,
        f"| motion | {motion} | stated |",
        "",
    ]
    return Decision(slug=SLUG, front=front, body="\n".join(lines))
