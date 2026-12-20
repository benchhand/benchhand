# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The pinned font of a build (spec 016, FR-027, FR-070; security review S5 and S6; prototype ``cadmodel.fonts``).

A model that draws text must name its font file: no system font is ever used, because the same model would then
build another shape on another machine. The build passes the record's pinned font to the model's ``build`` and to
a manufacturing state's ``build_manufacture`` alike, as ``params["font_path"]``, so a hook that draws text has the
font the first one had.

- ``refuse_without_font_path`` reads a model's source and refuses a ``text`` call that passes no font file path,
  ``fontPath=`` in CadQuery's ``Workplane.text`` and ``font_path=`` in build123d's ``Text``, with ``kernel.font_refused``
  and the line. A model with text and a request with no pinned font is refused the same way.
- ``prepare`` reads the request's font once, as a bounded copy, checks its sha256, writes that copy into the part's
  scratch folder and loads it in OCCT. The kernel gets the copy, never the path the request names, so a font that is
  saved again mid-build changes nothing. A font that is missing, unreadable, differs from its hash or doesn't load is
  ``kernel.font_unusable``."""

from __future__ import annotations

import ast
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from benchhand_kernel.inputs import InputError, materialize, read_verified

CODE_UNUSABLE = "kernel.font_unusable"
CODE_REFUSED = "kernel.font_refused"
FONT_PARAM = "font_path"
"""The key a model reads its font file from in ``params``."""
PATH_KEYWORDS = ("fontPath", "font_path")
FACE_SIZE_MM = 10.0


class FontError(Exception):
    """A font the build refuses. ``code`` is ``kernel.font_refused`` or ``kernel.font_unusable``."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _is_text_call(call: ast.Call) -> bool:
    function = call.func
    name = function.attr if isinstance(function, ast.Attribute) else getattr(function, "id", "")
    return name in ("text", "Text")


def text_calls(model: Path) -> list[ast.Call]:
    """The calls of ``model`` that draw text: a ``.text(...)`` of CadQuery and a ``Text(...)`` of build123d. A model
    that doesn't parse has none here: running it reports its syntax error with its own line."""
    try:
        tree = ast.parse(model.read_bytes(), filename=str(model))
    except (SyntaxError, ValueError, OSError):
        return []
    return [node for node in ast.walk(tree) if isinstance(node, ast.Call) and _is_text_call(node)]


def refuse_without_font_path(model: Path, font: Mapping[str, Any] | None) -> None:
    """``FontError`` (``kernel.font_refused``) for a text call with no font file path, and for a model with text when
    the request pins no font."""
    calls = text_calls(model)
    for call in calls:
        if not any(keyword.arg in PATH_KEYWORDS for keyword in call.keywords):
            raise FontError(
                CODE_REFUSED, f"{model.name}:{call.lineno}: text() must pass an explicit font file path"
            )
    if calls and font is None:
        raise FontError(
            CODE_REFUSED, f"{model.name} draws text and the request pins no font: no system font is used"
        )


def _loads(path: Path) -> bool:
    from OCP import NCollection  # noqa: PLC0415
    from OCP.StdPrs import StdPrs_BRepFont  # noqa: PLC0415

    text = (
        getattr(NCollection, "NCollection_Utf8String", None) or NCollection.NCollection_String
    )  # OCP 7.9 or 8
    return bool(StdPrs_BRepFont().Init(text(str(path)), FACE_SIZE_MM, 0))


def prepare(font: Mapping[str, Any] | None, scratch: Path) -> Path | None:
    """The verified copy of the pinned ``font`` in ``scratch``, or None when the request pins none. ``FontError``
    (``kernel.font_unusable``) when the font is missing, unreadable, too large, differs from its sha256 or doesn't
    load in OCCT."""
    if font is None:
        return None
    try:
        data = read_verified(font["path"], font["sha256"], "the pinned font")
    except InputError as error:
        raise FontError(CODE_UNUSABLE, f"{error} ({error.code})") from None
    copy = materialize(data, scratch / "font", "font.ttf")
    if not _loads(copy):
        raise FontError(CODE_UNUSABLE, "the pinned font doesn't load in the kernel")
    return copy
