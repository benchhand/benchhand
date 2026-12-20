# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The file formats of the record: strict YAML, contract-shaped CSV and decision front matter."""

from __future__ import annotations

import copy
import csv
import io
import re
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from itertools import combinations
from typing import Any, NamedTuple

import yaml


class FormatError(ValueError):
    """Text that is not valid in its record format. `line` (1-based) and `column` (1-based) say where, when the
    reader knows; the message never quotes the text at that place."""

    def __init__(self, message: str, *, line: int | None = None, column: int | None = None) -> None:
        super().__init__(message)
        self.line = line
        self.column = column


MAX_TEXT_BYTES = 4 * 1024 * 1024
"""The most bytes of a record text file that is read or parsed (FR-041; ADR-0026)."""
MAX_YAML_DEPTH = 64
"""The most levels of nested mappings and sequences in one YAML document."""
MAX_YAML_ALIASES = 1000
"""The most alias uses in one YAML document, as its aliases expand it."""
MAX_CSV_ROWS = 100_000
"""The most data rows in one CSV file; a blank line is no row."""


class TooLarge(FormatError):
    """Text past a fixed bound: `bound` is `max_bytes`, `max_depth`, `max_aliases` or, for CSV, `max_rows`. The
    message is fixed and quotes nothing from the text."""

    def __init__(self, bound: str) -> None:
        super().__init__(f"is past its {bound} bound")
        self.bound = bound


class _StrictLoader(yaml.SafeLoader):
    """Safe YAML that keeps dates as text (the contracts state dates as strings) and refuses a key given twice
    or a key that is not a string. `line_offset` is the number of lines the text follows in its file, added to each
    reported line."""

    line_offset = 0


_StrictLoader.yaml_implicit_resolvers = {
    first: [(tag, regexp) for tag, regexp in resolvers if tag != "tag:yaml.org,2002:timestamp"]
    for first, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
}


def _key_problem(node: yaml.Node, reason: str, line_offset: int) -> FormatError:
    """A fixed reason at the key's line and column: the key and the text around it are never quoted, since
    a finding must not quote a rejected value (spec 005 FR-082)."""
    mark = node.start_mark
    line = mark.line + 1 + line_offset
    return FormatError(
        f"line {line}: {reason}, at column {mark.column + 1}",
        line=line,
        column=mark.column + 1,
    )


def _construct_mapping(loader: _StrictLoader, node: yaml.MappingNode) -> dict[str, Any]:
    loader.flatten_mapping(node)
    mapping: dict[str, Any] = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=True)
        if not isinstance(key, str):
            raise _key_problem(key_node, "a mapping key is not text", loader.line_offset)
        if key in mapping:
            raise _key_problem(key_node, "a mapping key is given twice", loader.line_offset)
        mapping[key] = loader.construct_object(value_node, deep=True)
    return mapping


_StrictLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_mapping)


class _Shape:
    """What the composed part of one collection holds so far: the height of its deepest child and its alias
    uses, each as the aliases expand it."""

    def __init__(self) -> None:
        self.height = 0
        self.aliases = 0


class _BoundedLoader(_StrictLoader):
    """The strict loader, refusing a document past its depth or alias bound while the document is composed, so
    nothing past the bound is parsed and no value is built. The depth and the aliases count the document as its
    aliases expand it: an alias counts once plus the aliases of the node it names, and adds that node's depth
    where it stands. So an alias bomb is past `MAX_YAML_ALIASES` long before it expands, and an alias inside
    the node it names, the document's root included, is past any depth."""

    def __init__(self, text: str, alias_occurrences: bool = False) -> None:
        super().__init__(text)
        self.alias_occurrences = alias_occurrences
        self.alias_uses = 0
        self.anchor_starts: list[int] = []  # where each anchor (&name) starts, as the document composes
        self.open: list[_Shape] = []  # each collection being composed, outermost first
        self.composed: dict[int, tuple[int, int]] = {}  # id of each composed collection: its height, aliases

    def compose_node(self, parent: yaml.Node | None, index: Any) -> yaml.Node | None:
        if self.check_event(yaml.AliasEvent):
            alias = self.peek_event()
            self._count_alias(alias.anchor)
            node = super().compose_node(parent, index)
            if not self.alias_occurrences or node is None:
                return node
            occurrence = copy.copy(node)  # an editor that maps values to marks needs the alias's own place
            occurrence.start_mark, occurrence.end_mark = alias.start_mark, alias.end_mark
            return occurrence
        event = self.peek_event()
        if getattr(event, "anchor", None) is not None:
            self.anchor_starts.append(event.start_mark.index)
        if not self.check_event(yaml.SequenceStartEvent, yaml.MappingStartEvent):
            return super().compose_node(parent, index)
        if len(self.open) >= MAX_YAML_DEPTH:
            raise TooLarge("max_depth")
        shape = _Shape()
        self.open.append(shape)
        node = super().compose_node(parent, index)
        self.open.pop()
        self.composed[id(node)] = (shape.height + 1, shape.aliases)
        self._attach(shape.height + 1, shape.aliases)
        return node

    def _count_alias(self, anchor: str | None) -> None:
        """Count one alias as its node expands it. An alias to a collection still being composed holds itself."""
        target = self.anchors.get(anchor) if anchor is not None else None
        if target is None:
            return  # the composer refuses an undefined alias
        height, aliases = (
            (0, 0) if isinstance(target, yaml.ScalarNode) else self.composed.get(id(target), (-1, 0))
        )
        if height < 0 or len(self.open) + height > MAX_YAML_DEPTH:
            raise TooLarge("max_depth")
        self.alias_uses += 1 + aliases
        if self.alias_uses > MAX_YAML_ALIASES:
            raise TooLarge("max_aliases")
        self._attach(height, 1 + aliases)

    def _attach(self, height: int, aliases: int) -> None:
        """Add a composed child to the collection that holds it."""
        if self.open:
            holder = self.open[-1]
            holder.height = max(holder.height, height)
            holder.aliases += aliases


