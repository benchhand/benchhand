# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What a fit interface states for one part's sheet (design-v8.7 §10 Part sheets, Auto scale, open texture and fit
text [O24; M4.15]; C-10, C-20).

Each end of a ``fit`` interface that resolves to the part says what that side is drawn to:

- the ISO 286 tolerance class of the side, from the fit's ``designation``: ``H7/g6`` (or ``6 H7/g6``) gives ``H7``
  to the end that ``hole`` names and ``g6`` to the other, so swapping ``a`` and ``b`` doesn't move the class
  [C-20]. A single class, such as ``5 f7``, states only the side its case names: a capital for the hole, lower case
  for the shaft. Only the classes the ISO 286 data covers count (``reference/skills/cad-fits/data``): the hole H,
  the shafts c, d, f, g, h, js, k, m, n, p and s, of a grade from 6 to 11. A designation's nominal size, such as
  the 6 of ``6 H7/g6``, goes with the class, so the sheet draws the class only after a size that reads the same. A
  designation that isn't one of these, such as ``H99/g6``, states no class;
- else that side's stated ``limits``, ``{size_mm, lower_mm, upper_mm}``, with their ``source`` [C-10]: known text,
  or unknown, as ``{ status = "unknown", reason }`` states it and an omitted source is.

A side with neither is unstated, so a size on its feature can't be followed by a fit: the build plans no sheet and
gives ``drawing.unsupported`` (M4.12). So does an end whose occurrence resolves to no part, as every one does when
the assembly is invalid: which part's side its fit states isn't known, so it holds back the sheet of every part
whose table sizes a feature of its name.

A fit interface that states only its ``clearance_mm``, with no ``fit`` table, is drawn on the sheet of each end's part
as a numbered note, ``IF-006: 0.2 mm clearance to LMP-0003 head_clevis``, whose ``reference`` is that end's feature,
so the note's flag stands by it (:func:`clearance_notes`; bead bhn-hdcaj.36.3, ruling D14). No limit pair is drawn:
the mating size is the other part's. Its end holds back no size. A clearance-only fit whose mating end's occurrence
resolves to no part, or whose clearance isn't a positive finite size, can't be drawn as one: it holds back the part's
sheet by name.

``drawing.limit_source`` is expected per stated limit a sheet draws: on ``<PN>/<IF-nnn>`` for each end of the part
with limits, no class, on a feature a size dimension of its table names, or whose diameter the drawing provider adds
to carry the fit because no size dimension gives the feature's size (:func:`added_diameters`)."""

from __future__ import annotations

import json
import math
import re
from collections.abc import Collection, Iterator, Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from benchhand_contracts.models.project.drawing_schema import ProjectPartDrawing
from benchhand_contracts.models.project.interfaces_schema import (
    ProjectFitSide,
    ProjectInterface,
    ProjectUnknownLimitSource,
)
from benchhand_contracts.models.project.part_schema import PartFile

__all__ = [
    "CHECKED_OPERATIONS",
    "LIMIT_CHECK",
    "SIZE_OPERATIONS",
    "ClearanceNote",
    "SideFit",
    "added_diameters",
    "axis_features",
    "clearance_notes",
    "clearance_only",
    "deviations",
    "limit_subject",
    "fitted_sizes",
    "paints",
    "part_fits",
    "side_class",
    "side_designation",
    "sized_by",
    "sized_features",
    "table_sized",
    "unsized_features",
]

LIMIT_CHECK = "drawing.limit_source"
SIZE_OPERATIONS = frozenset({"diameter", "radius", "width", "thickness", "length", "plane_separation"})
"""The dimension operations that state a size, the ones a fit's text follows (design-v8.7 §10): the drawing
provider's own set (``benchhand_kernel.drawing.fits.SIZE_OPERATIONS``)."""
_DESIGNATION = re.compile(
    r"(?:(?P<nominal>\d+(?:\.\d+)?)\s+)?(?P<classes>[A-Za-z]{1,2}\d{1,2}(?:/[A-Za-z]{1,2}\d{1,2})?)"
)
_GRADE = r"(?:[6-9]|1[01])"
_HOLE = re.compile(rf"H{_GRADE}")
_SHAFT = re.compile(rf"(?:[cdfghkmnps]|js){_GRADE}")
"""The classes the ISO 286 data covers: the hole H, and the shafts c, d, f, g, h, js, k, m, n, p and s, of a grade
from IT6 to IT11 (``reference/skills/cad-fits/data/README.md``, Coverage). The pattern of ``KernelSheetFit.class``
is the same set."""
UNSTATED_SOURCE = "the fit's limits state no source"


