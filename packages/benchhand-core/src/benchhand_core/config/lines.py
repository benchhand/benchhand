# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Where a ``benchhand.toml`` names each key: the line and column of every key, table header and array element,
by its key path, so a finding can point at the source (spec 009, FR-063; research R6).

The reader runs only on text that ``tomllib`` has already parsed, so it reads just enough TOML to follow keys:
headers, dotted keys, strings, arrays and inline tables. A comment or a string is skipped whole, so text in it is
never read as a key."""

from __future__ import annotations

import re
import tomllib
from bisect import bisect_right
from dataclasses import dataclass
from typing import Any

type KeyPath = tuple[str | int, ...]
"""A path into a document: a ``str`` is a table key, an ``int`` an array index."""

MAX_DEPTH = 64
"""The most levels of tables and arrays a project file holds or an edit builds: far past any project file, and well
under the interpreter's recursion limit, which a deeper document meets in the contract engine, tomlkit and the
reader of key positions. A header such as ``[a.a.a. ...]`` is deep in a few bytes, so the cap on size doesn't
bound it."""

_BARE_KEY = re.compile(r"[A-Za-z0-9_-]+")
_ESCAPE = re.compile(r"\\(u[0-9A-Fa-f]{4}|U[0-9A-Fa-f]{8}|.)", re.DOTALL)
_SIMPLE_ESCAPES = {"b": "\b", "t": "\t", "n": "\n", "f": "\f", "r": "\r", "e": "\x1b", '"': '"', "\\": "\\"}
_SCALAR_END = ",]}#\r\n"
_FINAL_POSITION = re.compile(r"\(at line (\d+), column (\d+)\)\Z")
_END_OF_DOCUMENT = "(at end of document)"


@dataclass(frozen=True)
class Position:
    """A 1-based line and column in the source text."""

    line: int
    column: int


def key_positions(text: str) -> dict[KeyPath, Position]:
    """Where the source first names each key path. Never raises: on text it can't follow it keeps what it read."""
    reader = _Reader(text)
    try:
        reader.document()
    except (IndexError, ValueError, RecursionError):
        # The text parsed as TOML, so this guards the reader alone; the positions read so far stay.
        return reader.positions
    return reader.positions


def locate(positions: dict[KeyPath, Position], parts: KeyPath) -> Position | None:
    """The position of the deepest key on ``parts`` that the source names, or ``None`` for the whole file."""
    for end in range(len(parts), 0, -1):
        found = positions.get(parts[:end])
        if found is not None:
            return found
    return None


