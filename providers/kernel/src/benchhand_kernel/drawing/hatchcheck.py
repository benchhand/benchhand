# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``section.no_material`` and ``section.hatch``: a section's cut faces held to what is painted over them, kernel-free
(design-v8.7 §10 Part sheets, Section and detail checks; ported from
``reference/skills/cad-drawings/tests/test_section_hatch.py``). They read the painted lines and filled polygons of
role ``hatch`` and the cut faces' loops, never the layer's intention:

- a section with no cut face, or none with an area, cuts no material;
- each cut face is lined or filled solid, and a face with neither is missing its fill;
- one part takes one lining or one solid fill in a view: every lined face has the same angle and spacing, and no face
  is lined beside another that is solid;
- the lining runs at 45° to the largest face's main outline, spaced in proportion to the part's typical width, with at
  least 3 lines across that width and at least 0.7 mm between lines; a part whose typical width is under 3 times the
  least spacing is solid, and a wider one never;
- the lining is on every cut face, round a face's own holes and never over them: the lines painted over a face are
  exactly the lines of its lattice, cut at its outline and its holes, and no line lies over a hole or outside every
  face."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

from benchhand_kernel.drawing import hatch
from benchhand_kernel.drawing.findings import NO_MATERIAL, SECTION_HATCH, Finding
from benchhand_kernel.drawing.geometry import Point, Segment
from benchhand_kernel.drawing.hatch import Face
from benchhand_kernel.drawing.primitives import Line, Polygon

ANGLE_TOLERANCE_DEG = 0.5
SPACING_TOLERANCE = 0.02  # relative, plus SPACING_SLACK_MM
SPACING_SLACK_MM = 0.005
LIMIT_SLACK = 1e-3  # the painted list rounds lengths to 0.1 µm
MATCH_MM = 0.05  # how near a painted line's ends lie to the lattice line's
SLIVER_MM = 0.5  # a lattice piece shorter than this at a corner needn't be painted
MIN_AREA_MM2 = 1e-6
COVER_SHARE, COVER_SLACK_MM2 = 1e-3, 0.01


@dataclass(frozen=True)
class Lining:
    """The lining a face's painted lines make: their angle, their spacing and where one of them lies."""

    angle_deg: float
    spacing: float
    phase: float  # the offset of one line along the lines' normal


@dataclass
class _Covering:
    lines: list[Line]
    polygons: list[Polygon]


def no_material_findings(section: str, faces: Sequence[Face]) -> list[Finding]:
    """The section cuts no material when it has no cut face with an area."""
    if any(hatch.face_area(face) > MIN_AREA_MM2 for face in faces):
        return []
    return [Finding(NO_MATERIAL, f"section {section}: the cutting plane cuts no material")]


def _midpoint(segment: Segment) -> Point:
    return (segment.a + segment.b).scaled(0.5)


def _face_of(faces: Sequence[Face], p: Point) -> int | None:
    return next((i for i, face in enumerate(faces) if hatch.contains(face, p)), None)


def _sort(
    faces: Sequence[Face], lines: Sequence[Line], fills: Sequence[Polygon]
) -> tuple[list[_Covering], int]:
    """What is painted over each face, by where it lies, and the number of painted items over none."""
    held = [_Covering([], []) for _ in faces]
    stray = 0
    for painted in lines:
        i = _face_of(faces, _midpoint(painted.segment))
        stray += i is None
        if i is not None:
            held[i].lines.append(painted)
    for polygon in fills:
        i = _face_of(faces, hatch.centroid(polygon.points))
        stray += i is None
        if i is not None:
            held[i].polygons.append(polygon)
    return held, stray


def _angle_deg(segment: Segment) -> float:
    d = segment.b - segment.a
    return math.degrees(math.atan2(-d.y, d.x)) % 180.0


def _apart_deg(a: float, b: float) -> float:
    gap = abs(a - b) % 180.0
    return min(gap, 180.0 - gap)


def derive(lines: Sequence[Line]) -> Lining | str:
    """The lining the painted lines make, or why they make none."""
    longest = max(lines, key=lambda painted: painted.segment.length())
    angle = _angle_deg(longest.segment)
    if any(_apart_deg(_angle_deg(p.segment), angle) > ANGLE_TOLERANCE_DEG for p in lines):
        return "its lines are not parallel"
    a = math.radians(angle)
    normal = Point(math.sin(a), math.cos(a))
    levels = sorted((_midpoint(p.segment).x * normal.x + _midpoint(p.segment).y * normal.y) for p in lines)
    distinct = [levels[0]] + [b for a_, b in zip(levels, levels[1:], strict=False) if b - a_ > 0.01]
    if len(distinct) < 2:
        return "its lining is one line, with no spacing"
    gaps = [b - a_ for a_, b in zip(distinct, distinct[1:], strict=False)]
    spacing = min(gaps)
    if any(abs(g / spacing - round(g / spacing)) > 0.05 for g in gaps):
        return "its lines are not evenly spaced"
    return Lining(angle, spacing, distinct[0])


def _near(a: Point, b: Point) -> bool:
    return (a - b).length() <= MATCH_MM


def _painted(piece: Segment, lines: Sequence[Line]) -> bool:
    return any(
        (_near(piece.a, p.segment.a) and _near(piece.b, p.segment.b))
        or (_near(piece.a, p.segment.b) and _near(piece.b, p.segment.a))
        for p in lines
    )


def _lattice(face: Face, lining: Lining) -> list[Segment]:
    a = math.radians(lining.angle_deg)
    anchor = Point(math.sin(a), math.cos(a)).scaled(lining.phase)
    return hatch.hatch_lines(face, lining.angle_deg, lining.spacing, anchor)