def side_class(designation: str | None, hole: bool) -> str | None:
    """The ISO 286 tolerance class ``designation`` gives the hole's side (``hole``) or the shaft's, or None."""
    found = side_designation(designation, hole)
    return found[0] if found is not None else None


def side_designation(designation: str | None, hole: bool) -> tuple[str, float | None] | None:
    """The ISO 286 tolerance class ``designation`` gives the hole's side (``hole``) or the shaft's, with the
    nominal size in millimetres it names, None when it names none; or None when it gives that side no class it
    supports, or that names a nominal the wire's number doesn't hold exactly."""
    held = _DESIGNATION.fullmatch((designation or "").strip())
    if held is None:
        return None
    nominal = float(held["nominal"]) if held["nominal"] is not None else None
    if nominal is not None and (nominal <= 0 or Decimal(repr(nominal)) != Decimal(held["nominal"])):
        return None  # a size the wire number changes could sit across an ISO 286 size boundary from the one written
    classes = held["classes"].split("/")
    if len(classes) == 2:
        if not (_HOLE.fullmatch(classes[0]) and _SHAFT.fullmatch(classes[1])):
            return None
        return (classes[0] if hole else classes[1]), nominal
    wanted = _HOLE if hole else _SHAFT
    return (classes[0], nominal) if wanted.fullmatch(classes[0]) else None


@dataclass(frozen=True)
class SideFit:
    """What one fit interface states for one end on the part: the class of its side, or its stated limits."""

    interface: str
    feature: str
    tolerance_class: str | None = None
    limits: ProjectFitSide | None = None
    nominal_mm: float | None = None
    """The nominal size the designation names with the class, None when it names none."""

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
            nominal = {} if self.nominal_mm is None else {"size_mm": self.nominal_mm}
            return held | {"class": self.tolerance_class} | nominal
        assert self.limits is not None  # a SideFit states a class or limits
        known, _ = self.source
        limits = self.limits
        stated = {"size_mm": limits.size_mm, "lower_mm": limits.lower_mm, "upper_mm": limits.upper_mm}
        return held | stated | ({} if known else {"unconfirmed": True})


def _kind(interface: ProjectInterface) -> str:
    return str(getattr(interface.kind, "value", interface.kind))


def clearance_only(interface: ProjectInterface) -> bool:
    """Whether ``interface`` is a fit that states only its clearance: ``clearance_mm`` and no ``fit`` table."""
    return _kind(interface) == "fit" and interface.fit is None and interface.clearance_mm is not None


@dataclass(frozen=True)
class ClearanceNote:
    """The note a clearance-only fit is drawn as on the sheet of one end's part (ruling D14): its clearance to the
    mating part's feature, flagged by this end's ``feature``."""

    interface: str
    feature: str
    clearance_mm: float
    mate: str
    """The part number of the other end."""
    mate_feature: str

    @property
    def text(self) -> str:
        return (
            f"{self.interface}: {_exact(self.clearance_mm)} mm clearance to {self.mate} {self.mate_feature}"
        )

    def note(self) -> dict[str, str]:
        """The note as a ``[drawing]`` table's ``notes`` entry."""
        return {"kind": "general", "text": self.text, "reference": self.feature}


def clearance_notes(
    pn: str, interfaces: Mapping[str, ProjectInterface], part_of: Any
) -> tuple[list[ClearanceNote], dict[str, tuple[str, str]]]:
    """The note of each clearance-only fit with an end on part ``pn``, in id order, then end order, and each such
    end's feature that can't be drawn as one, with the first such interface and why: the other end's occurrence
    names no part (``part_of`` gives None), or the clearance isn't a positive finite size."""
    notes: list[ClearanceNote] = []
    held: dict[str, tuple[str, str]] = {}
    for interface_id, interface in sorted(interfaces.items()):
        if not clearance_only(interface):
            continue
        clearance = float(interface.clearance_mm or 0.0)
        for end, (other_side, other) in (
            (interface.a, ("b", interface.b)),
            (interface.b, ("a", interface.a)),
        ):
            if part_of(end.occ) != pn:
                continue
            mate = part_of(other.occ)
            if mate is None:
                why = (
                    f"it states only its clearance, and its end {other_side}'s occurrence {other.occ} names no part of "
                    "the version for the clearance note to name"
                )
                held.setdefault(end.feature, (interface_id, why))
            elif not (math.isfinite(clearance) and clearance > 0):
                why = f"it states only its clearance, {interface.clearance_mm} mm, which is no positive size a note states"
                held.setdefault(end.feature, (interface_id, why))
            else:
                notes.append(ClearanceNote(interface_id, end.feature, clearance, mate, other.feature))
    return notes, held


