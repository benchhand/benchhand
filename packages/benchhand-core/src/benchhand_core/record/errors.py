# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Typed record errors. Each names the project-relative file and turns into findings with stable codes."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import NamedTuple

from benchhand_contracts import ContractViolation, UnknownSchemaError, schema_at
from benchhand_contracts.quantity import unit_entry

from benchhand_core.record.contracts import shown_location
from benchhand_core.record.finding import Finding, Severity, error
from benchhand_core.record.formats import FormatError

RECORD_VERSION = 3
SOURCE_VERSIONS = (1, 2)  # the prototype's record_version 2, and PR #319's record version 1 (the same format)
MESSAGE_LIMIT = 300


class RecordError(Exception):
    """A record document that cannot be read or written as its contract requires."""

    code = "record.error"

    def __init__(self, path: str, message: str, *, code: str | None = None) -> None:
        super().__init__(f"{path}: {message}")
        self.path = path
        self.message = message
        if code is not None:
            self.code = code

    def findings(self) -> list[Finding]:
        return [error(self.code, self.path, self.message)]


class RecordMissingError(RecordError):
    code = "record.missing"

    def __init__(self, path: str, message: str = "required record file is missing") -> None:
        super().__init__(path, message)


class RecordReadError(RecordError):
    """A file that is not readable as its format: YAML, CSV columns, decision front matter or file name. `line`
    and `column` (both 1-based) say where, when the reader knows; the finding carries them beside the path."""

    code = "record.unreadable"

    def __init__(
        self,
        path: str,
        message: str,
        *,
        code: str | None = None,
        line: int | None = None,
        column: int | None = None,
    ) -> None:
        super().__init__(path, message, code=code)
        self.line = line
        self.column = column

    @classmethod
    def from_format(cls, path: str, failure: FormatError) -> RecordReadError:
        """The read error of `failure`, at the line and column it names."""
        return cls(path, str(failure), line=failure.line, column=failure.column)

    def findings(self) -> list[Finding]:
        return [error(self.code, self.path, self.message, line=self.line, column=self.column)]


class RecordTransactionError(RecordError):
    """The record transaction state stops a read or a write (spec 005, FR-081): a transaction that is open or was
    interrupted (`record.transaction_open`), a record that changed twice during a read (`record.read_inconsistent`),
    a journal that can't be restored (`record.transaction_unrecoverable`), a journal whose targets were edited since
    it was interrupted (`record.recovery_conflict`), a save whose commit sync failed
    (`record.commit_unconfirmed`), or a save whose journal would pass its fixed cap
    (`record.transaction_too_large`). A read that meets one reports it alone
    and no validity. `cause`, when given, is the located error behind it, such as a refused restore target; its
    findings follow this one's."""

    def __init__(self, path: str, message: str, *, code: str, cause: RecordError | None = None) -> None:
        super().__init__(path, message, code=code)
        self.cause = cause

    def findings(self) -> list[Finding]:
        return [*super().findings(), *(self.cause.findings() if self.cause is not None else [])]


@dataclass(frozen=True)
class WorkLimit:
    """One of FR-041's work bounds: its registry entry (research R16), its value and what it counts, as its
    finding words it."""

    name: str
    value: int
    counted: str


class RecordTooLargeError(RecordError):
    """A document or folder past a work bound of FR-041, refused before the work past it. Its one finding names
    the path and the limit, and quotes nothing from the file."""

    code = "record.too_large"

    def __init__(self, path: str, limit: WorkLimit) -> None:
        super().__init__(path, f"{path} is past the limit of {limit.value:,} {limit.counted} ({limit.name})")
        self.limit = limit

    def findings(self) -> list[Finding]:
        return [error(self.code, self.path, self.message, subject=self.limit.name)]


class RecordWorkLimitError(RecordTooLargeError):
    """A work bound of spec 005 (FR-083) that a document exhausted: the same refusal as `RecordTooLargeError`, under
    the code `record.work_limit`, for the documents the profile check and the annotation rules bound."""

    code = "record.work_limit"

    @classmethod
    def of(cls, refusal: RecordTooLargeError) -> RecordWorkLimitError:
        """`refusal` as the work-limit refusal of the same path and bound."""
        return cls(refusal.path, refusal.limit)


