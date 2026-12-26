# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A PNG as ``solver/render`` writes one, without drawing: a one-pixel image that holds the lines it says in its
``benchhand-caption`` text chunk (M6.8b), for the stand-in solver of the build tests."""

from __future__ import annotations

import json
import struct
import zlib
from collections.abc import Sequence

from benchhand_core.checks.fea import LABEL

SIGNATURE = b"\x89PNG\r\n\x1a\n"


def _chunk(kind: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))


def caption(level: int, converged: bool, scale: float = 5.04) -> list[str]:
    return [
        f"mesh level {level}",
        "converged" if converged else "not converged",
        f"displacement scale x{scale:.4g}",
        LABEL,
    ]


def caption_chunk(lines: Sequence[str]) -> bytes:
    return _chunk(b"tEXt", b"benchhand-caption\0" + json.dumps(list(lines)).encode("ascii"))


def field_png(
    lines: Sequence[str], pixel: int = 0, size: tuple[int, int] = (1, 1), row_filter: int = 0
) -> bytes:
    """A PNG of ``size`` pixels, all of grey ``pixel``, each row with filter type ``row_filter``, whose text chunk
    holds ``lines``."""
    width, height = size
    header = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    data = zlib.compress((bytes([row_filter]) + bytes([pixel]) * width) * height)
    return (
        SIGNATURE
        + _chunk(b"IHDR", header)
        + caption_chunk(lines)
        + _chunk(b"IDAT", data)
        + _chunk(b"IEND", b"")
    )


def caption_only_png(lines: Sequence[str]) -> bytes:
    """What a renderer that drew nothing could hand over: the signature, the text chunk and ``IEND``."""
    return SIGNATURE + caption_chunk(lines) + _chunk(b"IEND", b"")
