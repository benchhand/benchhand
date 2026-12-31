# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A PDF reader with the standard library alone, for §10's recipient test (tests/_rc_release.py), which opens a
handover's report and sheets as a recipient with no benchhand would: its cross-reference table, its page tree, and
the text each page shows, through each font's ``ToUnicode`` map.

It reads what Typst writes (design-v8.7 §10 Reports and PDF): a classic ``xref`` table, objects at the offsets it
lists, Flate-compressed streams and Type0 fonts with a ``ToUnicode`` CMap. Anything else, such as a file that is only
a PDF header, a cross-reference stream, a page tree that doesn't end in pages or a filter it doesn't know, is a
``PdfError``, never an empty document. The recipient's script holds this module's source, so it imports nothing but
the standard library."""

from __future__ import annotations

import re
import zlib
from dataclasses import dataclass
from typing import Any

MAX_DEPTH = 32
"""The deepest page tree or object nesting it follows, so a cycle ends in a ``PdfError``."""
_DELIMITERS = b"()<>[]{}/%"
_WHITE = b"\x00\t\n\x0c\r "
_STARTXREF = re.compile(rb"startxref\s+(\d+)\s+%%EOF\s*$")
_ENTRY = re.compile(rb"(\d{10}) (\d{5}) ([nf])")
_OBJ = re.compile(rb"(\d+)\s+(\d+)\s+obj\b")
_ESCAPES = {
    b"n": b"\n",
    b"r": b"\r",
    b"t": b"\t",
    b"b": b"\b",
    b"f": b"\f",
    b"(": b"(",
    b")": b")",
    b"\\": b"\\",
}
_HEX = re.compile(rb"<([0-9A-Fa-f\s]*)>")


class PdfError(ValueError):
    """The bytes are not a PDF this reader can open."""


@dataclass(frozen=True)
class Ref:
    number: int
    generation: int


@dataclass(frozen=True)
class Name:
    value: str


@dataclass(frozen=True)
class Op:
    value: bytes


@dataclass(frozen=True)
class Stream:
    dictionary: dict[str, Any]
    raw: bytes


class _Lexer:
    """The objects of a PDF body or content stream, one at a time from ``position``."""

    def __init__(self, data: bytes, position: int = 0) -> None:
        self.data = data
        self.position = position

    def _skip(self) -> None:
        data = self.data
        while self.position < len(data):
            byte = data[self.position : self.position + 1]
            if byte in _WHITE:
                self.position += 1
            elif byte == b"%":
                end = data.find(b"\n", self.position)
                self.position = len(data) if end < 0 else end + 1
            else:
                return

    def _word(self) -> bytes:
        start = self.position
        data = self.data
        while (
            self.position < len(data) and data[self.position : self.position + 1] not in _WHITE + _DELIMITERS
        ):
            self.position += 1
        if self.position == start:
            raise PdfError(f"an unexpected {data[start : start + 1]!r} at byte {start}")
        return data[start : self.position]

    def _literal(self) -> bytes:
        depth, out = 1, bytearray()
        data = self.data
        self.position += 1
        while depth:
            if self.position >= len(data):
                raise PdfError("a string that never ends")
            byte = data[self.position : self.position + 1]
            self.position += 1
            if byte == b"\\":
                out += self._escape()
                continue
            depth += {b"(": 1, b")": -1}.get(byte, 0)
            if depth:
                out += byte
        return bytes(out)

    def _escape(self) -> bytes:
        data = self.data
        octal = re.match(rb"[0-7]{1,3}", data[self.position : self.position + 3])
        if octal:
            self.position += len(octal.group())
            return bytes([int(octal.group(), 8) & 0xFF])
        byte = data[self.position : self.position + 1]
        self.position += 1
        if byte in b"\r\n":
            if byte == b"\r" and data[self.position : self.position + 1] == b"\n":
                self.position += 1
            return b""
        return _ESCAPES.get(byte, byte)

    def _hex(self) -> bytes:
        found = _HEX.match(self.data, self.position)
        if found is None:
            raise PdfError(f"a hex string that isn't one at byte {self.position}")
        self.position = found.end()
        digits = re.sub(rb"\s", b"", found.group(1))
        return bytes.fromhex((digits + b"0" * (len(digits) % 2)).decode("ascii"))

    def _container(self, opening: bytes, closing: bytes) -> list[Any]:
        self.position += len(opening)
        items: list[Any] = []
        while True:
            self._skip()
            if self.data.startswith(closing, self.position):
                self.position += len(closing)
                return items
            if self.position >= len(self.data):
                raise PdfError("an array or dictionary that never ends")
            items.append(self.next())

    def _dictionary(self) -> dict[str, Any]:
        items = self._container(b"<<", b">>")
        if len(items) % 2 or not all(isinstance(key, Name) for key in items[::2]):
            raise PdfError("a dictionary whose keys aren't names")
        return {key.value: value for key, value in zip(items[::2], items[1::2], strict=True)}

    def next(self) -> Any:
        """The next object, with ``<n> <g> R`` read as a ``Ref`` and a bare word as an ``Op``."""
        self._skip()
        data, at = self.data, self.position
        if data.startswith(b"<<", at):
            return self._dictionary()
        head = data[at : at + 1]
        if head == b"[":
            return self._container(b"[", b"]")
        if head == b"(":
            return self._literal()
        if head == b"<":
            return self._hex()
        if head == b"/":
            self.position += 1
            return Name(self._word().decode("latin-1")) if self._at_word() else Name("")
        return self._number_or_op(self._word())

    def _at_word(self) -> bool:
        return self.position < len(self.data) and self.data[self.position : self.position + 1] not in (
            _WHITE + _DELIMITERS
        )

    def _number_or_op(self, word: bytes) -> Any:
        if re.fullmatch(rb"[+-]?\d+", word):
            reference = re.compile(rb"\s+(\d+)\s+R\b").match(self.data, self.position)
            if reference:
                self.position = reference.end()
                return Ref(int(word), int(reference.group(1)))
            return int(word)
        if re.fullmatch(rb"[+-]?(\d+\.\d*|\.\d+)", word):
            return float(word)
        return {b"true": True, b"false": False, b"null": None}.get(word, Op(word))


class Document:
    """A PDF opened from its bytes: its cross-reference table and trailer, read at once."""

    def __init__(self, data: bytes) -> None:
        if not data.startswith(b"%PDF-"):
            raise PdfError("no %PDF- header")
        self.data = data
        found = _STARTXREF.search(data[-64:])
        if found is None:
            raise PdfError("no startxref at the end")
        self.offsets, self.trailer = self._xref(int(found.group(1)))
        self._cache: dict[int, Any] = {}

    def _xref(self, at: int) -> tuple[dict[int, int], dict[str, Any]]:
        if not self.data.startswith(b"xref", at):
            raise PdfError(f"startxref names byte {at}, where no xref table is")
        lexer = _Lexer(self.data, at + 4)
        offsets: dict[int, int] = {}
        while True:
            word = lexer.next()
            if word == Op(b"trailer"):
                break
            count = lexer.next()
            if not (isinstance(word, int) and isinstance(count, int)):
                raise PdfError("an xref subsection without its first number and count")
            lexer._skip()
            for number in range(word, word + count):
                entry = _ENTRY.match(self.data, lexer.position)
                if entry is None:
                    raise PdfError(f"xref entry {number} isn't one")
                lexer.position = entry.end()
                lexer._skip()
                if entry.group(3) == b"n":
                    offsets[number] = int(entry.group(1))
        trailer = lexer.next()
        if not isinstance(trailer, dict) or "Root" not in trailer:
            raise PdfError("a trailer without a Root")
        return offsets, trailer

    def resolve(self, value: Any) -> Any:
        """``value``, or the object a ``Ref`` names, read at its offset and held to its number."""
        if not isinstance(value, Ref):
            return value
        if value.number not in self._cache:
            self._cache[value.number] = self._object(value)
        return self._cache[value.number]

    def _object(self, ref: Ref) -> Any:
        at = self.offsets.get(ref.number)
        head = _OBJ.match(self.data, at) if at is not None else None
        if head is None or (int(head.group(1)), int(head.group(2))) != (ref.number, ref.generation):
            raise PdfError(f"object {ref.number} isn't at the offset its xref entry gives")
        lexer = _Lexer(self.data, head.end())
        value = lexer.next()
        after = lexer.next()
        if after == Op(b"stream") and isinstance(value, dict):
            return self._stream(value, lexer.position)
        if after != Op(b"endobj"):
            raise PdfError(f"object {ref.number} doesn't end in endobj")
        return value

    def _stream(self, dictionary: dict[str, Any], at: int) -> Stream:
        start = at + (2 if self.data.startswith(b"\r\n", at) else 1)
        length = self.resolve(dictionary.get("Length"))
        if not isinstance(length, int) or not self.data.startswith(
            b"endstream", _skip_white(self.data, start + length)
        ):
            raise PdfError("a stream whose Length doesn't end at endstream")
        return Stream(dictionary, self.data[start : start + length])

    def decoded(self, stream: Any) -> bytes:
        """The bytes of ``stream``, through its filters; Flate is the one it knows."""
        stream = self.resolve(stream)
        if not isinstance(stream, Stream):
            raise PdfError("a stream that isn't one")
        filters = self.resolve(stream.dictionary.get("Filter"))
        names = [filters] if isinstance(filters, Name) else list(filters or [])
        data = stream.raw
        for each in names:
            if self.resolve(each) != Name("FlateDecode"):
                raise PdfError(f"a stream filter it doesn't know: {each}")
            try:
                data = zlib.decompress(data)
            except zlib.error as error:
                raise PdfError(f"a Flate stream that doesn't inflate: {error}") from None
        return data

    def pages(self) -> list[dict[str, Any]]:
        """Each page of the page tree, in order, with its inherited ``Resources``; the tree's ``Count`` must be
        their number."""
        root = self.resolve(self.trailer["Root"])
        tree = self.resolve(root.get("Pages")) if isinstance(root, dict) else None
        if not isinstance(tree, dict):
            raise PdfError("a catalog without a page tree")
        found: list[dict[str, Any]] = []
        self._leaves(tree, {}, found, 0)
        if self.resolve(tree.get("Count")) != len(found):
            raise PdfError(f"the page tree counts {tree.get('Count')} pages and holds {len(found)}")
        return found

    def _leaves(
        self, node: dict[str, Any], inherited: dict[str, Any], found: list[dict[str, Any]], depth: int
    ) -> None:
        if depth > MAX_DEPTH:
            raise PdfError("a page tree deeper than it follows")
        kind = self.resolve(node.get("Type"))
        held = {**inherited, **({"Resources": node["Resources"]} if "Resources" in node else {})}
        if kind == Name("Page"):
            found.append({**held, **node})
            return
        if kind != Name("Pages"):
            raise PdfError(f"a page tree node of type {kind}")
        for kid in self.resolve(node.get("Kids")) or []:
            child = self.resolve(kid)
            if not isinstance(child, dict):
                raise PdfError("a page tree kid that isn't a dictionary")
            self._leaves(child, held, found, depth + 1)


def _skip_white(data: bytes, at: int) -> int:
    while at < len(data) and data[at : at + 1] in _WHITE:
        at += 1
    return at


@dataclass(frozen=True)
class _Font:
    width: int
    codes: dict[bytes, str]

    def text(self, shown: bytes) -> str:
        if not self.codes:
            return shown.decode("latin-1")
        return "".join(
            self.codes.get(shown[at : at + self.width], "\ufffd") for at in range(0, len(shown), self.width)
        )


def _cmap(data: bytes) -> _Font:
    """A ``ToUnicode`` CMap's code width and its ``bfchar`` and ``bfrange`` mappings."""
    lexer, codes, width = _Lexer(data), {}, 1
    tokens: list[Any] = []
    while True:
        lexer._skip()
        if lexer.position >= len(data):
            break
        tokens.append(lexer.next())
    for at, token in enumerate(tokens):
        if token == Op(b"begincodespacerange") and isinstance(tokens[at + 1], bytes):
            width = len(tokens[at + 1])
        elif token == Op(b"beginbfchar"):
            for source, target in _pairs(tokens, at + 1, 2):
                codes[source] = target.decode("utf-16-be", "replace")
        elif token == Op(b"beginbfrange"):
            for low, high, target in _pairs(tokens, at + 1, 3):
                _range(codes, low, high, target)
    return _Font(width, codes)