class RecordVersionError(RecordError):
    code = "record.version_unsupported"

    def __init__(self, path: str, found: object) -> None:
        try:
            shown = "missing" if found is None else repr(found)[:40]
        except ValueError:  # an integer past Python's digit limit can't be written out
            shown = "a number too long to show"
        super().__init__(
            path,
            f"record_version {shown} is not supported; this release reads record_version {RECORD_VERSION}",
        )
        self.found = found

    def findings(self) -> list[Finding]:
        action = "Use the benchhand release that wrote this record; nothing was changed."
        return [
            Finding(
                code=self.code,
                severity=Severity.error,
                path=self.path,
                pointer="/record_version",
                message=self.message,
                action=action,
            )
        ]


class RecordMigratedGateError(RecordError):
    """A save that adds, changes or removes a decision's `migrated_gate` trace (spec 012, FR-053): only
    `record migrate` writes it. The finding is at the trace's pointer, with one next action; it names no value
    of the trace."""

    code = "decision.migrated_gate"

    def __init__(self, path: str, *, unreadable: bool = False) -> None:
        super().__init__(
            path, "only record migrate writes a migrated_gate trace, so a save leaves it as the file has it"
        )
        self.unreadable = unreadable

    def findings(self) -> list[Finding]:
        action = (
            "Repair or restore the decision file so its front matter reads as a mapping, then save again;"
            " nothing was written."
            if self.unreadable
            else "Save the decision with the migrated_gate trace the file already has; nothing was written."
        )
        return [
            Finding(
                code=self.code,
                severity=Severity.error,
                path=self.path,
                pointer="/migrated_gate",
                message=self.message,
                action=action,
            )
        ]


class RecordSchemaError(RecordError):
    """A document that breaks its contract; each violation carries its document pointer and the location of
    the failing keyword in the contracts. A violation of a unit rule has its own code (`unit_findings`)."""

    code = "record.schema"

    def __init__(self, path: str, violations: list[ContractViolation]) -> None:
        first = _classified(violations)[0]
        shown = (
            first.message if first.code != self.code else f"{first.violation.pointer or '/'}: {first.message}"
        )
        super().__init__(path, shown)
        self.violations = violations

    def findings(self) -> list[Finding]:
        return [
            error(each.code, self.path, each.message, pointer=each.violation.pointer)
            for each in _classified(self.violations)
        ]


UNIT_UNKNOWN = "record.unit_unknown"
UNIT_DIMENSION_MISMATCH = "record.unit_dimension_mismatch"
_QUANTITY_UNITS_ENUM = "https://benchhand.dev/contracts/common/quantity.schema.json#/$defs/units/enum"


class _Classified(NamedTuple):
    """A violation with the code and message of the finding it gives."""

    violation: ContractViolation
    code: str
    message: str


def _classified(violations: list[ContractViolation]) -> list[_Classified]:
    """The finding each violation gives, in order (spec 005, research R5). A unit rule's violation gives
    `record.unit_unknown` or `record.unit_dimension_mismatch` in place of `record.schema`. One quantity gives one
    unit finding: a units `enum` that rejects a unit below a field whose `x-dimension` already rejected it adds
    none, and nor does a second at the same pointer."""
    units = [_unit_finding(violation) for violation in violations]
    fields = [
        unit.violation.pointer
        for unit in units
        if unit and unit.violation.schema_path.endswith("/x-dimension")
    ]
    found: list[_Classified] = []
    seen: set[str] = set()
    for violation, unit in zip(violations, units, strict=True):
        if unit is None:
            found.append(_Classified(violation, RecordSchemaError.code, described(violation)))
        elif violation.pointer not in seen and not any(
            violation.pointer.startswith(f"{field}/") for field in fields
        ):
            seen.add(violation.pointer)
            found.append(unit)
    return found


