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
from benchhand_contracts.schema_ids import contract_id

from benchhand_core.record.contracts import shown_location
from benchhand_core.record.finding import Finding, error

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
_QUANTITY_UNITS_ENUM = contract_id("common/quantity.schema.json#/$defs/units/enum")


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
