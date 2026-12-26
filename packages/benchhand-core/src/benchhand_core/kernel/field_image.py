# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The von Mises picture of a load case (design-v8.8 §M6.8; M6.8b, bead bhn-bn3w.9.23).

``solver/render`` of ``solver-calculix`` draws one PNG for each load case of each made part, of the finest mesh level
it solved, and says in it the level, ``converged`` or ``not converged``, the displacement's scale factor and the model's
label [C-31]. It is asked for when a solver is present and is the build's planned output
``analysis/<PN>/<case>.png`` once it is verified, cached with the case's solve, listed in the receipt, shown in
``report/index.html`` and named in the PDF. It is a picture for a person: no check reads it and it earns no credit, so
nothing here reaches ``checks.json``.

The PNG holds the lines it says as a JSON array in its ``benchhand-caption`` text chunk. :func:`caption_of` reads them
back, so the report and a cache hit say what the picture says without asking the provider again."""

from __future__ import annotations

import json
import struct
import zlib
from dataclasses import dataclass
from typing import Final

from benchhand_core.checks.fea import LABEL

__all__ = [
    "ANALYSIS_DIR",
    "CAPTION_KEY",
    "MAX_IMAGE_BYTES",
    "FieldImage",
    "Png",
    "asked_caption",
    "caption_of",
    "image_role",
    "is_image_role",
    "read_png",
    "says_what_was_asked",
    "scale_line",
]

ANALYSIS_DIR: Final = "analysis"
CAPTION_KEY: Final = b"benchhand-caption"
PNG_SIGNATURE: Final = b"\x89PNG\r\n\x1a\n"
MAX_IMAGE_BYTES: Final = 16 * 1024**2
"""The most bytes of one picture the build takes: an 800 by 600 PNG is a few hundred KiB."""
MAX_SIDE: Final = 4096
"""The most pixels one side of a picture may have: the built-in renderer draws 800 by 600."""
_CAPTION_LINES: Final = 4
_LINE_MAX: Final = 200
"""The most characters of a line a picture says, which is the report's bound of a caption line."""
_IHDR_BYTES: Final = 13


@dataclass(frozen=True)
class FieldImage:
    """One picture: its verified bytes and the lines it says."""

    data: bytes
    caption: tuple[str, ...]


def image_role(pn: str, case: str) -> str:
    """The role, and so the path in the build tree, of the picture of ``case`` of ``pn``."""
    return f"{ANALYSIS_DIR}/{pn}/{case}.png"


def is_image_role(role: str) -> bool:
    """Whether ``role`` is a picture's: a path ``analysis/<PN>/<case>.png``."""
    parts = role.split("/")
    return len(parts) == 3 and parts[0] == ANALYSIS_DIR and parts[2].endswith(".png")  # noqa: PLR2004


def asked_caption(level: int, converged: bool) -> tuple[str, str]:
    """The first two lines and the last the core asked the picture to say, with the scale factor between them: the
    level, whether the study converged, and the model's label. The picture's own lines must start and end so."""
    return f"mesh level {level}", "converged" if converged else "not converged"


@dataclass(frozen=True)
class Png:
    """What a PNG's own bytes say: its size in pixels and the lines of its one caption chunk."""

    width: int
    height: int
    caption: tuple[str, ...]


def scale_line(scale: float) -> str:
    """The line a picture says about the displacement's scale factor ``scale``: the one line the core derives from
    the reply's ``scaleFactor``, so no other text can stand in its place."""
    return f"displacement scale x{scale:.4g}"


def read_png(png: bytes) -> Png | None:
    """``png`` read as a PNG the build takes, or None: at most :data:`MAX_IMAGE_BYTES`, the signature, then ``IHDR``
    first with a size in pixels of at most :data:`MAX_SIDE` each way, one run of consecutive ``IDAT`` chunks whose
    data is the deflate stream of the rows the header names and no more, each row opening with a filter type 0 to 4, one ``benchhand-caption`` text chunk and ``IEND`` last,
    every chunk with its CRC. A file of a caption and no image is none."""
    if not png.startswith(PNG_SIGNATURE) or not 0 < len(png) <= MAX_IMAGE_BYTES:
        return None
    chunks = _chunks(png)
    if chunks is None or len(chunks) < 3 or chunks[0][0] != b"IHDR" or chunks[-1] != (b"IEND", b""):  # noqa: PLR2004
        return None
    size = _size(chunks[0][1])
    at = [index for index, (kind, _) in enumerate(chunks) if kind == b"IDAT"]
    if size is None or not at or at != list(range(at[0], at[-1] + 1)):
        return None
    data = b"".join(chunks[index][1] for index in at)
    raw = _inflated(data, _raw_size(chunks[0][1], size))
    if raw is None or not _rows_filtered(raw, size[1]):
        return None
    if any(kind == b"IHDR" for kind, _ in chunks[1:]):
        return None
    lines = _caption_of(chunks)
    return None if lines is None else Png(size[0], size[1], lines)


