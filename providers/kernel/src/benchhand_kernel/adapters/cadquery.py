# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The CadQuery adapter (spec 016, FR-008, FR-027): a model's ``build`` result as a CadQuery shape, and the binding
of CadQuery's text to the pinned font. Importing it imports CadQuery, so only a provider whose environment holds
CadQuery does (``benchhand_kernel.adapters.adapter_for``)."""

from __future__ import annotations

import inspect
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import cadquery as cq

from benchhand_kernel.model import ModelError, build_result

KERNEL = "cadquery"


def shape_of(result: Any, path: Path) -> cq.Shape:
    """The shape of a build result: a ``Shape``, or the shapes of a ``Workplane`` (one, or a compound of them)."""
    if isinstance(result, cq.Shape):
        return result
    if isinstance(result, cq.Workplane):
        shapes = [each for each in result.vals() if isinstance(each, cq.Shape)]
        if shapes and len(shapes) == len(result.vals()):
            return shapes[0] if len(shapes) == 1 else cq.Compound.makeCompound(shapes)
        raise ModelError(
            f"{path}: build returned a Workplane that holds no shape, or holds something else too"
        )
    raise ModelError(f"{path}: build returned a {type(result).__name__}, not a CadQuery shape or Workplane")


def load_shape(path: Path, parameters: Mapping[str, Any] | None = None) -> cq.Shape:
    """Load the model at ``path``, call its ``build`` with exactly ``parameters`` and return the CadQuery shape."""
    return shape_of(build_result(path, parameters), path)


def bind_font(check: Callable[[Any, str], None]) -> Callable[[], None]:
    """Have ``Compound.makeText``, which ``Workplane.text`` calls, pass its ``fontPath`` to ``check`` before it draws,
    and give the function that undoes it. CadQuery falls back to a system font when the path doesn't load, so the
    check runs on the argument itself (``benchhand_kernel.fonts.bound``)."""
    owner = cq.Compound
    original = owner.__dict__["makeText"]
    function = original.__func__
    signature = inspect.signature(function)

    def make_text(cls: Any, *args: Any, **kwargs: Any) -> Any:
        check(signature.bind(cls, *args, **kwargs).arguments.get("fontPath"), "Compound.makeText")
        return function(cls, *args, **kwargs)

    owner.makeText = classmethod(make_text)

    def undo() -> None:
        owner.makeText = original

    return undo
