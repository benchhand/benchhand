# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A leaf's placement and identity in an exported tree (spec 016, FR-021; spec 006 FR-012, FR-052), kernel-free.

A placement is a 4x4 row-major matrix of 16 numbers, the rotation in the upper left 3x3 and the translation in
millimetres in the last column. ``rigid`` refuses a matrix that isn't a rotation with a translation, because a
STEP placement and a glTF node can't hold a scale or a shear; nothing is rounded to make one fit. A leaf whose
``occurrence`` is its part number in lower case is an implicit occurrence (``benchhand_core.kernel.trees``), and
its identity is the part number alone, as spec 006 FR-052 names it: any other leaf is ``PN@occurrence``."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any

TOLERANCE = 1e-6
Rotation = tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]
Vector = tuple[float, float, float]


class PlacementError(ValueError):
    """A placement that isn't a rotation and a translation."""


def identity(leaf: Mapping[str, Any]) -> str:
    """The stable identity of a leaf: ``PN`` for an implicit occurrence, else ``PN@occurrence``."""
    pn, occurrence = leaf["pn"], leaf["occurrence"]
    return pn if occurrence == pn.lower() else f"{pn}@{occurrence}"


def rigid(placement: Sequence[float], who: str) -> tuple[Rotation, Vector]:
    """The rotation and the translation of ``placement``. ``PlacementError`` naming ``who`` when the matrix has
    a non-finite number, a last row other than 0 0 0 1, or a 3x3 block that isn't a proper rotation."""
    if len(placement) != 16 or not all(math.isfinite(value) for value in placement):
        raise PlacementError(f"the placement of {who} isn't 16 finite numbers")
    rows = [list(placement[offset : offset + 4]) for offset in (0, 4, 8, 12)]
    if any(abs(a - b) > TOLERANCE for a, b in zip(rows[3], (0.0, 0.0, 0.0, 1.0), strict=True)):
        raise PlacementError(f"the placement of {who} has a last row other than 0 0 0 1")
    rotation = tuple(tuple(row[:3]) for row in rows[:3])
    for i in range(3):
        for j in range(3):
            dot = sum(rotation[i][k] * rotation[j][k] for k in range(3))
            if abs(dot - (1.0 if i == j else 0.0)) > TOLERANCE:
                raise PlacementError(f"the placement of {who} isn't a rotation: it scales or shears")
    (a, b, c), (d, e, f), (g, h, i) = rotation
    if a * (e * i - f * h) - b * (d * i - f * g) + c * (d * h - e * g) < 0:
        raise PlacementError(f"the placement of {who} mirrors the part")
    return rotation, (rows[0][3], rows[1][3], rows[2][3])  # type: ignore[return-value]


def is_identity(rotation: Rotation, translation: Vector) -> bool:
    """Whether the rotation and the translation place nothing."""
    flat = [value for row in rotation for value in row] + list(translation)
    return all(
        abs(value - want) <= TOLERANCE
        for value, want in zip(flat, (1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0), strict=True)
    )
