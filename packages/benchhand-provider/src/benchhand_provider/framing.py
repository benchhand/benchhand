# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Content-Length framing and strict JSON (provider protocol section 1).

Both sides use this module: the provider runtime reads the host's frames with it, and the host's connection
reads the provider's frames with it (research R4). It imports nothing else of the runtime, so the core can
import it on its own.

Incoming bodies are decoded with msgspec, which is faster than ``json``; whatever it refuses, and every body
whose duplicate keys it can't rule out, goes to ``json`` with the strict hooks, which decides. Outgoing bodies
stay on ``json.dumps``: msgspec writes non-ASCII text, exponents (``1e22``) and non-finite numbers differently,
and ``maxMessageBytes`` is measured on the bytes.

Every number here is fixed by protocol section 1. None is a setting: the runtime runs in the provider's
process and can't read the core's limit registry.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable, Iterator
from typing import IO, Any

import msgspec

MAX_SAFE_INT = 2**53 - 1
"""The largest integer a message may carry, either sign (section 1, Integers)."""
MAX_DEPTH = 64
"""The deepest JSON nesting a message may have (section 1, JSON nesting depth)."""
MAX_HEADER_LINE = 1024
"""The longest header line in bytes, without its CRLF (section 1, Framing)."""
MAX_HEADER_LINES = 8
"""The most lines a header block may have (section 1, Framing)."""
DEFAULT_MAX_MESSAGE_BYTES = 16 * 1024 * 1024
"""``maxMessageBytes`` when the host proposes none (section 1, the limits table)."""
PRE_INITIALIZE_LIMIT = 1024 * 1024
"""The body limit before ``initialize`` completes (section 1, the limits table)."""


class FramingError(Exception):
    """A fatal framing violation: the reader can't trust the stream any more."""


class StreamEnded(FramingError):
    """The stream ended inside a frame: the writer closed its end, or ended, part way through one."""


class ParseError(Exception):
    """The body isn't valid JSON. The stream stays usable."""


_NAME_BYTES = frozenset(b"!#$%&'*+-.^_`|~0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ")
"""The bytes a header name is made of (RFC 9110 token). A header line starts with one, or with the CR that
ends the block."""


def _read_line(stream: IO[bytes]) -> bytes | None:
    first = stream.read(1)
    if not first:
        return None
    if first != b"\r" and first[0] not in _NAME_BYTES:
        # Classified as it arrives: a provider that writes this one byte and keeps stdout open must not
        # wait for a newline that never comes.
        raise FramingError(f"byte 0x{first[0]:02x} can't begin a header line")
    line = first + stream.readline(MAX_HEADER_LINE + 2)
    if not line.endswith(b"\n"):
        if len(line) > MAX_HEADER_LINE + 2:
            raise FramingError(f"header line longer than {MAX_HEADER_LINE} bytes")
        raise StreamEnded("stream ended inside a header line")
    if not line.endswith(b"\r\n") or b"\r" in line[:-2]:
        raise FramingError("header lines must end in CRLF")
    if len(line) - 2 > MAX_HEADER_LINE:
        raise FramingError(f"header line longer than {MAX_HEADER_LINE} bytes")
    return line[:-2]


def _parse_length(value: bytes) -> int:
    if not value or not all(0x30 <= b <= 0x39 for b in value):
        raise FramingError("Content-Length is not a plain decimal number")
    if len(value) > 1 and value[0] == 0x30:
        raise FramingError("Content-Length has leading zeros")
    if len(value) > 20:
        raise FramingError("Content-Length overflows 64 bits")
    return int(value)


def _content_length(line: bytes) -> bytes | None:
    """The unparsed value of a Content-Length header line, or None for any other header. The caller parses it only
    after its duplicate check, so a second Content-Length is refused as a duplicate whatever its value."""
    name, sep, value = line.partition(b":")
    if not sep:
        raise FramingError("header line has no colon")
    if name.strip(b" \t").lower() != b"content-length":
        return None
    return value.strip(b" \t")


def _header_lines(stream: IO[bytes], line: bytes) -> Iterator[bytes]:
    """The header lines that start with ``line``, the first read, up to the blank line that ends the block, each
    read only when the one before it has been taken."""
    count = 0
    while line:
        count += 1
        if count > MAX_HEADER_LINES:
            raise FramingError(f"more than {MAX_HEADER_LINES} header lines")
        yield line
        following = _read_line(stream)
        if following is None:
            raise StreamEnded("stream ended inside a header block")
        line = following


def _read_headers(stream: IO[bytes]) -> int | None:
    """The Content-Length of the next frame, or None at a clean end of stream."""
    first = _read_line(stream)
    if first is None:
        return None
    length: int | None = None
    for line in _header_lines(stream, first):
        found = _content_length(line)
        if found is not None:
            if length is not None:
                raise FramingError("duplicate Content-Length")
            length = _parse_length(found)
    if length is None:
        raise FramingError("missing Content-Length")
    return length


def read_frame(stream: IO[bytes], limit: Callable[[], int]) -> bytes | None:
    """Read one body, or return None at a clean end of stream.

    ``limit`` is called after the headers, so a limit negotiated while the reader waited applies. A body
    over the limit is a framing error, raised before any body byte is read.
    """
    length = _read_headers(stream)
    if length is None:
        return None
    max_body = limit()
    if length > max_body:
        raise FramingError(f"a body of {length} bytes exceeds the limit of {max_body}")
    return _read_exactly(stream, length)


