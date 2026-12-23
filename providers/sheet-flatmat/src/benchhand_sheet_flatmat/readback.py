# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Read the provider's own DXF back with ezdxf and compare it with the flat pattern it came from.

flatmat writes the DXF and the provider hands its bytes to the host, so a writer fault would otherwise ship as a
pass. The readback shares no code with the writer: it parses the text with ezdxf, samples each curve to line work in
the drawing's own coordinates (arcs and circles exactly, through their object coordinate system, and splines with
ezdxf's path module), and compares that with the flat pattern's loops and bend lines with shapely. It looks at:

- the drawing units: ``$INSUNITS`` is 4, millimetres;
- the layers: every entity is on one of flatmat's layers, and of a type flatmat writes there (``LAYER_TYPES``);
- the drawing plane: every point of a curve, a bend line and a label lies at z = 0, within ``TOLERANCE``;
- the outline (layer ``OUTER``): one curve per segment of the pattern's outline, closing into one ring, which lies
  within ``TOLERANCE`` of the pattern's outline everywhere, so an open outline, a scaled one and a mirrored one are
  all refused;
- the holes and slits (layer ``INNER``): the same, with one curve per segment and the same number of closed rings,
  so a duplicated cut is refused even where it overlaps the first;
- on each cut layer, before its line work is joined: no two lines along one line, and no two arcs along one circle,
  that share more than ``TOLERANCE`` of their length (``overlap.py``). A cut drawn twice over part of its length
  keeps the count and the union of a pattern edge made of two curves;
- the outline's box and the net area, the outline's area less the holes': within ``SIZE_TOLERANCE`` of the flat size
  and ``AREA_TOLERANCE`` of the flat area (design-v8.7 §6, DXF);
- each bend line: its layer (``BEND_UP`` or ``BEND_DOWN``) and its two ends;
- each bend's label, at the middle of its first bend line: flatmat 0.2.1's ``delem`` text, such as ``+90 R2``.

