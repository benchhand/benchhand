# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Command line: ``python -m sheet_glyphs {generate,check}`` (limits audit, Drawing; review of PR #1797 r1, P1 2).

Writes ``benchhand_provider/sheet_glyphs.py``, the characters a part sheet paints, from the DejaVu Sans Mono Book
face the Typst wheel embeds, which the painter alone uses (``benchhand_core.drawing.paint``, no system fonts and no
fallback). A character is listed when the face maps it to a glyph that advances one cell, 1233/2048 em, and it is
a letter, a number, a mark of punctuation, a symbol or the space, and reads left to right or neutrally (Unicode
bidirectional class L, EN, ES, ET, CS or ON). Combining marks, format and control characters, other spaces and
right-to-left scripts are left out, so the width of a listed text is its length in cells, which the core's record
checks and the drawing provider both measure with (``benchhand_provider.sheet_text``). ``check`` fails when the
table isn't the one the installed wheel gives."""

from __future__ import annotations

import struct
import sys
import unicodedata
from importlib import metadata
from pathlib import Path

import typst

OUTPUT = (
    Path(__file__).resolve().parents[2] / "packages/benchhand-provider/src/benchhand_provider/sheet_glyphs.py"
)
FAMILY, STYLE = "DejaVu Sans Mono", "Book"
ADVANCE, UNITS_PER_EM = 1233, 2048
CATEGORIES = ("L", "N", "P", "S")
BIDI = frozenset({"L", "EN", "ES", "ET", "CS", "ON"})
_SFNT = b"\x00\x01\x00\x00"


def _tables(data: bytes, at: int) -> dict[bytes, bytes] | None:
    """The tables of the font whose offset table is at ``at`` in ``data``, or None when none is there."""
    if data[at : at + 4] != _SFNT:
        return None
    (count,) = struct.unpack(">H", data[at + 4 : at + 6])
    if not 4 <= count <= 64:
        return None
    tables: dict[bytes, bytes] = {}
    for index in range(count):
        tag, _, offset, length = struct.unpack(">4sIII", data[at + 12 + 16 * index : at + 28 + 16 * index])
        if not tag.isascii() or at + offset + length > len(data):
            return None
        tables[tag] = data[at + offset : at + offset + length]
    return tables if {b"cmap", b"name", b"hmtx", b"hhea", b"head"} <= tables.keys() else None


def _names(table: bytes) -> dict[int, str]:
    count, strings = struct.unpack(">HH", table[2:6])
    found: dict[int, str] = {}
    for index in range(count):
        platform, _, _, name, length, offset = struct.unpack(">6H", table[6 + 12 * index : 18 + 12 * index])
        if platform == 3:
            found[name] = table[strings + offset : strings + offset + length].decode("utf-16-be")
    return found


def face() -> tuple[dict[bytes, bytes], str]:
    """The tables of the embedded DejaVu Sans Mono Book face, and its version."""
    library = next(Path(typst.__file__).parent.glob("_typst*.so"), None) or next(
        Path(typst.__file__).parent.glob("_typst*.pyd")
    )
    data = library.read_bytes()
    at = data.find(_SFNT)
    while at >= 0:
        tables = _tables(data, at)
        names = _names(tables[b"name"]) if tables is not None else {}
        if tables is not None and names.get(1) == FAMILY and names.get(2) == STYLE:
            return tables, names.get(5, "")
        at = data.find(_SFNT, at + 1)
    raise SystemExit(f"sheet_glyphs: the Typst wheel embeds no {FAMILY} {STYLE}")


def _cmap(table: bytes) -> dict[int, int]:
    """The character to glyph map of the Windows Unicode subtable, format 12 or else 4."""
    (count,) = struct.unpack(">H", table[2:4])
    subtables = {}
    for index in range(count):
        platform, encoding, offset = struct.unpack(">HHI", table[4 + 8 * index : 12 + 8 * index])
        subtables[(platform, encoding)] = offset
    if (3, 10) in subtables:
        return _format12(table[subtables[(3, 10)] :])
    return _format4(table[subtables[(3, 1)] :])


