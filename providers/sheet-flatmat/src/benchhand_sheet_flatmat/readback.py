# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Read the provider's own DXF back with ezdxf and compare it with the flat pattern it came from.

flatmat writes the DXF and the provider hands its bytes to the host, so a writer fault would otherwise ship as a
pass. The readback shares no code with the writer: it parses the text with ezdxf, samples each entity to a line
work (arcs exactly, splines with ezdxf's path module), and compares that with the flat pattern's loops and bend lines with shapely.
It looks at:

- the drawing units: ``$INSUNITS`` is 4, millimetres;
- the outline (layer ``OUTER``): its entities close into one ring, which lies within ``TOLERANCE`` of the pattern's
  outline everywhere, so an open outline, a scaled one and a mirrored one are all refused;
- the holes and slits (layer ``INNER``): the same, and the same number of closed rings;
- each bend line: its layer (``BEND_UP`` or ``BEND_DOWN``) and its two ends;
- each bend's label, at the middle of its first bend line: flatmat 0.2.1's ``delem`` text, such as ``+90 R2``.

Everything else in the DXF (the form and engraving rims, the text of features) isn't read, and the readback says
nothing of it.
"""

from __future__ import annotations

import io
import math
from collections import defaultdict
from collections.abc import Iterable
from typing import Any

import shapely
from ezdxf import path as ezpath
from ezdxf.document import Drawing
from ezdxf.entities.dxfgfx import DXFGraphic
from ezdxf.filemanagement import read
from ezdxf.lldxf.const import DXFError
from shapely.geometry import LineString
from shapely.ops import polygonize_full, unary_union

MM = 4
"""The value of ``$INSUNITS`` for millimetres."""
TOLERANCE = 5e-4
"""The largest distance in mm between a read-back loop and the pattern's, both flattened to 1e-5."""
FLATTEN = 1e-5
OUTER, INNER, TEXT = "OUTER", "INNER", "TEXT"
BEND_LAYERS = {"up": "BEND_UP", "down": "BEND_DOWN"}
DENSIFY = 0.02
"""The fraction of a segment at which the Hausdorff distance also looks, so a long segment's middle counts."""

Problem = dict[str, str]
Point = tuple[float, float]


def _problem(code: str, message: str) -> Problem:
    return {"code": code, "message": message}


def read_back(text: str, pattern: Any) -> list[Problem]:
    """Every way the DXF ``text`` disagrees with the flat ``pattern``, as ``{code, message}``: empty when it
    agrees. A text ezdxf can't read is one problem."""
    try:
        doc = read(io.StringIO(text))
    except (DXFError, ValueError, KeyError, IndexError) as unreadable:
        return [_problem("unreadable", f"ezdxf can't read the DXF: {unreadable}")]
    layers = _by_layer(doc)
    return [
        *_units(doc),
        *_outline(layers.get(OUTER, []), pattern),
        *_cuts(layers.get(INNER, []), pattern),
        *_bend_lines(layers, pattern),
        *_labels(layers.get(TEXT, []), pattern),
    ]


def _by_layer(doc: Drawing) -> dict[str, list[DXFGraphic]]:
    layers: dict[str, list[DXFGraphic]] = defaultdict(list)
    for entity in doc.modelspace():
        layers[entity.dxf.layer].append(entity)
    return layers


def _units(doc: Drawing) -> list[Problem]:
    units = doc.header.get("$INSUNITS")
    if units == MM:
        return []
    return [_problem("units", f"the DXF's $INSUNITS is {units}, not {MM} (millimetres)")]


def _arc(center: Point, radius: float, start_deg: float, sweep_deg: float) -> list[Point]:
    """Points on a circular arc from ``start_deg`` counter-clockwise through ``sweep_deg``, with a chord error of at
    most ``FLATTEN``. ezdxf's own path module approximates an arc with Bezier curves, which are off by up to 0.03 %
    of the radius, far over the tolerance for a hole, so arcs are sampled here."""
    step = 2 * math.acos(max(-1.0, 1 - FLATTEN / radius)) if radius > FLATTEN else math.pi / 4
    count = max(4, math.ceil(math.radians(sweep_deg) / max(step, 1e-6)))
    start = math.radians(start_deg)
    return [
        (
            center[0] + radius * math.cos(start + math.radians(sweep_deg) * i / count),
            center[1] + radius * math.sin(start + math.radians(sweep_deg) * i / count),
        )
        for i in range(count + 1)
    ]


def _points(entity: DXFGraphic) -> list[Point]:
    """One curve entity as a polyline: a line's ends, an arc or circle sampled exactly, a spline flattened."""
    kind = entity.dxftype()
    if kind == "LINE":
        return [(entity.dxf.start.x, entity.dxf.start.y), (entity.dxf.end.x, entity.dxf.end.y)]
    if kind == "CIRCLE":
        return _arc((entity.dxf.center.x, entity.dxf.center.y), entity.dxf.radius, 0.0, 360.0)
    if kind == "ARC":
        sweep = (entity.dxf.end_angle - entity.dxf.start_angle) % 360.0
        center = (entity.dxf.center.x, entity.dxf.center.y)
        return _arc(center, entity.dxf.radius, entity.dxf.start_angle, sweep)
    return [(v.x, v.y) for v in ezpath.make_path(entity).flattening(FLATTEN)]


def _lines(entities: Iterable[DXFGraphic]) -> list[LineString]:
    """The line work of the curve entities: each one as a polyline."""
    found = []
    for entity in entities:
        if entity.dxftype() in {"LINE", "ARC", "CIRCLE", "SPLINE"}:
            points = _points(entity)
            if len(points) >= 2:
                found.append(LineString(points))
    return found


def _loop(points: list[Point]) -> LineString:
    return LineString([*points, points[0]])


def _within(expected: Any, found: Any) -> bool:
    return bool(shapely.hausdorff_distance(expected, found, densify=DENSIFY) <= TOLERANCE)


def _outline(entities: list[DXFGraphic], pattern: Any) -> list[Problem]:
    rings, cuts, dangles, invalid = polygonize_full(unary_union(_lines(entities)))
    if len(rings.geoms) != 1 or cuts.geoms or dangles.geoms or invalid.geoms:
        return [
            _problem(
                "outline-open",
                f"the OUTER layer closes into {len(rings.geoms)} rings with {len(dangles.geoms)} loose ends, "
                "not one closed outline",
            )
        ]
    expected = _loop(pattern.outer.polyline(FLATTEN))
    if not _within(expected, rings.geoms[0].exterior):
        return [_problem("outline-differs", "the OUTER layer's outline is not the flat pattern's outline")]
    return []


def _cuts(entities: list[DXFGraphic], pattern: Any) -> list[Problem]:
    expected = [_loop(hole.polyline(FLATTEN)) for hole in pattern.holes]
    expected += [LineString(slit.polyline(FLATTEN)) for slit in pattern.slits]
    found = _lines(entities)
    if not expected and not found:
        return []
    if not expected or not found:
        return [
            _problem("cuts-differ", "the INNER layer and the flat pattern differ in having holes or slits")
        ]
    rings = polygonize_full(unary_union(found))[0]
    if len(rings.geoms) != len(pattern.holes):
        return [
            _problem(
                "cuts-differ",
                f"the INNER layer closes {len(rings.geoms)} holes, the flat pattern has {len(pattern.holes)}",
            )
        ]
    if not _within(unary_union(expected), unary_union(found)):
        return [_problem("cuts-differ", "the INNER layer's holes or slits are not the flat pattern's")]
    return []


def _ends(entity: DXFGraphic) -> tuple[Point, Point]:
    return (entity.dxf.start.x, entity.dxf.start.y), (entity.dxf.end.x, entity.dxf.end.y)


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


def _labels(entities: list[DXFGraphic], pattern: Any) -> list[Problem]:
    texts = [
        (each.dxf.text, (each.dxf.insert.x, each.dxf.insert.y))
        for each in entities
        if each.dxftype() == "TEXT"
    ]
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