The work is bounded: at most ``MAX_ENTITIES`` entities, ``MAX_POINTS`` sampled points and ``MAX_PAIRS`` pairs of
curves looked at for an overlap. A DXF over any of them is one problem, ``too-complex`` (``OVER_BUDGET``), and the
provider doesn't publish it; one whose geometry can't be sampled (a radius of zero, a coordinate that isn't finite)
is one problem too. The form and
engraving rims and the text of features are checked for their layer and type only.
"""

from __future__ import annotations

import io
import math
from collections import defaultdict
from collections.abc import Iterable
from typing import Any

from ezdxf import path as ezpath
from ezdxf.document import Drawing
from ezdxf.entities.dxfgfx import DXFGraphic
from ezdxf.filemanagement import read
from ezdxf.lldxf.const import DXFError
from ezdxf.math import Vec3
from shapely import unary_union
from shapely.errors import GEOSException
from shapely.geometry import LineString, Polygon
from shapely.ops import polygonize_full

from benchhand_sheet_flatmat import overlap

MM = 4
"""The value of ``$INSUNITS`` for millimetres."""
TOLERANCE = 5e-4
"""The largest distance in mm between a read-back loop and the pattern's, both flattened to 1e-5."""
SIZE_TOLERANCE = 1e-3
"""The largest difference in mm between the outline's box and the flat size."""
AREA_TOLERANCE = 1e-4
"""The largest difference between the net area and the flat area, as a fraction of the flat area: 0.01 %."""
FLATTEN = 1e-5
GRID = 1e-7
"""The grid in mm the cut layers' line work is joined on. Two curves that meet are sampled each on its own, so their
shared end can come out an ulp apart, as where two half circles of a hole meet at 0 degrees, and a union without a
grid leaves the hole open there. The grid moves a point by at most half of it, far under ``TOLERANCE``."""
MAX_ENTITIES = 50_000
"""The most entities a DXF of one flat pattern may hold: far above a sheet-metal part's."""
MAX_POINTS = 2_000_000
"""The most points the readback samples from the curves of the cut layers, all together."""
MAX_PAIRS = 2_000_000
"""The most pairs of curves on the cut layers the readback looks at for an overlap, all together."""
OVER_BUDGET = "too-complex"
"""The code of the one problem of a DXF over ``MAX_ENTITIES``, ``MAX_POINTS`` or ``MAX_PAIRS``."""
OUTER, INNER, TEXT = "OUTER", "INNER", "TEXT"
BEND_LAYERS = {"up": "BEND_UP", "down": "BEND_DOWN"}
CURVES = frozenset({"LINE", "ARC", "CIRCLE", "SPLINE"})
LAYER_TYPES = {
    OUTER: CURVES,
    INNER: CURVES,
    "FORM": CURVES,
    "ENGRAVE": CURVES,
    "BEND_UP": frozenset({"LINE"}),
    "BEND_DOWN": frozenset({"LINE"}),
    TEXT: frozenset({"TEXT"}),
}
"""Each layer flatmat 0.2.1's ``write_dxf`` draws on, with the entity types it draws there."""
QUAD_SEGS = 16
NAME_CHARS = 64

Problem = dict[str, str]
Point = tuple[float, float]


def _problem(code: str, message: str) -> Problem:
    return {"code": code, "message": message}


class _Refused(Exception):
    """A DXF the readback stops at: one problem, and nothing else is compared."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.problem = _problem(code, message)


class _Budget:
    """The points or pairs left to look at before the readback refuses the DXF as too complex."""

    def __init__(self, limit: int, what: str) -> None:
        self.left = limit
        self.message = f"the DXF's curves need more than {limit} {what} to compare"

    def take(self, count: int) -> None:
        self.left -= count
        if self.left < 0:
            raise _Refused(OVER_BUDGET, self.message)


def read_back(text: str, pattern: Any) -> list[Problem]:
    """Every way the DXF ``text`` disagrees with the flat ``pattern``, as ``{code, message}``: empty when it
    agrees. A text ezdxf can't read, a DXF over a bound and geometry that can't be sampled are each one problem."""
    try:
        doc = read(io.StringIO(text))
    except (DXFError, ValueError, KeyError, IndexError) as unreadable:
        return [_problem("unreadable", f"ezdxf can't read the DXF: {unreadable}")]
    try:
        return _compared(doc, pattern)
    except _Refused as refused:
        return [refused.problem]
    except (DXFError, GEOSException, ValueError, TypeError, ZeroDivisionError, IndexError) as broken:
        return [_problem("malformed", f"the DXF's geometry can't be sampled: {type(broken).__name__}")]


def _compared(doc: Drawing, pattern: Any) -> list[Problem]:
    layers = _by_layer(doc)
    budget = _Budget(MAX_POINTS, "points")
    outline, ring = _outline(_lines(layers.get(OUTER, []), budget), pattern)
    cuts, holes = _cuts(_lines(layers.get(INNER, []), budget), pattern)
    return [
        *_units(doc),
        *_layers(layers),
        *_counts(layers, pattern),
        *_overlaps(layers, _Budget(MAX_PAIRS, "pairs")),
        *outline,
        *cuts,
        *_measures(ring, holes, pattern),
        *_bend_lines(layers, pattern),
        *_labels(layers.get(TEXT, []), pattern),
    ]


def _by_layer(doc: Drawing) -> dict[str, list[DXFGraphic]]:
    layers: dict[str, list[DXFGraphic]] = defaultdict(list)
    for count, entity in enumerate(doc.modelspace(), start=1):
        if count > MAX_ENTITIES:
            raise _Refused(OVER_BUDGET, f"the DXF holds more than {MAX_ENTITIES} entities")
        layers[entity.dxf.layer].append(entity)
    return layers


def _units(doc: Drawing) -> list[Problem]:
    units = doc.header.get("$INSUNITS")
    if units == MM:
        return []
    return [_problem("units", f"the DXF's $INSUNITS is {units}, not {MM} (millimetres)")]


def _layers(layers: dict[str, list[DXFGraphic]]) -> list[Problem]:
    """A problem for each layer flatmat doesn't draw on, and for each layer that holds a type flatmat doesn't draw
    there, such as an ``LWPOLYLINE`` on ``OUTER``."""
    problems = []
    for name, entities in sorted(layers.items()):
        allowed = LAYER_TYPES.get(name)
        if allowed is None:
            problems.append(
                _problem(
                    "layer-unknown",
                    f"the DXF has {len(entities)} entities on the layer {name[:NAME_CHARS]!r}, "
                    "which flatmat doesn't draw on",
                )
            )
        elif kinds := sorted({entity.dxftype() for entity in entities} - allowed):
            problems.append(
                _problem(
                    "entity-unexpected",
                    f"the {name} layer holds {', '.join(kinds)}, which flatmat doesn't draw there",
                )
            )
    return problems


def _counts(layers: dict[str, list[DXFGraphic]], pattern: Any) -> list[Problem]:
    """A problem for a cut layer whose curves aren't one per segment of the pattern's loops: a duplicated cut
    disappears in the line work's union, so only its count shows it."""
    expected = {
        OUTER: len(pattern.outer.segments),
        INNER: sum(len(loop.segments) for loop in (*pattern.holes, *pattern.slits)),
    }
    problems = []
    for layer, count in expected.items():
        found = sum(1 for entity in layers.get(layer, []) if entity.dxftype() in CURVES)
        if found != count:
            problems.append(
                _problem(
                    "entity-count",
                    f"the {layer} layer holds {found} curves, the flat pattern's loops there have {count} segments",
                )
            )
    return problems


def _overlaps(layers: dict[str, list[DXFGraphic]], budget: _Budget) -> list[Problem]:
    """A problem for each cut layer where two curves run along each other, looked at before the union joins them.
    The cut layers' geometry has been sampled by now, so every point here is finite and on the plane."""
    problems = []
    for layer in (OUTER, INNER):
        pieces = [piece for each in layers.get(layer, []) if (piece := _piece(each)) is not None]
        shared = overlap.first_overlap(pieces, TOLERANCE, budget.take)
        if shared is not None:
            problems.append(
                _problem(
                    "cut-overlap",
                    f"two curves on the {layer} layer run along each other for {shared:.4f} mm, "
                    "which would be cut twice",
                )
            )
    return problems


def _piece(entity: DXFGraphic) -> overlap.Piece | None:
    """A line, arc or circle in drawing coordinates, for the overlap check; None for another type."""
    kind = entity.dxftype()
    if kind == "LINE":
        start, end = _planar((entity.dxf.start, entity.dxf.end), entity)
        return overlap.Segment(start, end)
    if kind not in {"ARC", "CIRCLE"}:
        return None
    ocs = entity.ocs()
    [centre] = _planar([ocs.to_wcs(entity.dxf.center)], entity)
    if kind == "CIRCLE":
        return overlap.Arc(centre, entity.dxf.radius, 0.0, overlap.TAU)
    return _arc_piece(entity, centre)


def _arc_piece(entity: DXFGraphic, centre: Point) -> overlap.Arc:
    """An arc as it runs in drawing coordinates. It runs counter-clockwise in its object coordinate system, which
    is clockwise in the drawing's when its extrusion points down, so there it starts from its end."""
    sweep = math.radians((entity.dxf.end_angle - entity.dxf.start_angle) % 360.0)
    ends = _planar(entity.vertices([entity.dxf.start_angle, entity.dxf.end_angle]), entity)
    first = ends[0] if entity.ocs().uz.z >= 0 else ends[1]
    start = math.atan2(first[1] - centre[1], first[0] - centre[0])
    return overlap.Arc(centre, entity.dxf.radius, start, sweep)


def _arc_count(radius: float, sweep_deg: float) -> int:
    """The number of chords that keep an arc's chord error at most ``FLATTEN``."""
    step = 2 * math.acos(max(-1.0, 1 - FLATTEN / radius)) if radius > FLATTEN else math.pi / 4
    return max(4, math.ceil(math.radians(sweep_deg) / max(step, 1e-6)))


def _arc(entity: DXFGraphic, budget: _Budget) -> list[Vec3]:
    """An arc or circle sampled exactly, in drawing coordinates: its centre and angles are in its object coordinate
    system, which its extrusion sets, so it is sampled there and turned into the drawing's. A full circle ends on
    its first point. ezdxf's own path module approximates an arc with Bezier curves, which are off by up to 0.03 %
    of the radius, far over the tolerance for a hole, so arcs are sampled here."""
    radius = entity.dxf.radius
    if not (math.isfinite(radius) and radius > 0):
        raise _Refused(
            "malformed", f"a {entity.dxftype()} on the {entity.dxf.layer} layer has radius {radius}"
        )
    full = entity.dxftype() == "CIRCLE"
    start = 0.0 if full else entity.dxf.start_angle
    sweep = 360.0 if full else (entity.dxf.end_angle - start) % 360.0
    count = _arc_count(radius, sweep)
    budget.take(count + 1)
    centre = entity.dxf.center
    angles = [math.radians(start + sweep * i / count) for i in range(count + 1)]
    points = [
        Vec3(centre.x + radius * math.cos(a), centre.y + radius * math.sin(a), centre.z) for a in angles
    ]
    if full:
        points[-1] = points[0]
    return list(entity.ocs().points_to_wcs(points))


def _spline(entity: DXFGraphic, budget: _Budget) -> list[Vec3]:
    points = []
    for point in ezpath.make_path(entity).flattening(FLATTEN):
        budget.take(1)
        points.append(point)
    return points


def _planar(points: Iterable[Vec3], entity: DXFGraphic) -> list[Point]:
    """The points' drawing coordinates. Refused when one isn't finite, or lies off the plane z = 0."""
    flat = []
    for point in points:
        if not all(math.isfinite(value) for value in point):
            raise _Refused(
                "malformed", f"a {entity.dxftype()} on the {entity.dxf.layer} layer has a point at {point}"
            )
        if abs(point.z) > TOLERANCE:
            raise _Refused(
                "not-planar",
                f"a {entity.dxftype()} on the {entity.dxf.layer} layer lies off the drawing plane, at z = {point.z:g}",
            )
        flat.append((point.x, point.y))
    return flat


def _points(entity: DXFGraphic, budget: _Budget) -> list[Point]:
    """One curve entity as a polyline in drawing coordinates: a line's ends, an arc or circle sampled exactly, a
    spline flattened."""
    kind = entity.dxftype()
    if kind == "LINE":
        budget.take(2)
        return _planar((entity.dxf.start, entity.dxf.end), entity)
    if kind in {"ARC", "CIRCLE"}:
        return _planar(_arc(entity, budget), entity)
    return _planar(_spline(entity, budget), entity)


def _lines(entities: Iterable[DXFGraphic], budget: _Budget) -> list[LineString]:
    """The line work of the curve entities: each one as a polyline. Entities of other types are left out here;
    ``_layers`` names them."""
    found = []
    for entity in entities:
        if entity.dxftype() in CURVES:
            points = _points(entity, budget)
            if len(points) >= 2:
                found.append(LineString(points))
    return found


def _loop(points: list[Point]) -> LineString:
    return LineString([*points, points[0]])


def _within(expected: Any, found: Any) -> bool:
    """Whether every point of each lies within ``TOLERANCE`` of the other: their Hausdorff distance, measured as
    each covered by the other's buffer, in time near linear in the points, where shapely's densified Hausdorff
    distance is quadratic. The buffer's arcs are polygons of ``QUAD_SEGS`` sides a quarter, inside the true buffer
    by under 0.5 % of ``TOLERANCE``, so the test is that much stricter, never looser."""
    return bool(
        expected.buffer(TOLERANCE, quad_segs=QUAD_SEGS).covers(found)
        and found.buffer(TOLERANCE, quad_segs=QUAD_SEGS).covers(expected)
    )


def _outline(lines: list[LineString], pattern: Any) -> tuple[list[Problem], Polygon | None]:
    """The outline's problems and, when it agrees with the pattern's, its ring as a polygon."""
    rings, cuts, dangles, invalid = polygonize_full(unary_union(lines, grid_size=GRID))
    if len(rings.geoms) != 1 or cuts.geoms or dangles.geoms or invalid.geoms:
        problem = _problem(
            "outline-open",
            f"the OUTER layer closes into {len(rings.geoms)} rings with {len(dangles.geoms)} loose ends, "
            "not one closed outline",
        )
        return [problem], None
    ring = Polygon(rings.geoms[0].exterior)
    if not _within(_loop(pattern.outer.polyline(FLATTEN)), ring.exterior):
        return [
            _problem("outline-differs", "the OUTER layer's outline is not the flat pattern's outline")
        ], None
    return [], ring


def _cuts(found: list[LineString], pattern: Any) -> tuple[list[Problem], list[Polygon]]:
    """The holes' and slits' problems, and the holes the INNER layer closes."""
    expected = [_loop(hole.polyline(FLATTEN)) for hole in pattern.holes]
    expected += [LineString(slit.polyline(FLATTEN)) for slit in pattern.slits]
    if not expected and not found:
        return [], []
    if not expected or not found:
        return [
            _problem("cuts-differ", "the INNER layer and the flat pattern differ in having holes or slits")
        ], []
    joined = unary_union(found, grid_size=GRID)
    holes = list(polygonize_full(joined)[0].geoms)
    if len(holes) != len(pattern.holes):
        message = f"the INNER layer closes {len(holes)} holes, the flat pattern has {len(pattern.holes)}"
        return [_problem("cuts-differ", message)], holes
    if not _within(unary_union(expected), joined):
        return [_problem("cuts-differ", "the INNER layer's holes or slits are not the flat pattern's")], holes
    return [], holes


def _measures(ring: Polygon | None, holes: list[Polygon], pattern: Any) -> list[Problem]:
    """The outline's box against the flat size, and the net area against the flat area, measured on the DXF."""
    if ring is None:
        return []
    problems = []
    minx, miny, maxx, maxy = ring.bounds
    width, height = pattern.size
    if abs(maxx - minx - width) > SIZE_TOLERANCE or abs(maxy - miny - height) > SIZE_TOLERANCE:
        problems.append(
            _problem(
                "size-differs",
                f"the OUTER layer measures {maxx - minx:.6f} by {maxy - miny:.6f} mm, "
                f"the flat size is {width:.6f} by {height:.6f} mm",
            )
        )
    area = ring.area - sum(hole.area for hole in holes)
    if abs(area - pattern.area) > AREA_TOLERANCE * pattern.area:
        problems.append(
            _problem(
                "area-differs",
                f"the DXF's net area is {area:.6f} mm², the flat area is {pattern.area:.6f} mm²",
            )
        )
    return problems


def _ends(entity: DXFGraphic) -> tuple[Point, Point]:
    start, end = _planar((entity.dxf.start, entity.dxf.end), entity)
    return start, end


def _same_line(a: tuple[Point, Point], b: tuple[Point, Point]) -> bool:
    forward = math.dist(a[0], b[0]) <= TOLERANCE and math.dist(a[1], b[1]) <= TOLERANCE
    backward = math.dist(a[0], b[1]) <= TOLERANCE and math.dist(a[1], b[0]) <= TOLERANCE
    return forward or backward


def _bend_lines(layers: dict[str, list[DXFGraphic]], pattern: Any) -> list[Problem]:
    problems = []
    for direction, layer in BEND_LAYERS.items():
        found = [_ends(each) for each in layers.get(layer, []) if each.dxftype() == "LINE"]
        expected = [(line.p0, line.p1) for line in pattern.bend_lines if line.direction == direction]
        for line in expected:
            match = next((each for each in found if _same_line(line, each)), None)
            if match is None:
                problems.append(
                    _problem("bend-line-missing", f"the {layer} layer has no bend line at {_show(line)}")
                )
            else:
                found.remove(match)
        problems += [
            _problem(
                "bend-line-extra",
                f"the {layer} layer has a bend line at {_show(each)} that is not the pattern's",
            )
            for each in found
        ]
    return problems


def _show(line: tuple[Point, Point]) -> str:
    return " to ".join(f"({x:.4f}, {y:.4f})" for x, y in line)


def bend_label(bend: Any) -> str:
    """The text flatmat 0.2.1 writes at a bend, in its ``delem`` style: the direction's sign, the angle and the
    inner radius, with ``H`` or ``J`` ahead of a hem or a joggle."""
    prefix = {"hem": "H", "joggle": "J"}.get(bend.kind, "")
    sign = "+" if bend.direction == "up" else "-"
    return f"{prefix}{sign}{bend.angle_deg:.0f} R{bend.r_in:g}"


def _insert(entity: DXFGraphic) -> Point:
    """Where a text is placed, in drawing coordinates: its insertion point is in its object coordinate system."""
    [point] = _planar([entity.ocs().to_wcs(entity.dxf.insert)], entity)
    return point


def _labels(entities: list[DXFGraphic], pattern: Any) -> list[Problem]:
    texts = [(each.dxf.text, _insert(each)) for each in entities if each.dxftype() == "TEXT"]
    first = {}
    for line in pattern.bend_lines:
        first.setdefault(line.bend_id, line)
    bends = {bend.id: bend for bend in pattern.bends}
    problems = []
    for bend_id, line in first.items():
        middle = ((line.p0[0] + line.p1[0]) / 2, (line.p0[1] + line.p1[1]) / 2)
        label = bend_label(bends[bend_id])
        if not any(text == label and math.dist(at, middle) <= TOLERANCE for text, at in texts):
            problems.append(
                _problem(
                    "bend-label-missing",
                    f"bend {bend_id} has no label {label!r} at ({middle[0]:.4f}, {middle[1]:.4f})",
                )
            )
    return problems