def _pairs(tokens: list[Any], at: int, size: int) -> list[tuple[Any, ...]]:
    end = next(index for index in range(at, len(tokens)) if isinstance(tokens[index], Op))
    return [tuple(tokens[index : index + size]) for index in range(at, end - size + 1, size)]


def _range(codes: dict[bytes, str], low: bytes, high: bytes, target: Any) -> None:
    first, last = int.from_bytes(low, "big"), int.from_bytes(high, "big")
    for offset, code in enumerate(range(first, last + 1)):
        key = code.to_bytes(len(low), "big")
        if isinstance(target, list):
            codes[key] = target[offset].decode("utf-16-be", "replace") if offset < len(target) else "\ufffd"
        else:
            base = int.from_bytes(target, "big") + offset
            codes[key] = base.to_bytes(len(target), "big").decode("utf-16-be", "replace")


def _fonts(document: Document, page: dict[str, Any]) -> dict[str, _Font]:
    resources = document.resolve(page.get("Resources")) or {}
    fonts = document.resolve(resources.get("Font")) or {}
    found: dict[str, _Font] = {}
    for name, font in fonts.items():
        unicode = document.resolve(font).get("ToUnicode")
        found[name] = _cmap(document.decoded(unicode)) if unicode is not None else _Font(1, {})
    return found


