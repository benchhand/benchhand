# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The plan of a sheet's views and a placed view, both kernel-free (design-v8.7 §10 Part sheets; ported from
``research/drawing-layer/drawing_layer/views.py``).

Each record view is orthographic and ``normal_to`` a plane feature, and the viewpoint is on that plane's outward
normal. The first view is the principal view, with the model's +z up; every other view must be a principal
projection of it, placed where the projection method puts it: first angle draws the view from above below the
principal and the view from the right on its left. A detail view, a view along another reference, a
``coordinate_frame`` and a principal view along z are refused with ``drawing.unsupported``. A section view isn't
planned here: ``compose`` takes it out before this plan, and ``section`` draws it."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from benchhand_kernel.drawing.findings import UNSUPPORTED, refused
from benchhand_kernel.drawing.geometry import Box, Point, Segment
from benchhand_kernel.drawing.resolved import Feature, PlaneFeature, Vector, cross, dot, neg

VISIBLE_MM, HIDDEN_MM = 0.5, 0.25  # ISO 128-20 line widths of the 0.5 group: wide and narrow
UP: Vector = (0.0, 0.0, 1.0)


def _same(a: Vector, b: Vector) -> bool:
    return dot(a, b) > 1 - 1e-9


@dataclass(frozen=True)
class ViewPlan:
    """Where a view looks from, the sheet's up and right in model space, and where it goes beside the principal."""

    id: str
    direction: Vector  # from the part toward the viewer
    up: Vector
    right: Vector
    beside: str  # principal, above, below, left or right of the principal view


def _kind(view: Any) -> str:
    return str(getattr(view.kind, "value", view.kind))


def plan_views(views: Sequence[Any], features: dict[str, Feature], projection: str) -> list[ViewPlan]:
    """The record's views, the principal one first."""
    plans: list[ViewPlan] = []
    for view in views:
        if _kind(view) != "orthographic" or not isinstance(view.normal_to, str):
            raise refused(
                UNSUPPORTED, f"view {view.id}: the sheet draws orthographic views normal_to a plane only"
            )
        feature = features.get(view.normal_to)
        if not isinstance(feature, PlaneFeature):
            raise refused(UNSUPPORTED, f"view {view.id}: normal_to {view.normal_to} is not a plane feature")
        direction = feature.normal
        if not plans:
            if abs(dot(direction, UP)) > 1e-9:
                raise refused(UNSUPPORTED, f"view {view.id}: a principal view along z has no +z up")
            plans.append(ViewPlan(view.id, direction, UP, cross(neg(direction), UP), "principal"))
            continue
        plans.append(_projected(view.id, direction, plans[0], projection))
    if not plans:
        raise refused(UNSUPPORTED, "the drawing names no view")
    return plans


def _projected(view_id: str, direction: Vector, principal: ViewPlan, projection: str) -> ViewPlan:
    flip = {"above": "below", "below": "above", "left": "right", "right": "left"}
    placements = [
        (principal.up, neg(principal.direction), "below"),  # seen from above
        (neg(principal.up), principal.direction, "above"),  # seen from below
        (principal.right, principal.up, "left"),  # seen from the right
        (neg(principal.right), principal.up, "right"),  # seen from the left
    ]
    for seen_from, up, first_angle in placements:
        if _same(direction, seen_from):
            beside = first_angle if projection == "first_angle" else flip[first_angle]
            return ViewPlan(view_id, direction, up, cross(neg(direction), up), beside)
    raise refused(UNSUPPORTED, f"view {view_id}: not a principal projection of the first view")


@dataclass(frozen=True)
class View:
    """A placed view: the sheet position of the model origin, its scale, its edges as sheet segments, and its SVG."""

    plan: ViewPlan
    scale: float
    origin: Point
    visible: tuple[Segment, ...]
    hidden: tuple[Segment, ...]
    circles: tuple[tuple[Point, float], ...]  # the visible full circles: centre and sheet radius
    svg: str
    svg_box: Box  # the sheet box the SVG image covers
    rims: frozenset[tuple[str, float]] = field(default=frozenset(), kw_only=True)
    """Each ordinary leader target's id with a leader angle at whose tip this view sees the target's own rim
    (``detail_draw.with_rims``), as a ray on the part finds it: a visible edge on a feature's circle may be another
    feature's rim over the feature's hidden one, on part of the circle or all of it. A view that is given none
    sees no feature's rim."""

    def to_sheet(self, p: Vector) -> Point:
        return Point(
            self.origin.x + self.scale * dot(p, self.plan.right),
            self.origin.y - self.scale * dot(p, self.plan.up),
        )

    @property
    def box(self) -> Box:
        return Box.around([s.a for s in self.visible] + [s.b for s in self.visible])

    def moved(self, by: Point) -> View:
        def shift(s: Segment) -> Segment:
            return Segment(s.a + by, s.b + by)

        box = self.svg_box
        return View(
            self.plan,
            self.scale,
            self.origin + by,
            tuple(shift(s) for s in self.visible),
            tuple(shift(s) for s in self.hidden),
            tuple((c + by, r) for c, r in self.circles),
            self.svg,
            Box(box.x0 + by.x, box.y0 + by.y, box.x1 + by.x, box.y1 + by.y),
            rims=self.rims,
        )
