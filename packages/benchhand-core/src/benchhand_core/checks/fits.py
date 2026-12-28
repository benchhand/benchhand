# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What a fit interface states for one part's sheet (design-v8.7 §10 Part sheets, Auto scale, open texture and fit
text [O24; M4.15]; C-10, C-20).

Each end of a ``fit`` interface that resolves to the part says what that side is drawn to:

- the ISO 286 tolerance class of the side, from the fit's ``designation``: ``H7/g6`` (or ``6 H7/g6``) gives ``H7``
  to the end that ``hole`` names and ``g6`` to the other, so swapping ``a`` and ``b`` doesn't move the class
  [C-20]. A single class, such as ``5 f7``, states only the side its case names: a capital for the hole, lower case
  for the shaft. A designation that isn't one of these states no class;
- else that side's stated ``limits``, ``{size_mm, lower_mm, upper_mm}``, with their ``source`` [C-10]: known text,
  or unknown, as ``{ status = "unknown", reason }`` states it and an omitted source is.

A side with neither is unstated, so a size on its feature can't be followed by a fit: the build plans no sheet and
gives ``drawing.unsupported`` (M4.12). So does an end whose occurrence resolves to no part, as every one does when
the assembly is invalid: which part's side its fit states isn't known, so it holds back the sheet of every part
whose table sizes a feature of its name.

``drawing.limit_source`` is expected per stated limit a sheet draws: on ``<PN>/<IF-nnn>`` for each end of the part
with limits, no class, on a feature a size dimension of its table names."""

from __future__ import annotations

import re
from collections.abc import Collection, Iterator, Mapping
from dataclasses import dataclass
from typing import Any

from benchhand_contracts.models.project.interfaces_schema import (
    ProjectFitSide,
    ProjectInterface,
    ProjectUnknownLimitSource,
)
from benchhand_contracts.models.project.part_schema import PartFile

__all__ = [
    "LIMIT_CHECK",
    "SIZE_OPERATIONS",
    "SideFit",
    "limit_subject",
    "part_fits",
    "side_class",
    "sized_features",
]

LIMIT_CHECK = "drawing.limit_source"
SIZE_OPERATIONS = frozenset({"diameter", "radius", "width", "thickness", "length", "plane_separation"})
"""The dimension operations that state a size, the ones a fit's text follows (design-v8.7 §10): the drawing
provider's own set (``benchhand_kernel.drawing.intent.SIZE_OPERATIONS``)."""
_DESIGNATION = re.compile(r"(?:\d+(?:\.\d+)?\s+)?(?P<classes>[A-Za-z]{1,2}\d{1,2}(?:/[A-Za-z]{1,2}\d{1,2})?)")
_HOLE = re.compile(r"[A-Z]{1,2}\d{1,2}")
_SHAFT = re.compile(r"[a-z]{1,2}\d{1,2}")
UNSTATED_SOURCE = "the fit's limits state no source"


def side_class(designation: str | None, hole: bool) -> str | None:
    """The ISO 286 tolerance class ``designation`` gives the hole's side (``hole``) or the shaft's, or None."""
    held = _DESIGNATION.fullmatch((designation or "").strip())
    if held is None:
        return None
    classes = held["classes"].split("/")
    if len(classes) == 2:
        if not (_HOLE.fullmatch(classes[0]) and _SHAFT.fullmatch(classes[1])):
            return None
        return classes[0] if hole else classes[1]
    wanted = _HOLE if hole else _SHAFT
    return classes[0] if wanted.fullmatch(classes[0]) else None


@dataclass(frozen=True)
class SideFit:
    """What one fit interface states for one end on the part: the class of its side, or its stated limits."""

    interface: str
    feature: str
    tolerance_class: str | None = None
    limits: ProjectFitSide | None = None

    @property
    def source(self) -> tuple[bool, str]:
        """Whether the stated limits' source is known, with the source or the reason it isn't."""
        held = getattr(self.limits, "source", None)
        held = getattr(held, "root", held)
        if held is None:
            return False, UNSTATED_SOURCE
        if isinstance(held, ProjectUnknownLimitSource):
            return False, held.reason
        return True, str(getattr(held, "root", held))

    def request(self) -> dict[str, Any]:
        """The fit as ``KernelSheetFit``."""
        held: dict[str, Any] = {"feature": self.feature, "interface": self.interface}
        if self.tolerance_class is not None:
            return held | {"class": self.tolerance_class}
        assert self.limits is not None  # a SideFit states a class or limits
        known, _ = self.source
        limits = self.limits
        stated = {"size_mm": limits.size_mm, "lower_mm": limits.lower_mm, "upper_mm": limits.upper_mm}
        return held | stated | ({} if known else {"unconfirmed": True})


def _kind(interface: ProjectInterface) -> str:
    return str(getattr(interface.kind, "value", interface.kind))


def _stated(interface_id: str, interface: ProjectInterface, side: str, feature: str) -> SideFit | None:
    fit = interface.fit
    if fit is None:
        return None
    hole = str(getattr(fit.hole, "value", fit.hole)) == side
    found = side_class(fit.designation, hole)
    if found is not None:
        return SideFit(interface_id, feature, tolerance_class=found)
    limits = getattr(fit.limits, side, None) if fit.limits is not None else None
    return SideFit(interface_id, feature, limits=limits) if limits is not None else None


def part_fits(
    pn: str, interfaces: Mapping[str, ProjectInterface], part_of: Any
) -> tuple[list[SideFit], dict[str, tuple[str, str]]]:
    """What each ``fit`` interface states for an end on part ``pn``, in id order, and each feature of an end that
    may be on ``pn`` and states nothing, or whose occurrence resolves to no part (``part_of`` gives None), with the
    first such interface and why."""
    stated: list[SideFit] = []
    held: dict[str, tuple[str, str]] = {}
    for interface_id, interface in sorted(interfaces.items()):
        if _kind(interface) != "fit":
            continue
        for side, end in (("a", interface.a), ("b", interface.b)):
            owner = part_of(end.occ)
            if owner is None:
                held.setdefault(
                    end.feature, (interface_id, f"its end {side}'s occurrence {end.occ} names no part")
                )
            elif owner == pn:
                found = _stated(interface_id, interface, side, end.feature)
                if found is None:
                    why = "that fit states neither an ISO 286 class nor limits for this part's side"
                    held.setdefault(end.feature, (interface_id, why))
                else:
                    stated.append(found)
    return stated, held


def sized_features(part: PartFile) -> set[str]:
    """Each feature a size dimension of the part's ``[drawing]`` table names."""
    dimensions = (part.drawing.dimensions if part.drawing is not None else None) or []
    return {
        feature
        for dimension in dimensions
        if str(getattr(dimension.operation, "value", dimension.operation)) in SIZE_OPERATIONS
        for feature in dimension.features
    }


def limit_subject(pn: str, interface: str) -> str:
    """The subject of ``drawing.limit_source`` on the limits of ``interface`` that ``pn``'s sheet draws."""
    return f"{pn}/{interface}"


def drawn_limits(fits: Collection[SideFit], sized: Collection[str]) -> Iterator[SideFit]:
    """The stated limits a sheet draws: each side with limits, and no class, on a feature it sizes."""
    return (
        fit for fit in fits if fit.limits is not None and fit.tolerance_class is None and fit.feature in sized
    )