def line_column(text: str, offset: int) -> tuple[int, int]:
    """The 1-based line and column of character `offset` in `text`, counting line breaks as the YAML reader does."""
    line, start = 1, 0
    for index, char in enumerate(text[:offset]):
        if char in "\n\x85\u2028\u2029" or (char == "\r" and text[index + 1 : index + 2] != "\n"):
            line, start = line + 1, index + 1
    return line, offset - start + 1


def _not_yaml(error: BaseException, text: str, line_offset: int = 0) -> FormatError:
    """A fixed reason with the parser's line and column; the parser's own text quotes the file's line. A reader
    error has a character offset in place of a mark."""
    if isinstance(error, yaml.MarkedYAMLError) and error.problem_mark is not None:
        line, column = error.problem_mark.line + 1, error.problem_mark.column + 1
    elif isinstance(error, yaml.reader.ReaderError) and isinstance(error.position, int):
        line, column = line_column(text, error.position)
    else:
        return FormatError("is not valid YAML")
    line += line_offset
    return FormatError(f"line {line}: is not valid YAML, at column {column}", line=line, column=column)


def _bounded_loader(text: str, alias_occurrences: bool = False, line_offset: int = 0) -> _BoundedLoader:
    """The loader of `text`, after its byte bound: TooLarge("max_bytes") before the parse."""
    if len(text.encode("utf-8", "surrogatepass")) > MAX_TEXT_BYTES:
        raise TooLarge("max_bytes")
    try:
        # The loader reads the stream as it is built, so a forbidden character fails here already.
        loader = _BoundedLoader(text, alias_occurrences)
    except yaml.YAMLError as error:
        raise _not_yaml(error, text, line_offset) from error
    loader.line_offset = line_offset
    return loader


def parse_yaml(text: str, *, line_offset: int = 0) -> Any:
    """The one document of `text`, the one bounded loader of every YAML parse of project input. TooLarge for a
    text past the fixed bounds: its bytes before the parse, its depth and aliases while it is composed, before
    any value is built. `line_offset` is the number of lines `text` follows in its file; it is added to the
    reported lines and leaves the text as it is."""
    loader = _bounded_loader(text, line_offset=line_offset)
    try:
        return loader.get_single_data()
    except FormatError:
        raise
    except (yaml.YAMLError, ValueError, TypeError, RecursionError) as error:
        raise _not_yaml(error, text, line_offset) from error
    finally:
        loader.dispose()


class ComposedYaml(NamedTuple):
    """A composed document: its root, and where each anchor (&name) starts in the text, in order."""

    root: yaml.Node | None
    anchor_starts: tuple[int, ...]


def compose_yaml(text: str, *, alias_occurrences: bool = False) -> ComposedYaml:
    """The composed one document of `text`, under the bounds of `parse_yaml`, for an editor or a locator that
    works on nodes and marks. With `alias_occurrences`, each alias is a copy of the node it names, marked where
    the alias is written, so each use has its own place."""
    loader = _bounded_loader(text, alias_occurrences)
    try:
        root = loader.get_single_node()
        return ComposedYaml(root, tuple(sorted(loader.anchor_starts)))
    except FormatError:
        raise
    except (yaml.YAMLError, ValueError, TypeError, RecursionError) as error:
        raise _not_yaml(error, text) from error
    finally:
        loader.dispose()


def render_yaml(document: Any) -> str:
    return yaml.safe_dump(document, sort_keys=False, allow_unicode=True, default_flow_style=False, width=110)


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


def render_csv(rows: list[dict[str, Any]], row_schema: dict[str, Any]) -> str:
    """The CSV text of `rows`: the required columns, the grouped columns when a row states one, and each loose
    column that a row states (see `_Layout`). Every row then states every grouped column, since a blank cell
    reads back as null; a row that omits a loose column gets a blank cell."""
    layout = _layout(row_schema)
    header = layout.header(set().union(*rows))
    for index, row in enumerate(rows):
        missing = [name for name in header if name not in row and name not in layout.loose]
        if missing:
            raise FormatError(
                f"row {index} lacks the columns {', '.join(missing)} that another row states; "
                "every row states the optional columns, or none does"
            )
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(header)
    by_name = {column.name: column for column in columns(row_schema)}
    for row in rows:
        writer.writerow([by_name[name].write(row.get(name)) for name in header])
    return out.getvalue()


# --- decision files --------------------------------------------------------------------------------------

FRONT_MATTER = re.compile(r"\A---\r?\n(?P<front>.*?\n)?---\r?\n(?P<body>.*)\Z", re.DOTALL)


def split_front_matter(text: str) -> tuple[Any, str]:
    """The parsed YAML front matter and the verbatim Markdown body of a decision file; the delimiter lines
    end in LF or CRLF. The front matter is parsed as `parse_yaml` parses it."""
    match = FRONT_MATTER.match(text)
    if match is None:
        raise FormatError("no YAML front matter between --- lines at the top of the file")
    # The front matter starts on line 2, after the opening ---, so a YAML error names the line in the file.
    return parse_yaml(match["front"] or "", line_offset=1), match["body"]


def join_front_matter(front: dict[str, Any], body: str) -> str:
    return f"---\n{render_yaml(front)}---\n{body}"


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
