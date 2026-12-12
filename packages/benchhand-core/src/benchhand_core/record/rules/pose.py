# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The net pose of a composed placement (spec 006 FR-012): its placements, outermost first, as one rotation and
one translation.

A placement is x -> R x + t, its rotation an axis and an angle (`contracts/record/assembly.tsp`, `placement`).
Composing an outer pose A with an inner placement P gives R = R_A R_P and t = t_A + R_A t_P. While no rotation
applies, the translations add exactly, as the decimals the record wrote; once one does, the pose is in floating
point and compares to the identity within `POSE_TOLERANCE`.

Stated limit: the pose is defended against crashing, not against imprecision. A chain whose composition leaves
the float range, or isn't finite, has no pose and fails the frame check closed. Within the float range, a
translation large enough that float rounding exceeds `POSE_TOLERANCE` can read as off the identity, or on it,
when exact arithmetic would say otherwise. Such a record is written by the project's own user and misleads only
that user, and the constitution's single-user threat model (as spec 003 FR-063 applies it) doesn't defend a user
from their own record, so no bound on magnitude or precision is enforced here.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from fractions import Fraction

from benchhand_contracts.models.record import assembly_schema

# A fixed bound, not a setting: the largest translation (mm) and the largest rotation (sine of half the angle)
# still read as the identity, and the smallest axis length still read as an axis.
POSE_TOLERANCE = 1e-9

Quaternion = tuple[float, float, float, float]
"""A unit quaternion (w, x, y, z)."""

Translation = tuple[Fraction | float, Fraction | float, Fraction | float]
"""In mm: each a Fraction while no rotation applies, else a float."""


@dataclass(frozen=True)
class NetPose:
    # None when no placement in the chain turns, so the translation is exact.
    rotation: Quaternion | None
    translation: Translation

    @property
    def identity(self) -> bool:
        """Placed with no translation and no rotation: exactly, while no rotation applies, else within the
        tolerance."""
        if self.rotation is None:
            return all(value == 0 for value in self.translation)
        turned = math.hypot(*self.rotation[1:]) > POSE_TOLERANCE
        return not turned and all(abs(value) <= POSE_TOLERANCE for value in self.translation)


class _UncomposableError(ValueError):
    """A placement with no defined pose: a rotation about an axis of no length, or a value that isn't finite."""


def _quaternion(rotation: assembly_schema.Rotation | None) -> Quaternion | None:
    """The rotation's unit quaternion, or None for no rotation: none given, or a whole number of turns, about any
    axis."""
    if rotation is None:
        return None
    angle = rotation.angle_deg
    if not math.isfinite(angle):
        raise _UncomposableError
    # Exact in IEEE arithmetic, so a huge angle keeps its turn; radians() of the raw angle would lose it.
    reduced = math.remainder(angle, 360.0)
    if reduced == 0:
        return None
    length = math.hypot(*rotation.axis)
    if not math.isfinite(length) or length <= POSE_TOLERANCE:
        raise _UncomposableError
    half = math.radians(reduced) / 2
    scale = math.sin(half) / length
    x, y, z = (component * scale for component in rotation.axis)
    return (math.cos(half), x, y, z)


def _decimal(value: float) -> Fraction:
    """The shortest decimal that reads back as `value`: the number the record wrote."""
    if not math.isfinite(value):
        raise _UncomposableError
    return Fraction(repr(value))


def _multiply(a: Quaternion, b: Quaternion) -> Quaternion:
    aw, ax, ay, az = a
    bw, bx, by, bz = b
    return (
        aw * bw - ax * bx - ay * by - az * bz,
        aw * bx + ax * bw + ay * bz - az * by,
        aw * by - ax * bz + ay * bw + az * bx,
        aw * bz + ax * by - ay * bx + az * bw,
    )


def _cross(a: Sequence[float], b: Sequence[float]) -> tuple[float, float, float]:
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def rotate(rotation: Quaternion, vector: Sequence[Fraction | float]) -> tuple[float, float, float]:
    """`vector` turned by `rotation`: v + 2w (u x v) + 2 u x (u x v), for the unit quaternion (w, u)."""
    w, u = rotation[0], rotation[1:]
    v = tuple(float(value) for value in vector)
    once = _cross(u, v)
    twice = _cross(u, once)
    x, y, z = (v[axis] + 2 * (w * once[axis] + twice[axis]) for axis in range(3))
    return (x, y, z)


def _offset(placement: assembly_schema.Placement, rotation: Quaternion | None) -> Sequence[Fraction | float]:
    """The placement's translation turned by the rotation outside it."""
    exact = [_decimal(value) for value in placement.translation_mm or (0.0, 0.0, 0.0)]
    return exact if rotation is None else rotate(rotation, exact)


def _step(translation: Translation, offset: Sequence[Fraction | float]) -> Translation:
    """`translation` moved by `offset`. A float sum past the float range, or one that isn't finite, has no pose."""
    moved = (translation[0] + offset[0], translation[1] + offset[1], translation[2] + offset[2])
    if any(isinstance(value, float) and not math.isfinite(value) for value in moved):
        raise _UncomposableError
    return moved


def net_pose(chain: Iterable[assembly_schema.Placement]) -> NetPose | None:
    """The one pose that applying `chain`, outermost first, places a part at; None when a placement in it has no
    defined pose, or composing it leaves the float range, so the result is never taken for the identity."""
    rotation: Quaternion | None = None
    translation: Translation = (Fraction(0), Fraction(0), Fraction(0))
    try:
        for placement in chain:
            turn = _quaternion(placement.rotation)
            translation = _step(translation, _offset(placement, rotation))
            if turn is not None:
                rotation = turn if rotation is None else _multiply(rotation, turn)
    except (_UncomposableError, OverflowError):
        return None
    return NetPose(rotation, translation)
