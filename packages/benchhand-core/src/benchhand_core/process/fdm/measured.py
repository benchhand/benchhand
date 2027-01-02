# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What the FDM plugin reads of its measurements (design-v8.7 §6 Wall thickness, §14 M3.4).

The core runs the plugin's :class:`~benchhand_core.process.plugin.MeasureRequest` and hands back, under each request's
key, that part's entry of the kernel operation's output: ``inspect``'s ``bounds_mm``, ``wall_thickness``'s status,
``sampled_min_mm``, ``samples``, ``coverage``, ``skins`` and ``ribs``, and ``mass_props``'s ``mass_g``. The row's
``unskinned_min_mm`` and ``rays_outside_skins`` are information, and nothing here reads them. A reader gives None for
an entry that is missing, or whose figure isn't a finite number, so a check records ``unknown`` and never reads a
malformed figure as a pass."""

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
    "Ribs",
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
BOUNDS_ONLY = {"strict_boolean": False}
"""The arguments of the bounds request: the plugin reads only ``bounds_mm``, so the kernel skips its strict Boolean
check, which can take many minutes on a modelled thread (bead bhn-zoiar)."""


def requests(orientation: str | Mapping[str, Any]) -> tuple[MeasureRequest, ...]:
    """The measurements of a part printed in ``orientation``, as :func:`~benchhand_core.process.fdm.hints.orientation_of`
    gives it: the wall request carries the rotation, so the kernel lists the part's horizontal skins as it lies on the
    bed; for ``as-modelled`` it carries none, and they are listed as modelled."""
    turned: dict[str, Any] = {}
    if isinstance(orientation, Mapping):
        turned = {"rotation": {"axis": list(orientation["axis"]), "deg": orientation["deg"]}}
    return (
        MeasureRequest(BOUNDS, "inspect", BOUNDS_ONLY),
        MeasureRequest(WALL, "wall_thickness", turned),
        MeasureRequest(MASS, "mass_props"),
    )


@dataclass(frozen=True)
class Skin:
    """A pair of opposed horizontal planar faces, with the exact distance ``thickness_mm`` between their planes."""

    thickness_mm: float


@dataclass(frozen=True)
class Ribs:
    """A part's rib rays, which ``wall_thickness`` set apart by its ``ribbed_bore`` features (bead bhn-gaqnh): the
    features whose rib sets resolved and those that didn't, how many rays ran between two faces of one rib set, and
    the shortest of them, None when none hit."""

    features: tuple[str, ...]
    unresolved: tuple[str, ...]
    rays: int
    min_mm: float | None


@dataclass(frozen=True)
class Wall:
    """A part's sampled wall: whether the sampling ``sampled`` it (else it is indeterminate), the shortest ray
    ``min_mm`` when a ray hit, the ``samples`` cast and the ``coverage`` of them that hit, and its horizontal ``skins``,
    thinnest first: none when the kernel listed none or listed ones that don't read. A skin can only fail a part, so
    ``min_mm`` is over every ray, a skin's own too. With ``ribs``, ``min_mm`` is over every ray but the rib rays,
    which ``ribs`` holds apart."""

    sampled: bool
    min_mm: float | None
    samples: int | None
    coverage: float | None
    skins: tuple[Skin, ...] = field(default=())
    ribs: Ribs | None = None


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


def _ribs(found: Any, shortest: float | None) -> tuple[Ribs, float | None] | None:
    """A wall entry's rib rays and the shortest of its other rays, or None when it holds none that read: then no ray
    is set apart. A rib minimum, or an other minimum, that the entry gives but can't read as a figure no shorter than
    its sampled minimum reads as none at all, so no ray is set apart on a figure the kernel's own minimum contradicts.
    So does a partition that contradicts itself: a rib minimum with no rib ray, rib rays without one, or rib rays with
    no resolved rib set. Then the part's sampled minimum stands for all its rays."""
    if not isinstance(found, Mapping):
        return None
    features, rays = found.get("features"), found.get("rays")
    unresolved = found.get("unresolved", [])
    if (
        not isinstance(features, list)
        or not all(isinstance(each, str) for each in features)
        or not isinstance(rays, int)
        or isinstance(rays, bool)
        or not isinstance(unresolved, list)
    ):
        return None
    figures = []
    for key in ("min_mm", "unribbed_min_mm"):
        value = found.get(key)
        figure = _number(value)
        if value is not None and (figure is None or shortest is None or figure < shortest):
            return None
        figures.append(figure)
    if shortest is not None and all(each is None or each > shortest for each in figures):
        return None  # the kernel's shortest ray is in neither part, so the parts don't read
    if (figures[0] is None) != (rays == 0) or (rays > 0 and not features):
        return None  # a rib minimum with no rib ray, rib rays with none, or rib rays with no rib set to hold them
    names = tuple(each.get("feature") for each in unresolved if isinstance(each, Mapping))
    if not all(isinstance(each, str) for each in names):
        return None
    return Ribs(tuple(features), tuple(str(each) for each in names), rays, figures[0]), figures[1]


def wall(measured: PartMeasurements) -> Wall | None:
    """The part's sampled wall thickness. With rib rays that read (:func:`_ribs`), its ``min_mm`` is the shortest of
    its other rays, and its rib rays are its ``ribs``."""
    found = _entry(measured, WALL)
    if found is None or found.get("status") not in {"sampled", "indeterminate"}:
        return None
    samples = found.get("samples")
    shortest = _number(found.get("sampled_min_mm"))
    skins = _skins(found.get("skins"))
    ribbed = _ribs(found.get("ribs"), shortest) if found["status"] == "sampled" else None
    return Wall(
        found["status"] == "sampled",
        ribbed[1] if ribbed is not None else shortest,
        samples if isinstance(samples, int) and not isinstance(samples, bool) else None,
        _number(found.get("coverage")),
        skins or (),
        ribbed[0] if ribbed is not None else None,
    )


def mass_g(measured: PartMeasurements) -> float | None:
    """The part's nominal solid mass in grams, None when it has no density."""
    found = _entry(measured, MASS)
    return _number(found.get("mass_g")) if found is not None else None
