# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A press brake's bend table as the sheet plugin reads it (design-v8.7 §6 The bend table and Selection; bead
bhn-ni4ib.24).

A row is matched by the material, the measured thickness to 0.01 mm, the punch and the die (:func:`bend_key`), and
one punch and die serve every bend of a part in v1. The machine resolver refuses two rows with one key as
``bend.k_ambiguous``, so a resolved machine holds at most one row for a key; :func:`select_bend` still never picks
among several, because a wrong K is a wrong flat pattern.

A thickness is keyed in whole steps of 0.01 mm from its decimal text, half a step rounding up: 2.005 mm keys as
2.01 mm and 1.995 mm as 2.00 mm. The contract bounds a row's thickness to 0.01 to 100 mm, and a thickness outside
that range, or one that isn't a finite number, is refused with ``ValueError`` before any row is keyed or chosen, so a
measured 0 mm never meets a row.

A row states its K in a convention. Under ``ansi`` the figure is K, the neutral axis's offset over the thickness.
Under ``din`` it is DIN 6935's k, which is 2K, and :func:`row_k` hands the plugin K either way: a ``din`` row of 0.84
reaches it as 0.42."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from benchhand_contracts.models.process.sheet_schema import SheetBend, SheetConvention

__all__ = [
    "MAX_THICKNESS_MM",
    "MIN_THICKNESS_MM",
    "THICKNESS_STEP_MM",
    "BendKey",
    "NeutralK",
    "bend_key",
    "neutral_k",
    "row_k",
    "select_bend",
    "thickness_steps",
]

THICKNESS_STEP_MM = 0.01
"""The thickness a row is matched to: a measured 1.996 mm sheet matches a 2 mm row."""
MIN_THICKNESS_MM = 0.01
MAX_THICKNESS_MM = 100.0
"""The thicknesses a row may state, as the contract bounds them, and that a measurement may be matched at."""
_STEP = Decimal("0.01")
BendKey = tuple[str, int, str, str]
"""The material, the thickness in steps of 0.01 mm, the punch and the die."""


@dataclass(frozen=True)
class NeutralK:
    """The K of a row in flatmat's terms: ``scalar`` for a row that states one K, else ``by_r_over_t``, the pairs of
    inner radius over thickness and K, in the order the row lists them."""

    scalar: float | None
    by_r_over_t: tuple[tuple[float, float], ...] = ()


def thickness_steps(thickness_mm: float) -> int:
    """``thickness_mm`` in whole steps of 0.01 mm, half a step rounding up. ``ValueError`` for a thickness that
    isn't a finite number from ``MIN_THICKNESS_MM`` to ``MAX_THICKNESS_MM``."""
    if not (math.isfinite(thickness_mm) and MIN_THICKNESS_MM <= thickness_mm <= MAX_THICKNESS_MM):
        raise ValueError(
            f"a thickness must be a finite number from {MIN_THICKNESS_MM:g} to {MAX_THICKNESS_MM:g} mm"
        )
    return int((Decimal(repr(float(thickness_mm))) / _STEP).to_integral_value(rounding=ROUND_HALF_UP))


def bend_key(material: str, thickness_mm: float, punch: str, die: str) -> BendKey:
    """What a row and a part must share for the row to serve the part. ``ValueError`` for a thickness outside the
    contract's range (:func:`thickness_steps`)."""
    return (material, thickness_steps(thickness_mm), punch, die)


def neutral_k(convention: SheetConvention, figure: float) -> float:
    """K from the figure a row states in ``convention``: ``ansi``'s is K, ``din``'s is 2K."""
    return figure / 2 if convention is SheetConvention.din else figure


def row_k(row: SheetBend) -> NeutralK:
    """The K of ``row``: its scalar, or its table, each figure converted from the row's convention."""
    if row.k is not None:
        return NeutralK(neutral_k(row.convention, row.k))
    points = [] if row.k_by_r_over_t is None else row.k_by_r_over_t
    return NeutralK(None, tuple((point.r_over_t, neutral_k(row.convention, point.k)) for point in points))


def select_bend(
    bends: Sequence[SheetBend], material: str, thickness_mm: float, punch: str, die: str
) -> SheetBend | None:
    """The one row of ``bends`` that matches, or None when none does or several do. A measured ``thickness_mm``
    that isn't a finite number from ``MIN_THICKNESS_MM`` to ``MAX_THICKNESS_MM``, such as 0, is ``ValueError`` before
    any row is looked at: no row serves it, and the caller must say why."""
    wanted = bend_key(material, thickness_mm, punch, die)
    found = [row for row in bends if bend_key(row.material, row.thickness_mm, row.punch, row.die) == wanted]
    return found[0] if len(found) == 1 else None