def _stated(interface_id: str, interface: ProjectInterface, side: str, feature: str) -> SideFit | None:
    fit = interface.fit
    if fit is None:
        return None
    hole = str(getattr(fit.hole, "value", fit.hole)) == side
    found = side_designation(fit.designation, hole)
    if found is not None:
        return SideFit(interface_id, feature, tolerance_class=found[0], nominal_mm=found[1])
    limits = getattr(fit.limits, side, None) if fit.limits is not None else None
    return SideFit(interface_id, feature, limits=limits) if limits is not None else None


def _unstated(interface: ProjectInterface) -> str:
    """Why a fit states nothing for a side: no class or limits, or a designation of no class the sheet draws."""
    designation = interface.fit.designation if interface.fit is not None else None
    if designation:
        return (
            f"its designation {designation!r} gives this part's side no ISO 286 class of H, c, d, f, g, h, js, k, "
            "m, n, p or s in a grade from 6 to 11, and it states no limits for that side"
        )
    return "that fit states neither an ISO 286 class nor limits for this part's side"


def part_fits(
    pn: str, interfaces: Mapping[str, ProjectInterface], part_of: Any
) -> tuple[list[SideFit], dict[str, tuple[str, str]]]:
    """What each ``fit`` interface states for an end on part ``pn``, in id order, and each feature of an end that
    may be on ``pn`` and states nothing, or whose occurrence resolves to no part (``part_of`` gives None), with the
    first such interface and why. An end on ``pn`` of a fit that states only its clearance is neither: it is drawn as
    a note (:func:`clearance_notes`)."""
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
                if found is not None:
                    stated.append(found)
                elif not clearance_only(interface):
                    held.setdefault(end.feature, (interface_id, _unstated(interface)))
    return stated, held


def sized_features(part: PartFile) -> set[str]:
    """Each feature a size dimension of the part's ``[drawing]`` table names."""
    return table_sized(part.drawing)


def table_sized(drawing: ProjectPartDrawing | None, axes: Collection[str] = ()) -> set[str]:
    """Each feature a size dimension of the ``[drawing]`` table gives the size of (:func:`sized_by`)."""
    dimensions = (drawing.dimensions if drawing is not None else None) or []
    return {feature for dimension in dimensions for feature in sized_by(dimension, axes)}


def sized_by(dimension: Any, axes: Collection[str] = ()) -> tuple[str, ...]:
    """The features a dimension gives the size of, which a fit on them follows: every feature a size dimension
    names, except that a ``length`` of one bore or shaft, between its ends, sizes none, and a ``thickness`` of two
    features sizes neither of ``axes``, the bore it is measured from the floor of (:func:`axis_features`). Either's
    fit follows its diameter. With no ``axes``, as before a build, a thickness sizes both: the feature is fitted
    either way, by it or by the diameter the provider adds. The drawing provider holds the same rule
    (``benchhand_kernel.drawing.fits.sized_by``), so the sizes it adds a diameter for and the callouts it paints a
    fit after are the ones the build checks (PR #1537 review r1, P0)."""
    operation = str(getattr(dimension.operation, "value", dimension.operation))
    features = tuple(dimension.features)
    if operation not in SIZE_OPERATIONS or (operation == "length" and len(features) == 1):
        return ()
    if operation == "thickness" and len(features) == 2:
        return tuple(feature for feature in features if feature not in axes)
    return features


def axis_features(document: bytes, pn: str) -> frozenset[str]:
    """The features of part ``pn`` in a ``features.json`` document that are axes, a bore or a shaft: those whose
    locator holds a cylinder patch, as the drawing provider resolves a feature with a cylinder face to its axis.
    Empty when the document holds no such entry."""
    try:
        entry = json.loads(document)["parts"][pn]["features"]
    except (ValueError, KeyError, TypeError):
        return frozenset()
    if not isinstance(entry, Mapping):
        return frozenset()
    return frozenset(
        name
        for name, feature in entry.items()
        if isinstance(feature, Mapping)
        and any(
            isinstance(patch, Mapping) and patch.get("support_type") == "cylinder"
            for patch in (feature.get("locator") or {}).get("patches") or ()
        )
    )


