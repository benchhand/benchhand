# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""verification.csv evidence cells: each filled-in cell names a current file the record holds (FR-010 to FR-013,
IR-063).

Every filled-in cell is checked, whatever the row's result, and its first fault is its one finding (FR-026):

1. its form: a trailing colon, a final `.` part or a trailing `/`, or only a template placeholder;
2. where it lies, by the location rule the evidence assessment shares (`evidence.paths.project_location`), with
   no `..` or empty part. An absolute path is judged by where it lies, as the prototype does: it lies inside
   only when it begins with the resolved project folder as written, and is judged as the project path it names;
3. that the file is read as a regular file, through the fixed text cap (`read_regular`), below the project folder
   (`inside`): a path that resolves outside it, as a link out does, is outside; a link that resolves inside is
   followed;
4. that the file exists; a file that cannot be opened is a finding of its own. A cell under hw/ is not opened
   without `legacy_record`, the record-migration flag the edge decided (spec 003, FR-002): it does not exist.

A `pass` row needs a filled-in cell. Validate calls no git: whether git tracks the file stays the assessment's
judgement alone. A file past the text cap exists and is regular, so it is not this rule's finding."""

from __future__ import annotations

import os
import re
from enum import Enum
from pathlib import Path

from benchhand_contracts.models.record.verification_row_schema import Result

from benchhand_core.record import documents
from benchhand_core.record.evidence.paths import project_location
from benchhand_core.record.finding import Finding, error, info, pointer
from benchhand_core.record.formats import MAX_TEXT_BYTES
from benchhand_core.record.limits import ENTRIES
from benchhand_core.record.rules import run_limits
from benchhand_core.record.store import MatrixRow, VerificationMatrix
from benchhand_core.storage.inside import (
    FileOverCapError,
    NotRegularFileError,
    PathOutsideRootError,
    inside,
    read_regular,
)

VERIFICATION = documents.VERIFICATION.path
EVIDENCE = "evidence"
RESULT = "result"
CHECK = "verification evidence"
PLACEHOLDERS = frozenset({"tbd", "todo", "n/a", "none", "-"})  # matched case-insensitively after stripping
QUOTE_MAX_CHARS = ENTRIES["record.quote_max_chars"].default
"""The most characters of a quote a finding shows: the default of the registry's entry ``record.quote_max_chars``."""
_PLAIN_PATH = re.compile(r"[A-Za-z0-9_.+-]+(?:/[A-Za-z0-9_.+-]+)*")
_NOT_PLAIN = "is not a plain path: name the file with no .. or empty part"


class _Found(Enum):
    REGULAR = "is a regular file"
    MISSING = "does not exist"
    OUTSIDE = "resolves outside the project: cite a file inside it"
    SCRATCH = "resolves to scratch space, not the record: cite the record's own file"
    NOT_REGULAR = "is not a regular file"
    UNCHECKED = "cannot be checked: the file cannot be opened"


def _probe(root: Path, rel: str) -> _Found:
    """What the project path `rel` names: read through `read_regular`, below the project folder `root`. The
    location rule applies to the resolved target too, so an in-project link can't lead into scratch (FR-013)."""
    try:
        target = inside(root, rel)
        if project_location(root, rel, target).problem is not None:
            return _Found.SCRATCH
        read_regular(target, MAX_TEXT_BYTES)
    except FileOverCapError:
        return _Found.REGULAR
    except PathOutsideRootError:
        return _Found.OUTSIDE
    except (FileNotFoundError, NotADirectoryError):
        return _Found.MISSING
    except NotRegularFileError:
        return _Found.NOT_REGULAR
    except OSError:
        return _Found.UNCHECKED
    return _Found.REGULAR


def _named(row: MatrixRow, path: str | None) -> str:
    """How a finding names a cell: its row, and its path only when that is a plain project path within the quote
    bound, so no finding echoes an absolute, home or outside path, an escape or a long text (FR-040)."""
    where = f"row {row.index} (line {row.line})"
    bound = run_limits.quote_max_chars(QUOTE_MAX_CHARS)
    plain = path is not None and len(path) <= bound and _PLAIN_PATH.fullmatch(path) is not None
    if plain and path is not None and ".." not in path.split("/"):
        return f"{where}: evidence {path}"
    return f"{where}: the evidence path"


def _finding(code: str, row: MatrixRow, path: str | None, problem: str) -> Finding:
    message = f"{_named(row, path)} {problem}"
    return error(code, VERIFICATION, message, pointer=pointer(row.index, EVIDENCE))


