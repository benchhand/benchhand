# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Writing the record: each document checked and rendered, then replaced through one record transaction."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from benchhand_contracts.base import ContractModel

from benchhand_core.record import contracts, documents
from benchhand_core.record.documents import DocumentSpec
from benchhand_core.record.errors import (
    RecordError,
    RecordMigratedGateError,
    RecordMissingError,
    RecordReadError,
    RecordTooLargeError,
)
from benchhand_core.record.finding import Finding
from benchhand_core.record.formats import (
    FormatError,
    TooLarge,
    join_front_matter,
    ordered_like,
    render_csv,
    render_yaml,
    same,
    split_front_matter,
)
from benchhand_core.record.model import Decision, Part, Record, as_json, recheck_exclusive_fields
from benchhand_core.record.store.bounds import _bound_limit, byte_limit, read_bounded
from benchhand_core.record.store.containment import _make_folder, _make_project_folder, _target
from benchhand_core.record.store.effects import _plain_parts
from benchhand_core.record.store.reading import _parse, document_from_text, matrix_from_text, read_text
from benchhand_core.record.store.transaction import RecordTransaction
from benchhand_core.record.store.validation import _check_decision_name, _decision_front, check_document
from benchhand_core.record.store.vocabulary import DECISION_FILE

Document = ContractModel | list[ContractModel]


def _as_data(spec: DocumentSpec, document: Document) -> Any:
    if isinstance(document, list):
        return [as_json(row) for row in document]
    return as_json(document)


def _on_disk(root: Path, spec: DocumentSpec) -> Any:
    """What the file at `spec` states now, or None if it is absent or unreadable. The matrix is read by header
    name, so a file in another column order or with a byte-order mark that states the same rows is unchanged.
    design/trials.yaml is read only by `_refuse_past_bounds`, which refuses it past a work bound; it is never
    compared. A file past a work bound is not absent: its RecordTooLargeError is raised, so a save never replaces
    a file it couldn't read."""
    if spec == documents.TRIALS:  # STUB(bhn-cisl): a guarded read lets trials compare as every document does
        _refuse_past_bounds(root, spec)
        return None
    try:
        if spec == documents.VERIFICATION:
            matrix, errors = matrix_from_text(read_text(root, spec.path))
            return None if errors else [as_json(row.model) for row in matrix.rows if row.model is not None]
        return _parse(spec, read_text(root, spec.path))
    except RecordTooLargeError:
        raise
    except RecordError:
        return None


def _past_row_bounds(spec: DocumentSpec, text: str) -> None:
    """RecordTooLargeError when `text`, which is within its byte bound, is past a row, depth or alias bound. Any
    other fault of the text is not this check's: the contract checks name it."""
    try:
        if spec == documents.VERIFICATION:
            matrix_from_text(text)
        else:
            _parse(spec, text)
    except RecordTooLargeError:
        raise
    except RecordError:
        return


def _check_publishable(path: str, text: str, spec: DocumentSpec | None = None) -> None:
    """Refuse a `text` that the next read of `path` would refuse: past its byte bound with RecordTooLargeError,
    and, given its `spec`, on any error the reader raises when it reads `text` back. A save never writes a file
    it can't read back, since that leaves the record stuck."""
    limit = byte_limit(path)
    if len(text.encode("utf-8", "surrogatepass")) > limit.value:
        raise RecordTooLargeError(path, limit)
    if spec is not None:
        document_from_text(spec, text)


def _checked(spec: DocumentSpec, document: Document) -> Any:
    """`document` as data, after the checks that read no file: its contract, for a part that its directory
    is its PN, and for a CSV file that its rows render under its columns."""
    data = _as_data(spec, document)
    check_document(spec, data)
    if spec.model is Part and spec != documents.part(data["PN"]):
        message = f"PN {data['PN']} is saved as {spec.path}; a part directory is named after its PN"
        raise RecordError(spec.path, message, code="part.directory_mismatch")
    if spec.format != "yaml":
        _csv_text(spec, data)
    return data


def _csv_text(spec: DocumentSpec, data: Any) -> str:
    try:
        return render_csv(data, contracts.schema(spec.contract))
    except FormatError as error:
        raise RecordError(spec.path, str(error), code="record.csv_columns") from error


def _render(root: Path, spec: DocumentSpec, document: Document) -> str | None:
    """The new text of `spec`'s file, after `_checked`; None when the file already states it."""
    data = _checked(spec, document)
    current = _on_disk(root, spec)
    if current is not None and same(data, current):
        return None
    text = render_yaml(ordered_like(data, current)) if spec.format == "yaml" else _csv_text(spec, data)
    _check_publishable(spec.path, text, spec)
    return text