def _unit_finding(violation: ContractViolation) -> _Classified | None:
    """The finding of a violation of a unit rule, or None for any other violation. The message names the
    pointer, the unit and the expected dimensions, and only a listed unit or a capped scalar."""
    at = violation.pointer or "/"
    keyword = violation.schema_path.rsplit("/", 1)[-1]
    if keyword == "x-dimension":
        return _Classified(violation, UNIT_DIMENSION_MISMATCH, f"{at}: {violation.message}")
    if keyword != "enum" or not violation.pointer.endswith("/units"):
        return None
    unit = _quoted_text(violation.quote)
    entry = unit_entry(unit) if unit is not None else None
    if violation.schema_path == _QUANTITY_UNITS_ENUM or entry is None:
        message = f"{at}: the unit {violation.quote or 'given'} is not on the unit list"
        return _Classified(violation, UNIT_UNKNOWN, message)
    message = (
        f"{at}: unit {unit!r} is a {entry.dimension} unit, and the field takes {_dimensions_of(violation)}"
    )
    return _Classified(violation, UNIT_DIMENSION_MISMATCH, message)


def _quoted_text(quote: str | None) -> str | None:
    """The string that `quote`, a violation's JSON text of a scalar, holds; None for any other scalar or a cut one."""
    try:
        text = json.loads(quote) if quote is not None else None
    except ValueError:
        return None
    return text if isinstance(text, str) else None


def _dimensions_of(violation: ContractViolation) -> str:
    """The dimensions of the units that the field-level `enum` of `violation` lists, in the order the list gives them."""
    try:
        listed = schema_at(violation.schema_path)
    except UnknownSchemaError:
        return "other units"
    found: list[str] = []
    for unit in listed if isinstance(listed, list) else ():
        entry = unit_entry(unit) if isinstance(unit, str) else None
        if entry is not None and entry.dimension not in found:
            found.append(entry.dimension)
    return " or ".join(found) or "other units"


class RecordColumnError(RecordError):
    """A CSV header that lacks a required column, or names a column that is not known or names one twice. Its
    finding is on the header, line 1, and has no pointer."""

    code = "record.csv_columns"

    def __init__(self, path: str, column: str, message: str) -> None:
        super().__init__(path, message)
        self.column = column

    def findings(self) -> list[Finding]:
        return [error(self.code, self.path, self.message, line=1, subject=self.column)]


class RecordRowWidthError(RecordError):
    """A CSV data row with fewer or more fields than the header; `index` counts data rows from 0."""

    code = "record.csv_row_width"

    def __init__(self, path: str, index: int, line: int, width: int, expected: int) -> None:
        super().__init__(path, f"row {index} (line {line}) has {width} fields; the header has {expected}")
        self.index = index
        self.line = line

    def findings(self) -> list[Finding]:
        at = f"/{self.index}"
        return [
            error(self.code, self.path, self.message, pointer=at, line=self.line, subject=str(self.index))
        ]


# The keywords whose jsonschema message names only what the schema asks for: `'x' is a required property` and
# `'b' is a dependency of 'a'`. Every other keyword's message can quote a whole object or array from the instance
# (`{…} is not of type 'string'`), so it is replaced by a fixed text and the violation's capped scalar quote
# (spec 005, FR-082). A violation without a schema location carries one of benchhand_contracts' own fixed
# messages, such as the NaN refusal.
_SCHEMA_ONLY_KEYWORDS = frozenset({"required", "dependentRequired"})
_UNDECLARED_KEYWORDS = frozenset({"additionalProperties", "unevaluatedProperties"})


def described(violation: ContractViolation, *, quoted: bool = True) -> str:
    """`violation` as text, followed by the failing rule's location in the contracts: the rule, and the rejected
    value when it is a scalar, cut to the quote bound (`ContractViolation.quote`). ``quoted`` False leaves the value
    out, for a finding that names only the field and its rule. A refusal or finding that leaves the process uses
    this, never `violation.message`."""
    keyword = violation.schema_path.rsplit("/", 1)[-1]
    if not violation.schema_path or keyword in _SCHEMA_ONLY_KEYWORDS:
        message = violation.message
    elif keyword in _UNDECLARED_KEYWORDS:
        message = "the object holds a property its contract doesn't declare"
        if violation.unexpected:
            message = f"{message}: {', '.join(violation.unexpected)}"
    else:
        message = "the value doesn't match the field's rule"
    if quoted and violation.quote is not None:
        message = f"{message}: {violation.quote}"
    if len(message) > MESSAGE_LIMIT:
        message = message[: MESSAGE_LIMIT - 1] + "…"
    where = f" ({shown_location(violation.schema_path)})" if violation.schema_path else ""
    return f"{message}{where}"
