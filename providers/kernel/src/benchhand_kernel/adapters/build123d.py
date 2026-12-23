# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The build123d adapter (spec 016, FR-008, FR-010, FR-027): a model's ``build`` result as a build123d shape, and
the binding of build123d's text to the pinned font. Importing it imports build123d, so only a provider whose
environment holds build123d does (``benchhand_kernel.adapters.adapter_for``)."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import build123d as bd

from benchhand_kernel.model import ModelError, build_result

KERNEL = "build123d"


def shape_of(result: Any, path: Path) -> bd.Shape:
    """The shape of a build result: a ``Shape``, or the part of a ``BuildPart`` the model returned."""
    if isinstance(result, bd.Shape):
        return result
    if isinstance(result, bd.BuildPart) and result.part is not None:
        return result.part
    raise ModelError(f"{path}: build returned a {type(result).__name__}, not a build123d shape or BuildPart")


def load_shape(path: Path, parameters: Mapping[str, Any] | None = None) -> bd.Shape:
    """Load the model at ``path``, call its ``build`` with exactly ``parameters`` and return the build123d shape."""
    return shape_of(build_result(path, parameters), path)


def bind_font(check: Callable[[Any, str], None]) -> Callable[[], None]:
    """Have ``Compound.resolve_font``, which ``Text`` and ``Compound.make_text`` call, pass the font file it resolved
    to ``check``, and give the function that undoes it. build123d resolves a ``font_path`` that doesn't load, and
    one that names no file, to a system font, so the check runs on the file it resolved
    (``benchhand_kernel.fonts.bound``)."""
    owner = bd.Compound
    original = owner.__dict__["resolve_font"]
    function = original.__func__

    def resolve_font(*args: Any, **kwargs: Any) -> Any:
        resolved = function(*args, **kwargs)
        check(resolved[1], "Text")
        return resolved

    owner.resolve_font = staticmethod(resolve_font)

    def undo() -> None:
        owner.resolve_font = original

    return undo
