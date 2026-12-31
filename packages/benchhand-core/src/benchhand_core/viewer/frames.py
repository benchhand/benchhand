# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The transforms of a scene GLB's nodes, as a viewer reads them, and those the scene pins (M6.3b; PR #1464 review r1).

The page poses a joint about its parent occurrence's world matrix as three.js gives it, so the host holds each
occurrence's and each joint frame's world matrix to the scene before the page is written:

- :func:`local` is a node's own matrix as glTF 2.0 and three.js's ``GLTFLoader`` read it: its ``matrix`` when it
  has one, else its ``translation``, ``rotation`` and ``scale``, composed as three.js composes them, and an error
  for a value that isn't the numbers glTF gives it. A node's world matrix is the product of those from the scene's
  root down (:func:`product`).
- :func:`rigid` is whether that matrix is a rigid placement, the only kind the kernel writes: a rotation, a translation
  and a scale of one. The host refuses any node that isn't, so that the product of the nodes' matrices is the matrix
  three.js draws (its loader decomposes each into a position, a quaternion and a scale), and so that the page's
  joint placement, which composes a new local matrix, cannot introduce a shear.
- :func:`pinned` is the world matrix the scene GLB gives a frame placed by a leaf's placement, a 4x4 row-major
  matrix in mm, Z up, with its origin at ``origin`` mm of that placement: ``C M C^-1``, where ``C`` turns (x, y, z)
  mm into (x, z, -y) / 1000 metres, as ``benchhand_kernel.assembly_glb.to_gltf`` writes it.
- :func:`near` allows for the kernel's rounding: it writes each entry to 9 decimals."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence

__all__ = ["IDENTITY", "RIGID", "UNIT", "WITHIN", "Matrix", "local", "near", "pinned", "product", "rigid"]

type Matrix = tuple[tuple[float, ...], ...]
"""A 4x4 matrix, row-major."""

IDENTITY: Matrix = tuple(tuple(1.0 if row == col else 0.0 for col in range(4)) for row in range(4))
WITHIN = 1e-8
"""How far an entry of a node's world matrix may lie from the scene's: twenty times the half unit of the 9 decimals the
kernel writes (``benchhand_kernel.assembly_glb.DIGITS``), so 10 nm of a translation, in metres."""
_TRS = (
    ("translation", 3, (0.0, 0.0, 0.0)),
    ("rotation", 4, (0.0, 0.0, 0.0, 1.0)),
    ("scale", 3, (1.0, 1.0, 1.0)),
)
RIGID = 2e-9
"""How far a node's rotation may lie from orthonormal, and its determinant from one: the 9 decimals the kernel writes
each entry to leave a rotation up to 1.7e-9 off (measured over 20 000 random rotations), so a little over that."""
UNIT = 1e-9
"""How far a node's ``scale`` may lie from one."""
_UP = ((1.0, 0.0, 0.0), (0.0, 0.0, 1.0), (0.0, -1.0, 0.0))
"""``C``'s turn: (x, y, z), Z up, into (x, z, -y), Y up."""


def _numbers(value: object, count: int) -> bool:
    return (
        isinstance(value, list)
        and len(value) == count
        and all(
            isinstance(each, int | float) and not isinstance(each, bool) and math.isfinite(each)
            for each in value
        )
    )


def _compose(translation: Sequence[float], rotation: Sequence[float], scale: Sequence[float]) -> Matrix:
    """``Matrix4.compose`` of three.js: a translation, a quaternion (x, y, z, w) and a scale."""
    x, y, z, w = rotation
    xx, xy, xz = x * 2 * x, x * 2 * y, x * 2 * z
    yy, yz, zz = y * 2 * y, y * 2 * z, z * 2 * z
    wx, wy, wz = w * 2 * x, w * 2 * y, w * 2 * z
    sx, sy, sz = scale
    return (
        ((1 - (yy + zz)) * sx, (xy - wz) * sy, (xz + wy) * sz, translation[0]),
        ((xy + wz) * sx, (1 - (xx + zz)) * sy, (yz - wx) * sz, translation[1]),
        ((xz - wy) * sx, (yz + wx) * sy, (1 - (xx + yy)) * sz, translation[2]),
        (0.0, 0.0, 0.0, 1.0),
    )


def local(node: Mapping[str, object]) -> Matrix | str:
    """The matrix of ``node`` in its parent's space, or the key whose value isn't the numbers glTF gives it."""
    if "matrix" in node:
        matrix = node["matrix"]
        if not _numbers(matrix, 16):
            return "matrix"
        column_major: list[float] = matrix  # type: ignore[assignment]
        return tuple(tuple(float(column_major[col * 4 + row]) for col in range(4)) for row in range(4))
    given: list[Sequence[float]] = []
    for key, count, default in _TRS:
        value = node.get(key, list(default))
        if not _numbers(value, count):
            return key
        given.append(value)  # type: ignore[arg-type]
    return _compose(*given)


def rigid(node: Mapping[str, object], matrix: Matrix) -> bool:
    """Whether ``matrix``, the :func:`local` of ``node``, is a rigid placement: a rotation that is orthonormal with a
    determinant of +1, a translation that is finite, and a scale of one, with no shear and no perspective."""
    scale: Sequence[float] = node.get("scale", (1.0, 1.0, 1.0))  # type: ignore[assignment]  # numbers, by `local`
    scaled = "matrix" not in node and any(abs(each - 1.0) > UNIT for each in scale)
    if scaled or any(abs(a - b) > UNIT for a, b in zip(matrix[3], IDENTITY[3], strict=True)):
        return False
    columns = [[matrix[row][col] for row in range(3)] for col in range(3)]
    gram = all(
        abs(sum(a * b for a, b in zip(columns[i], columns[j], strict=True)) - (i == j)) <= RIGID
        for i in range(3)
        for j in range(i, 3)
    )
    x, y, z = columns
    det = sum(x[i] * (y[(i + 1) % 3] * z[(i + 2) % 3] - y[(i + 2) % 3] * z[(i + 1) % 3]) for i in range(3))
    return gram and abs(det - 1.0) <= RIGID


def product(left: Matrix, right: Matrix) -> Matrix:
    return tuple(tuple(sum(left[i][k] * right[k][j] for k in range(4)) for j in range(4)) for i in range(4))


def pinned(placement: Sequence[float], origin: Sequence[float] = (0.0, 0.0, 0.0)) -> Matrix:
    """The glTF world matrix, metres and Y up, of the frame at ``origin`` mm of ``placement``, a leaf's 4x4 row-major
    placement in mm, Z up, turned as the placement is."""
    rows = [placement[offset : offset + 4] for offset in (0, 4, 8)]
    at = [sum(rows[i][k] * origin[k] for k in range(3)) + rows[i][3] for i in range(3)]
    turned = [[sum(_UP[i][k] * rows[k][j] for k in range(3)) for j in range(3)] for i in range(3)]
    moved = [[sum(turned[i][k] * _UP[j][k] for k in range(3)) for j in range(3)] for i in range(3)]
    shifted = [sum(_UP[i][k] * at[k] for k in range(3)) / 1000.0 for i in range(3)]
    return (*(tuple([*moved[i], shifted[i]]) for i in range(3)), (0.0, 0.0, 0.0, 1.0))


def near(found: Matrix, wanted: Matrix) -> bool:
    """Whether ``found`` is ``wanted`` to the kernel's rounding, entry by entry."""
    return all(
        abs(a - b) <= WITHIN
        for row, want in zip(found, wanted, strict=True)
        for a, b in zip(row, want, strict=True)
    )
