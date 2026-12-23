# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A part's print orientation as a matrix (design-v8.7 §6 FDM; M3.20a).

A ``[hints.fdm]`` orientation is a rotation by ``deg`` degrees about ``axis`` (``project/shared``'s
``ProjectRotation``). ``matrix`` gives it as a 3 by 3 matrix ``R`` that turns a point ``p`` into ``R p``, by Rodrigues'
formula, or None for an axis of no length or a value that isn't finite. The export writes the matrix as the 3MF
writes numbers, to six decimals (``rounded``), turns the STL's corners by that rounded matrix, and puts the same
numbers in the 3MF's build item (``transform_numbers``), so the two files place the mesh alike to the last digit."""

from __future__ import annotations

import math
from collections.abc import Sequence

Vertex = tuple[float, float, float]
Matrix = tuple[Vertex, Vertex, Vertex]
"""The rows of ``R``: a point ``p`` turns into ``R p``."""

IDENTITY: Matrix = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))
DECIMALS = 6
"""The decimals the 3MF writes a number with (``threemf``), and so those of the matrix the export applies."""


def _unit(axis: Sequence[float]) -> Vertex | None:
    """``axis`` as a unit vector, None when it has no direction. It is scaled by its largest component first, so a
    tiny but valid axis doesn't underflow to zero."""
    largest = max((abs(each) for each in axis), default=0.0)
    if len(axis) != 3 or not math.isfinite(largest) or largest == 0:
        return None
    x, y, z = (each / largest for each in axis)
    length = math.sqrt(x * x + y * y + z * z)
    return (x / length, y / length, z / length)


def matrix(axis: Sequence[float], deg: float) -> Matrix | None:
    """The rotation by ``deg`` degrees about ``axis``, or None when it can't be applied."""
    unit = _unit(axis)
    if unit is None or not math.isfinite(deg):
        return None
    x, y, z = unit
    angle = math.radians(deg)
    c, s = math.cos(angle), math.sin(angle)
    t = 1 - c
    return (
        (c + x * x * t, x * y * t - z * s, x * z * t + y * s),
        (y * x * t + z * s, c + y * y * t, y * z * t - x * s),
        (z * x * t - y * s, z * y * t + x * s, c + z * z * t),
    )


def rounded(found: Matrix) -> Matrix:
    """``found`` with each entry at ``DECIMALS`` decimals, as the 3MF writes it, and no negative zero."""
    a, b, c = (tuple(round(value, DECIMALS) + 0.0 for value in row) for row in found)
    return ((a[0], a[1], a[2]), (b[0], b[1], b[2]), (c[0], c[1], c[2]))


def transform_numbers(found: Matrix) -> list[float] | None:
    """The twelve numbers of a 3MF ``transform`` that places a mesh as ``found`` turns it, or None for the identity.
    The 3MF multiplies a row vector by its matrix, so its rows are the columns of ``R``, and the translation is 0."""
    if found == IDENTITY:
        return None
    return [found[row][column] for column in range(3) for row in range(3)] + [0.0, 0.0, 0.0]


def turn(vertices: Sequence[Sequence[float]], found: Matrix) -> list[Vertex]:
    """Each vertex turned by ``found``."""
    (a, b, c), (d, e, f), (g, h, i) = found
    return [(a * x + b * y + c * z, d * x + e * y + f * z, g * x + h * y + i * z) for x, y, z in vertices]