class _Reader:
    def __init__(self, text: str) -> None:
        self.text = text
        self.pos = 0
        self.positions: dict[KeyPath, Position] = {}
        self._line_starts = [0, *(index + 1 for index, char in enumerate(text) if char == "\n")]
        self._table: KeyPath = ()
        self._array_index: dict[tuple[str, ...], int] = {}

    def document(self) -> None:
        while self._skip_blank():
            if self.text.startswith("[[", self.pos):
                self._header(is_array=True)
            elif self.text.startswith("[", self.pos):
                self._header(is_array=False)
            else:
                self._key_value(self._table)

    def _header(self, *, is_array: bool) -> None:
        start = self.pos
        self.pos += 2 if is_array else 1
        parts = self._key_parts()
        names = tuple(name for name, _ in parts)
        if is_array:
            self._array_index[names] = self._array_index.get(names, -1) + 1
            # A new element starts the arrays of tables below it afresh.
            for nested in [
                key for key in self._array_index if len(key) > len(names) and key[: len(names)] == names
            ]:
                del self._array_index[nested]
        path: KeyPath = ()
        for end, (name, at) in enumerate(parts, start=1):
            path = (*path, name)
            self._record(path, at)
            index = self._array_index.get(names[:end])
            if index is not None and (end < len(parts) or is_array):
                path = (*path, index)
                self._record(path, start)
        self._table = path
        end_of_line = self.text.find("\n", self.pos)
        self.pos = len(self.text) if end_of_line < 0 else end_of_line

    def _key_value(self, base: KeyPath) -> None:
        path = base
        for name, at in self._key_parts():
            path = (*path, name)
            self._record(path, at)
        self._skip_space()
        if not self.text.startswith("=", self.pos):
            raise ValueError("expected '='")
        self.pos += 1
        self._value(path)

    def _key_parts(self) -> list[tuple[str, int]]:
        """A dotted key's parts, each with the offset where it starts."""
        parts: list[tuple[str, int]] = []
        while True:
            self._skip_space()
            start = self.pos
            parts.append((self._simple_key(), start))
            self._skip_space()
            if not self.text.startswith(".", self.pos):
                return parts
            self.pos += 1

    def _simple_key(self) -> str:
        char = self.text[self.pos]
        if char == '"':
            return _unescape(self._basic_string())
        if char == "'":
            return self._literal_string()
        match = _BARE_KEY.match(self.text, self.pos)
        if match is None:
            raise ValueError("expected a key")
        self.pos = match.end()
        return match.group()

    def _value(self, path: KeyPath) -> None:
        self._skip_space()
        char = self.text[self.pos]
        if self.text.startswith(('"""', "'''"), self.pos):
            self._multiline_string(char)
        elif char == '"':
            self._basic_string()
        elif char == "'":
            self._literal_string()
        elif char == "[":
            self._array(path)
        elif char == "{":
            self._inline_table(path)
        else:
            self._scalar()

    def _array(self, path: KeyPath) -> None:
        self.pos += 1
        index = 0
        while self._skip_blank() and not self.text.startswith("]", self.pos):
            self._record((*path, index), self.pos)
            self._value((*path, index))
            self._skip_blank()
            if self.text.startswith(",", self.pos):
                self.pos += 1
            index += 1
        self.pos += 1

    def _inline_table(self, path: KeyPath) -> None:
        self.pos += 1
        while self._skip_blank() and not self.text.startswith("}", self.pos):
            self._key_value(path)
            self._skip_blank()
            if self.text.startswith(",", self.pos):
                self.pos += 1
        self.pos += 1

    def _basic_string(self) -> str:
        """Skip a one-line basic string; return its text between the quotes, still escaped."""
        index = self.pos + 1
        while self.text[index] != '"':
            index += 2 if self.text[index] == "\\" else 1
        raw = self.text[self.pos + 1 : index]
        self.pos = index + 1
        return raw

    def _literal_string(self) -> str:
        end = self.text.index("'", self.pos + 1)
        raw = self.text[self.pos + 1 : end]
        self.pos = end + 1
        return raw

    def _multiline_string(self, quote: str) -> None:
        index = self.pos + 3
        while not self.text.startswith(quote * 3, index):
            index += 2 if quote == '"' and self.text[index] == "\\" else 1
            if index >= len(self.text):
                raise ValueError("unterminated string")
        self.pos = index + 3
        # Up to two more quotes belong to the string: """a""""" ends in two quotes.
        for _ in range(2):
            if self.text.startswith(quote, self.pos):
                self.pos += 1

    def _scalar(self) -> None:
        start = self.pos
        while self.pos < len(self.text) and self.text[self.pos] not in _SCALAR_END:
            self.pos += 1
        if self.pos == start:
            raise ValueError("expected a value")

    def _skip_blank(self) -> bool:
        """Skip spaces, newlines and comments; say whether any text is left."""
        while self.pos < len(self.text):
            char = self.text[self.pos]
            if char == "#":
                end_of_line = self.text.find("\n", self.pos)
                self.pos = len(self.text) if end_of_line < 0 else end_of_line
            elif char in " \t\r\n":
                self.pos += 1
            else:
                return True
        return False

    def _skip_space(self) -> None:
        while self.pos < len(self.text) and self.text[self.pos] in " \t":
            self.pos += 1

    def _record(self, path: KeyPath, offset: int) -> None:
        line = bisect_right(self._line_starts, offset)
        self.positions.setdefault(path, Position(line, offset - self._line_starts[line - 1] + 1))


def _unescape(raw: str) -> str:
    """A basic string's escapes resolved, as TOML defines them."""

    def replace(match: re.Match[str]) -> str:
        escape = match.group(1)
        if escape[0] in "uU" and len(escape) > 1:
            return chr(int(escape[1:], 16))
        return _SIMPLE_ESCAPES.get(escape, escape)

    return _ESCAPE.sub(replace, raw)


def parse_error_position(error: ValueError | RecursionError, text: str) -> tuple[int | None, int | None]:
    """A parse error's 1-based line and column, from the error's own fields (Python 3.14 has ``lineno`` and
    ``colno``) or from the suffix that ends the message. Text earlier in the message, such as a quoted key, is
    never read. An error at the end of the document is on the last line."""
    if not isinstance(error, tomllib.TOMLDecodeError):
        return None, None
    line, column = getattr(error, "lineno", None), getattr(error, "colno", None)
    if isinstance(line, int) and isinstance(column, int) and line >= 1 and column >= 1:
        return line, column
    message = str(error)
    match = _FINAL_POSITION.search(message)
    if match is not None and int(match.group(1)) >= 1 and int(match.group(2)) >= 1:
        return int(match.group(1)), int(match.group(2))
    if message.endswith(_END_OF_DOCUMENT):
        return _end_position(text)
    return None, None


def _end_position(text: str) -> tuple[int, int]:
    """The line and column just after the last character, counting only TOML's newlines, LF and CRLF, so a
    character such as U+2028 in a comment starts no line. A final newline ends the last line rather than
    starting one."""
    normal = text.replace("\r\n", "\n").removesuffix("\n")
    last_line = normal.rpartition("\n")[2]
    return normal.count("\n") + 1, len(last_line) + 1


def depth_over(value: Any, limit: int) -> int:
    """The levels of mappings and lists ``value`` nests, counted up to ``limit + 1``: a deeper value, or one that
    holds itself, stops the count there, and it takes no recursion."""
    deepest = 0
    work: list[tuple[Any, int]] = [(value, 0)]
    while work and deepest <= limit:
        node, level = work.pop()
        if isinstance(node, dict):
            children = list(node.values())
        elif isinstance(node, (list, tuple)):
            children = list(node)
        else:
            continue
        deepest = max(deepest, level + 1)
        work.extend((child, level + 1) for child in children)
    return deepest