def _coverage_findings(
    name: str, index: int, face: Face, lining: Lining, lines: Sequence[Line]
) -> list[Finding]:
    """The lines over a face are its lattice: one that leaves the face, and a stripe left bare, are findings."""
    findings = []
    over = sum(not hatch.lies_in(p.segment, face) for p in lines)
    if over:
        message = f"{name}: {over} lines of face {index} run over its own hole or past its outline"
        findings.append(Finding(SECTION_HATCH, message))
    bare = sum(piece.length() >= SLIVER_MM and not _painted(piece, lines) for piece in _lattice(face, lining))
    if bare:
        findings.append(
            Finding(SECTION_HATCH, f"{name}: the lining of face {index} leaves {bare} stripes bare")
        )
    return findings


def _density_findings(name: str, width: float, lining: Lining) -> list[Finding]:
    findings = []
    across = width / lining.spacing
    if across < hatch.MIN_LINES - LIMIT_SLACK:
        message = f"{name} gives {across:.1f} lines across its {width:.2f} mm typical width, under 3"
        findings.append(Finding(SECTION_HATCH, message))
    if lining.spacing < hatch.MIN_SPACING_MM - LIMIT_SLACK:
        message = f"{name} spaces its lines {lining.spacing:.2f} mm, under the 0.7 mm minimum"
        findings.append(Finding(SECTION_HATCH, message))
    return findings


def _proportion_findings(name: str, width: float, lining: Lining, faces: Sequence[Face]) -> list[Finding]:
    findings = []
    spacing = hatch.spacing_for(width)
    if abs(lining.spacing - spacing) > SPACING_TOLERANCE * spacing + SPACING_SLACK_MM:
        message = (
            f"{name} spaces its lines {lining.spacing:.2f} mm, not the {spacing:.2f} mm that fits its "
            f"{width:.2f} mm typical width"
        )
        findings.append(Finding(SECTION_HATCH, message))
    angle = hatch.lining_angle_deg(faces)
    if _apart_deg(lining.angle_deg, angle) > ANGLE_TOLERANCE_DEG:
        message = f"{name} lines at {lining.angle_deg:.1f}°, not 45° to the main outline ({angle:.1f}°)"
        findings.append(Finding(SECTION_HATCH, message))
    return findings


def _same(a: Lining, b: Lining) -> bool:
    return (
        _apart_deg(a.angle_deg, b.angle_deg) <= ANGLE_TOLERANCE_DEG
        and abs(a.spacing - b.spacing) <= SPACING_TOLERANCE * a.spacing + SPACING_SLACK_MM
    )


def _ways(fills: Sequence[Lining | None]) -> int:
    """How many different fills the faces have: solid is one, and each lining that differs from those before is one."""
    groups: list[Lining | None] = []
    for fill in fills:
        if not any(g is fill or (g is not None and fill is not None and _same(g, fill)) for g in groups):
            groups.append(fill)
    return len(groups)


def _solid_findings(name: str, index: int, face: Face, polygons: Sequence[Polygon]) -> list[Finding]:
    area = sum(hatch.polygon_area(p.points) for p in polygons)
    expected = hatch.face_area(face)
    if abs(area - expected) > COVER_SHARE * expected + COVER_SLACK_MM2:
        return [
            Finding(
                SECTION_HATCH,
                f"{name}: the solid fill of face {index} covers {area:.2f} of its {expected:.2f} mm²",
            )
        ]
    return []


def hatch_findings(
    section: str, faces: Sequence[Face], lines: Sequence[Line], fills: Sequence[Polygon]
) -> list[Finding]:
    """What is wrong with the lining or solid fill painted over a section's cut faces."""
    if not faces or no_material_findings(section, faces):
        return []
    name = f"section {section}"
    held, stray = _sort(faces, lines, fills)
    findings = (
        [Finding(SECTION_HATCH, f"{name}: {stray} hatch items lie over a hole or outside every cut face")]
        if stray
        else []
    )
    width = hatch.typical_width(faces)
    linings: list[Lining | None] = []
    for index, (face, covering) in enumerate(zip(faces, held, strict=True)):
        if covering.lines and covering.polygons:
            findings.append(Finding(SECTION_HATCH, f"{name}: face {index} is lined and filled solid at once"))
        elif covering.lines:
            lining = derive(covering.lines)
            if isinstance(lining, str):
                findings.append(Finding(SECTION_HATCH, f"{name}: face {index}: {lining}"))
                continue
            linings.append(lining)
            findings += _coverage_findings(name, index, face, lining, covering.lines)
        elif covering.polygons:
            linings.append(None)
            findings += _solid_findings(name, index, face, covering.polygons)
        else:
            findings.append(Finding(SECTION_HATCH, f"{name}: face {index} has a missing fill"))
    return findings + _part_findings(name, width, linings, faces)


def _part_findings(
    name: str, width: float, linings: Sequence[Lining | None], faces: Sequence[Face]
) -> list[Finding]:
    """What holds for the part as one: one fill, solid exactly when thin, the lining's angle, spacing and density."""
    findings: list[Finding] = []
    if _ways(linings) > 1:
        message = f"{name} is filled {_ways(linings)} ways across its cut faces; one part takes one lining or one solid fill in a view"
        return [Finding(SECTION_HATCH, message)]
    if not linings:
        return findings
    lining = linings[0]
    if lining is None and not hatch.is_thin(width):
        message = f"{name} is filled solid at a typical width of {width:.2f} mm, which takes a lining"
        findings.append(Finding(SECTION_HATCH, message))
    if lining is not None and hatch.is_thin(width):
        findings += _density_findings(name, width, lining)
        findings.append(
            Finding(SECTION_HATCH, f"{name} is lined at a typical width of {width:.2f} mm, which is solid")
        )
    elif lining is not None:
        findings += _proportion_findings(name, width, lining, faces)
    return findings