def _form_fault(cell: str) -> tuple[str, str] | None:
    """The path a malformed cell names, and its fault."""
    if cell.casefold() in PLACEHOLDERS or (cell.startswith("<") and cell.endswith(">")):
        return cell, "is a placeholder, not a path"
    if cell.endswith(":"):
        return cell.rstrip(":"), "ends in a colon"
    if cell == "." or cell.endswith(("/", "/.")):
        return cell, "ends in a . part or a slash, not a file name"
    return None


def _placed(root: Path, cell: str) -> Path:
    """`cell` placed below the resolved project folder `root`, without reading the filesystem: a relative cell
    joined to it, and an absolute one taken as written. An absolute cell lies inside only when its parts as
    written, `..` left in place, begin with `root`'s; one with a `..` part is then refused like a relative one."""
    if not cell.startswith("/"):
        return Path(os.path.normpath(root / cell))
    written = Path(cell)  # pathlib drops `.` and repeated slashes but keeps `..`
    return Path(os.path.normpath(written)) if written.is_relative_to(root) else written


def _probed(found: _Found, row: MatrixRow, rel: str) -> Finding:
    """The finding on a cell whose file `_probe` found to be `found`, any but a regular file."""
    match found:
        case _Found.OUTSIDE | _Found.SCRATCH:
            return _finding("verification.evidence_location", row, rel, found.value)
        case _Found.NOT_REGULAR:
            return _finding("verification.evidence_not_regular", row, rel, found.value)
        case _Found.MISSING:
            return _finding("verification.evidence_missing", row, rel, found.value)
        case _:
            return _finding("verification.evidence_unreadable", row, rel, found.value)


def _cell(root: Path, row: MatrixRow, cell: str, legacy_record: bool) -> Finding | None:
    """The one finding on a filled-in cell, its first fault; None for a cell that names a current file."""
    form = _form_fault(cell)
    if form is not None:
        return _finding("verification.evidence_form", row, *form)
    location = project_location(root, cell, _placed(root, cell))
    if location.problem is not None or location.rel is None:
        return _finding("verification.evidence_location", row, location.rel, location.problem or "")
    parts = cell.removeprefix("/").split("/")
    if "\0" in cell or any(part in ("", "..") for part in parts):
        return _finding("verification.evidence_location", row, None, _NOT_PLAIN)
    legacy = location.rel.split("/")[0].casefold() == documents.LEGACY  # HW/ names hw/ on a case-blind disk
    found = _probe(root, location.rel) if legacy_record or not legacy else _Found.MISSING
    if found is _Found.REGULAR:
        return None
    return _probed(found, row, location.rel)


def _skipped(column: str, why: str) -> Finding:
    message = f"the {CHECK} check is skipped: the column {column} is {why}"
    return info("record.check_skipped", VERIFICATION, message, line=1, subject=column)


def check(root: Path, matrix: VerificationMatrix, *, legacy_record: bool = False) -> list[Finding]:
    """The evidence-cell findings on the matrix of the project at `root`. A row with the wrong number of fields,
    or whose evidence or result cell breaks the row contract, has its own finding and is not judged again. A
    column the header lacks or names twice is named as skipped when a row has a cell it would judge. A cell under
    hw/ is opened only with `legacy_record`."""
    if not matrix.rows:
        return []
    unusable = dict.fromkeys(matrix.missing, "missing") | dict.fromkeys(
        matrix.duplicated, "named more than once"
    )
    if EVIDENCE in unusable:
        return [_skipped(EVIDENCE, unusable[EVIDENCE])]
    return _rows(root.resolve(), matrix, unusable, legacy_record)


def _empty(row: MatrixRow) -> Finding:
    message = f"row {row.index} (line {row.line}) states pass with no evidence: name the file that shows it"
    return error("verification.evidence_empty", VERIFICATION, message, pointer=pointer(row.index, EVIDENCE))


def _rows(
    root: Path, matrix: VerificationMatrix, unusable: dict[str, str], legacy_record: bool
) -> list[Finding]:
    findings: list[Finding] = []
    unjudged = False
    for row in matrix.rows:
        cell = row.cells.get(EVIDENCE)
        if not isinstance(cell, str):
            continue
        text = cell.strip()
        if text:
            finding = _cell(root, row, text, legacy_record)
            findings.extend([finding] if finding is not None else [])
        elif RESULT in unusable:
            unjudged = True
        elif row.cells.get(RESULT) == Result.pass_:
            findings.append(_empty(row))
    if unjudged:
        findings.append(_skipped(RESULT, unusable[RESULT]))
    return findings
