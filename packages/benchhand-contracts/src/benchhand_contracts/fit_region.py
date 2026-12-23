# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Where a box lies against a declared fit's region (design-v8.7 §2 Interference and declared fits): the one rule
``no_interference`` (``benchhand_core.checks.interference``) and the kernel's ``joint_sweep``
(``benchhand_kernel.sweep``) both read an overlap by.

A region is a box in the frame of the occurrence an interface end states it on, and the caller takes the points into
that frame. A value is inside the region's span on an axis by more than ``REGION_TOLERANCE_MM``, the rounding of the
kernel's bounds, outside it by more, or else on its boundary. A set of points is ``INSIDE`` when every value of every
point is, ``OUTSIDE`` when any is, and otherwise on the ``BOUNDARY``: a component that touches a region's face, or
comes within the tolerance of it, can't be told inside it, so it is neither intended nor a collision."""

from __future__ import annotations

import itertools
from collections.abc import Iterable, Iterator, Sequence
from typing import Final

__all__ = ["BOUNDARY", "INSIDE", "OUTSIDE", "REGION_TOLERANCE_MM", "axis", "containment", "corners", "worst"]

REGION_TOLERANCE_MM: Final = 1e-6
"""The rounding of the kernel's bounds: a component's box within this of a region's face is on its boundary, neither
inside the region nor outside it."""

INSIDE: Final = "in"
BOUNDARY: Final = "edge"
OUTSIDE: Final = "out"


def axis(value: float, low: float, high: float) -> str:
    """Where ``value`` lies on one axis of a region: inside by more than the tolerance, outside by more, or on it."""
    if value < low - REGION_TOLERANCE_MM or value > high + REGION_TOLERANCE_MM:
        return OUTSIDE
    return INSIDE if low + REGION_TOLERANCE_MM < value < high - REGION_TOLERANCE_MM else BOUNDARY


def worst(found: Iterable[str]) -> str:
    """The weakest of several containments: outside any, else on the boundary of any, else inside."""
    seen = set(found)
    if OUTSIDE in seen:
        return OUTSIDE
    return BOUNDARY if BOUNDARY in seen else INSIDE


def corners(low: Sequence[float], high: Sequence[float]) -> Iterator[tuple[float, ...]]:
    """The eight corners of the box from ``low`` to ``high``."""
    return itertools.product(*zip(low, high, strict=True))


def containment(points: Iterable[Sequence[float]], low: Sequence[float], high: Sequence[float]) -> str:
    """Where ``points``, in the region's own frame, lie against the region from ``low`` to ``high``."""
    return worst(
        axis(value, bottom, top)
        for point in points
        for value, bottom, top in zip(point, low, high, strict=True)
    )
