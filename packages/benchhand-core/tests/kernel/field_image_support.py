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


def field_png(lines: Sequence[str], pixel: int = 0) -> bytes:
    """A PNG whose one pixel is ``pixel`` and whose text chunk holds ``lines``."""
    header = struct.pack(">IIBBBBB", 1, 1, 8, 0, 0, 0, 0)
    text = b"benchhand-caption\0" + json.dumps(list(lines)).encode("ascii")
    data = zlib.compress(bytes([0, pixel]))
    return (
        SIGNATURE
        + _chunk(b"IHDR", header)
        + _chunk(b"tEXt", text)
        + _chunk(b"IDAT", data)
        + _chunk(b"IEND", b"")
    )