def _shown(content: bytes, fonts: dict[str, _Font]) -> str:
    """The text a content stream shows, each text object on a line of its own."""
    lexer, operands, font = _Lexer(content), [], _Font(1, {})
    out: list[str] = []
    while True:
        lexer._skip()
        if lexer.position >= len(content):
            return "".join(out)
        token = lexer.next()
        if not isinstance(token, Op):
            operands.append(token)
            continue
        if token == Op(b"Tf") and operands and isinstance(operands[0], Name):
            font = fonts.get(operands[0].value, _Font(1, {}))
        elif token in (Op(b"Tj"), Op(b"'"), Op(b'"')) and operands and isinstance(operands[-1], bytes):
            out.append(font.text(operands[-1]))
        elif token == Op(b"TJ") and operands and isinstance(operands[-1], list):
            out.extend(font.text(each) for each in operands[-1] if isinstance(each, bytes))
        elif token == Op(b"ET"):
            out.append("\n")
        elif token == Op(b"BI"):
            end = content.find(b"EI", lexer.position)
            lexer.position = len(content) if end < 0 else end + 2
        operands = []


def page_texts(data: bytes) -> list[str]:
    """The text of each page of the PDF ``data``, in page order. Raises ``PdfError`` for bytes it can't open."""
    document = Document(data)
    texts = []
    for page in document.pages():
        contents = document.resolve(page.get("Contents"))
        streams = contents if isinstance(contents, list) else [contents] if contents is not None else []
        fonts = _fonts(document, page)
        texts.append("".join(_shown(document.decoded(each), fonts) for each in streams))
    return texts
