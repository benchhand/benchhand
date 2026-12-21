# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The pinned font of a part's text, and no other (spec 016, FR-027).

Engraved or embossed text needs one font file the build knows. A hosted build passes the record's pinned font to the
model; a standalone model passes its own font path to :func:`font_path` and gives the result to the kernel's text call
(``font_path=`` in build123d, ``fontPath=`` in CadQuery). No system font is ever used: a part with text and no usable
font file is refused, never given a font the machine happens to have.

``font_path`` refuses, with a :class:`FontError` that names the path, a path that is missing or isn't a regular file,
a file it can't read, a file whose sha256 differs from the one pinned, and a file the kernel can't load as a font.
"""

# OCP comes from the kernel environment the code runs in; the workspace one holds none.
# pyright: reportMissingImports=false

from __future__ import annotations

import hashlib
import os
from pathlib import Path

__all__ = ["FONT_UNUSABLE", "FontError", "font_path"]

FONT_UNUSABLE = "kernel.font_unusable"
"""The finding a refused font is reported with."""
_CHUNK = 1 << 20


class FontError(ValueError):
    """A font that can't be used: ``code`` is ``kernel.font_unusable``, and the message names the path."""

    code = FONT_UNUSABLE


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def _loads(path: Path) -> bool:
    """Whether the kernel's font manager loads ``path`` as a font. It checks that one file: it neither registers it
    nor looks for another."""
    from OCP.Font import Font_FontMgr

    return Font_FontMgr.GetInstance_s().CheckFont(str(path)) is not None


def font_path(path: str | os.PathLike[str] | None, *, sha256: str | None = None) -> str:
    """The absolute path of the font file ``path``, once it is usable, or a :class:`FontError` that names ``path``.

    ``sha256``, when given, is the digest the file must have. ``None`` or an empty path is refused too: a model with
    text must say which font it uses."""
    if path is None or not str(path):
        raise FontError("text needs a font file, but no font path was given; no system font is used")
    given = Path(path)
    if not given.is_file():
        raise FontError(f"font file {given} is missing or is not a regular file; no system font is used")
    try:
        found = _sha256(given)
    except OSError as error:
        raise FontError(f"font file {given} can't be read: {error.strerror or error}") from error
    if sha256 is not None and found != sha256.lower():
        raise FontError(f"font file {given} has sha256 {found}, but {sha256.lower()} is pinned")
    if not _loads(given):
        raise FontError(f"font file {given} doesn't load as a font in the kernel; no system font is used")
    return str(given.resolve())
