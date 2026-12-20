# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The build123d adapter (spec 016, FR-008, FR-010): a model's ``build`` result as a build123d shape. Importing it
imports build123d, so only a provider whose environment holds build123d does
(``benchhand_kernel.adapters.adapter_for``)."""

from __future__ import annotations

from collections.abc import Mapping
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


def load_shape(path: Path, overrides: Mapping[str, Any] | None = None) -> bd.Shape:
    """Load the model at ``path``, call its ``build`` and return the build123d shape."""
    return shape_of(build_result(path, overrides), path)
