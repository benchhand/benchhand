# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What the FDM plugin reads of its measurements (design-v8.7 §6 Wall thickness, §14 M3.4).

The core runs the plugin's :class:`~benchhand_core.process.plugin.MeasureRequest` and hands back, under each request's
key, that part's entry of the kernel operation's output: ``inspect``'s ``bounds_mm``, ``wall_thickness``'s status,
``sampled_min_mm``, ``samples``, ``coverage``, ``skins``, ``unskinned_min_mm`` and ``rays_outside_skins``, and
``mass_props``'s ``mass_g``. A reader gives None for an entry
that is missing, or whose figure isn't a finite number, so a check records ``unknown`` and never reads a malformed
figure as a pass."""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from benchhand_core.process.plugin import MeasureRequest, PartMeasurements

__all__ = [
    "BOUNDS",
    "MASS",
    "WALL",
    "Apart",
    "Skin",
    "Wall",
    "bounds",
    "mass_g",
    "requests",
    "wall",
]

BOUNDS = "bounds"
WALL = "wall"
MASS = "mass"


def requests(orientation: str | Mapping[str, Any]) -> tuple[MeasureRequest, ...]:
    """The measurements of a part printed in ``orientation``, as :func:`~benchhand_core.process.fdm.hints.orientation_of`
    gives it: the wall request carries the rotation, so the kernel lists the part's horizontal skins as it lies on the
    bed; for ``as-modelled`` it carries none, and they are listed as modelled."""
    turned: dict[str, Any] = {}
    if isinstance(orientation, Mapping):
        turned = {"rotation": {"axis": list(orientation["axis"]), "deg": orientation["deg"]}}
    return (
        MeasureRequest(BOUNDS, "inspect"),
        MeasureRequest(WALL, "wall_thickness", turned),
        MeasureRequest(MASS, "mass_props"),
    )


@dataclass(frozen=True)
class Skin:
    """A pair of opposed horizontal planar faces, with the exact distance ``thickness_mm`` between their planes."""

    thickness_mm: float


@dataclass(frozen=True)
class Apart:
    """The sample with each listed skin's own rays set apart: the shortest other ray ``min_mm``, None when every ray
    that hit is a skin's, and how many other rays lie in no listed skin, ``across`` as through a wall and ``up`` as
    through a curved or sloped skin."""

    min_mm: float | None
    across: int
    up: int


@dataclass(frozen=True)
class Wall:
    """A part's sampled wall: whether the sampling ``sampled`` it (else it is indeterminate), the shortest ray
    ``min_mm`` when a ray hit, the ``samples`` cast and the ``coverage`` of them that hit, and its horizontal ``skins``,
    thinnest first: none when the kernel listed none or listed ones that don't read. ``apart`` sets the skins' own
    rays apart, None when the kernel didn't, or gave figures that don't read or don't agree with the sample: then
    every ray is a wall's."""

    sampled: bool
    min_mm: float | None
    samples: int | None
    coverage: float | None
    skins: tuple[Skin, ...] = field(default=())
    apart: Apart | None = None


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


def _skins(found: Any) -> tuple[Skin, ...] | None:
    """The skins of a wall entry: None unless every one has a positive, finite thickness, so a list that doesn't read
    lists nothing and is never read as a skin."""
    if not isinstance(found, list):
        return None
    thicknesses = [_number(each.get("thickness_mm")) if isinstance(each, Mapping) else None for each in found]
    if any(each is None or each <= 0.0 for each in thicknesses):
        return None
    return tuple(
        sorted((Skin(each) for each in thicknesses if each is not None), key=lambda skin: skin.thickness_mm)
    )


def _count(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


# How much shorter than its skin's thickness a skin's own ray may be: the ray starts a little inside the face.
_RAY_NOISE_MM = 1e-6


def _outside(found: Mapping[str, Any]) -> tuple[int, int] | None:
    """The ``across`` and ``up`` counts of ``rays_outside_skins``, None unless both read as counts."""
    rays = found.get("rays_outside_skins")
    if not isinstance(rays, Mapping):
        return None
    across, up = _count(rays.get("across")), _count(rays.get("up"))
    return (across, up) if across is not None and up is not None else None


def _agrees(
    shortest: float | None, outside: tuple[int, int], min_mm: float | None, skins: tuple[Skin, ...]
) -> bool:
    """Whether the shortest other ray agrees with the sample: present when any ray lies outside the skins, and no
    shorter than the shortest of all; and a shortest of all shorter than it, then a skin's own, is no thinner than
    the thinnest skin."""
    if shortest is None and any(outside):
        return False
    if shortest is not None and (min_mm is None or shortest < min_mm):
        return False
    skin_ray = min_mm is not None and (shortest is None or min_mm < shortest)
    return not skin_ray or (
        bool(skins) and min_mm is not None and min_mm >= skins[0].thickness_mm - _RAY_NOISE_MM
    )


def _apart(found: Mapping[str, Any], min_mm: float | None, skins: tuple[Skin, ...]) -> Apart | None:
    """The rays apart from the skins, None unless they read and agree with the sample."""
    outside = _outside(found)
    shortest = _number(found.get("unskinned_min_mm"))
    if outside is None or ("unskinned_min_mm" in found and shortest is None):
        return None
    if not _agrees(shortest, outside, min_mm, skins):
        return None
    return Apart(shortest, *outside)


def wall(measured: PartMeasurements) -> Wall | None:
    """The part's sampled wall thickness."""
    found = _entry(measured, WALL)
    if found is None or found.get("status") not in {"sampled", "indeterminate"}:
        return None
    samples = found.get("samples")
    shortest = _number(found.get("sampled_min_mm"))
    skins = _skins(found.get("skins"))
    return Wall(
        found["status"] == "sampled",
        shortest,
        samples if isinstance(samples, int) and not isinstance(samples, bool) else None,
        _number(found.get("coverage")),
        skins or (),
        _apart(found, shortest, skins) if skins is not None else None,
    )


def mass_g(measured: PartMeasurements) -> float | None:
    """The part's nominal solid mass in grams, None when it has no density."""
    found = _entry(measured, MASS)
    return _number(found.get("mass_g")) if found is not None else None