def unsized_features(drawing: ProjectPartDrawing | None, axes: Collection[str] = ()) -> list[str]:
    """Each feature of the table with a ``size``, ``general`` or ``interface``, that no size dimension of it gives,
    in id order."""
    intents = (drawing.features if drawing is not None else None) or {}
    sized = table_sized(drawing, axes)
    return [name for name in sorted(intents) if intents[name].size is not None and name not in sized]


def added_diameters(
    drawing: ProjectPartDrawing | None, fitted: Collection[str], axes: Collection[str] = ()
) -> dict[str, str]:
    """The diameter the drawing provider adds to carry a fit, by feature: ``<feature>_diameter`` for each feature of
    :func:`unsized_features` that a fit of ``fitted`` names, when no dimension of the table takes that id (bead
    bhn-hdcaj.36, D2). The provider adds it only on a whole bore or shaft and refuses the sheet otherwise, so a sheet
    it returns paints each, followed by the fit as a size dimension of the table would be."""
    taken = {dimension.id for dimension in (drawing.dimensions if drawing is not None else None) or ()}
    return {
        name: f"{name}_diameter"
        for name in unsized_features(drawing, axes)
        if name in fitted and f"{name}_diameter" not in taken
    }


def fitted_sizes(part: PartFile, fits: Collection[SideFit]) -> set[str]:
    """Each feature whose size the part's sheet draws a fit of ``fits`` after: one a size dimension of the table
    names, or one whose diameter the drawing provider adds (:func:`added_diameters`)."""
    return sized_features(part) | set(added_diameters(part.drawing, {fit.feature for fit in fits}))


def limit_subject(pn: str, interface: str) -> str:
    """The subject of ``drawing.limit_source`` on the limits of ``interface`` that ``pn``'s sheet draws."""
    return f"{pn}/{interface}"


def drawn_limits(fits: Collection[SideFit], sized: Collection[str]) -> Iterator[SideFit]:
    """The stated limits a sheet draws: each side with limits, and no class, on a feature it sizes."""
    return (
        fit for fit in fits if fit.limits is not None and fit.tolerance_class is None and fit.feature in sized
    )


CHECKED_OPERATIONS = SIZE_OPERATIONS - {"radius"}
"""The size dimensions a sheet draws a fit after, whose painted value the build checks: a diameter, or a distance
between planes. A fit on a ``radius`` is refused by the drawing provider, so a sheet that paints one is no reply."""
UNCONFIRMED = "unconfirmed"
_DIAMETER = "\u2300"
_MINUS = "\u2212"
_NUMBER = re.compile(r"\d+(?:\.\d+)?")


def _exact(value: float) -> str:
    text = format(Decimal(repr(abs(value) + 0.0)), "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def _signed(value: float) -> str:
    return ("+" if value > 0 else _MINUS if value < 0 else "") + _exact(value)


def deviations(lower: float, upper: float) -> str:
    """Limit deviations as ISO 129-1 writes them, and the drawing provider draws them: ±0.04 when they are equal
    and opposite, else the upper over the lower, as +0.05/−0.03 or +0.1/0."""
    if lower == -upper and upper > 0:
        return f"\u00b1{_exact(upper)}"
    return f"{_signed(upper)}/{_signed(lower)}"


def paints(fit: Any, operation: str, text: str) -> bool:
    """Whether the painted value ``text`` of a size dimension of ``operation`` (one of :data:`CHECKED_OPERATIONS`)
    is its size followed by exactly ``fit`` (``KernelSheetFit``), and nothing else: a class after any size, or after
    the nominal size its designation names; stated limits after their stated size, with "unconfirmed" when, and only
    when, the request says their source isn't known."""
    prefix = _DIAMETER if operation == "diameter" else ""
    number, space, rest = text.removeprefix(prefix).partition(" ")
    if not text.startswith(prefix) or not space or _NUMBER.fullmatch(number) is None:
        return False
    size = None if fit.size_mm is None else _exact(fit.size_mm)
    tolerance_class = getattr(fit, "class_", None)
    if tolerance_class is not None:
        return rest == tolerance_class and size in (None, number)
    stated = deviations(fit.lower_mm or 0.0, fit.upper_mm or 0.0)
    return number == size and rest == (f"{stated} {UNCONFIRMED}" if fit.unconfirmed else stated)
