# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The file formats of the record: the text read bound and contract-shaped CSV. Decision files use TOML front matter
between +++ lines, which `project.load` reads (design-v8.7 sections 1 and 5); the YAML reader moved to the dev
tooling's `strict_yaml` (M5.7g)."""

from __future__ import annotations

import csv
import io
import re
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from itertools import combinations
from typing import Any


class FormatError(ValueError):
    """Text that is not valid in its record format. `line` (1-based) and `column` (1-based) say where, when the
    reader knows; the message never quotes the text at that place."""

    def __init__(self, message: str, *, line: int | None = None, column: int | None = None) -> None:
        super().__init__(message)
        self.line = line
        self.column = column


MAX_TEXT_BYTES = 4 * 1024 * 1024
"""The most bytes of a record text file that is read or parsed (FR-041; ADR-0026)."""
MAX_CSV_ROWS = 100_000
"""The most data rows in one CSV file; a blank line is no row."""


class TooLarge(FormatError):
    """Text past a fixed bound: `bound` is `max_rows`, the CSV row bound. The message is fixed and quotes nothing
    from the text."""

    def __init__(self, bound: str) -> None:
        super().__init__(f"is past its {bound} bound")
        self.bound = bound


# --- CSV ---------------------------------------------------------------------------------------------------

_INTEGER = re.compile(r"[+-]?[0-9]+")
_NUMBER = re.compile(r"[+-]?([0-9]+\.?[0-9]*|\.[0-9]+)([eE][+-]?[0-9]+)?")


@dataclass(frozen=True)
class Column:
    """How one CSV column's cells read, derived from its property schema in the row contract."""

    name: str
    nullable: bool
    numeric: str | None  # "integer", "number" or None for text

    def read(self, cell: str) -> Any:
        if cell == "":
            return None if self.nullable else cell
        if self.numeric is None:
            return cell
        if _INTEGER.fullmatch(cell):
            return int(cell)
        if self.numeric == "number" and _NUMBER.fullmatch(cell):
            return float(cell)
        return cell

    def write(self, value: Any) -> str:
        if value is None:
            return ""
        if self.numeric == "integer" and isinstance(value, float) and value.is_integer():
            return str(int(value))  # JSON Schema counts 1.0 as an integer; the reader wants 1
        return str(value)


def _types(property_schema: dict[str, Any]) -> set[Any]:
    declared = property_schema.get("type", [])
    types = set(declared if isinstance(declared, list) else [declared])
    if None in property_schema.get("enum", []):
        types.add("null")
    for branch in property_schema.get("anyOf", []):
        types |= _types(branch)
    return types


def columns(row_schema: dict[str, Any]) -> tuple[Column, ...]:
    out = []
    for name, property_schema in row_schema["properties"].items():
        types = _types(property_schema)
        numeric = "integer" if "integer" in types else "number" if "number" in types else None
        out.append(Column(name=name, nullable="null" in types, numeric=numeric))
    return tuple(out)


@dataclass(frozen=True)
class _Layout:
    """Which columns a file of one row contract states. The required columns are always there. The grouped
    columns are there all together or not at all. Each loose column, a nullable optional column that no
    `dependentRequired` rule ties to another, may be there or not on its own, and a row that omits it writes a
    blank cell."""

    every: tuple[str, ...]
    required: frozenset[str]
    grouped: frozenset[str]
    loose: tuple[str, ...]

    def header(self, stated: set[str]) -> tuple[str, ...]:
        """The columns, in property order, of a file whose rows state the names in `stated`."""
        group = bool(stated & self.grouped)
        return tuple(
            name
            for name in self.every
            if name in self.required
            or (group and name in self.grouped)
            or (name in self.loose and name in stated)
        )


def _layout(row_schema: dict[str, Any]) -> _Layout:
    every = tuple(row_schema["properties"])
    required = frozenset(row_schema.get("required", []))
    tied = set(row_schema.get("dependentRequired", {}))
    for names in row_schema.get("dependentRequired", {}).values():
        tied.update(names)
    loose = tuple(
        column.name
        for column in columns(row_schema)
        if column.nullable and column.name not in required and column.name not in tied
    )
    grouped = frozenset(every) - required - set(loose)
    return _Layout(every=every, required=required, grouped=grouped, loose=loose)


def accepted_headers(row_schema: dict[str, Any]) -> tuple[tuple[str, ...], ...]:
    """The column lists a file may have, each in property order: the required columns, with or without the
    grouped columns, and with any of the loose columns (see `_Layout`)."""
    layout = _layout(row_schema)
    groups = [set(), set(layout.grouped)] if layout.grouped else [set()]
    subsets = [
        set(chosen) for size in range(len(layout.loose) + 1) for chosen in combinations(layout.loose, size)
    ]
    return tuple(layout.header(group | subset) for group in groups for subset in subsets)


def _csv_records(stream: io.StringIO) -> Iterator[tuple[int, list[str]]]:
    """Each CSV record of `stream` with the line it starts on, read as it is asked for; a quoted cell can span
    lines. Between two records, `stream` stands just after the record last given."""
    reader = csv.reader(stream, strict=True)
    try:
        while True:
            start = reader.line_num + 1
            cells = next(reader, None)
            if cells is None:
                return
            yield start, cells
    except csv.Error as error:
        raise FormatError(f"line {reader.line_num}: {error}", line=max(reader.line_num, 1)) from error


