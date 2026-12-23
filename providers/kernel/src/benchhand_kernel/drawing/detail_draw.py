# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Drawing a part sheet's detail views on the part, with build123d (design-v8.7 §10 Part sheets, Detail views;
M4.14). What a detail view is, and what the checks read of it, is ``detail``, which needs no kernel.

A detail's parent is the first view that shows its feature: one that looks along the axis, draws a visible edge on
the feature's circle, and sees the feature's own rim. ``rim_seen`` tests the rim on the part: a ray toward the viewer
from the rim itself, ``RIM_INSET_MM`` toward the axis at the end nearest the viewer, meets no material. So a hole
behind another hole's rim on the same circle is never credited with that rim, even when the two diameters differ by
less than the 0.01 mm the drawn circle is matched within. The parent view is then drawn again at the detail's scale and cut at
the circle (``detail.clipped_svg``)."""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Any

import build123d as bd

from benchhand_kernel.drawing.detail import (
    LETTERS,
    TOLERANCE_MM,
    DetailView,
    boundary,
    clip_segment,
    clipped_svg,
    records,
    shows,
    text_of,
)
from benchhand_kernel.drawing.findings import DETAIL_LABEL, OVER_BUDGET, UNSUPPORTED, refused
from benchhand_kernel.drawing.geometry import Box, Point
from benchhand_kernel.drawing.layout import along_view
from benchhand_kernel.drawing.plan import View
from benchhand_kernel.drawing.resolved import AxisFeature, Feature, Vector, cross, dot
from benchhand_kernel.drawing.views import MAX_SVG_BYTES, draw_view

RIM_INSET_MM = (
    1e-4  # the rays start this far inside the rim, toward the axis: a hundredth of the circle's match
)
RAY_START_MM = 1e-3  # and this far in front of the rim, toward the viewer
RAYS = 8  # round the rim
RAY_MET_MM = 1e-6  # a ray that runs through more material than this is blocked


def _across(direction: Vector) -> tuple[Vector, Vector]:
    """Two unit vectors square to ``direction`` and to each other."""
    helper: Vector = (1.0, 0.0, 0.0) if abs(direction[0]) < 0.9 else (0.0, 1.0, 0.0)
    first = cross(direction, helper)
    size = math.sqrt(dot(first, first))
    first = (first[0] / size, first[1] / size, first[2] / size)
    return first, cross(direction, first)


def _blocked(shape: bd.Shape, start: bd.Vector, toward: bd.Vector, reach: float) -> bool:
    met = shape.intersect(bd.Edge.make_line(start, start + toward * reach))
    return met is not None and sum(e.length for e in met.edges()) > RAY_MET_MM


def rim_seen(shape: bd.Shape, feature: AxisFeature, direction: Vector) -> bool:
    """Whether a viewer along ``direction`` (from the part toward the viewer) sees the feature's own rim: one of
    eight rays toward the viewer, each from the rim at the axis end nearest the viewer, ``RIM_INSET_MM`` toward the
    axis, meets no material of the part."""
    near = max(feature.ends, key=lambda end: dot(end, direction))
    first, second = _across(feature.direction)
    toward = bd.Vector(*direction)
    box = shape.bounding_box()
    reach = 2 * box.diagonal + 1.0
    off_axis = max(feature.radius - RIM_INSET_MM, 0.0)
    for index in range(RAYS):
        angle = 2 * math.pi * index / RAYS
        offset = [
            off_axis * (math.cos(angle) * a + math.sin(angle) * b) for a, b in zip(first, second, strict=True)
        ]
        start = bd.Vector(*near) + bd.Vector(*offset) + toward * RAY_START_MM
        if not _blocked(shape, start, toward, reach):
            return True
    return False


def with_rims(shape: bd.Shape, views: dict[str, View], features: dict[str, Feature]) -> dict[str, View]:
    """Each view with the ids of the axis features whose own rim it sees (``View.rims``): the view looks along the
    feature's axis and ``rim_seen``. The rim a view draws on a feature's circle may be another feature's, which a
    leader to the feature must not end on."""
    axes = [f for f in features.values() if isinstance(f, AxisFeature)]
    return {
        key: replace(
            view,
            rims=frozenset(
                f.id for f in axes if along_view(view, f) and rim_seen(shape, f, view.plan.direction)
            ),
        )
        for key, view in views.items()
    }


@dataclass(frozen=True)
class DetailPlan:
    id: str
    letter: str
    feature: str
    scale_text: str
    factor: float
    parent: str


def _parent(shape: bd.Shape, ordinary_views: dict[str, View], feature: Feature) -> View | None:
    """The first view that draws the feature's circle and sees the feature's own rim."""
    for view in ordinary_views.values():
        if shows(view, feature):
            assert isinstance(feature, AxisFeature)  # shows() holds for a round feature only
            if rim_seen(shape, feature, view.plan.direction):
                return view
    return None


def _factor(record: Any, parse: Callable[[str], float], sheet_factor: float) -> tuple[str, float]:
    text = None if record.scale is None else text_of(record.scale)
    if text is None:
        raise refused(DETAIL_LABEL, f"detail {record.id}: it states no scale, so its label can't read one")
    if text == "auto":
        raise refused(UNSUPPORTED, f"detail {record.id}: scale auto: the sheet draws a stated scale")
    factor = parse(text)
    if factor <= sheet_factor * (1 + 1e-12):
        raise refused(UNSUPPORTED, f"detail {record.id}: scale {text} doesn't enlarge the sheet's scale")
    return text, factor


def plan_details(
    shape: bd.Shape,
    drawing: Any,
    ordinary_views: dict[str, View],
    features: dict[str, Feature],
    parse: Callable[[str], float],
) -> list[DetailPlan]:
    """Each detail view's plan with its parent view, the first view that shows its feature."""
    sheet_factor = next(iter(ordinary_views.values())).scale
    plans = []
    for index, record in enumerate(records(drawing)):
        text, factor = _factor(record, parse, sheet_factor)
        parent = _parent(shape, ordinary_views, features[record.feature])
        if parent is None:
            raise refused(
                UNSUPPORTED,
                f"detail {record.id}: no view draws {record.feature} as a round feature seen along its axis",
            )
        plans.append(DetailPlan(record.id, LETTERS[index], record.feature, text, factor, parent.plan.id))
    return plans