def _check_one_file_per_decision(root: Path, key: str, path: str) -> None:
    """Refuse to write `path` beside another DR file of the same id: renaming one is not a save."""
    directory = root / documents.DECISIONS_DIR
    others = sorted(
        other.name
        for other in (directory.glob(f"{key}-*.md") if directory.is_dir() else [])
        if DECISION_FILE.fullmatch(other.name) and documents.decision_path(other.name) != path
    )
    if others:
        message = f"{key} is also the id of {others[0]}; a slug changes by renaming that file, not by a save"
        raise RecordError(path, message, code="decision.duplicate")


def _checked_decision(key: str, decision: Decision) -> tuple[str, Any]:
    """The decision file's path and front matter as data, after checking its file name, its front matter, that
    its id is `key` and that a recheck record carries none of accepts, confirms or migrated_gate
    (`decision.recheck_exclusive`, which record validation reports on a file written another way). Reads no file."""
    path = documents.decision_path(f"{key}-{decision.slug}.md")
    _check_decision_name(path, decision.slug)
    front = as_json(decision.front)
    _decision_front(path, front)
    if front["id"] != key:
        message = f"front matter id {front['id']} is saved as {key}"
        raise RecordError(path, message, code="decision.id_mismatch")
    if found := recheck_exclusive_fields(decision):
        message = (
            f"{key} records a lowered recheck threshold and carries {', '.join(found)}; a recheck decision is "
            "audit only and carries none of accepts, confirms or migrated_gate"
        )
        raise RecordError(path, message, code="decision.recheck_exclusive")
    return path, front


def render_new_decision(decision: Decision) -> tuple[str, str]:
    """The path and text of a new decision file, after the checks of its file name and front matter. It reads
    no file: whether a file already holds the id is the caller's check, through a reader of its own."""
    path, front = _checked_decision(str(as_json(decision.front).get("id", "")), decision)
    return path, join_front_matter(front, decision.body)


def _render_decision(root: Path, key: str, decision: Decision) -> tuple[str, str | None]:
    """The decision file's path and new text (None when unchanged), after checking its front matter, that
    its id is `key`, the id the record holds it under, and that no other file holds that id. It compares with
    and merges into the file already at its path. A trace the file lacks, or states otherwise, or one the file
    holds that the decision lacks, is refused with `decision.migrated_gate` (FR-053): only `record migrate` writes
    the trace, so a save that keeps it as it is succeeds."""
    path, front = _checked_decision(key, decision)
    _check_one_file_per_decision(root, key, path)
    try:
        current_front, current_body = split_front_matter(read_text(root, path))
    except TooLarge as refusal:  # a file past a work bound is not absent, so it is never replaced
        raise RecordTooLargeError(path, _bound_limit(refusal.bound)) from None
    except RecordTooLargeError:
        raise
    except RecordMissingError:
        current_front, current_body = None, None
    except (RecordError, FormatError):
        # An existing file that can't be read may hold a trace, so a save over it is refused rather than
        # treating it as new and dropping that trace (FR-053).
        raise RecordMigratedGateError(path, unreadable=True) from None
    if current_body is not None and not isinstance(
        current_front, dict
    ):  # a file that is there: null front too
        raise RecordMigratedGateError(path, unreadable=True)
    if current_body == decision.body and same(front, current_front):
        return path, None
    if front.get("migrated_gate") != (current_front or {}).get("migrated_gate"):
        raise RecordMigratedGateError(path)
    text = join_front_matter(ordered_like(front, current_front), decision.body)
    _check_publishable(path, text)
    try:
        split_front_matter(text)
    except TooLarge as refusal:
        raise RecordTooLargeError(path, _bound_limit(refusal.bound)) from None
    except FormatError as error:
        raise RecordReadError.from_format(path, error) from error
    return path, text


def _record_documents(record: Record) -> list[tuple[DocumentSpec, Document]]:
    found: list[tuple[DocumentSpec, Document]] = [
        (documents.PRODUCT, record.product),
        (documents.REQUIREMENTS, record.requirements),
        (documents.INTERFACES, record.interfaces),
        (documents.ASSEMBLY, record.assembly),
        (documents.BOM, list(record.bom)),
        (documents.VERIFICATION, list(record.verification)),
    ]
    if record.policy is not None:
        found.append((documents.POLICY, record.policy))
    if record.trials is not None:
        found.append((documents.TRIALS, record.trials))
    found.extend((documents.manufacturing(name), document) for name, document in record.manufacturing.items())
    found.extend((documents.guideline(stem), document) for stem, document in record.guidelines.items())
    return found


