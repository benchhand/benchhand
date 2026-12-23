# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What the FDM plugin reads of its measurements (design-v8.7 §6 Wall thickness, §14 M3.4).

The core runs the plugin's :class:`~benchhand_core.process.plugin.MeasureRequest` and hands back, under each request's
key, that part's entry of the kernel operation's output: ``inspect``'s ``bounds_mm``, ``wall_thickness``'s status,
``sampled_min_mm``, ``samples`` and ``coverage``, and ``mass_props``'s ``mass_g``. A reader gives None for an entry
that is missing, or whose figure isn't a finite number, so a check records ``unknown`` and never reads a malformed
figure as a pass."""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from benchhand_core.process.plugin import MeasureRequest, PartMeasurements

__all__ = [
    "BOUNDS",
    "MASS",
    "REQUESTS",
    "WALL",
    "Wall",
    "bounds",
    "mass_g",
    "wall",
]

BOUNDS = "bounds"
WALL = "wall"
MASS = "mass"

REQUESTS = (
    MeasureRequest(BOUNDS, "inspect"),
    MeasureRequest(WALL, "wall_thickness"),
    MeasureRequest(MASS, "mass_props"),
)


@dataclass(frozen=True)
class Wall:
    """A part's sampled wall: whether the sampling ``sampled`` it (else it is indeterminate), the shortest ray
    ``min_mm`` when a ray hit, and the ``samples`` cast and the ``coverage`` of them that hit."""

    sampled: bool
    min_mm: float | None
    samples: int | None
    coverage: float | None


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        return None
    return float(value)


def _entry(measured: PartMeasurements, key: str) -> Mapping[str, Any] | None:
    found = measured.get(key)
    return found if isinstance(found, Mapping) else None


def _corner(value: Any) -> tuple[float, float, float] | None:
    if not isinstance(value, list | tuple) or len(value) != 3:
        return None
    numbers = [_number(each) for each in value]
    if any(each is None for each in numbers):
        return None
    return (float(numbers[0] or 0), float(numbers[1] or 0), float(numbers[2] or 0))


def bounds(
    measured: PartMeasurements,
) -> tuple[tuple[float, float, float], tuple[float, float, float]] | None:
    """The part's axis-aligned bounds ``(min, max)`` in its modelled frame, in millimetres."""
    found = _entry(measured, BOUNDS)
    box = found.get("bounds_mm") if found is not None else None
    if not isinstance(box, Mapping):
        return None
    low, high = _corner(box.get("min")), _corner(box.get("max"))
    if low is None or high is None or any(a > b for a, b in zip(low, high, strict=True)):
        return None
    return low, high


def wall(measured: PartMeasurements) -> Wall | None:
    """The part's sampled wall thickness."""
    found = _entry(measured, WALL)
    if found is None or found.get("status") not in {"sampled", "indeterminate"}:
        return None
    samples = found.get("samples")
    return Wall(
        found["status"] == "sampled",
        _number(found.get("sampled_min_mm")),
        samples if isinstance(samples, int) and not isinstance(samples, bool) else None,
        _number(found.get("coverage")),
    )


def mass_g(measured: PartMeasurements) -> float | None:
    """The part's nominal solid mass in grams, None when it has no density."""
    found = _entry(measured, MASS)
    return _number(found.get("mass_g")) if found is not None else None