def draw_detail(shape: bd.Shape, plan: DetailPlan, parent: View, feature: AxisFeature) -> DetailView:
    """The parent view drawn again at the detail's scale and cut at the circle; the model origin is at sheet (0, 0)."""
    bound = boundary(feature, parent)
    drawn = draw_view(shape, replace(parent.plan, id=plan.id, beside="detail"), plan.factor)
    scale = plan.factor
    centre, radius = Point(scale * bound.u, -scale * bound.v), scale * bound.radius
    clipped = [
        [c for s in edges if (c := clip_segment(s, centre, radius)) is not None]
        for edges in (drawn.visible, drawn.hidden)
    ]
    circles = tuple((c, r) for c, r in drawn.circles if (c - centre).length() + r <= radius + TOLERANCE_MM)
    svg = clipped_svg(drawn.svg, bound, scale)
    if len(svg.encode()) > MAX_SVG_BYTES:  # the clip adds a few hundred bytes to a view that fitted
        raise refused(OVER_BUDGET, f"detail {plan.id}: its SVG is over {MAX_SVG_BYTES} bytes")
    box = Box(centre.x - radius, centre.y - radius, centre.x + radius, centre.y + radius)
    return DetailView(
        drawn.plan, scale, drawn.origin, tuple(clipped[0]), tuple(clipped[1]), circles, svg, box,
        parent.plan.id, plan.letter, plan.scale_text, plan.feature, bound, True,
    )  # fmt: skip


def draw_details(
    shape: bd.Shape,
    drawing: Any,
    ordinary_views: dict[str, View],
    features: dict[str, Feature],
    parse: Callable[[str], float],
) -> list[DetailView]:
    """Every detail view of the record, drawn and cut at its circle, with the model origin at sheet (0, 0). ``parse``
    reads a scale ``n:d`` as a factor, within the sheet's bounds on scales, and ``ordinary_views`` are at the
    sheet's scale."""
    drawn = []
    for plan in plan_details(shape, drawing, ordinary_views, features, parse):
        feature = features[plan.feature]
        assert isinstance(feature, AxisFeature)  # a parent view shows a round feature only
        drawn.append(draw_detail(shape, plan, ordinary_views[plan.parent], feature))
    return drawn
