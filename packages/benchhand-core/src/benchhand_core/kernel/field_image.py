# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The von Mises picture of a load case (design-v8.8 §M6.8; M6.8b, bead bhn-bn3w.9.23).

``solver/render`` of ``solver-calculix`` draws one PNG for each load case of each made part, of the finest mesh level
it solved, and says in it the level, ``converged`` or ``not converged``, the displacement's scale factor and the model's
label [C-31]. It is planned as the build's output ``analysis/<PN>/<case>.png`` when a solver is present, cached with the
case's solve, listed in the receipt, shown in ``report/index.html`` and named in the PDF. It is a picture for a person:
no check reads it and it earns no credit, so nothing here reaches ``checks.json``.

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
    "FieldImage",
    "asked_caption",
    "says_what_was_asked",
    "caption_of",
    "image_role",
    "is_image_role",
]

ANALYSIS_DIR: Final = "analysis"
CAPTION_KEY: Final = b"benchhand-caption"
PNG_SIGNATURE: Final = b"\x89PNG\r\n\x1a\n"
MAX_IMAGE_BYTES: Final = 16 * 1024**2
"""The most bytes of one picture the build takes: an 800 by 600 PNG is a few hundred KiB."""
_CAPTION_LINES: Final = 4
_IEND: Final = struct.pack(">I", 0) + b"IEND" + struct.pack(">I", zlib.crc32(b"IEND"))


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


def caption_of(png: bytes) -> tuple[str, ...] | None:
    """The lines ``png`` says in its ``benchhand-caption`` text chunk, or None when it isn't a whole PNG that has exactly
    one, holding a JSON array of four strings."""
    if not png.startswith(PNG_SIGNATURE) or not png.endswith(_IEND):
        return None
    found: list[bytes] = []
    at = len(PNG_SIGNATURE)
    while at + 8 <= len(png):
        (size,) = struct.unpack(">I", png[at : at + 4])
        kind, body = png[at + 4 : at + 8], png[at + 8 : at + 8 + size]
        if len(body) != size:
            return None
        if kind == b"tEXt" and body.startswith(CAPTION_KEY + b"\0"):
            found.append(body[len(CAPTION_KEY) + 1 :])
        at += 12 + size
    if len(found) != 1:
        return None
    try:
        lines = json.loads(found[0])
    except ValueError:
        return None
    ok = (
        isinstance(lines, list)
        and len(lines) == _CAPTION_LINES
        and all(isinstance(each, str) for each in lines)
    )
    return tuple(lines) if ok else None


def says_what_was_asked(lines: tuple[str, ...], level: int, converged: bool) -> bool:
    """Whether ``lines`` start with the level and the convergence the core asked for and end with the label."""
    first = asked_caption(level, converged)
    return lines[:2] == first and lines[-1] == LABEL
