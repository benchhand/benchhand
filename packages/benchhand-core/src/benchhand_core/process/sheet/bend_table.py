# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A press brake's bend table as the sheet plugin reads it (design-v8.7 §6 The bend table and Selection; bead
bhn-ni4ib.24).

A row is matched by the material, the measured thickness to 0.01 mm, the punch and the die (:func:`bend_key`), and
one punch and die serve every bend of a part in v1. The machine resolver refuses two rows with one key as
``bend.k_ambiguous``, so a resolved machine holds at most one row for a key; :func:`select_bend` still never picks
among several, because a wrong K is a wrong flat pattern.

A row states its K in a convention. Under ``ansi`` the figure is K, the neutral axis's offset over the thickness.
Under ``din`` it is DIN 6935's k, which is 2K, and :func:`row_k` hands the plugin K either way: a ``din`` row of 0.84
reaches it as 0.42."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from benchhand_contracts.models.process.sheet_schema import SheetBend, SheetConvention

__all__ = ["THICKNESS_STEP_MM", "BendKey", "NeutralK", "bend_key", "neutral_k", "row_k", "select_bend"]

THICKNESS_STEP_MM = 0.01
"""The thickness a row is matched to: a measured 1.996 mm sheet matches a 2 mm row."""
BendKey = tuple[str, int, str, str]
"""The material, the thickness in steps of 0.01 mm, the punch and the die."""


@dataclass(frozen=True)
class NeutralK:
    """The K of a row in flatmat's terms: ``scalar`` for a row that states one K, else ``by_r_over_t``, the pairs of
    inner radius over thickness and K, in the order the row lists them."""

    scalar: float | None
    by_r_over_t: tuple[tuple[float, float], ...] = ()


def bend_key(material: str, thickness_mm: float, punch: str, die: str) -> BendKey:
    """What a row and a part must share for the row to serve the part."""
    return (material, round(thickness_mm / THICKNESS_STEP_MM), punch, die)


def neutral_k(convention: SheetConvention, figure: float) -> float:
    """K from the figure a row states in ``convention``: ``ansi``'s is K, ``din``'s is 2K."""
    return figure / 2 if convention is SheetConvention.din else figure


def row_k(row: SheetBend) -> NeutralK:
    """The K of ``row``: its scalar, or its table, each figure converted from the row's convention."""
    if row.k is not None:
        return NeutralK(neutral_k(row.convention, row.k))
    points = row.k_by_r_over_t or []
    return NeutralK(None, tuple((point.r_over_t, neutral_k(row.convention, point.k)) for point in points))


def select_bend(
    bends: Sequence[SheetBend], material: str, thickness_mm: float, punch: str, die: str
) -> SheetBend | None:
    """The one row of ``bends`` that matches, or None when none does or several do."""
    wanted = bend_key(material, thickness_mm, punch, die)
    found = [row for row in bends if bend_key(row.material, row.thickness_mm, row.punch, row.die) == wanted]
    return found[0] if len(found) == 1 else None
