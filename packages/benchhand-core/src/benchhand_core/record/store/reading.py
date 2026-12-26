# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Reading the record: each document read against its contract, leniently or strictly."""

from __future__ import annotations

import os
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from benchhand_contracts import ContractViolation
from benchhand_contracts.base import ContractModel

from benchhand_core.record import contracts, documents
from benchhand_core.record.documents import DocumentSpec
from benchhand_core.record.errors import (
    RecordColumnError,
    RecordError,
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
from benchhand_core.record.formats import (
    FormatError,
    KeyedCsv,
    KeyedRow,
    TooLarge,
    parse_csv,
    parse_csv_by_header,
    parse_yaml,
    split_front_matter,
)
from benchhand_core.record.ignore import is_junk
from benchhand_core.record.model import (
    MANUFACTURING_DOCUMENTS,
    AnnotationEdits,
    Assembly,
    BomRow,
    Decision,
    Guideline,
    Interfaces,
    Part,
    Policy,
    Product,
    Record,
    Requirements,
    Trials,
    VerificationRow,
)
from benchhand_core.record.store.bounds import MAX_DOCUMENT_BYTES, _bound_limit, read_bounded
from benchhand_core.record.store.effects import _path_refused, _read_failure
from benchhand_core.record.store.validation import _decision_front, _model, check_document
from benchhand_core.record.store.view import settled_transaction_state, transaction_state
from benchhand_core.record.store.vocabulary import (
    DECISION_FILE,
    DECISION_ID,
    READ_INCONSISTENT,
    READ_PASSES,
    TXN_GENERATION,
)
from benchhand_core.storage.inside import PathOutsideRootError, inside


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


def _part_files(directory: Path, names: list[str]) -> list[str]:
    """The part folders `names` of `directory` that hold a part.yaml, by no read of a part: the one set a pass
    counts and reads. A folder whose part.yaml can't be probed is kept, so its read gives its named finding."""
    return [name for name in names if _may_hold_part(directory / name / "part.yaml")]


def _may_hold_part(path: Path) -> bool:
    """Whether `path` is present, or can't be probed; False only when it is plainly absent."""
    try:
        os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return False
    except OSError:
        return True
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
        if not (self.root / self.at(documents.PARTS_DIR)).is_dir():
            self.read.errors.append(RecordMissingError(documents.PARTS_DIR, "parts directory is missing"))
            return
        listed = self._part_listing()
        if listed is None:
            return
        directory, names = listed
        limit = self.part_files
        names = _part_files(directory, names)  # one snapshot, counted and read, per pass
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
        """The part record in the part folder `name`; None when its part.yaml doesn't read. A
        part.yaml past its byte, depth or alias bound puts `name` in `refused_parts`. A listed part.yaml is required:
        one that is gone or a link whose target is missing gives `record.missing` at its path, never a skipped part."""
        spec = documents.part(name)
        try:
            text = read_text(self.root, spec.path, self.at(spec.path))
            return document_from_text(spec, text)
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
