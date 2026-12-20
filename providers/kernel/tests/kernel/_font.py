# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A TrueType font of three block letters, written byte for byte from this file, for the kernel suites' text cases
(spec 016, FR-027). It is no one's typeface: ``L`` is a bar with a foot, ``M`` an arch, ``P`` a flag with a hole in
it, and ``space`` is empty. Every outline is one simple polygon with straight sides, so the solid a model cuts from
it is valid in both kernels, which a stroke font's overlapping outlines are not. The file holds the seven tables
FreeType needs to load a face, and a ``name`` table with the family ``Benchhand Test``: OCCT's font manager, which
both kernels ask before they draw, takes no face without a family name, and each kernel then draws with a system
font instead."""

from __future__ import annotations

import struct
from pathlib import Path

UNITS = 1000
GLYPHS: list[tuple[int, int, list[list[tuple[int, int]]]]] = [
    # (code point, advance, contours): the outer contour runs clockwise and a hole counter-clockwise
    (0x20, 300, []),
    (0x4C, 700, [[(100, 0), (100, 700), (250, 700), (250, 150), (600, 150), (600, 0)]]),
    (0x4D, 800, [[(100, 0), (100, 700), (700, 700), (700, 0), (550, 0), (550, 550), (250, 550), (250, 0)]]),
    (
        0x50,
        700,
        [
            [(100, 0), (100, 700), (600, 700), (600, 300), (250, 300), (250, 0)],
            [(250, 450), (450, 450), (450, 550), (250, 550)],
        ],
    ),
]
NOTDEF = (500, [[(50, 0), (50, 700), (450, 700), (450, 0)]])
NAMES = {1: "Benchhand Test", 2: "Regular", 4: "Benchhand Test Regular", 6: "BenchhandTest-Regular"}
"""The ``name`` records: family, subfamily, full name and PostScript name."""


def _glyph(contours: list[list[tuple[int, int]]]) -> bytes:
    if not contours:
        return b""
    points = [point for contour in contours for point in contour]
    xs, ys = [x for x, _ in points], [y for _, y in points]
    ends, count = [], 0
    for contour in contours:
        count += len(contour)
        ends.append(count - 1)
    head = struct.pack(">hhhhh", len(contours), min(xs), min(ys), max(xs), max(ys))
    body = b"".join(struct.pack(">H", end) for end in ends) + struct.pack(">H", 0)
    body += bytes([1] * len(points))
    previous = 0
    for value in xs:
        body += struct.pack(">h", value - previous)
        previous = value
    previous = 0
    for value in ys:
        body += struct.pack(">h", value - previous)
        previous = value
    return head + body + b"\0" * (-len(head + body) % 4)


def _cmap() -> bytes:
    codes = [code for code, _, _ in GLYPHS]
    segments = len(codes) + 1
    search = 2 * 2 ** (segments.bit_length() - 1)
    subtable = struct.pack(
        ">HHHHHHH",
        4,
        16 + 8 * segments,
        0,
        2 * segments,
        search,
        segments.bit_length() - 1,
        2 * segments - search,
    )
    subtable += b"".join(struct.pack(">H", code) for code in codes) + struct.pack(">H", 0xFFFF)
    subtable += struct.pack(">H", 0)
    subtable += b"".join(struct.pack(">H", code) for code in codes) + struct.pack(">H", 0xFFFF)
    subtable += b"".join(
        struct.pack(">h", index + 1 - code) for index, code in enumerate(codes)
    ) + struct.pack(">h", 1)
    subtable += struct.pack(">H", 0) * segments
    return struct.pack(">HHHHI", 0, 1, 3, 1, 12) + subtable


def _name() -> bytes:
    """A format 0 ``name`` table of ``NAMES``, for Windows, Unicode BMP, US English, in UTF-16BE."""
    strings = [(number, text.encode("utf-16-be")) for number, text in sorted(NAMES.items())]
    header = struct.pack(">HHH", 0, len(strings), 6 + 12 * len(strings))
    records, storage = b"", b""
    for number, data in strings:
        records += struct.pack(">HHHHHH", 3, 1, 0x409, number, len(data), len(storage))
        storage += data
    return header + records + storage


def font_bytes(named: bool = True) -> bytes:
    """The font as a ``.ttf`` file's bytes; with ``named`` false, without its ``name`` table, which FreeType loads and
    OCCT's font manager refuses."""
    glyphs = [NOTDEF[1], *(contours for _, _, contours in GLYPHS)]
    advances = [NOTDEF[0], *(advance for _, advance, _ in GLYPHS)]
    outlines = [_glyph(contours) for contours in glyphs]
    offsets = [0]
    for outline in outlines:
        offsets.append(offsets[-1] + len(outline))
    boxes = [(100, 0)] * len(glyphs)
    tables = {
        b"cmap": _cmap(),
        b"glyf": b"".join(outlines),
        b"head": struct.pack(
            ">IIIIHHqqhhhhHHhhh",
            0x00010000,
            0x00010000,
            0,
            0x5F0F3CF5,
            0,
            UNITS,
            0,
            0,
            0,
            0,
            800,
            700,
            0,
            8,
            2,
            1,
            0,
        ),
        b"hhea": struct.pack(
            ">IhhhHhhhhhhhhhhhH",
            0x00010000,
            800,
            -200,
            0,
            max(advances),
            0,
            0,
            800,
            1,
            0,
            0,
            0,
            0,
            0,
            0,
            0,
            len(glyphs),
        ),
        b"hmtx": b"".join(
            struct.pack(">Hh", advance, left) for advance, (left, _) in zip(advances, boxes, strict=True)
        ),
        b"loca": b"".join(struct.pack(">I", offset) for offset in offsets),
        b"maxp": struct.pack(
            ">IHHHHHHHHHHHHHH", 0x00010000, len(glyphs), 8, 2, 0, 0, 2, 0, 0, 0, 0, 0, 0, 0, 0
        ),
        b"name": _name(),
    }
    if not named:
        del tables[b"name"]
    count = len(tables)
    search = 16 * 2 ** (count.bit_length() - 1)
    out = struct.pack(">IHHHH", 0x00010000, count, search, count.bit_length() - 1, 16 * count - search)
    offset = 12 + 16 * count
    body = b""
    for tag, data in sorted(tables.items()):
        out += tag + struct.pack(">III", 0, offset + len(body), len(data))
        body += data + b"\0" * (-len(data) % 4)
    return out + body


def write_font(path: Path, named: bool = True) -> Path:
    """Write the font to ``path`` and give the path."""
    path.write_bytes(font_bytes(named))
    return path