def _record_files(root: Path, record: Record) -> list[tuple[str, str | None]]:
    files = [(spec.path, _render(root, spec, document)) for spec, document in _record_documents(record)]
    parts = [(documents.part(pn), part) for pn, part in record.parts.items()]
    files.extend((spec.path, _render(root, spec, part)) for spec, part in parts)
    files.extend(_render_decision(root, key, decision) for key, decision in record.decisions.items())
    return files


def _check_record(record: Record) -> None:
    """Every check of `save_record` that reads no file: each document's contract, each part's directory and
    each decision's file name, front matter and id."""
    for spec, document in _record_documents(record):
        _checked(spec, document)
    for pn, part in record.parts.items():
        _checked(documents.part(pn), part)
    for key, decision in record.decisions.items():
        _checked_decision(key, decision)


def save_document(root: Path, spec: DocumentSpec, document: Document) -> list[Finding]:
    """Write one YAML document or the rows of one CSV file, after the checks `save_record` makes of it, as one
    `RecordTransaction`, and give what its start recovered. The checks that read no file come first, so a document
    that breaks its contract creates nothing. The document is then rendered under the project lock, because
    rendering reads the live file: the save creates the project folder, and the lock its lock file, when
    missing."""
    _checked(spec, document)
    _make_project_folder(root)
    with RecordTransaction(root) as transaction:
        text = _render(root, spec, document)
        if text is not None:
            transaction.write(spec.path, text)
    return transaction.recovered


def save_document_text(root: Path, spec: DocumentSpec, text: str) -> list[Finding]:
    """Write `text` as `spec`'s file, after checking it as `read_document` does, so a text that breaks its
    contract is refused before any file is touched (FR-007), and give what the transaction's start recovered. The
    text is written as it is, so its comments, key order and flow style stay.

    The file is resolved under `root` by `inside`, missing folders are created, and it is replaced whole by
    `write_atomic` (FR-080). A target that resolves outside `root`, or one that is not a regular file, gives
    `record.path_refused`, and nothing outside `root` is changed. The file it replaces is checked against the work
    bounds first, under the project lock."""
    _plain_parts(spec.path)
    _check_publishable(spec.path, text)
    document_from_text(spec, text)
    with RecordTransaction(root) as transaction:
        _refuse_past_bounds(root, spec)
        transaction.write(spec.path, text)
    return transaction.recovered


def _refuse_past_bounds(root: Path, spec: DocumentSpec) -> None:
    """RecordTooLargeError when the file at `spec` is past a work bound, before anything is replaced, so a save
    never replaces a file it couldn't read. An absent file, or one that can't be read as text, is replaceable: the
    transaction's own read of it refuses one that isn't a regular file."""
    try:
        data = read_bounded(_target(root, spec.path), spec.path)
    except OSError:
        return
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return
    _past_row_bounds(spec, text)


def save_decision(root: Path, decision: Decision) -> list[Finding]:
    """Write one decision record file as one `RecordTransaction`, and give what its start recovered. Its file
    name, front matter and id are checked first, which creates nothing; then, under the project lock, that no
    other file holds its id, and the write."""
    key = str(as_json(decision.front).get("id", ""))
    target, _ = _checked_decision(key, decision)
    _make_project_folder(root)
    with RecordTransaction(root) as transaction:
        path, text = _render_decision(root, key, decision)
        if text is not None:
            transaction.write(path, text)
    return transaction.recovered


def save_record(root: Path, record: Record) -> list[Finding]:
    """Write every document of `record` under `root/design` as one `RecordTransaction`, and give what its start
    recovered. Every document is checked first, so a violation leaves every file as it was. Files the record does
    not hold are left alone; nothing is deleted. The checks that read no file come first and create nothing; the
    ones that read live files (whether a file already states its document, that no other file holds a
    decision's id, and that the next read of each new text would accept it) run under the project lock,
    before its first write. A failure in any write restores every earlier byte and removes
    every file the save created (FR-006). Every folder it creates is linked durably (`make_dirs`)."""
    _check_record(record)
    _make_project_folder(root)
    with RecordTransaction(root) as transaction:
        files = _record_files(root, record)
        _make_folder(root, documents.PARTS_DIR)
        for path, text in files:
            if text is not None:
                transaction.write(path, text)
    return transaction.recovered
