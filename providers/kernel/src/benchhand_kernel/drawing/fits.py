# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The fit text that follows a size on a part sheet (design-v8.7 §10 Part sheets, Auto scale, open texture and fit
text [O24; M4.15]; C-10, C-20).

The request's ``fits`` say, for each feature that a fit interface of the version names on the part, what its side is
drawn to: the ISO 286 tolerance class of that side, which the core reads from the interface's designation and its
``hole`` end, so swapping the ends doesn't move the class; or the side's stated size and limit deviations. A size
dimension on such a feature is followed by its fit, as ``⌀6 H7`` or ``⌀7.77 ±0.04``. Limits whose source isn't known
read "unconfirmed" beside them. No ISO 286 limit value is drawn beside a class.

The request's contract admits only the ISO 286 classes the core's data covers, and no limit deviations beside a
class, so the protocol refuses any other before a sheet is drawn. A size dimension is a ``diameter`` or a distance
between planes (``width``, ``thickness``, ``length``, ``plane_separation``). A fit on a ``radius``, two fits of other
text on one dimension, and a fit whose size (the stated limits' size, or the
nominal size a designation names with its class) doesn't read as the size the sheet draws from the STEP refuse the
sheet: they would paint a fit the record doesn't state, or shift the interval it states to another size. Limits
whose lower deviation is above the upper are ``drawing.tolerance_invalid``."""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from benchhand_kernel.drawing.findings import (
    FIT_MISMATCH,
    TABLE_INVALID,
    TOLERANCE_INVALID,
    UNSUPPORTED,
    refused,
)

FITTED_OPERATIONS = frozenset({"diameter", "width", "thickness", "length", "plane_separation"})
"""The size dimensions a fit follows: a diameter, or a distance between planes."""
FIT_DIAMETER = "fit-diameter"
"""The protocol feature (section 3) under which the sheet adds the diameter of a fitted feature that no size
dimension of the table gives, followed by its fit (provider protocol schema 2.30.0; bead bhn-hdcaj.36, D2). A host
before 2.30.0 doesn't offer it: it neither checks a fit on that diameter nor expects its ``drawing.limit_source``,
so without it the sheet adds no such diameter and refuses the feature, as a 2.29.0 provider does (PR #1527 review
r1, P0)."""
UNCONFIRMED = "unconfirmed"
TEXTURE_OPEN_NOTE = "Surface texture: not specified"
"""The general note an ``open`` surface texture draws."""
MINUS = "\u2212"


@dataclass(frozen=True)
class Fit:
    """One fit of a feature: its interface, and the class of its side or its stated size and limit deviations."""

    feature: str
    interface: str
    tolerance_class: str | None = None
    size_mm: float | None = None
    lower_mm: float = 0.0
    upper_mm: float = 0.0
    unconfirmed: bool = False

    @property
    def text(self) -> str:
        if self.tolerance_class is not None:
            return self.tolerance_class
        limits = deviations(self.lower_mm, self.upper_mm)
        return f"{limits} {UNCONFIRMED}" if self.unconfirmed else limits


def _exact(value: float) -> str:
    text = format(Decimal(repr(abs(value) + 0.0)), "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text


def _signed(value: float) -> str:
    return ("+" if value > 0 else MINUS if value < 0 else "") + _exact(value)


def drawn_size(value: float) -> str:
    """A measured size as the sheet draws it: to three decimals, with no trailing zero, so 6.0004 is 6."""
    return f"{value:.3f}".rstrip("0").rstrip(".")


def deviations(lower: float, upper: float) -> str:
    """A size's limit deviations as ISO 129-1 writes them: ±0.04 when they are equal and opposite, else the upper
    over the lower, as +0.05/−0.03 or +0.1/0."""
    if lower == -upper and upper > 0:
        return f"\u00b1{_exact(upper)}"
    return f"{_signed(upper)}/{_signed(lower)}"


def from_request(fits: Iterable[Any] | None) -> tuple[Fit, ...]:
    """The request's ``fits`` (``KernelSheetFit``) as :class:`Fit`, each checked: limits whose lower deviation is
    above the upper are ``drawing.tolerance_invalid``."""
    found = []
    for each in fits or ():
        held = getattr(each, "root", each)
        fit = Fit(
            held.feature,
            held.interface,
            getattr(held, "class_", None),
            held.size_mm,
            held.lower_mm or 0.0,
            held.upper_mm or 0.0,
            bool(held.unconfirmed),
        )
        if fit.tolerance_class is None and fit.lower_mm > fit.upper_mm:
            message = (
                f"fit {fit.interface} on {fit.feature}: the lower deviation {_signed(fit.lower_mm)} is above the "
                f"upper {_signed(fit.upper_mm)}"
            )
            raise refused(TOLERANCE_INVALID, message)
        found.append(fit)
    return tuple(found)


def by_feature(fits: Iterable[Fit]) -> dict[str, list[Fit]]:
    held: dict[str, list[Fit]] = {}
    for fit in fits:
        held.setdefault(fit.feature, []).append(fit)
    return held


SIZE_OPERATIONS = {"diameter", "radius", "plane_separation", "thickness", "width", "length"}
"""The dimensions that give a feature's size; an axis_distance locates a feature and gives none."""