def _read_exactly(stream: IO[bytes], length: int) -> bytes:
    """``length`` bytes. A raw pipe may hand back fewer than asked, so a short read is not the end: only an
    empty read is."""
    chunks: list[bytes] = []
    remaining = length
    while remaining:
        chunk = stream.read(remaining)
        if not chunk:
            raise StreamEnded("stream ended inside a body")
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def encode_frame(body: bytes) -> bytes:
    """One frame: the Content-Length header block, then ``body``."""
    return b"Content-Length: %d\r\n\r\n" % len(body) + body


def _pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise FramingError(f"duplicate key {key!r} in an object")
        out[key] = value
    return out


def _constant(name: str) -> Any:
    raise ParseError(f"{name} is not JSON")


def depth_of(value: Any) -> int:
    """Nesting depth of a parsed value. A scalar is 0 and ``{}`` is 1."""
    deepest = 0
    stack: list[tuple[Any, int]] = [(value, 0)]
    while stack:
        item, depth = stack.pop()
        children: Iterable[Any]
        if isinstance(item, dict):
            children = item.values()
        elif isinstance(item, list):
            children = item
        else:
            continue
        depth += 1
        deepest = max(deepest, depth)
        stack.extend((child, depth) for child in children)
    return deepest


_STRING_LITERALS = re.compile(rb'"[^"\\]*(?:\\.[^"\\]*)*"')
_BRACKETS = bytes.maketrans(b"{}", b"[]")
_NOT_BRACKETS = bytes(b for b in range(256) if b not in b"[]{}")


def _outside_strings(body: bytes) -> bytes:
    """The valid JSON ``body`` with everything inside its strings cut out."""
    if b"\\" not in body:
        return b"".join(body.split(b'"')[::2])  # no escaped quote: the strings are the odd pieces
    return _STRING_LITERALS.sub(b"", body)


def _nests_deeper_than_limit(outside: bytes) -> bool:
    """Whether the brackets of ``outside``, the JSON with its strings cut out, nest deeper than MAX_DEPTH. Each
    round cuts every empty container, so the rounds it takes are the depth."""
    brackets = outside.translate(_BRACKETS, _NOT_BRACKETS)
    for _ in range(MAX_DEPTH):
        brackets = brackets.replace(b"[]", b"")
    return bool(brackets)


_UNDECIDED = object()
"""What ``_decoded_by_msgspec`` returns when only ``json`` can say what the body is."""


def _decoded_by_msgspec(body: bytes) -> Any:
    """The value of ``body``, or ``_UNDECIDED``. Raises FramingError for too deep a nesting.

    Nesting and duplicate keys are judged on the body with its strings cut out, in C rather than in a walk of
    the result: msgspec keeps the last of two equal keys, so a body whose objects have more members than the
    parsed value has a duplicate. A body that is the parsed value written back has none."""
    try:
        value = msgspec.json.decode(body)
    except (msgspec.MsgspecError, RecursionError):
        return _UNDECIDED
    outside = _outside_strings(body)
    if _nests_deeper_than_limit(outside):
        raise FramingError(f"nesting deeper than {MAX_DEPTH}")
    written = msgspec.json.encode(value)
    if written != body and outside.count(b":") != _outside_strings(written).count(b":"):
        return _UNDECIDED
    return value


def loads_strict(body: bytes) -> Any:
    """Parse one body. Raises ParseError, or FramingError for a duplicate key or too deep a nesting.

    msgspec parses it. Whatever msgspec refuses, or the check can't clear, goes to ``json`` with the strict
    hooks, which raises the exact error. ``json.loads`` is called from this frame, as it was before msgspec,
    so the recursion limit cuts a deep body at the same place: a nested ``NaN`` is still a ParseError."""
    value = _decoded_by_msgspec(body)
    if value is not _UNDECIDED:
        return value
    try:
        text = body.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ParseError("the body is not UTF-8") from exc
    if text.startswith("\ufeff"):
        raise ParseError("the body starts with a byte order mark")
    try:
        value = json.loads(text, object_pairs_hook=_pairs, parse_constant=_constant)
    except RecursionError as exc:
        raise FramingError("nesting too deep") from exc
    except ValueError as exc:  # json.JSONDecodeError is a ValueError
        raise ParseError(f"the body is not valid JSON: {exc}") from exc
    if depth_of(value) > MAX_DEPTH:
        raise FramingError(f"nesting deeper than {MAX_DEPTH}")
    return value


def unsafe_integer(value: Any, pointer: str = "") -> str | None:
    """The JSON pointer to the first integer outside ±(2^53−1) in ``value``, or None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return pointer if abs(value) > MAX_SAFE_INT else None
    children: Iterable[tuple[str | int, Any]] = ()
    if isinstance(value, dict):
        children = value.items()
    elif isinstance(value, list):
        children = enumerate(value)
    for key, child in children:
        found = unsafe_integer(child, pointer + "/" + str(key).replace("~", "~0").replace("/", "~1"))
        if found is not None:
            return found
    return None


def transport_problem(value: Any) -> str | None:
    """Why ``value`` can't go on the wire although its schema may accept it, or None (protocol section 1)."""
    if depth_of(value) > MAX_DEPTH:
        return f"nesting deeper than {MAX_DEPTH}"
    pointer = unsafe_integer(value)
    if pointer is not None:
        return f"an integer outside \u00b1(2^53\u22121) at {pointer or '/'}"
    return None


def is_integer(value: Any) -> bool:
    """A JSON integer as written: ``1.0`` and ``1e2`` are not integers on the wire (slopvac framing rules)."""
    return type(value) is int


def dumps(value: Any) -> bytes:
    """Serialise one message. ASCII only, so no lone surrogate can break the stream."""
    return json.dumps(value, separators=(",", ":"), allow_nan=False).encode("ascii")
