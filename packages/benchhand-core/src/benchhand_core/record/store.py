# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Read and write a project's design/ record, validated against the record contracts on every read and write.

`read_record` is lenient: it reads every document it can and keeps each problem as a typed error, so
validation can report them all. `load_record` is strict: it raises the first error. `save_record` and
`save_document` validate every document before any file is touched, then replace each changed file
atomically. A saved file keeps the key order it had, and a file whose content is unchanged is not rewritten.
`save_document_text` writes one document's checked text inside the root (FR-080): its target is resolved under the
project folder by `inside`, and one that resolves outside it, through `..` or a link that leads out, is refused.

Every store write is one `RecordTransaction` (spec 005, FR-006, FR-080, FR-081; data-model.md, Record transaction):
`save_record`, `save_document`, `save_document_text` and `save_decision` each run their checks and write their
files through one. The decisions this module takes where the spec leaves them open:

- **Where it lives.** Here, in the store: the transaction reuses the store's bounded reads and its checks,
  which a second module would have to import back from this one.
- **The lock.** Every transaction runs under the project lock (`storage.lock.ProjectLock`, spec 003 FR-069): it
  waits for it up to the lock's bound, and a wait that runs out is `record.busy`, the store's name for 003's
  `storage.busy`. A caller that already holds the lock, such as spec 001's write boundary, passes it down
  (`lock=`), and the transaction takes none of its own, since `flock` blocks across two handles in one process.
  The boundary settles a journal first (`settle_journal`), under the lock it holds, and refuses its publication
  when the journal can't be restored.
- **The next store open.** The store has no open object, so a write is the open: each transaction, under the
  lock and before its own work, settles what an earlier one left. It restores a journal's earlier bytes and
  reports `record.transaction_recovered` (info) in its `recovered` findings, which every save returns; `recover`
  does only that. A journal that can't be read or parsed, or holds an earlier copy of another length than it
  records, is never treated as absent: it refuses the write, and every later one, with
  `record.transaction_unrecoverable`. A `/2` journal is restored only when every target holds its earlier bytes
  or its after-state; one edited since refuses with `record.recovery_conflict` and is left as it is.
- **Readers.** A reader takes no lock, needs no write access, creates nothing and never restores (FR-081). It
  can't tell a live writer's journal from one a killed writer left, so `read_record`
  reports any journal it finds when it starts as `record.transaction_open`: an open or interrupted transaction,
  either way not a committed state. A read that sees the generation or the journal change from its first file to
  its last reads once more, and on a second change reports `record.read_inconsistent`. Each is a
  `RecordTransactionError` alone in `RecordRead.errors`, with no document: `load_record` raises it, and
  `validate()` reports its findings alone, so the record is never reported valid. Another reader of record files
  makes the same check with `settled_transaction_state` and `transaction_state`.
- **The journal format** is this module's private recovery state, not a wire shape, so it has no contract:
  `.benchhand/record-txn/journal` is one JSON file in format `benchhand.record-txn.journal/2`, written by
  `write_atomic`. Each entry holds a target's resolved destination, its earlier bytes in base64 and their size
  (both null for an absent target), and the sha256 of its after-state. The previous release's `/1` journal, a
  folder of `manifest.json` and one file of earlier bytes per entry, is read for recovery only. A journal is
  retired by a rename to `.discard-*` and a sync of its folder, the commit point; a leftover discard or temporary
  file is cleared by the next writer. `.benchhand/record-txn/` is recovery state, never a cache (plan M17).
- **Targets** are record files under design/, each resolved under the project folder by `inside`, read by
  `read_regular` and replaced whole by `write_atomic`, which syncs the target's folder. A folder a transaction
  created stays when it rolls back; every file it created is removed and its folder synced. Every folder a write
  creates, on the journal's side or a target's, has its parent synced as it is made (`make_dirs`). A crash and a
  power loss together, after a killed writer's mkdir and before its parent's sync, can lose that folder; nothing
  else is deleted then, and it is an accepted gap (ADR-0026).
- **Decision ids.** `next_decision_id` is the project's one allocator, which spec 001's write boundary and
  `allocate_decision_id` both call under the project lock: the next free `DR-###` past every id a decision file
  starts with and every commit of the write boundary, so neither writer reuses an id the other published.
- **Stated limit.** The guarantees above hold between benchhand writers of this release, which take the project
  lock; a process of the previous release doesn't (ADR-0026 decision 5). A direct edit of a record file, or
  another process that moves a folder of a target's or the journal's path while a transaction runs, is outside
  them (ADR-0026).