def sized_by(dimension: Any, axes: Collection[str] = ()) -> tuple[str, ...]:
    """The features a dimension gives the size of, which a fit on them follows: every feature a size dimension
    names, except that a ``length`` of one bore or shaft, between its ends, sizes none, and a ``thickness`` of two
    features sizes neither of ``axes``, the bore it is measured from the floor of (``axis_features``). Either's fit
    follows its diameter (``annotations._fitted``), so a feature whose only size is such a dimension gets its diameter
    added to carry its fit (``general``). The host holds the same rule (``benchhand_core.checks.fits.sized_by``; PR
    #1537 review r1, P0)."""
    operation = str(getattr(dimension.operation, "value", dimension.operation))
    features = tuple(dimension.features)
    if operation not in SIZE_OPERATIONS or (operation == "length" and len(features) == 1):
        return ()
    if operation == "thickness" and len(features) == 2:
        return tuple(feature for feature in features if feature not in axes)
    return features


def axis_features(features_entry: Mapping[str, Any]) -> frozenset[str]:
    """The features of a part's ``features.json`` entry that are axes, a bore or a shaft: those whose locator holds
    a cylinder patch, as ``resolve`` resolves a feature with a cylinder face to its axis. The host reads the same
    (``benchhand_core.checks.fits.axis_features``)."""
    return frozenset(
        name
        for name, feature in features_entry.items()
        if any(patch.get("support_type") == "cylinder" for patch in feature["locator"]["patches"])
    )


def dimension_fit(dimension: Any, operation: str, value: float, fits: Mapping[str, list[Fit]]) -> str:
    """The fit text that follows ``dimension``'s measured ``value``, or "" when no fit names its features."""
    named = [fit for feature in dimension.features for fit in fits.get(feature, ())]
    if not named:
        return ""
    if operation == "radius":
        raise refused(UNSUPPORTED, f"dimension {dimension.id}: a fit follows a diameter, not a radius")
    if operation not in FITTED_OPERATIONS:
        return ""
    texts = sorted({fit.text for fit in named})
    if len(texts) > 1:
        interfaces = ", ".join(sorted({fit.interface for fit in named}))
        message = (
            f"dimension {dimension.id}: the fits {interfaces} state other texts for it: {', '.join(texts)}"
        )
        raise refused(TABLE_INVALID, message)
    for fit in named:
        if fit.size_mm is not None and _exact(fit.size_mm) != drawn_size(value):
            message = (
                f"dimension {dimension.id}: the fit {fit.interface} states the size {_exact(fit.size_mm)} mm, and "
                f"the part's STEP measures {value:.3f} mm, drawn as {drawn_size(value)}"
            )
            raise refused(FIT_MISMATCH, message)
    return texts[0]