def _chunks(png: bytes) -> list[tuple[bytes, bytes]] | None:
    """Each ``(type, body)`` of ``png`` after its signature, ending with its ``IEND``, each with a good CRC; None
    for a chunk cut short, with a wrong CRC or after the ``IEND``."""
    found: list[tuple[bytes, bytes]] = []
    at = len(PNG_SIGNATURE)
    while at + 12 <= len(png):  # noqa: PLR2004 - a chunk is its length, type, body and CRC
        (size,) = struct.unpack(">I", png[at : at + 4])
        end = at + 8 + size
        if end + 4 > len(png):
            return None
        kind, body = png[at + 4 : at + 8], png[at + 8 : end]
        if struct.unpack(">I", png[end : end + 4])[0] != zlib.crc32(kind + body):
            return None
        found.append((kind, body))
        at = end + 4
        if kind == b"IEND":
            return found if at == len(png) else None
    return None


_LAST_FILTER: Final = 4
"""The highest PNG row filter type: none, sub, up, average and the predictor (type 4)."""

_CHANNELS: Final = {0: (1, (1, 2, 4, 8, 16)), 2: (3, (8, 16)), 4: (2, (8, 16)), 6: (4, (8, 16))}
"""The channels of each PNG colour type that needs no palette, and the bit depths it allows."""


def _size(header: bytes) -> tuple[int, int] | None:
    """The width and height ``IHDR``'s ``header`` names, when it is a non-interlaced, deflate-compressed image of a
    colour type and bit depth PNG allows and each side is 1 to :data:`MAX_SIDE`; else None."""
    if len(header) != _IHDR_BYTES:
        return None
    width, height, depth, colour, compression, filtering, interlace = struct.unpack(">IIBBBBB", header)
    channels = _CHANNELS.get(colour)
    if channels is None or depth not in channels[1] or (compression, filtering, interlace) != (0, 0, 0):
        return None
    ok = 0 < width <= MAX_SIDE and 0 < height <= MAX_SIDE
    return (width, height) if ok else None


def _raw_size(header: bytes, size: tuple[int, int]) -> int:
    """The bytes the rows of the image ``header`` names hold once inflated: each row a filter byte and its pixels."""
    depth, colour = header[8], header[9]
    bits = _CHANNELS[colour][0] * depth
    return size[1] * (1 + (size[0] * bits + 7) // 8)


def _inflated(data: bytes, expected: int) -> bytes | None:
    """``data`` inflated, when it is a whole deflate stream that gives exactly ``expected`` bytes, read no further
    than that; else None."""
    inflater = zlib.decompressobj()
    try:
        raw = inflater.decompress(data, expected + 1)
    except zlib.error:
        return None
    return raw if len(raw) == expected and inflater.eof and not inflater.unused_data else None


def _rows_filtered(raw: bytes, height: int) -> bool:
    """Whether each of the ``height`` rows of ``raw`` opens with one of the five filter types PNG defines, 0 to 4."""
    row = len(raw) // height
    return all(raw[index * row] <= _LAST_FILTER for index in range(height))


def _caption_of(chunks: list[tuple[bytes, bytes]]) -> tuple[str, ...] | None:
    found = [body[len(CAPTION_KEY) + 1 :] for kind, body in chunks if _is_caption(kind, body)]
    if len(found) != 1:
        return None
    try:
        lines = json.loads(found[0])
    except ValueError:
        return None
    ok = (
        isinstance(lines, list)
        and len(lines) == _CAPTION_LINES
        and all(isinstance(each, str) and len(each) <= _LINE_MAX for each in lines)
    )
    return tuple(lines) if ok else None


def _is_caption(kind: bytes, body: bytes) -> bool:
    return kind == b"tEXt" and body.startswith(CAPTION_KEY + b"\0")


def caption_of(png: bytes) -> tuple[str, ...] | None:
    """The lines ``png`` says in its ``benchhand-caption`` text chunk, or None when it isn't a PNG :func:`read_png`
    takes that has exactly one, holding a JSON array of four strings."""
    found = read_png(png)
    return None if found is None else found.caption


def says_what_was_asked(lines: tuple[str, ...], level: int, converged: bool, scale: float) -> bool:
    """Whether ``lines`` are exactly what the core asked the picture to say: the level, the convergence, the line of
    the displacement's ``scale`` factor and the label. Another third line, such as a claim about the whole part,
    is none."""
    first = asked_caption(level, converged)
    return lines[:2] == first and lines[2] == scale_line(scale) and lines[-1] == LABEL