def _data_records(records: Iterator[tuple[int, list[str]]]) -> list[tuple[int, list[str]]]:
    """The data rows of `records`, each with its line; a blank line is no row. TooLarge("max_rows") as soon as
    one more than MAX_CSV_ROWS is met, before any row object is built."""
    data = []
    for line, cells in records:
        if cells:
            if len(data) >= MAX_CSV_ROWS:
                raise TooLarge("max_rows")
            data.append((line, cells))
    return data


@dataclass(frozen=True)
class KeyedRow:
    """One data row of a CSV file read by header name."""

    line: int  # the line the row starts on
    width: int  # how many fields the row has
    cells: dict[str, Any]  # each known column the header names once and the row has a field for


@dataclass(frozen=True)
class KeyedCsv:
    """A CSV file read by header name. A fault in the header leaves every row readable."""

    header: tuple[str, ...]
    missing: tuple[str, ...]  # the required columns the header lacks
    unknown: tuple[str, ...]  # the header names that are no known column, each once
    duplicated: tuple[
        str, ...
    ]  # the known columns the header names more than once; their cells are ambiguous
    rows: tuple[KeyedRow, ...]


def parse_csv_by_header(text: str, row_schema: dict[str, Any], known: tuple[str, ...]) -> KeyedCsv:
    """The rows of `text` keyed by header name, in any column order, after a UTF-8 byte-order mark if there is
    one. `known` names the columns a row may have; the required ones are `row_schema`'s `required`. A blank line
    is no row."""
    stream = io.StringIO(text.removeprefix("\ufeff"), newline="")
    records = _csv_records(stream)
    first = next(records, None)
    header = tuple(first[1]) if first is not None else ()
    data = _data_records(records)
    counts = Counter(header)
    positions = {name: index for index, name in enumerate(header) if name in known and counts[name] == 1}
    by_name = {column.name: column for column in columns(row_schema)}
    return KeyedCsv(
        header=header,
        missing=tuple(name for name in row_schema.get("required", []) if name not in counts),
        unknown=tuple(name for name in counts if name not in known),
        duplicated=tuple(name for name in counts if name in known and counts[name] > 1),
        rows=tuple(_keyed_row(line, cells, positions, by_name) for line, cells in data),
    )


def _keyed_row(
    line: int, cells: list[str], positions: dict[str, int], by_name: dict[str, Column]
) -> KeyedRow:
    read = {}
    for name, position in positions.items():
        if position < len(cells):
            try:
                read[name] = by_name[name].read(cells[position])
            except ValueError as error:  # such as an integer past Python's digit limit
                raise FormatError(f"line {line}, column {name}: {str(error)[:200]}", line=line) from error
    return KeyedRow(line=line, width=len(cells), cells=read)


def parse_csv(text: str, row_schema: dict[str, Any]) -> list[dict[str, Any]]:
    """The rows of `text`, whose header is one of the schema's accepted headers."""
    stream = io.StringIO(text, newline="")
    records = _csv_records(stream)
    first = next(records, None)
    header = tuple(first[1]) if first is not None else ()
    data = _data_records(records)
    headers = accepted_headers(row_schema)
    if header not in headers:
        expected = " or ".join(",".join(columns_) for columns_ in headers)
        raise FormatError(
            f"expected CSV columns in order: {expected}", line=first[0] if first is not None else None
        )
    by_name = {column.name: column for column in columns(row_schema)}
    parsed = []
    for number, cells in data:
        if len(cells) != len(header):
            raise FormatError(f"line {number}: {len(cells)} cells, expected {len(header)}", line=number)
        parsed.append(_csv_row(number, header, cells, by_name))
    return parsed


def _csv_row(
    number: int, header: tuple[str, ...], cells: list[str], by_name: dict[str, Column]
) -> dict[str, Any]:
    row = {}
    for name, cell in zip(header, cells, strict=True):
        try:
            row[name] = by_name[name].read(cell)
        except ValueError as error:  # such as an integer past Python's digit limit
            raise FormatError(f"line {number}, column {name}: {str(error)[:200]}", line=number) from error
    return row


# --- rewriting -------------------------------------------------------------------------------------------


def same(left: Any, right: Any) -> bool:
    """Whether two parsed documents state the same JSON: 2 and 2.0 are one number, true and 1 are not."""
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(same(left[key], right[key]) for key in left)
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(same(a, b) for a, b in zip(left, right, strict=True))
    numbers = all(isinstance(value, int | float) and not isinstance(value, bool) for value in (left, right))
    return (numbers or type(left) is type(right)) and left == right


def ordered_like(new: Any, old: Any) -> Any:
    """`new` laid out as `old` was: each mapping's keys in `old`'s order, keys `old` lacks after them in
    `new`'s order, and a value `old` states the same way kept as `old` wrote it (2, not 2.0)."""
    if isinstance(new, dict) and isinstance(old, dict):
        keys = [key for key in old if key in new] + [key for key in new if key not in old]
        return {key: ordered_like(new[key], old.get(key)) for key in keys}
    if isinstance(new, list) and isinstance(old, list):
        olds = [*old, *[None] * (len(new) - len(old))]
        return [ordered_like(item, previous) for item, previous in zip(new, olds, strict=False)]
    return old if not isinstance(new, dict | list) and same(new, old) else new