def _format12(table: bytes) -> dict[int, int]:
    (groups,) = struct.unpack(">I", table[12:16])
    found: dict[int, int] = {}
    for index in range(groups):
        first, last, glyph = struct.unpack(">III", table[16 + 12 * index : 28 + 12 * index])
        found.update((code, glyph + code - first) for code in range(first, last + 1))
    return found


def _format4(table: bytes) -> dict[int, int]:
    segments = struct.unpack(">H", table[6:8])[0] // 2
    ends = struct.unpack(f">{segments}H", table[14 : 14 + 2 * segments])
    base = 16 + 2 * segments
    starts = struct.unpack(f">{segments}H", table[base : base + 2 * segments])
    deltas = struct.unpack(f">{segments}h", table[base + 2 * segments : base + 4 * segments])
    ranges_at = base + 4 * segments
    offsets = struct.unpack(f">{segments}H", table[ranges_at : ranges_at + 2 * segments])
    found: dict[int, int] = {}
    for index in range(segments):
        for code in range(starts[index], ends[index] + 1):
            at = ranges_at + 2 * index + offsets[index] + 2 * (code - starts[index])
            glyph = _glyph4(table, code, deltas[index], at if offsets[index] else None)
            if glyph and code != 0xFFFF:
                found[code] = glyph
    return found


def _glyph4(table: bytes, code: int, delta: int, at: int | None) -> int:
    """The glyph of ``code`` in a format 4 segment: by ``delta`` alone, or through the glyph array at ``at``."""
    if at is None:
        return (code + delta) & 0xFFFF
    (glyph,) = struct.unpack(">H", table[at : at + 2])
    return (glyph + delta) & 0xFFFF if glyph else 0


def _advances(tables: dict[bytes, bytes]) -> list[int]:
    (metrics,) = struct.unpack(">H", tables[b"hhea"][34:36])
    return [struct.unpack(">H", tables[b"hmtx"][4 * index : 4 * index + 2])[0] for index in range(metrics)]


def _painted(code: int) -> bool:
    char = chr(code)
    category = unicodedata.category(char)
    if code == 0x20:
        return True
    return (
        category[0] in CATEGORIES
        and unicodedata.combining(char) == 0
        and unicodedata.bidirectional(char) in BIDI
        and unicodedata.normalize("NFC", char) == char
    )


def ranges() -> tuple[list[tuple[int, int]], str]:
    """The listed characters as inclusive ranges, and the face's version."""
    tables, version = face()
    (units,) = struct.unpack(">H", tables[b"head"][18:20])
    if units != UNITS_PER_EM:
        raise SystemExit(f"sheet_glyphs: {FAMILY} has {units} units per em, not {UNITS_PER_EM}")
    advances = _advances(tables)
    codes = sorted(
        code
        for code, glyph in _cmap(tables[b"cmap"]).items()
        if advances[min(glyph, len(advances) - 1)] == ADVANCE and _painted(code)
    )
    found: list[tuple[int, int]] = []
    for code in codes:
        if found and found[-1][1] == code - 1:
            found[-1] = (found[-1][0], code)
        else:
            found.append((code, code))
    return found, version


def render() -> str:
    found, version = ranges()
    rows = "\n".join(f"    (0x{first:04X}, 0x{last:04X})," for first, last in found)
    return f'''# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The characters a part sheet paints, generated by ``python -m sheet_glyphs generate`` (tools/gen/sheet_glyphs.py)
from the {FAMILY} {STYLE} face, {version}, of the Typst wheel {metadata.version("typst")}. Don't edit it."""

RANGES: tuple[tuple[int, int], ...] = (
{rows}
)
"""Inclusive ranges of code points, ascending and disjoint, each advancing one cell of {ADVANCE}/{UNITS_PER_EM} em."""
'''


def main(argv: list[str]) -> int:
    if argv not in (["generate"], ["check"]):
        print("usage: python -m sheet_glyphs {generate,check}", file=sys.stderr)
        return 2
    text = render()
    if argv == ["generate"]:
        OUTPUT.write_text(text, encoding="utf-8")
        return 0
    if OUTPUT.read_text(encoding="utf-8") != text:
        print(
            f"sheet_glyphs: {OUTPUT} isn't the table of the installed Typst wheel; run task sheet-glyphs",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