"""

from __future__ import annotations

import base64
import contextlib
import dataclasses
import errno
import hashlib
import json
import os
import posixpath
import re
import secrets
import stat
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from types import TracebackType
from typing import Any

import pydantic
from benchhand_contracts import ContractViolation
from benchhand_contracts.base import ContractModel

from benchhand_core.record import contracts, documents
from benchhand_core.record.documents import DocumentSpec
from benchhand_core.record.errors import (
    RECORD_VERSION,
    RecordColumnError,
    RecordError,
    RecordMigratedGateError,
    RecordMissingError,
    RecordReadError,
    RecordRowWidthError,
    RecordSchemaError,
    RecordTooLargeError,
    RecordTransactionError,
    RecordVersionError,
    RecordWorkLimitError,
    WorkLimit,
)
from benchhand_core.record.finding import Finding, info
from benchhand_core.record.formats import (
    MAX_CSV_ROWS,
    MAX_TEXT_BYTES,
    MAX_YAML_ALIASES,
    MAX_YAML_DEPTH,
    FormatError,
    KeyedCsv,
    KeyedRow,
    TooLarge,
    join_front_matter,
    ordered_like,
    parse_csv,
    parse_csv_by_header,
    parse_yaml,
    render_csv,
    render_yaml,
    same,
    split_front_matter,
)
from benchhand_core.record.ignore import is_junk
from benchhand_core.record.limits import ENTRIES
from benchhand_core.record.model import (
    MANUFACTURING_DOCUMENTS,
    AnnotationEdits,
    Assembly,
    BomRow,
    Decision,
    DecisionFrontMatter,
    Guideline,
    Interfaces,
    Part,
    Policy,
    Product,
    Record,
    Requirements,
    Trials,
    VerificationRow,
    as_json,
    recheck_exclusive_fields,
)
from benchhand_core.record.rules import run_limits
from benchhand_core.storage.atomic import make_dirs, sync_folder, write_atomic, write_new
from benchhand_core.storage.inside import (
    FileOverCapError,
    NotRegularFileError,
    PathOutsideRootError,
    inside,
    read_regular,
)
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.lock import LOCK_PATH, ProjectLock, StorageBusyError

DECISION_FILE = re.compile(r"(?P<id>DR-[0-9]{3})-(?P<slug>[a-z0-9]+(?:-[a-z0-9]+)*)\.md")
DECISION_ID = re.compile(r"DR-[0-9]{3}(?=-)")  # the id a decision file name starts with, whatever its slug

# FR-041's work bounds on the reads below, fixed (ADR-0026): each an estimate well above the lamp-arm record.
MAX_DOCUMENT_BYTES = WorkLimit("record.text_bytes", MAX_TEXT_BYTES, "bytes")
"""For every record file, the matrix and the BOM included."""
MAX_DOCUMENT_DEPTH = WorkLimit("record.yaml_depth", MAX_YAML_DEPTH, "levels of nesting")
YAML_ALIASES = WorkLimit("record.yaml_aliases", MAX_YAML_ALIASES, "aliases")
CSV_ROWS = WorkLimit("record.csv_rows", MAX_CSV_ROWS, "rows")
# Spec 005's bounds (FR-083), fixed (ADR-0026): the bytes, depth and aliases of a file are the ones above; past one
# of them, or past these two counts, the profile check and the annotation rules give one `record.work_limit`.
ANNOTATION_REFERENCES = WorkLimit("record.max_annotation_references", 10_000, "references")
"""The most references (ids an edit names) the annotation rules resolve in one annotations document."""
PROFILE_PART_FILES = WorkLimit("record.max_profile_part_files", 2_000, "part files")
"""The most part files (`parts/<PN>/part.yaml`) `check_profile` reads (`read_pass`, `part_files`)."""
YAML_FILE_BYTES = ENTRIES["record.yaml_max_bytes"]
"""The registry entry of the size bound of one record YAML file: 1 MiB unless the run resolved another value."""


def byte_limit(path: str) -> WorkLimit:
    """The byte bound of the record file `path`, the one every reader of a record file applies: for a YAML file,
    `record.yaml_max_bytes` in force (`run_limits.in_force`, else its default; owner decision 2026-12-14), at
    most the fixed text-read cap, for a YAML file the loader parses (`documents.is_parsed_yaml`); for any other,
    a supporting `.yaml` file included, `MAX_DOCUMENT_BYTES`. A transaction's recovery reads keep the fixed cap,
    so a changed setting never strands a journal."""
    if not documents.is_parsed_yaml(path):
        return MAX_DOCUMENT_BYTES
    value = run_limits.yaml_max_bytes(YAML_FILE_BYTES.default)
    return WorkLimit(YAML_FILE_BYTES.name, min(value, MAX_DOCUMENT_BYTES.value), "bytes")


def read_bounded(file: Path, path: str) -> bytes:
    """The bytes of the regular file `file`, the record file `path`, by `read_regular` up to `byte_limit(path)`:
    past it RecordTooLargeError naming `path`, before the file is read; a file that isn't regular an OSError, and
    an absent one FileNotFoundError."""
    limit = byte_limit(path)
    try:
        return read_regular(file, limit.value)
    except FileOverCapError:
        raise RecordTooLargeError(path, limit) from None


def _bound_limit(bound: str) -> WorkLimit:
    """The limit a `TooLarge` bound `bound` names."""
    return {
        "max_bytes": MAX_DOCUMENT_BYTES,
        "max_depth": MAX_DOCUMENT_DEPTH,
        "max_aliases": YAML_ALIASES,
        "max_rows": CSV_ROWS,
    }[bound]


Document = ContractModel | list[ContractModel]


@dataclass(frozen=True)
class MatrixRow:
    """One verification.csv data row, read by header name whether or not it meets the row contract."""

    index: int  # its place among the data rows, from 0, as a finding's pointer counts it
    line: int  # the line the row starts on
    cells: dict[
        str, Any
    ]  # each cell that meets the row contract; none for a row with the wrong number of fields
    faulty: frozenset[str]  # the columns whose cell breaks the row contract
    model: (
        VerificationRow | None
    )  # the row, when it is contract-valid; only such a row counts toward coverage


@dataclass(frozen=True)
class VerificationMatrix:
    """verification.csv as read by header name: its header faults and every data row."""

    missing: tuple[str, ...]  # the required columns the header lacks
    unknown: tuple[str, ...]  # the header names that are no verification-row column
    duplicated: tuple[str, ...]  # the columns the header names more than once; their cells are ambiguous
    rows: tuple[MatrixRow, ...]


@dataclass
class RecordRead:
    """What `read_record` could read: each document that passed its contract, and every error met."""

    product: Product | None = None
    requirements: Requirements | None = None
    interfaces: Interfaces | None = None
    assembly: Assembly | None = None
    bom: list[BomRow] | None = None
    verification: list[VerificationRow] | None = None
    matrix: VerificationMatrix | None = (
        None  # every row of verification.csv, for the rules on a faulty matrix
    )
    parts: dict[str, Part] = field(default_factory=dict)
    decisions: dict[str, Decision] = field(default_factory=dict)
    # the ids of design/decisions/DR-###-*.md files that didn't read; each keeps its reader error
    unreadable_decisions: set[str] = field(default_factory=set)
    manufacturing: dict[str, ContractModel] = field(default_factory=dict)
    guidelines: dict[str, Guideline] = field(default_factory=dict)
    policy: Policy | None = None
    trials: Trials | None = None
    # design/annotations.yaml, optional and only read for validation: no save writes it (spec 005, FR-042)
    annotations: AnnotationEdits | None = None
    # the part folders whose part.yaml is past a work bound; each keeps its record.too_large, and no rule reports
    # its part number as unknown (FR-026)
    refused_parts: set[str] = field(default_factory=set)
    # the ids of design/decisions/DR-###-*.md files past a work bound; a citation of one is no unknown decision
    refused_decisions: set[str] = field(default_factory=set)
    # the path of every document or folder past a work bound, each with its one record.too_large (FR-026): a rule
    # never reads such a document as absent and never assumes its default
    refused_paths: set[str] = field(default_factory=set)
    errors: list[RecordError] = field(default_factory=list)

    def record(self) -> Record:
        """The complete record, or the first error (an unsupported record version first)."""
        if self.errors:
            versions = [error for error in self.errors if isinstance(error, RecordVersionError)]
            raise (versions or self.errors)[0]
        assert self.product is not None and self.requirements is not None and self.interfaces is not None
        assert self.assembly is not None and self.bom is not None and self.verification is not None
        return Record(
            product=self.product,
            requirements=self.requirements,
            interfaces=self.interfaces,
            assembly=self.assembly,
            bom=self.bom,
            verification=self.verification,
            parts=self.parts,
            decisions=self.decisions,
            manufacturing=self.manufacturing,
            guidelines=self.guidelines,
            policy=self.policy,
            trials=self.trials,
        )


# --- validation -----------------------------------------------------------------------------------------


def check_document(spec: DocumentSpec, data: Any) -> None:
    """Raise RecordSchemaError when `data` (a document's JSON, or the rows of a CSV file) breaks its
    contract; for product.yaml, RecordVersionError first when its record_version is not this release's."""
    if spec == documents.PRODUCT:
        check_version(spec.path, data)
    if spec.format == "csv":
        found = _row_violations(spec.contract, data)
    else:
        found = contracts.violations(spec.contract, data)
    if found:
        raise RecordSchemaError(spec.path, found)


def _row_violations(contract: str, rows: Any) -> list[ContractViolation]:
    if not isinstance(rows, list):
        return [ContractViolation(contracts.schema_id(contract), "", "", "rows must be a list")]
    found = []
    for index, row in enumerate(rows):
        for violation in contracts.violations(contract, row):
            found.append(
                ContractViolation(
                    violation.schema_id,
                    f"/{index}{violation.pointer}",
                    violation.schema_path,
                    violation.message,
                )
            )
    return found


def check_version(path: str, product: Any) -> None:
    found = product.get("record_version") if isinstance(product, dict) else None
    if isinstance(found, bool) or found != RECORD_VERSION:
        raise RecordVersionError(path, found)


def _check_decision_name(path: str, slug: str) -> None:
    if DECISION_FILE.fullmatch(f"DR-000-{slug}.md") is None:
        raise RecordReadError(
            path, f"slug {slug!r} is not lowercase words joined by -", code="decision.file_name"
        )


def _decision_front(path: str, data: Any) -> Any:
    found = contracts.violations(documents.DECISION_CONTRACT, data)
    if found:
        raise RecordSchemaError(path, found)
    return _model(path, documents.DECISION_CONTRACT, DecisionFrontMatter, data).root


def _model(path: str, contract: str, model: type[pydantic.BaseModel], data: Any, pointer: str = "") -> Any:
    """`data`, which meets its contract, as the contract's generated model. A model that refuses it anyway is
    a schema error of the file, not a crash."""
    try:
        return model.model_validate(data)
    except pydantic.ValidationError as error:
        schema_id = contracts.schema_id(contract)
        found = [
            ContractViolation(schema_id, pointer + _pointer(item["loc"]), "", item["msg"])
            for item in error.errors()
        ]
        raise RecordSchemaError(path, found) from error


def _pointer(parts: tuple[str | int, ...]) -> str:
    return "".join("/" + str(part).replace("~", "~0").replace("/", "~1") for part in parts)


# --- reading -----------------------------------------------------------------------------------------


def project_file(root: Path, path: str, at: str | None = None) -> Path:
    """The record path `path` under `root`, at the project path `at` when it is given, resolved by `inside` before it
    is listed or opened. One that resolves outside the project folder, as through a link that leads out, gives
    `record.path_refused` naming `path`; a link whose target stays inside is followed. A path that can't be resolved
    gives OSError. The record reader and migrate's read and copy take each path through it."""
    try:
        return inside(root, at or path)
    except PathOutsideRootError:
        raise _path_refused(path, "resolves outside the project folder") from None


def _read_bytes(root: Path, path: str, at: str | None = None) -> bytes:
    """The bytes of the record file `path` under `root`, read at the project path `at` when it is given, by
    `read_bounded` once `project_file` resolved it inside the project: one that resolves outside is
    `record.path_refused`, past the file's byte bound (`byte_limit`) is RecordTooLargeError, a file that isn't
    regular an OSError, and an absent one FileNotFoundError. An error names `path`."""
    return read_bounded(project_file(root, path, at), path)


def _read_failure(failure: OSError) -> str:
    """A fixed message with the errno's symbolic name: the system's own text can name a host path."""
    if isinstance(failure, NotRegularFileError):
        return "cannot be read: it is not a regular file"
    name = errno.errorcode.get(failure.errno) if failure.errno is not None else None
    return f"cannot be read: the system refused it ({name})" if name else "cannot be read"


def unreadable(path: str, failure: OSError) -> RecordReadError:
    """The `record.unreadable` refusal of the record file `path` that the system would not read."""
    return RecordReadError(path, _read_failure(failure))


def _decoded(path: str, data: bytes) -> str:
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as error:
        raise RecordReadError(path, f"cannot read: {str(error)[:200]}") from error


def read_text(root: Path, path: str, at: str | None = None) -> str:
    """The file's text with its line endings as written; past `MAX_DOCUMENT_BYTES`, RecordTooLargeError. With
    `at`, the file is read there and an error still names `path`."""
    return _decoded(path, read_bytes(root, path, at))


def read_bytes(root: Path, path: str, at: str | None = None) -> bytes:
    """The file's bytes as `read_text` reads them, for a caller that reports them before it decodes or parses them;
    the errors are `read_text`'s."""
    try:
        return _read_bytes(root, path, at)
    except FileNotFoundError:
        raise RecordMissingError(path) from None
    except OSError as failure:
        raise RecordReadError(path, _read_failure(failure)) from None


def decoded_text(path: str, data: bytes) -> str:
    """The text of the record file `path` from `data`, its bytes as a caller's confined read gave them."""
    return _decoded(path, data)


def _optional_text(root: Path, path: str, at: str | None = None) -> str | None:
    """The text of an optional file, None when it is absent; `at` as for `read_text`."""
    try:
        data = _read_bytes(root, path, at)
    except FileNotFoundError:
        return None
    except OSError as failure:
        raise RecordReadError(path, _read_failure(failure)) from None
    return _decoded(path, data)


def _parse(spec: DocumentSpec, text: str) -> Any:
    try:
        if spec.format == "csv":
            return parse_csv(text, contracts.schema(spec.contract))
        return parse_yaml(text)
    except TooLarge as refusal:
        raise RecordTooLargeError(spec.path, _bound_limit(refusal.bound)) from None
    except FormatError as error:
        raise RecordReadError.from_format(spec.path, error) from error


def read_yaml(root: Path, path: str) -> Any:
    """The YAML value of the file `path` under `root`, read and parsed with the record's bounds: its bytes
    (`byte_limit`), depth and aliases. RecordTooLargeError past one, `RecordReadError` for text that isn't YAML or
    can't be read, RecordMissingError for an absent file and `record.path_refused` for one outside the project. The
    value is no document of the record, so no contract is applied."""
    text = read_text(root, path)
    try:
        return parse_yaml(text)
    except TooLarge as refusal:
        raise RecordTooLargeError(path, _bound_limit(refusal.bound)) from None
    except FormatError as error:
        raise RecordReadError.from_format(path, error) from error


def read_document(root: Path, spec: DocumentSpec) -> Any:
    """One document as its model (a CSV file as a list of row models), checked against its contract;
    product.yaml also against the record version."""
    return document_from_text(spec, read_text(root, spec.path))


def document_from_text(spec: DocumentSpec, text: str) -> Any:
    """The document `text` (read from, or upgraded from, a file) as its model, checked as read_document does."""
    if spec == documents.VERIFICATION:
        matrix, errors = matrix_from_text(text)
        if errors:
            raise errors[0]
        return [row.model for row in matrix.rows if row.model is not None]
    data = _parse(spec, text)
    check_document(spec, data)
    if spec.format == "csv":
        return [
            _model(spec.path, spec.contract, spec.model, row, f"/{index}") for index, row in enumerate(data)
        ]
    return _model(spec.path, spec.contract, spec.model, data)


VERIFICATION_COLUMNS = tuple(field.alias or name for name, field in VerificationRow.model_fields.items())


def matrix_from_text(text: str) -> tuple[VerificationMatrix, list[RecordError]]:
    """verification.csv read by header name, and every fault met: one per header fault, one per row with the
    wrong number of fields, and the contract violations of each other row. Only unreadable CSV text raises, and a
    text past MAX_DOCUMENT_BYTES or with more than MAX_CSV_ROWS data rows, with RecordTooLargeError before any
    row is checked."""
    spec = documents.VERIFICATION
    if len(text.encode("utf-8", "surrogatepass")) > MAX_DOCUMENT_BYTES.value:
        raise RecordTooLargeError(spec.path, MAX_DOCUMENT_BYTES)
    schema = contracts.schema(spec.contract)
    try:
        table = parse_csv_by_header(text, schema, VERIFICATION_COLUMNS)
    except TooLarge as refusal:
        raise RecordTooLargeError(spec.path, _bound_limit(refusal.bound)) from None
    except FormatError as error:
        raise RecordReadError.from_format(spec.path, error) from error
    errors = _column_errors(table)
    rows = []
    for index, row in enumerate(table.rows):
        rows.append(_matrix_row(index, row, table, errors))
    return VerificationMatrix(table.missing, table.unknown, table.duplicated, tuple(rows)), errors


PLAIN_HEADER_NAME = re.compile(r"[A-Za-z0-9_. -]{1,40}")


def _header_label(table: KeyedCsv, name: str) -> str:
    """How a finding names an unknown header name: the name itself when it is short and plain, otherwise its
    1-based position, so a finding never echoes a path, an escape or a long text from the file."""
    if PLAIN_HEADER_NAME.fullmatch(name):
        return name
    return f"column {table.header.index(name) + 1}"


def _column_errors(table: KeyedCsv) -> list[RecordError]:
    path = documents.VERIFICATION.path
    columns = ", ".join(VERIFICATION_COLUMNS)
    return [
        *(RecordColumnError(path, name, f"the required column {name} is missing") for name in table.missing),
        *(
            RecordColumnError(path, label, f"{label} is no verification matrix column; they are {columns}")
            for label in (_header_label(table, name) for name in table.unknown)
        ),
        *(
            RecordColumnError(
                path, name, f"the column {name} is named more than once, so its cells are ambiguous"
            )
            for name in table.duplicated
        ),
    ]


def _matrix_row(index: int, row: KeyedRow, table: KeyedCsv, errors: list[RecordError]) -> MatrixRow:
    """The row, with its faults added to `errors`. A row with the wrong number of fields has that one fault and
    shows the rules no cell, since which field is which is unknown. Every other row shows the rules only the
    cells that meet the row contract, so a rule never quotes a cell the contract refused."""
    spec = documents.VERIFICATION
    if row.width != len(table.header):
        errors.append(RecordRowWidthError(spec.path, index, row.line, row.width, len(table.header)))
        return MatrixRow(index, row.line, {}, frozenset(), None)
    found = _matrix_violations(row.cells, table)
    kept = [violation for violation in found if not _header_caused(violation, table)]
    model = None
    if kept:
        shown = [_at_row(index, violation) for violation in kept]
        errors.append(RecordSchemaError(spec.path, shown))
    elif not found:
        try:
            model = _model(spec.path, spec.contract, VerificationRow, row.cells, f"/{index}")
        except RecordSchemaError as error:
            errors.append(error)
    faulty = frozenset(column for violation in kept if (column := _column(violation.pointer)) is not None)
    cells = {name: cell for name, cell in row.cells.items() if name not in faulty}
    return MatrixRow(index, row.line, cells, faulty, model)


def _matrix_violations(cells: dict[str, Any], table: KeyedCsv) -> list[ContractViolation]:
    """The row's contract violations, with each column the header lacks or names twice stated as null: it meets
    `required`, so the row contract doesn't repeat the header's fault, and its own violations are the header's.
    A blank optional cell, read as null, is left out: the contract counts it as absent, so a not_applicable row
    with a blank reason and decision lacks both rather than holding a decision of the wrong type."""
    required = contracts.schema(documents.VERIFICATION.contract)["required"]
    stated = {name: cell for name, cell in cells.items() if cell is not None or name in required}
    return contracts.violations(
        documents.VERIFICATION.contract, stated | dict.fromkeys(table.missing + table.duplicated)
    )


def _header_caused(violation: ContractViolation, table: KeyedCsv) -> bool:
    """Whether a column the header lacks or names twice causes `violation`: it is in that column, or it is on the
    whole row and its rule names that column, as a not_applicable row's reason-or-decision rule does. A whole-row
    `required` violation never is: such a column is stated as null, which meets `required`."""
    unusable = {*table.missing, *table.duplicated}
    column = _column(violation.pointer)
    if column is not None:
        return column in unusable
    rule = _rule(violation.schema_path)
    return not violation.schema_path.endswith("/required") and bool(_named_columns(rule) & unusable)


def _column(at: str) -> str | None:
    """The column a row pointer such as /criteria is in; None for the whole row."""
    return at.split("/")[1] if at else None


def _rule(schema_path: str) -> Any:
    """The part of the verification-row schema at `schema_path`; None when the path leads elsewhere."""
    resource, _, fragment = schema_path.partition("#")
    if resource != contracts.schema_id(documents.VERIFICATION.contract):
        return None
    node: Any = contracts.schema(documents.VERIFICATION.contract)
    for part in fragment.split("/")[1:]:
        key = part.replace("~1", "/").replace("~0", "~")
        node = node[int(key)] if isinstance(node, list) else node.get(key)
    return node


def _named_columns(rule: Any) -> set[str]:
    """The columns a schema rule names in its `properties` or `required`, at any depth."""
    if isinstance(rule, list):
        return set().union(*(_named_columns(item) for item in rule))
    if not isinstance(rule, dict):
        return set()
    named = set(rule.get("properties", {})) | set(rule.get("required", []))
    return named.union(*(_named_columns(value) for value in rule.values()))


def _at_row(index: int, violation: ContractViolation) -> ContractViolation:
    """`violation` with its pointer from the matrix's root, the row's index ahead of the column."""
    at = ContractViolation(
        violation.schema_id,
        f"/{index}{violation.pointer}",
        violation.schema_path,
        violation.message,
        violation.missing,
    )
    at.quote = violation.quote
    return at


def read_decision(root: Path, file_name: str) -> Decision:
    _decision_match(file_name)  # a misnamed file is refused before it is read
    return decision_from_text(file_name, read_text(root, documents.decision_path(file_name)))


def _decision_match(file_name: str) -> re.Match[str]:
    """The name match of the decision file `file_name`, refused unless it is named DR-###-<slug>.md."""
    match = DECISION_FILE.fullmatch(file_name)
    if match is None:
        path = documents.decision_path(file_name)
        raise RecordReadError(path, "a decision record is named DR-###-<slug>.md", code="decision.file_name")
    return match


def decision_from_text(file_name: str, text: str) -> Decision:
    """The decision file `file_name` from `text` (its bytes as a caller's confined read gave them), checked as
    read_decision checks a file."""
    match = _decision_match(file_name)
    path = documents.decision_path(file_name)
    try:
        front, body = split_front_matter(text)
    except TooLarge as refusal:
        raise RecordTooLargeError(path, _bound_limit(refusal.bound)) from None
    except FormatError as error:
        raise RecordReadError.from_format(path, error) from error
    decision = Decision(slug=match["slug"], front=_decision_front(path, front), body=body)
    if decision.id != match["id"]:
        raise RecordReadError(
            path, f"front matter id {decision.id} does not match the file name", code="decision.id_mismatch"
        )
    return decision


def _misnamed_part(name: str, pn: str, names: list[str]) -> RecordReadError:
    """The error for parts/<name>/part.yaml whose PN is not its directory name; a PN another directory also
    holds is a duplicate."""
    path = documents.part(name).path
    others = [documents.part(other).path for other in names if other != name]
    if others:
        return RecordReadError(path, f"PN {pn} is also the PN of {', '.join(others)}", code="part.duplicate")
    return RecordReadError(path, f"directory name does not match PN {pn}", code="part.directory_mismatch")


def _scan(directory: Path, folder: str, pattern: str) -> list[Path]:
    """The files under `directory`, the project folder `folder` resolved, that match `pattern`, in name order,
    without OS and tool junk. Each file is resolved again when it is read."""
    found = (path for path in directory.glob(pattern))
    return sorted(path for path in found if not is_junk(Path(folder) / path.relative_to(directory)))


def _part_folder(root: Path, at: str, entry: os.DirEntry[str]) -> bool:
    """Whether the entry of the parts folder, read at the project path `at`, is a part folder the reader looks in:
    a folder that is no junk. A link is resolved under `root` first, so a link that leads out of the project gives
    `record.path_refused`, naming the part folder under design/, before it is listed."""
    if is_junk(Path(at) / entry.name):
        return False
    if entry.is_symlink():
        project_file(root, f"{documents.PARTS_DIR}/{entry.name}", f"{at}/{entry.name}")
    return entry.is_dir()


def _part_folders(root: Path, directory: Path, at: str) -> tuple[list[str], list[RecordError]]:
    """The names of the folders in `directory`, the parts folder read at `at` resolved, without OS and tool junk,
    in name order: the ones the reader looks for a part.yaml in; and the refusal of each one that resolves outside
    the project, or that can't be resolved (`record.unreadable`). A listing the system refuses raises its OSError:
    it is no empty folder, since a part it hides would go unjudged."""
    names: list[str] = []
    refused: list[RecordError] = []
    with os.scandir(directory) as entries:
        for entry in entries:
            try:
                if _part_folder(root, at, entry):
                    names.append(entry.name)
            except RecordError as refusal:
                refused.append(refusal)
            except OSError as failure:
                refused.append(unreadable(f"{documents.PARTS_DIR}/{entry.name}", failure))
    return sorted(names), refused


def _misspelt(path: str, canonical: str) -> RecordReadError:
    """The refusal of the entry `path`, another spelling of `canonical` (`documents.misspelt`)."""
    message = f"{path} is spelt in another case than {canonical}, so it isn't read as the record"
    return RecordReadError(path, message, code=documents.RECORD_MISSPELT)


def _part_files(directory: Path, names: list[str]) -> tuple[list[str], list[RecordError]]:
    """The part folders `names` of `directory` whose listing holds the entry spelt exactly part.yaml, by no read of
    a part: the one set a pass counts and reads; and the refusal of each other spelling of it, such as
    `Part.yaml`, which a case-insensitive volume would open as the record (`documents.misspelt`). A folder that
    can't be listed is kept, so its read gives its named finding."""
    kept: list[str] = []
    refused: list[RecordError] = []
    for name in names:
        try:
            entries = os.listdir(directory / name)
        except (FileNotFoundError, NotADirectoryError):
            continue
        except OSError:
            kept.append(name)
            continue
        if documents.PART_FILE in entries:
            kept.append(name)
        refused.extend(
            _misspelt(f"{documents.PARTS_DIR}/{name}/{entry}", documents.PART_FILE)
            for entry in sorted(entries)
            if documents.misspelt(entry, documents.PART_FILE)
        )
    return kept, refused


def _misspelt_folder(root: Path, at: str) -> RecordReadError | None:
    """The refusal of the parts folder, read at `at`, when its parent's listing holds it only by another spelling,
    such as `Parts`, which a case-insensitive volume would open as it; None when it is spelt exactly, or when the
    parent can't be listed, so the read gives its own finding."""
    where = PurePosixPath(at)
    try:
        entries = os.listdir(root / where.parent)
    except OSError:
        return None
    if where.name in entries:
        return None
    other = next((entry for entry in sorted(entries) if documents.misspelt(entry, where.name)), None)
    if other is None:
        return None
    return _misspelt(f"{documents.DESIGN}/{other}", documents.PARTS_FOLDER)
    return True


class _Reader:
    """One read pass. With `from_legacy`, each document path under design/ is read at its place under hw/, the
    prototype record root, and every error still names the design/ path."""

    def __init__(self, root: Path, *, from_legacy: bool = False, part_files: WorkLimit | None = None) -> None:
        self.root = root
        self.from_legacy = from_legacy
        self.part_files = part_files
        self.read = RecordRead()

    def at(self, path: str) -> str:
        """Where the project path `path`, under design/, is read."""
        return documents.legacy(path) if self.from_legacy else path

    def text(self, path: str) -> str:
        return read_text(self.root, path, self.at(path))

    def document(self, spec: DocumentSpec) -> Any:
        if self.from_legacy:
            return document_from_text(spec, self.text(spec.path))
        return read_document(self.root, spec)

    def decision(self, file_name: str) -> Decision:
        if self.from_legacy:
            _decision_match(file_name)  # a misnamed file is refused before it is read
            return decision_from_text(file_name, self.text(documents.decision_path(file_name)))
        return read_decision(self.root, file_name)

    def folder(self, path: str) -> Path | None:
        """The record folder `path`, resolved inside the project before it is listed; None, with the refusal kept,
        for one that resolves outside it, and None for one that can't be resolved or isn't a folder."""
        try:
            directory = project_file(self.root, path, self.at(path))
        except RecordError as refusal:
            self.keep(refusal)
            return None
        except OSError:
            return None
        return directory if directory.is_dir() else None

    def keep(self, error: RecordError) -> None:
        """Keep `error`; one past a work bound also names its path in `refused_paths`."""
        if isinstance(error, RecordTooLargeError) and error.path == documents.ANNOTATIONS.path:
            error = RecordWorkLimitError.of(error)  # spec 005's own document: FR-083's refusal code
        self.read.errors.append(error)
        if isinstance(error, RecordTooLargeError):
            self.read.refused_paths.add(error.path)

    def attempt(self, spec: DocumentSpec) -> Any:
        try:
            return self.document(spec)
        except RecordError as error:
            self.keep(error)
            return None

    def optional(self, spec: DocumentSpec) -> Any:
        """An optional document: None when it is absent. A file the system refuses to read gives a fixed
        message with the errno's name, never its own text, which can name a host path."""
        try:
            text = _optional_text(self.root, spec.path, self.at(spec.path))
            return None if text is None else document_from_text(spec, text)
        except RecordError as error:
            self.keep(error)
            return None

    def verification(self) -> None:
        """The matrix, every row of it, and its faults; the strict rows only when it has no fault."""
        try:
            matrix, errors = matrix_from_text(self.text(documents.VERIFICATION.path))
        except RecordError as error:
            self.keep(error)
            return
        self.read.errors.extend(errors)
        self.read.matrix = matrix
        if not errors:
            self.read.verification = [row.model for row in matrix.rows if row.model is not None]

    def parts(self) -> None:
        misspelt = _misspelt_folder(self.root, self.at(documents.PARTS_DIR))
        if misspelt is not None:
            self.read.errors.append(misspelt)
            return
        if not (self.root / self.at(documents.PARTS_DIR)).is_dir():
            self.read.errors.append(RecordMissingError(documents.PARTS_DIR, "parts directory is missing"))
            return
        listed = self._part_listing()
        if listed is None:
            return
        directory, names = listed
        limit = self.part_files
        names, refused = _part_files(directory, names)  # one snapshot, counted and read, per pass
        self.read.errors.extend(refused)
        if limit is not None and len(names) > limit.value:
            self.keep(RecordWorkLimitError(documents.PARTS_DIR, limit))  # none read
            return
        found: dict[str, list[str]] = {}
        for name in names:
            part = self._part(name)
            if part is not None:
                found.setdefault(part.pn, []).append(name)
                if part.pn == name:
                    self.read.parts[name] = part
        self._misnamed(found)

    def _part_listing(self) -> tuple[Path, list[str]] | None:
        """The parts folder, resolved, and the part folders its listing names, each entry's refusal kept; None, with
        its error kept, for a folder that resolves outside the project, or that the system won't resolve or list
        (`record.unreadable`): a listing that fails is no empty parts folder, which would judge no part (FR-047)."""
        path = documents.PARTS_DIR
        at = self.at(path)
        try:
            directory = project_file(self.root, path, at)
            names, refused = _part_folders(self.root, directory, at)
        except RecordError as refusal:
            self.keep(refusal)
            return None
        except FileNotFoundError:  # removed since it was found
            self.read.errors.append(RecordMissingError(path, "parts directory is missing"))
            return None
        except OSError as failure:
            self.keep(unreadable(path, failure))
            return None
        self.read.errors.extend(refused)
        return directory, names

    def _misnamed(self, found: dict[str, list[str]]) -> None:
        """The error of each part folder whose part.yaml states another PN, by the folders `found` per PN."""
        for pn, names_of_pn in found.items():
            for name in names_of_pn:
                if name != pn:
                    self.read.errors.append(_misnamed_part(name, pn, names_of_pn))

    def _part(self, name: str) -> Part | None:
        """The part record in the part folder `name`; None when the folder has no part.yaml or it doesn't read. A
        part.yaml past its byte, depth or alias bound puts `name` in `refused_parts`."""
        spec = documents.part(name)
        try:
            text = _optional_text(self.root, spec.path, self.at(spec.path))
            return None if text is None else document_from_text(spec, text)
        except RecordError as error:
            self.keep(error)
            if isinstance(error, RecordTooLargeError):
                self.read.refused_parts.add(name)
        return None

    def decisions(self) -> None:
        directory = self.folder(documents.DECISIONS_DIR)
        found = [] if directory is None else _scan(directory, self.at(documents.DECISIONS_DIR), "DR-*.md")
        names = [path.name for path in found]
        for file_name in names:
            try:
                decision = self.decision(file_name)
            except RecordError as error:
                self.keep(error)
                if (candidate := DECISION_ID.match(file_name)) is not None:
                    self.read.unreadable_decisions.add(candidate[0])
                    if isinstance(error, RecordTooLargeError):
                        self.read.refused_decisions.add(candidate[0])
                continue
            if decision.id in self.read.decisions:
                other = self.read.decisions[decision.id].file_name
                self.read.errors.append(
                    RecordReadError(
                        documents.decision_path(file_name),
                        f"{decision.id} is also the id of {other}",
                        code="decision.duplicate",
                    )
                )
                continue
            self.read.decisions[decision.id] = decision

    def manufacturing(self) -> None:
        for name in MANUFACTURING_DOCUMENTS:
            document = self.optional(documents.manufacturing(name))
            if document is not None:
                self.read.manufacturing[name] = document
        directory = self.folder(documents.GUIDELINES_DIR)
        found = [] if directory is None else _scan(directory, self.at(documents.GUIDELINES_DIR), "*.yaml")
        for path in found:
            document = self.attempt(documents.guideline(path.stem))
            if document is not None:
                self.read.guidelines[path.stem] = document


def read_record(root: Path, *, from_legacy: bool = False) -> RecordRead:
    """Every record document under `root/design` that reads and meets its contract, and every error met, all of one
    committed state (FR-081): read once more when the transaction state changed from its first file to its last,
    and given up on the second change. A transaction open when a pass starts, a second change, or a transaction
    state that can't be read gives one `RecordTransactionError` and no document. It takes no lock and writes
    nothing. With `from_legacy`, the documents are read where a prototype record lies, under `root/hw`, with the
    same caps, and each document and error keeps its design/ path (spec 003, FR-002)."""
    read = read_consistent(root, lambda: read_pass(root, from_legacy=from_legacy))
    return RecordRead(errors=[read]) if isinstance(read, RecordTransactionError) else read


def read_consistent[T](root: Path, once: Callable[[], T]) -> T | RecordTransactionError:
    """What `once` reads of the project at `root`, all of one committed state (FR-081): `once` runs again when the
    transaction state changed from before it to after it, and the read is given up on the second change. A
    transaction open when a pass starts, a second change, or a transaction state that can't be read is the
    `RecordTransactionError` returned in place of a value. A caller that reads more than the record's documents
    reads all of it inside `once`, so no part of it is of another state."""
    try:
        for _ in range(READ_PASSES):
            before = settled_transaction_state(root)
            value = once()
            if transaction_state(root) == before:
                return value
    except RecordTransactionError as refusal:
        return refusal
    return read_inconsistent()


def read_inconsistent() -> RecordTransactionError:
    """`record.read_inconsistent`: the transaction state changed during each of a reader's passes (FR-081)."""
    message = "the record changed twice while it was read, so no one state of it was read"
    return RecordTransactionError(TXN_GENERATION, message, code=READ_INCONSISTENT)


def read_decisions(root: Path) -> dict[str, Decision]:
    """Every decision record under `root/design/decisions` that reads and meets its contract, by id, as one pass of
    the record reader reads them: a file that doesn't read is left out, so a citation of it approves nothing
    (`cites_approval`). It takes no lock and writes nothing; a caller that needs one committed state samples the
    transaction state around it."""
    reader = _Reader(root)
    reader.decisions()
    return reader.read.decisions


def read_pass(root: Path, *, from_legacy: bool = False, part_files: WorkLimit | None = None) -> RecordRead:
    """One pass of the record reader over every document, with no check of the transaction state: only for a
    `read_consistent` pass, which checks it around the pass. With `part_files`, a parts folder whose listing holds
    more part files than it is one `record.work_limit` at the folder, and no part is read: the count and the reads
    are of the one listing."""
    reader = _Reader(root, from_legacy=from_legacy, part_files=part_files)
    read = reader.read
    read.product = reader.attempt(documents.PRODUCT)
    read.requirements = reader.attempt(documents.REQUIREMENTS)
    read.interfaces = reader.attempt(documents.INTERFACES)
    read.assembly = reader.attempt(documents.ASSEMBLY)
    read.bom = reader.attempt(documents.BOM)
    reader.verification()
    read.policy = reader.optional(documents.POLICY)
    read.trials = reader.optional(documents.TRIALS)
    read.annotations = reader.optional(documents.ANNOTATIONS)
    reader.parts()
    reader.decisions()
    reader.manufacturing()
    return read


def load_record(root: Path) -> Record:
    """The record of the project at `root`; raises the first RecordError (record_version problems first)."""
    if not (root / documents.DESIGN).is_dir():
        raise RecordMissingError(documents.DESIGN, "the project has no design/ directory")
    return read_record(root).record()


# --- writing -----------------------------------------------------------------------------------------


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


# --- the flow effect documents (spec 001, FR-061) ---------------------------------------------------------------

# the record documents a flow write may change as its effect, besides its decision file (spec 001, FR-061)
FLOW_EFFECT_DOCUMENTS = frozenset(
    {
        documents.PRODUCT.path,
        documents.POLICY.path,
        documents.TRIALS.path,
        documents.manufacturing("selection").path,
    }
)


PATH_REFUSED = "storage.path_refused"  # spec 003, FR-063
_LOCK_OUTSIDE = (
    "the project lock's folder or file resolves outside the project folder, so nothing was created"
)


@contextlib.contextmanager
def record_lock(root: Path, *, code: str | None = None) -> Iterator[ProjectLock]:
    """Hold the project lock of `root` (spec 003, FR-069) for a record writer. A wait that runs out gives
    `record.busy` (FR-081), or `code` when the caller passes one, as a flow write passes `storage.busy`. A lock
    path that resolves outside the project gives `storage.path_refused` (FR-063), and any other failure to take it
    a fixed message with its errno's name."""
    with contextlib.ExitStack() as stack:
        try:
            held = stack.enter_context(ProjectLock.hold(root))
        except StorageBusyError as busy:
            raise RecordError(
                LOCK_PATH, busy.finding().message, code=BUSY if code is None else code
            ) from None
        except PathOutsideRootError:
            raise RecordError(LOCK_PATH, _LOCK_OUTSIDE, code=PATH_REFUSED) from None
        except OSError as failure:
            raise RecordError(LOCK_PATH, _write_failure(failure)) from None
        yield held


NEW_DOCUMENT_MODE = 0o644  # a record file is text the project shares, like a file git checks out
_NOT_REGULAR = "is not a regular file"


def _write_failure(failure: OSError) -> str:
    """A fixed message with the errno's symbolic name: the system's own text can name a host path."""
    name = errno.errorcode.get(failure.errno) if failure.errno is not None else None
    return f"cannot be written: the system refused it ({name})" if name else "cannot be written"


def _path_refused(path: str, message: str) -> RecordError:
    return RecordError(path, message, code="record.path_refused")


def _plain_parts(path: str) -> list[str]:
    """The parts of a document path. A DocumentSpec path is built by code, and a finding can't locate one with
    an empty, . or .. part, so such a path is a programming error, not a finding."""
    parts = path.split("/")
    if any(part in ("", ".", "..") or "\0" in part for part in parts):
        raise ValueError("a document path is relative, with no empty, . or .. part")
    return parts


# --- containment of the store's own writes (FR-080) ---------------------------------------------------------


def _target(root: Path, path: str) -> Path:
    """The project-relative `path` under `root`, resolved by `inside`; one that resolves outside the project
    folder, as through a link that leads out, gives `record.path_refused`."""
    try:
        return inside(root, path)
    except PathOutsideRootError:
        raise _path_refused(path, "resolves outside the project folder") from None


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


def _make_folder(root: Path, path: str) -> None:
    """The folder at the project-relative `path` and every folder above it, created when missing, each new one
    linked durably (`make_dirs`)."""
    try:
        make_dirs(_target(root, path))
    except OSError as failure:
        raise RecordError(path, _write_failure(failure)) from None


def _make_project_folder(root: Path) -> None:
    """Make the project folder `root`, and every missing folder above it, as the save that needs it starts, each
    new one flushed into its parent before anything is made inside (`make_dirs`). A refusal is the fixed message
    with the errno's name."""
    try:
        make_dirs(root)
    except OSError as failure:
        raise RecordError(documents.DESIGN, _write_failure(failure)) from None


def recover(root: Path) -> list[Finding]:
    """Open the store for writing and write nothing: settle what an interrupted transaction left, as every write
    does first, and give `record.transaction_recovered` when it restored one. It refuses, as every write then
    does, with `record.transaction_unrecoverable` when the journal can't be restored, and with
    `record.recovery_conflict` when a target changed since the transaction was interrupted."""
    with RecordTransaction(root) as transaction:
        pass
    return transaction.recovered


# --- the record transaction (spec 005, FR-006, FR-080, FR-081) ----------------------------------------------
# The module docstring states the design: the lock, what the next store open is, and what a reader reports.

TXN_FOLDER = f"{ProjectLayout(Path('/')).machine.relative_to('/').as_posix()}/record-txn"
TXN_GENERATION = f"{TXN_FOLDER}/generation"
TXN_JOURNAL = f"{TXN_FOLDER}/journal"
TXN_FOLDER_MODE = 0o700  # recovery state of this user only

BUSY = "record.busy"
TRANSACTION_OPEN = "record.transaction_open"
TRANSACTION_RECOVERED = "record.transaction_recovered"
TRANSACTION_UNRECOVERABLE = "record.transaction_unrecoverable"
COMMIT_UNCONFIRMED = "record.commit_unconfirmed"
RECOVERY_CONFLICT = "record.recovery_conflict"
TRANSACTION_TOO_LARGE = "record.transaction_too_large"
READ_INCONSISTENT = "record.read_inconsistent"

# The fixed read cap of a journal: a save whose journal would pass it is refused before any target is touched, so
# every journal written can be read back.
MAX_JOURNAL_BYTES = 64 * 1024 * 1024
_GENERATION_LIMIT = WorkLimit("record.txn_generation_bytes", 32, "bytes")  # the counter's own format
READ_PASSES = 2  # a read, and the one more FR-081 allows when a transaction starts or commits during it

_GENERATION_NAME = "generation"
_JOURNAL_NAME = "journal"
_MANIFEST_NAME = "manifest.json"  # the entry list of a /1 journal, a folder
# a journal being written: `write_atomic`'s temporary file, or a /1 journal's staging folder
_STAGING_PREFIX = ".journal"
_DISCARD_PREFIX = ".discard-"  # a retired journal, renamed away in one step, then removed
_JOURNAL_FORMAT = "benchhand.record-txn.journal/2"
_JOURNAL_FORMAT_1 = "benchhand.record-txn.journal/1"  # the previous release's, read for recovery only
_LENGTH_DIFFERS = "an earlier copy in the journal is missing or has another length than the journal records"
_UNMATCHED = object()  # a target past the text cap or not a regular file: no state a journal records
_GENERATION_TEXT = re.compile(rb"[0-9]{1,20}\n")
_SHA256_HEX = re.compile(r"[0-9a-f]{64}")
_DECISION_ONLY = re.compile(r"DR-[0-9]{3}")
_LAST_DECISION = 999

# A /1 manifest entry: its path, whether that path is a resolved destination, and its earlier bytes' size (None:
# absent).
ManifestEntry = tuple[str, bool, int | None]


@dataclass(frozen=True)
class Journalled:
    """One target of a journal: its path, whether that path is a resolved destination (`destination`, as every
    `/2` entry and a `/1` entry of a later build hold) rather than a record path (`path`, as an early `/1` build
    wrote), its bytes before the transaction (None: absent), and the sha256 of the bytes the transaction leaves
    (None: absent, or unknown, for a `/1` entry)."""

    path: str
    resolved: bool
    earlier: bytes | None
    after_sha256: str | None = None


class RecordTargetExistsError(RecordError):
    """A file a record transaction creates (`RecordTransaction.create`) is there already, or landed at its name
    before the link: the transaction writes nothing, and the file stays as it is."""

    def __init__(self, path: str) -> None:
        super().__init__(
            path,
            "a file is at this new record file's name, so nothing is written over it",
            code="record.path_refused",
        )


class RecordChangedError(RecordError):
    """A file a record transaction replaces (`RecordTransaction.write` with `expect`) no longer holds the bytes its
    new text was built from, as when an editor saved it after the caller read it: the transaction writes nothing,
    and the file stays as it is."""

    def __init__(self, path: str) -> None:
        super().__init__(
            path,
            "the file changed on disk after it was read, so nothing is written over it; read it again and retry",
            code="record.changed_on_disk",
        )


class RecordTransaction:
    """Several record file writes as one (spec 005, FR-006, FR-081; data-model.md, Record transaction).

    Entering takes the project lock (`record_lock`), waiting up to its bound, or `record.busy`; a caller that holds
    it already passes it as `lock`, and the transaction takes none of its own. It then settles what an earlier
    transaction left, into `recovered`. The body reads what it needs and stages each
    file with `write`, which resolves its name once, by `inside` (`_destination`). A body that raises writes
    nothing. On a clean exit every resolved target is found a regular file or absent (`record.path_refused`
    otherwise), and its earlier bytes and after-state are journalled (`_apply`); each target is replaced whole by
    `write_atomic`, the generation is bumped, and the journal is renamed away and its folder synced, the commit
    point, before the lock is released, when it took it. A failure before that rename restores every earlier
    byte, removes every created file and retires the journal before it is raised; a sync that fails after it
    gives `record.commit_unconfirmed`."""

    def __init__(self, root: Path, *, lock: ProjectLock | None = None) -> None:
        self.root = root
        self.recovered: list[Finding] = []
        self._lock = lock
        self._writes: dict[
            str, str | None
        ] = {}  # each staged text, None for a removal, by its resolved destination
        self._named: dict[str, str] = {}  # each resolved destination, to the record path that staged it
        self._created: set[str] = (
            set()
        )  # each resolved destination `create` staged, installed without a replace
        self._allocated: set[str] = set()
        self._expected: dict[
            str, tuple[str, bytes]
        ] = {}  # each destination `write` checks, to its path and bytes
        self._stack = contextlib.ExitStack()
        self._entered = False

    def __enter__(self) -> RecordTransaction:
        stack = contextlib.ExitStack()
        try:
            if self._lock is None:
                stack.enter_context(record_lock(self.root))
            else:
                self._lock.check(self.root)
            folder = _target(self.root, TXN_FOLDER)  # made only by a write that passed staging (`_apply`)
            self.recovered = _recover(self.root, folder) if os.path.lexists(folder) else []
        except BaseException:
            stack.close()
            raise
        self._entered, self._stack = True, stack
        return self

    def __exit__(
        self, kind: type[BaseException] | None, value: BaseException | None, traceback: TracebackType | None
    ) -> None:
        with self._stack:
            if kind is None and self._writes:
                self._held()
                _apply(self.root, self._writes, self._created, self._expected)

    def _held(self) -> None:
        if not self._entered:
            raise ValueError("a record transaction is used inside its with block")

    def write(self, path: str, text: str, *, expect: bytes | None = None) -> None:
        """Stage `text` as the record file at `path`, written when the transaction exits cleanly. `path` is
        resolved now, once (`_destination`), and that destination is the one backed up, written, journalled and
        rolled back. A second record path that resolves to the same file is refused with `record.path_refused`
        before anything is written, and a `text` past its byte bound (`byte_limit`) with `record.too_large`, since
        the next read of `path` refuses it. With `expect`, the bytes `text` was built from, a target whose bytes
        at the snapshot are other ones refuses the transaction with `record.changed_on_disk` (`RecordChangedError`)
        before anything is written. A recovery reads a target within the fixed text cap to recognise its
        after-state, whatever the bound was when it was staged."""
        destination = self._stage(path, text, _destination)
        if expect is not None:
            self._expected[destination] = (path, expect)

    def _stage(self, path: str, text: str, resolve: Callable[[Path, str], str]) -> str:
        self._held()
        if not _is_record_path(path):
            raise ValueError("a record transaction writes record files only")
        destination = resolve(self.root, path)
        named = self._named.setdefault(destination, path)
        if named != path:
            raise _path_refused(path, f"resolves to the same file as {named}")
        limit = byte_limit(path)
        if len(text.encode("utf-8")) > limit.value:
            raise RecordTooLargeError(path, limit)
        self._writes[destination] = text
        return destination

    def create(self, path: str, text: str) -> None:
        """Stage `text` as the new record file at `path`, staged and refused as `write` does, and installed by a
        link that never replaces a file (`write_new`): a file at its name when the transaction exits, or one
        that lands there before the link, refuses the transaction with `RecordTargetExistsError`, and nothing
        is written. Only its folder is resolved (`_new_destination`), so a link at its name, a dangling one
        included, takes the name."""
        self._created.add(self._stage(path, text, _new_destination))

    def remove(self, path: str) -> None:
        """Stage the removal of the record file at `path`, resolved and refused as `write` does. Its journal entry's
        after-state is absent, so a recovery restores the file or leaves it removed; a file that is already absent
        stays absent."""
        self._held()
        if not _is_record_path(path):
            raise ValueError("a record transaction removes record files only")
        destination = _destination(self.root, path)
        named = self._named.setdefault(destination, path)
        if named != path:
            raise _path_refused(path, f"resolves to the same file as {named}")
        self._writes[destination] = None

    def allocate_decision_id(self) -> str:
        """The next free `DR-###`, chosen under the lock by the project's one allocator (`next_decision_id`),
        also past every id this transaction allocated or claimed."""
        self._held()
        found = next_decision_id(self.root, self._allocated)
        self._allocated.add(found)
        return found

    def claim_decision_id(self, decision_id: str) -> None:
        """Take the new decision id `decision_id` under the lock; a malformed or existing id is refused."""
        self._held()
        taken = _taken_decision_ids(self.root) | self._allocated
        if _DECISION_ONLY.fullmatch(decision_id) is None:
            message = "a decision id is DR- and three digits"
            raise RecordError(documents.DECISIONS_DIR, message, code="decision.file_name")
        if decision_id in taken:
            message = f"{decision_id} is already taken"
            raise RecordError(documents.DECISIONS_DIR, message, code="decision.duplicate")
        self._allocated.add(decision_id)


def _is_record_path(path: str) -> bool:
    return _is_plain_path(path) and path.startswith(f"{documents.DESIGN}/")


def _is_plain_path(path: str) -> bool:
    try:
        _plain_parts(path)
    except ValueError:
        return False
    return True


def _destination(root: Path, path: str) -> str:
    """The project-relative path the record path `path` resolves to, by `inside` (FR-080). One that resolves
    outside the project folder, onto it, or into its state folder `.benchhand/`, the project lock included, gives
    `record.path_refused`, so a record write never replaces project state. The state folder is refused both where
    it is named and where it resolves to, as through a link to another folder of the project, which is where the
    lock is opened. A path that resolves into the prototype's sealed trees, `hw/versions/` and `hw/checks/`, is
    refused the same way, so a link from the record can't rewrite a sealed snapshot or check bundle."""
    return _contained(root, path, _target(root, path))


def _new_destination(root: Path, path: str) -> str:
    """The project-relative path of the new record file at `path`: its folder resolved and refused as
    `_destination` does, and its own name kept as named, so a link at that name is the file there."""
    parent, name = posixpath.split(path)
    return _contained(root, path, _target(root, parent) / name)


def _contained(root: Path, path: str, resolved: Path) -> str:
    """`resolved`, the record path `path` resolved under `root`, as a project-relative path, refused as
    `_destination` says."""
    top = root.resolve()
    state = ProjectLayout(top).machine
    if resolved == top or resolved.is_relative_to(state) or resolved.is_relative_to(state.resolve()):
        raise _path_refused(path, "resolves to the project folder or into its state folder .benchhand/")
    if any(resolved.is_relative_to(top / documents.LEGACY / sealed) for sealed in ("versions", "checks")):
        raise _path_refused(path, f"resolves into a sealed folder under {documents.LEGACY}/")
    return resolved.relative_to(top).as_posix()


def _at(root: Path, destination: str) -> Path:
    """The file at the resolved project-relative `destination` (`_destination`), not resolved again."""
    return root.resolve() / destination


def next_decision_id(root: Path, also_taken: Iterable[str] = ()) -> str:
    """The project's one decision-id allocator (spec 001, FR-061; spec 005, FR-081; spec 012, FR-005), for a
    caller that holds the project lock: spec 001's write boundary and every `RecordTransaction` that allocates. It
    gives one past every id a decision file starts with and every id in `also_taken`, so neither writer reuses an id
    the other published. `root` is the project folder."""
    taken = _taken_decision_ids(root) | set(also_taken)
    number = max((int(taken_id.removeprefix("DR-")) for taken_id in taken), default=0) + 1
    if number > _LAST_DECISION:
        message = "every decision id up to DR-999 is taken"
        raise RecordError(documents.DECISIONS_DIR, message, code="decision.ids_exhausted")
    return f"DR-{number:03d}"


def _taken_decision_ids(root: Path) -> set[str]:
    """Every id a decision file name starts with. Superseded by security cut S26 (bead bhn-5wqf.26): the
    `.benchhand/flow/commits/` listing is no longer read."""
    return {
        found[0] for name in _listing(root, documents.DECISIONS_DIR) if (found := DECISION_ID.match(name))
    }


def _listing(root: Path, path: str) -> list[str]:
    """The names in the folder at `path` under `root`; none when it is absent."""
    try:
        return os.listdir(_target(root, path))
    except FileNotFoundError:
        return []
    except OSError as failure:
        raise RecordError(path, _read_failure(failure)) from None


# --- the reader's view of the transaction state


def transaction_state(root: Path) -> tuple[bytes | None, bool]:
    """Whether a journal is present and then the generation's bytes (None when absent), in that order (FR-081),
    given as (generation, present). Read without a lock, without write access and without creating anything: a
    reader samples it after its last file, and compares it with `settled_transaction_state` sampled before its
    first. `root` is the project folder. A state folder that resolves outside it, or a state that can't be read,
    gives a RecordTransactionError: a reader never takes an unknown state for a settled one."""
    try:
        folder = _target(root, TXN_FOLDER)
        present = os.path.lexists(folder / _JOURNAL_NAME)
        generation = _read_generation(folder)
    except RecordError as refusal:
        raise RecordTransactionError(refusal.path, refusal.message, code=refusal.code) from None
    except OSError as failure:
        raise RecordTransactionError(
            TXN_FOLDER, _read_failure(failure), code=TRANSACTION_UNRECOVERABLE
        ) from None
    return generation, present


def settled_transaction_state(root: Path) -> tuple[bytes | None, bool]:
    """The transaction state at the start of a read pass, refused with `record.transaction_open` when a journal
    is present: a writer holds it, or one was interrupted and the next write restores it."""
    state = transaction_state(root)
    if state[1]:
        message = (
            "a record transaction is open or was interrupted, so the record is not read until it settles"
        )
        raise RecordTransactionError(TXN_JOURNAL, message, code=TRANSACTION_OPEN)
    return state


def _read_generation(folder: Path) -> bytes | None:
    """The bytes of the generation in `folder`, `.benchhand/record-txn/`; None when it is absent."""
    try:
        return read_regular(folder / _GENERATION_NAME, _GENERATION_LIMIT.value)
    except FileNotFoundError:
        return None
    except FileOverCapError:
        raise RecordTooLargeError(TXN_GENERATION, _GENERATION_LIMIT) from None


def _transaction_folder(root: Path) -> Path:
    """`.benchhand/record-txn/` under `root`, made when missing and kept to this user."""
    folder = _target(root, TXN_FOLDER)
    try:
        make_dirs(folder)
        os.chmod(folder, TXN_FOLDER_MODE)
    except OSError as failure:
        raise RecordError(TXN_FOLDER, _write_failure(failure)) from None
    return folder


def settle_journal(project: Path, lock: ProjectLock) -> list[Finding]:
    """For spec 001's write boundary, which holds the project lock `lock`: settle what an interrupted record
    transaction left before the boundary reads its snapshot, as a transaction's start does, and give
    `record.transaction_recovered` when it restored one. `project` is the project folder.

    It takes no lock of its own: the boundary's lock keeps every record writer out. A project
    without `.benchhand/record-txn/` has no journal, and nothing is created. A journal that can't be restored
    refuses with `record.transaction_unrecoverable`, and one whose targets changed since with
    `record.recovery_conflict`, which the boundary then refuses its publication with; it never proceeds as if
    there were no journal."""
    lock.check(project)
    folder = _target(project, TXN_FOLDER)
    if not os.path.lexists(folder):  # no record transaction ever ran here
        return []
    return _recover(project, folder)


# --- writing, committing and rolling back


def _apply(
    root: Path,
    writes: dict[str, str | None],
    created: set[str],
    expected: Mapping[str, tuple[str, bytes]] | None = None,
) -> None:
    """Write every staged file, `writes` by its resolved destination (`_destination`), as one transaction, under
    the project lock: journal every target's earlier bytes and after-state, replace each target, bump the
    generation, then commit by renaming the journal away (`_commit`). Each target of `created` is installed
    without a replace: one that is there already, or lands before its link, refuses with
    `RecordTargetExistsError`, before `.benchhand/record-txn/` is made when it is there at the snapshot. A target
    of `expected` (its record path and bytes, by destination) whose bytes at the snapshot are other ones refuses
    with `RecordChangedError`, before that folder is made. A failure before that rename rolls every target the
    transaction reached back, then raises."""
    # A new file's name is checked before any target is read, without following a link there, so a link at
    # that name refuses as taken even when reading through it would fail (S13 final delta).
    taken = [path for path in writes if path in created and os.path.lexists(_at(root, path))]
    if taken:
        raise RecordTargetExistsError(taken[0])
    entries = [_journal_entry(root, path, text) for path, text in writes.items()]
    taken = [entry.path for entry in entries if entry.path in created and entry.earlier is not None]
    if taken:
        raise RecordTargetExistsError(taken[0])
    changed = [named for entry in entries if (named := _changed(entry, expected or {})) is not None]
    if changed:
        raise RecordChangedError(changed[0])
    data = _journal_data(entries)
    folder = _transaction_folder(root)
    _write_journal(folder, data)
    attempted = 0
    try:
        for path, text in writes.items():
            attempted += 1
            if path in created and text is not None:
                _create_target(root, path, text)
            else:
                _write_target(root, path, text)
        _bump_generation(folder)
        discard = _rename_journal_away(folder)
    except RecordTargetExistsError:  # its link found the name taken: that target was never reached
        # Accepted gap (S13 r2): losing this race still made the journal folder and bumps the generation in
        # the roll-back; only `.benchhand/` transaction state changes, and the write is refused.
        _roll_back(root, folder, entries[: attempted - 1])
        raise
    except BaseException:
        _roll_back(root, folder, entries[:attempted])
        raise
    _commit(folder, discard)


def _changed(entry: Journalled, expected: Mapping[str, tuple[str, bytes]]) -> str | None:
    """The record path of `entry`'s target when its bytes at the snapshot aren't the expected ones, else None."""
    if entry.path not in expected:
        return None
    path, data = expected[entry.path]
    return None if entry.earlier == data else path


def _journal_entry(root: Path, path: str, text: str | None) -> Journalled:
    """The journal entry of the target at the resolved destination `path`: its earlier bytes and the sha256 of
    `text`, its after-state, which is absent for a removal (`text` None)."""
    after = None if text is None else hashlib.sha256(text.encode("utf-8")).hexdigest()
    return Journalled(path, resolved=True, earlier=_earlier(root, path), after_sha256=after)


def _earlier(root: Path, path: str) -> bytes | None:
    """The bytes of the target at the resolved destination `path` (`_destination`) before the transaction, None
    when it is absent. It is read by `read_regular`; one that isn't a regular file is refused with
    `record.path_refused` (FR-080)."""
    try:
        return read_regular(_at(root, path), MAX_DOCUMENT_BYTES.value)
    except FileNotFoundError:
        return None
    except FileOverCapError:
        raise RecordTooLargeError(path, MAX_DOCUMENT_BYTES) from None
    except NotRegularFileError:
        raise _path_refused(path, _NOT_REGULAR) from None
    except OSError as failure:
        raise RecordError(path, _read_failure(failure)) from None


def _write_target(root: Path, path: str, text: str | None) -> None:
    """Replace the target at the resolved destination `path` (`_destination`) whole by `write_atomic`, which syncs
    its folder; a folder it makes is synced into its parent (`make_dirs`). A removal (`text` None) unlinks it, if
    it is there, and syncs its folder."""
    target = _at(root, path)
    try:
        if text is None:
            _remove(target)
            return
        make_dirs(target.parent)
        write_atomic(target, text.encode("utf-8"))
    except OSError as failure:
        raise RecordError(path, _write_failure(failure)) from None


def _create_target(root: Path, path: str, text: str) -> None:
    """Create the target at the resolved destination `path` (`_destination`) by `write_new`, which never replaces
    a file and syncs its folder; a name already taken refuses with `RecordTargetExistsError`, nothing written."""
    target = _at(root, path)
    try:
        make_dirs(target.parent)
        try:
            write_new(target, text.encode("utf-8"))
        except FileExistsError:
            raise RecordTargetExistsError(path) from None
    except OSError as failure:
        raise RecordError(path, _write_failure(failure)) from None


def _journal_data(entries: list[Journalled]) -> bytes:
    """The journal of `entries` as `.benchhand/record-txn/journal` holds it. One past `MAX_JOURNAL_BYTES` refuses
    with `record.transaction_too_large`, before anything is made or touched."""
    listed = [
        {
            "destination": entry.path,
            "size": None if entry.earlier is None else len(entry.earlier),
            "earlier": None if entry.earlier is None else base64.b64encode(entry.earlier).decode("ascii"),
            "after_sha256": entry.after_sha256,
        }
        for entry in entries
    ]
    data = json.dumps({"format": _JOURNAL_FORMAT, "entries": listed}).encode("utf-8")
    if len(data) > MAX_JOURNAL_BYTES:
        message = (
            f"the save's journal would be {len(data):,} bytes, past the fixed cap of {MAX_JOURNAL_BYTES:,} bytes "
            "a recovery reads, so nothing is written; save fewer or smaller files at a time"
        )
        raise RecordTransactionError(TXN_JOURNAL, message, code=TRANSACTION_TOO_LARGE)
    return data


def _write_journal(folder: Path, data: bytes) -> None:
    """Write the journal `data` (`_journal_data`) to `.benchhand/record-txn/journal` in one step, by
    `write_atomic`. A failure leaves no journal, and no target is touched. One published before its folder sync
    failed is retired, as far as it can be."""
    try:
        write_atomic(folder / _JOURNAL_NAME, data)
    except OSError as failure:
        if os.path.lexists(folder / _JOURNAL_NAME):  # renamed into place, then the folder sync failed
            with contextlib.suppress(RecordError):
                _retire(folder)
        raise RecordError(TXN_JOURNAL, _write_failure(failure)) from None


def _bump_generation(folder: Path) -> None:
    """Add one to `.benchhand/record-txn/generation`, replaced whole; an unreadable counter refuses the write."""
    try:
        data = _read_generation(folder)
        if data is not None and _GENERATION_TEXT.fullmatch(data) is None:
            message = "the generation can't be read, so writes are refused until it is repaired by hand"
            raise RecordTransactionError(TXN_GENERATION, message, code=TRANSACTION_UNRECOVERABLE)
        number = 0 if data is None else int(data)
        write_atomic(folder / _GENERATION_NAME, f"{number + 1}\n".encode())
    except OSError as failure:
        raise RecordError(TXN_GENERATION, _write_failure(failure)) from None


def _rename_journal_away(folder: Path) -> str:
    """Rename the journal to a `.discard-<hex>` name in `folder`, and give that name: the step that retires it."""
    discard = f"{_DISCARD_PREFIX}{secrets.token_hex(8)}"
    try:
        os.rename(folder / _JOURNAL_NAME, folder / discard)
    except OSError as failure:
        raise RecordError(TXN_JOURNAL, _write_failure(failure)) from None
    return discard


def _commit(folder: Path, discard: str) -> None:
    """The commit point, once the journal is renamed to `discard`: sync `folder`, then remove the discard. A sync
    that fails leaves every target written but the commit not known to be on disk: `record.commit_unconfirmed`,
    which is not a rollback."""
    try:
        sync_folder(folder)
    except OSError:
        _remove_flat_folder(folder / discard)
        message = (
            f"the save is in place, but the sync of {TXN_FOLDER} after its journal was retired failed, so it is "
            "not known to be on disk; check the record, and save again if it isn't as you wrote it"
        )
        raise RecordTransactionError(TXN_JOURNAL, message, code=COMMIT_UNCONFIRMED) from None
    _remove_flat_folder(folder / discard)


def _retire(folder: Path) -> None:
    """Retire the journal once every target is as it was: bump the generation, rename the journal away and sync
    `folder`, then remove the discard. A sync that fails after the rename leaves the discard in place, since a `/1`
    discard is a folder emptied one file at a time, and the next open syncs before it removes it
    (`_clear_leftovers`). The targets already hold their earlier bytes, so a journal that comes back finds nothing
    to restore."""
    _bump_generation(folder)
    discard = _rename_journal_away(folder)
    try:
        sync_folder(folder)
    except OSError:
        return
    _remove_flat_folder(folder / discard)


def _roll_back(root: Path, folder: Path, entries: list[Journalled]) -> None:
    """Restore every earlier byte of the targets the transaction reached, `entries`, and remove every file it
    created, then retire the journal; when that fails, the journal stays and `record.transaction_unrecoverable`
    refuses writes until a store open restores it. A target edited meanwhile stops it with
    `record.recovery_conflict` (`_restore`)."""
    _restore_all(root, entries, checked=True)
    try:
        _retire(folder)
    except RecordError as refusal:
        raise _unrecoverable("the rolled-back journal can't be deleted", refusal) from None


def _restore_all(root: Path, entries: list[Journalled], *, checked: bool) -> None:
    for entry in entries:
        try:
            _restore(root, entry, checked=checked)
        except RecordTransactionError:
            raise
        except RecordError as refusal:
            raise _unrecoverable("a file of the journal can't be restored", refusal) from None
        except OSError as failure:
            cause = RecordError(entry.path, _write_failure(failure))
            raise _unrecoverable("a file of the journal can't be restored", cause) from None


def _restore(root: Path, entry: Journalled, *, checked: bool) -> None:
    """Put the target of `entry`, at its resolved destination (`_destination`), back as it was: its earlier bytes,
    replaced whole unless it holds them already, or, for a target that was absent, no file. Its folder is synced
    even when it was as it was already, since a recovery killed before that sync may have left the change in
    memory only. When `checked`, as for an entry with an after-state, the bytes read just before the replace or
    the removal must be its earlier bytes or its after-state, or it stops with `record.recovery_conflict`: an
    edit made since the all-target check (`_refuse_conflicts`) is never overwritten."""
    target = _at(root, entry.path)
    if not checked and entry.earlier is None:  # a /1 entry for a created file: remove it, no read needed
        _remove(target)
        return
    now = _current(target)
    if now == entry.earlier:
        with contextlib.suppress(FileNotFoundError):  # no folder left, so no entry to sync
            sync_folder(target.parent)
        return
    if checked and not _is_journalled_state(entry, now):
        raise _recovery_conflict([entry.path])
    if entry.earlier is None:
        _remove(target)
    else:
        make_dirs(target.parent)
        write_atomic(target, entry.earlier)


def _remove(target: Path) -> None:
    """Unlink `target` if it is there, then sync its folder if that is there."""
    with contextlib.suppress(FileNotFoundError):
        os.unlink(target)
    with contextlib.suppress(FileNotFoundError):
        sync_folder(target.parent)


def _current(target: Path) -> object:
    """The bytes of the file `target` now: None when it is absent, and `_UNMATCHED` when it is past the text cap
    or not a regular file, which matches no state a journal records."""
    try:
        return read_regular(target, MAX_DOCUMENT_BYTES.value)
    except FileNotFoundError:
        return None
    except (FileOverCapError, NotRegularFileError):
        return _UNMATCHED


def _unrecoverable(message: str, cause: RecordError | None = None) -> RecordTransactionError:
    shown = f"{message}, so writes are refused until the journal is restored or removed by hand"
    return RecordTransactionError(TXN_JOURNAL, shown, code=TRANSACTION_UNRECOVERABLE, cause=cause)


def _remove_flat_folder(folder: Path) -> None:
    """Remove the scratch entry `folder`: a real folder and the files in it, as a `/1` journal holds only files;
    a link or a file at that name is unlinked itself, never followed, so a removal never reaches outside
    `record-txn/`. One that can't be removed stays, and the next writer tries again."""
    try:
        if not stat.S_ISDIR(os.lstat(folder).st_mode):
            os.unlink(folder)
            return
        for entry in os.listdir(folder):
            os.unlink(folder / entry)
        os.rmdir(folder)
    except OSError:
        return


# --- recovery: the next store open


def _recover(root: Path, folder: Path) -> list[Finding]:
    """Under the project lock, before a writer's own work: clear what an interrupted journal write or retirement
    left, then restore a journal's earlier bytes and report it. A `/2` journal is restored only when every target
    holds its earlier bytes or its after-state (`_refuse_conflicts`); a `/1` journal records no after-state and is
    restored as it is. A journal that can't be read or restored is never treated as absent: it refuses with
    `record.transaction_unrecoverable`."""
    try:
        _clear_leftovers(folder)
        if not os.path.lexists(folder / _JOURNAL_NAME):
            return []
        entries, with_after_states = _read_journal(folder)
    except OSError as failure:
        raise _unrecoverable(f"the journal {_read_failure(failure)}") from None
    restorable = _resolved_entries(root, entries)
    if with_after_states:
        _refuse_conflicts(root, restorable)
    _restore_all(root, restorable, checked=with_after_states)
    try:
        _retire(folder)
    except RecordError as refusal:
        raise _unrecoverable("the restored journal can't be deleted", refusal) from None
    message = (
        f"an interrupted record transaction was rolled back: {len(entries)} files are as they were before it"
    )
    return [info(TRANSACTION_RECOVERED, TXN_JOURNAL, message)]


def _resolved_entries(root: Path, entries: list[Journalled]) -> list[Journalled]:
    """The journal's `entries` by their resolved destinations (`_destination`). One that holds its resolved
    destination is resolved once more, and one that resolves to another file now, as through a link placed since,
    can't be restored, so a recovery never writes or removes a file the transaction didn't. One of an early `/1`
    build, which holds its record path, resolves as it did when it was written. One that resolves outside the
    project folder or into `.benchhand/` can't be restored. A refusal comes before any restore."""
    restorable: list[Journalled] = []
    try:
        for entry in entries:
            destination = _destination(root, entry.path)
            if entry.resolved and destination != entry.path:
                raise _path_refused(entry.path, "resolves to another file than the one journalled")
            restorable.append(dataclasses.replace(entry, path=destination))
    except RecordError as refusal:
        raise _unrecoverable("a file of the journal can't be restored", refusal) from None
    return restorable


def _refuse_conflicts(root: Path, entries: list[Journalled]) -> None:
    """Refuse with `record.recovery_conflict`, before anything is restored, when a target of `entries` holds
    neither its earlier bytes nor its after-state, absent counting as a state: it was edited since the
    transaction was interrupted, and a restore would overwrite that edit."""
    conflicted = [entry.path for entry in entries if not _holds_a_journalled_state(root, entry)]
    if conflicted:
        raise _recovery_conflict(conflicted)


def _recovery_conflict(conflicted: list[str]) -> RecordTransactionError:
    message = (
        f"{', '.join(conflicted)} changed since an interrupted record transaction, so it is not rolled back "
        f"and writes are refused; keep or revert each edit by hand, then delete {TXN_JOURNAL}"
    )
    return RecordTransactionError(TXN_JOURNAL, message, code=RECOVERY_CONFLICT)


def _holds_a_journalled_state(root: Path, entry: Journalled) -> bool:
    try:
        now = _current(_at(root, entry.path))
    except OSError as failure:
        cause = RecordError(entry.path, _read_failure(failure))
        raise _unrecoverable("a file of the journal can't be read", cause) from None
    return _is_journalled_state(entry, now)


def _is_journalled_state(entry: Journalled, now: object) -> bool:
    """Whether `now`, a target's bytes as `_current` gives them, is the earlier state of `entry` or its
    after-state, absent counting as a state."""
    if now == entry.earlier:
        return True
    if now is None:
        return entry.after_sha256 is None
    return isinstance(now, bytes) and hashlib.sha256(now).hexdigest() == entry.after_sha256


def _clear_leftovers(folder: Path) -> None:
    """Remove what an interrupted journal write or retirement left in `record-txn/`: a journal's temporary file
    (`write_atomic`), a `/1` staging folder, or a journal renamed away. `folder` is synced first, so the rename
    that retired a discard is on disk before the discard is emptied; a sync that fails leaves them all, and the
    next open tries again."""
    leftovers = [name for name in os.listdir(folder) if name.startswith((_STAGING_PREFIX, _DISCARD_PREFIX))]
    if not leftovers:
        return
    try:
        sync_folder(folder)
    except OSError:
        return
    for name in leftovers:
        _remove_flat_folder(folder / name)


def _read_journal(folder: Path) -> tuple[list[Journalled], bool]:
    """The journal's entries, and whether they record after-states: a `/2` journal is a file, and a `/1` journal,
    of the previous release, a folder (`_read_journal_1`). Any fault refuses."""
    journal = folder / _JOURNAL_NAME
    if journal.is_dir():
        return _read_journal_1(journal), False
    try:
        data = read_regular(journal, MAX_JOURNAL_BYTES)
    except FileOverCapError:
        raise _unrecoverable("the journal is past its fixed read cap") from None
    except NotRegularFileError:
        raise _unrecoverable("the journal is not a regular file") from None
    entries = [_entry_2(entry) for entry in _journal_listing(data, _JOURNAL_FORMAT)]
    _refuse_duplicates(entries)
    return entries, True


def _journal_listing(data: bytes | None, known: str) -> list[Any]:
    """The entries of the journal document `data` in format `known`; one that doesn't parse refuses."""
    try:
        document = json.loads(b"" if data is None else data)
    except (UnicodeDecodeError, ValueError):
        raise _unrecoverable("the journal can't be read") from None
    listed = (
        document.get("entries") if isinstance(document, dict) and document.get("format") == known else None
    )
    if not isinstance(listed, list):
        raise _unrecoverable("the journal is not one this release reads")
    return listed


def _refuse_duplicates(entries: list[Journalled]) -> None:
    if len({entry.path for entry in entries}) != len(entries):
        raise _unrecoverable("the journal names a file twice")


def _entry_2(entry: Any) -> Journalled:
    """A `/2` journal entry: its destination, the base64 of its earlier bytes and their size (both null for a
    target that was absent), and the sha256 of its after-state (null for one left absent)."""
    malformed = _unrecoverable("an entry of the journal is malformed")
    if not isinstance(entry, dict) or set(entry) != {"destination", "size", "earlier", "after_sha256"}:
        raise malformed
    path, size, encoded, after = entry["destination"], entry["size"], entry["earlier"], entry["after_sha256"]
    if not (isinstance(path, str) and _is_plain_path(path)):
        raise malformed
    if not (after is None or (isinstance(after, str) and _SHA256_HEX.fullmatch(after) is not None)):
        raise malformed
    return Journalled(path, resolved=True, earlier=_earlier_copy(size, encoded), after_sha256=after)


def _earlier_copy(size: Any, encoded: Any) -> bytes | None:
    """The earlier bytes of a `/2` entry, from their base64 `encoded`, checked against their recorded `size`."""
    if size is None and encoded is None:
        return None
    if not (_is_size(size) and isinstance(encoded, str)):
        raise _unrecoverable("an entry of the journal is malformed")
    try:
        data = base64.b64decode(encoded, validate=True)
    except ValueError:  # binascii.Error, and the ValueError of text that isn't ASCII
        raise _unrecoverable("an entry of the journal is malformed") from None
    if len(data) != size:
        raise _unrecoverable(_LENGTH_DIFFERS)
    return data


def _is_size(size: Any) -> bool:
    return isinstance(size, int) and not isinstance(size, bool) and size >= 0


def _read_journal_1(journal: Path) -> list[Journalled]:
    """A `/1` journal, of the previous release: `manifest.json` lists each target with the size of its earlier
    bytes, and `<n>` holds the earlier bytes of the n-th entry, each checked against its recorded size."""
    try:
        manifest: bytes | None = read_regular(journal / _MANIFEST_NAME, MAX_JOURNAL_BYTES)
    except FileNotFoundError:
        manifest = None
    except FileOverCapError:
        raise _unrecoverable("the journal is past its fixed read cap") from None
    listed = [_entry_1(entry) for entry in _journal_listing(manifest, _JOURNAL_FORMAT_1)]
    if sum(size for _, _, size in listed if size is not None) > MAX_JOURNAL_BYTES:  # each size is at least 0
        raise _unrecoverable("the journal is past its fixed read cap")
    entries = [
        Journalled(path, resolved=resolved, earlier=_entry_bytes(journal, index, size))
        for index, (path, resolved, size) in enumerate(listed)
    ]
    _refuse_duplicates(entries)
    return entries


def _entry_1(entry: Any) -> ManifestEntry:
    """A `/1` manifest entry: its path, under `destination` (resolved) or `path` (a record path, as an early build
    wrote), with its earlier bytes' size and sha256, both null for a target that was absent. The sha256 isn't
    checked: the size is."""
    keys = set(entry) if isinstance(entry, dict) else set()
    named = keys - {"size", "sha256"}
    if len(keys) != len(named) + 2 or named not in ({"destination"}, {"path"}):
        raise _unrecoverable("an entry of the journal's manifest is malformed")
    [key] = named
    path, size = entry[key], entry["size"]
    if not (isinstance(path, str) and _is_plain_path(path)) or not (size is None or _is_size(size)):
        raise _unrecoverable("an entry of the journal's manifest is malformed")
    return path, key == "destination", size


def _entry_bytes(journal: Path, index: int, size: int | None) -> bytes | None:
    """The earlier bytes of `/1` entry `index`, read within its recorded `size`; a copy of another length refuses."""
    if size is None:
        return None
    try:
        data = read_regular(journal / str(index), size)
    except (FileNotFoundError, FileOverCapError):
        raise _unrecoverable(_LENGTH_DIFFERS) from None
    if len(data) != size:
        raise _unrecoverable(_LENGTH_DIFFERS)
    return data
