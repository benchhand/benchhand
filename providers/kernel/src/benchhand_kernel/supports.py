# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Where a part's FDM supports go in a print orientation: ``support_map`` of ``kernel/inspect`` (design-v8.8 §14
M6.5; bead bhn-bn3w.9.16).

The part is turned about the origin by the orientation and rests on the bed, the plane of the lowest point of its
valid closed solids. Each face is decided in the turned part, and named by the B-rep index it has in the part's
STEP, which the turn doesn't change:

- **Overhangs.** A planar face needs support when its outward normal points down by more than the threshold from
  horizontal, so ``-n_z > sin(overhang_max_deg)``, unless it lies on the bed. Its normal is one, so the rule is
  exact. A cylinder or cone whose axis is along z has one normal height all round, so it is exact too. Any other
  curved face is sampled on the wall grid (``measure.face_samples``): a sample point off the bed whose normal points
  down past the threshold is a witness that the face needs support. A curved face with no witness is ``curved``,
  unclassified, as a sample bounds nothing between samples.
- **Bands.** A tolerance never proves a face clear. A normal whose height lies within the float error of the
  threshold's sine, either side, or a downward face whose top lies above the bed by no more than that error, is
  ``ambiguous``, unclassified. Only a face exactly on the bed lies on it.
- **The print files' precision.** The 3MF places each corner within ``EXPORT_MM`` of the B-rep: six decimals, and
  the agreement its export check allows with the STL. That can turn a plane's normal by the angle whose sine is
  twice that over the plane's width, and a cylinder's or cone's by as much over its mean generator, and each
  triangle of the face's mesh by as much over that triangle's own width, which a sliver makes far narrower than its
  face. So a face that such a turn of it or of any of its triangles could carry across the threshold, either way, is
  ``ambiguous`` too. The mesh is the print files' own: ``glb.face_meshes``, which the export reads, on the kernel
  that exports them, which the host asks for the map. A cylinder's or cone's triangles are chords of it, whose
  normals can point another way than any of its own, so each is judged too, and the face takes the verdict only when
  its normal and every triangle's agree. A face with no triangle in the mesh, or that the turned part's index
  doesn't name, is ``ambiguous`` before any rule, the bed's included: no missing evidence clears a face.
- **The print files' turn.** The export applies the orientation's matrix at six decimals (``rotation.rounded``).
  When that matrix is a rotation, as each quarter turn's is, the map turns the part by it, so it decides the part
  the print files place. When it isn't, the map turns the part by the exact rotation, and reads each normal, and
  projects each face, through the linear map from that rotation to the print files' placement, which is exact for a
  plane and a projection. What the rounding can still move it bands: a vertical cylinder's or cone's normal height
  by ``ROUNDED_NORMAL``, as its axis leans, and a height by its share of the part's reach, so no face lies on the bed.
- **Landings.** From each overhang's sample points that need support, a ray along the print files' -z, started
  just off the face in air, meets the first face of the part below it. It lands there when it meets the face inside
  it and enters the material, the face's outward normal pointing against the ray. A ray that meets a face on its
  boundary, or from inside, makes that face ``boundary``. A ray that meets no face lands on the bed.
- **Protected faces** are decided exactly: a protected face that no overhang lists and no ray lands on, and that
  can take a vertical ray at all, is ``shadowed`` when the exact projection along the print files' -z of an
  overhang or an undecided face covers any of it, as material between may stop the supports and the rays can't
  tell. One under no such projection receives none. A face takes no vertical ray only when every normal of it,
  bounded over the whole face and not at a sample, points down by more than the print files' precision can turn it.

A part with more than ``SUPPORT_FACES_MAX`` faces, no valid closed solid, or a face outside its valid closed solids,
which the map would neither decide nor cast onto, is unmapped. Each orientation's map is made once per direction
the part's up takes, as a spin about z moves no face's normal height and no ray's target, and once per turn where
the print files' rounding is read."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from benchhand_kernel import glb, measure, mesh, rotation, skins

__all__ = ["SUPPORT_FACES_MAX", "Map", "PartMap", "part_map"]

SUPPORT_FACES_MAX = 2000
"""The most faces of a part the provider maps: each protected face's projection test is a Boolean per overhang."""
LATERAL_TOLERANCE = 1e-12
"""How far a unit normal's x and y may be from 0 for a face to lie flat, and an axis's for it to be along z: past
the float error of a unit vector turned by a rotation."""
ANGLE_TOLERANCE = 1e-12
"""The float error of a unit normal's height: one within it of the threshold's sine, either side, is ambiguous."""
BED_TOLERANCE_MM = 1e-9
"""The float error of a height: a downward face whose top lies above the bed by no more is ambiguous, and a sample
point no higher is on the bed."""
ROUNDED_NORMAL = 1e-5
"""How far a unit normal's height may move between the exact rotation and the six-decimal matrix the print files
apply, when that matrix isn't a rotation: each entry is off by at most half a millionth, which moves the normal by
under 3e-6. It bands a vertical cylinder or cone, whose axis the print files lean by as much."""
ORTHONORMAL = 1e-14
"""How far the six-decimal matrix's rows may be from orthonormal for the map to turn the part by it."""
RAY_LIFT_MM = 1e-4
"""How far off an overhang, along its outward normal, a landing ray starts, so it doesn't meet the face it leaves."""
WITNESS_MM = 1e-5
"""How far a feature's witness point may be from the face it names, as ``draw_sheet`` reads it."""
EXPORT_MM = 1e-6 + mesh.TOLERANCE_MM
"""How far the print files may place a point of a face from where the B-rep has it: the 3MF writes each corner at
six decimals, which moves it by under 1e-6 mm, and the export check takes a 3MF whose corners sit within
``mesh.TOLERANCE_MM`` of the STL's."""
NORMAL_COSINE = 1 - 1e-6
"""How near the face's outward normal at a witness point must be to the witness's normal."""
CURVED, BOUNDARY, SHADOWED, AMBIGUOUS = "curved", "boundary", "shadowed", "ambiguous"
OVERHANG, CLEAR = "overhang", "clear"

Vector = tuple[float, float, float]


@dataclass
class Map:
    """One orientation's map: the area of each overhang, the overhangs whose rays land on each face, and why each
    unclassified face is."""

    overhangs: dict[int, float] = field(default_factory=dict)
    landings: dict[int, set[int]] = field(default_factory=dict)
    unclassified: dict[int, str] = field(default_factory=dict)

    def values(self, orientation: Any) -> dict[str, Any]:
        return {
            "orientation": orientation,
            "overhangs": [{"face": face, "area_mm2": area} for face, area in sorted(self.overhangs.items())],
            "landings": [
                {"face": face, "from": sorted(came)} for face, came in sorted(self.landings.items())
            ],
            "unclassified": [
                {"face": face, "reason": why} for face, why in sorted(self.unclassified.items())
            ],
            "support_area_mm2": math.fsum(self.overhangs.values()),
        }


@dataclass
class PartMap:
    """A part's protected features, resolved, and its map in each orientation, or why it has none."""

    features: list[dict[str, Any]]
    maps: list[Map] | None = None
    reason: str | None = None

    def values(self, orientations: Sequence[Any]) -> dict[str, Any]:
        row: dict[str, Any] = {"features": self.features}
        if self.maps is None:
            return {"status": "unmapped", "reason": self.reason or "the part isn't mapped", **row}
        maps = [each.values(orientation) for each, orientation in zip(self.maps, orientations, strict=True)]
        return {"status": "mapped", **row, "maps": maps}


@dataclass(frozen=True)
class _Mesh:
    """What the print files' mesh holds of one face: ``turn``, how far they may turn its narrowest triangle, and, for
    a cylinder or cone, each triangle's outward unit normal as modelled."""

    turn: float
    normals: tuple[Vector, ...] = ()


@dataclass(frozen=True)
class _Bands:
    """How one orientation's map reads the threshold and the bed: ``sine`` is the threshold's, ``axial`` how far a
    vertical cylinder's or cone's normal height may be off besides, ``bed_mm`` how far a height may be. ``placed``
    turns a normal of the map into the print files' direction of it, and ``down`` is the print files' -z in the map;
    ``placed`` is None when the map turns the part as they do. ``meshes`` is the print files' mesh of each face, by
    its B-rep index, and ``turn`` the matrix the map turns the part, and so each triangle's normal, by."""

    sine: float
    axial: float = 2 * LATERAL_TOLERANCE
    bed_mm: float = BED_TOLERANCE_MM
    placed: rotation.Matrix | None = None
    down: Vector = (0.0, 0.0, -1.0)
    meshes: Mapping[int, _Mesh] = field(default_factory=dict)
    turn: rotation.Matrix = rotation.IDENTITY


@dataclass(frozen=True)
class _Face:
    index: int
    face: Any
    verdict: str
    """``overhang``, ``clear``, ``curved`` or ``ambiguous``."""
    samples: tuple[tuple[Vector, Vector], ...] = ()
    """The points a landing ray starts from, each with the face's outward normal there."""
    vertical_only: bool = False
    """Whether no vertical ray can enter the face: each of its normals points down by more than the print files can
    turn it, bounded over the whole face."""


def _normal(face: Any, u: float, v: float) -> Vector | None:
    from OCP.BRepGProp import BRepGProp_Face  # noqa: PLC0415
    from OCP.gp import gp_Pnt, gp_Vec  # noqa: PLC0415

    point, normal = gp_Pnt(), gp_Vec()
    BRepGProp_Face(face).Normal(u, v, point, normal)
    length = normal.Magnitude()
    if length <= 0.0:
        return None
    return (normal.X() / length, normal.Y() / length, normal.Z() / length)


def _along_z(direction: Any) -> bool:
    return abs(direction.X()) <= LATERAL_TOLERANCE and abs(direction.Y()) <= LATERAL_TOLERANCE


def _dot(one: Sequence[float], other: Sequence[float]) -> float:
    return math.fsum(a * b for a, b in zip(one, other, strict=True))


def _height(normal: Vector, bands: _Bands) -> float:
    """The height of ``normal`` as the print files place it."""
    if bands.placed is None:
        return normal[2]
    seen = rotation.turn([normal], bands.placed)[0]
    return seen[2] / math.hypot(*seen)


def _tilt(index: int, face: Any, spread: float, bands: _Bands) -> float:
    """How far the print files may turn the normal of ``face``, moving each of its points by ``EXPORT_MM``: a face
    whose normal turns by ``t`` has two points ``width * sin(t)`` apart across the turned plane, so ``sin(t)`` is at
    most ``2 * EXPORT_MM`` over its width, and a half turn when that is 1 or more. The width is bounded from below by
    its area over the extent it is read across, ``spread`` times its box's diagonal: once for a plane, whose area
    is at most its width times its diameter, and pi times for a cylinder or cone, whose mean generator is its area
    over a circle's length. Its narrowest triangle may turn further (``bands.meshes``), and the most of the two
    bounds it; a face with no mesh may turn by a half turn."""
    bounds = measure.geometry_bounds_of(face)
    diagonal = math.dist(bounds[:3], bounds[3:])
    width = _area(face) / (spread * diagonal) if diagonal > 0.0 else 0.0
    sine = 2 * EXPORT_MM / width if width > 0.0 else math.inf
    whole = math.asin(sine) if sine < 1.0 else math.pi
    meshed = bands.meshes.get(index)
    return max(whole, meshed.turn if meshed is not None else math.pi)


def _cross(a: Vector, b: Vector, c: Vector) -> Vector:
    one = [q - p for p, q in zip(a, b, strict=True)]
    other = [q - p for p, q in zip(a, c, strict=True)]
    return (
        one[1] * other[2] - one[2] * other[1],
        one[2] * other[0] - one[0] * other[2],
        one[0] * other[1] - one[1] * other[0],
    )


def _width(a: Vector, b: Vector, c: Vector) -> float:
    """The width of the triangle ``a b c``, its least altitude: twice its area over its longest side, 0 when it has
    none."""
    longest = max(math.dist(a, b), math.dist(b, c), math.dist(c, a))
    return math.hypot(*_cross(a, b, c)) / longest if longest > 0.0 else 0.0


def _sliver_turn(width: float) -> float:
    """How far the print files may turn a triangle ``width`` wide, moving each corner by ``EXPORT_MM``: the moved
    triangle is at least ``width - 2 * EXPORT_MM`` wide, and its corners' heights off the first plane differ by at
    most ``2 * EXPORT_MM``, so the tangent of the turn is at most the one over the other. A triangle no wider than
    ``2 * EXPORT_MM`` may turn over, a half turn."""
    reach = 2 * EXPORT_MM
    return math.atan(reach / (width - reach)) if width > reach else math.pi


def _round(face: Any) -> bool:
    """Whether ``face`` is a cylinder or a cone, whose triangles are chords of it."""
    from OCP.BRepAdaptor import BRepAdaptor_Surface  # noqa: PLC0415
    from OCP.GeomAbs import GeomAbs_Cone, GeomAbs_Cylinder  # noqa: PLC0415

    return BRepAdaptor_Surface(face, True).GetType() in (GeomAbs_Cylinder, GeomAbs_Cone)


def _unit_normals(corners: Sequence[tuple[Vector, Vector, Vector]]) -> tuple[Vector, ...]:
    """The outward unit normal of each triangle that has one; one with no area turns by a half turn anyway."""
    found = []
    for each in corners:
        normal = _cross(*each)
        length = math.hypot(*normal)
        if length > 0.0:
            found.append((normal[0] / length, normal[1] / length, normal[2] / length))
    return tuple(found)


def _meshes(shape: Any) -> dict[int, _Mesh]:
    """The print files' mesh of each face, by its B-rep index: ``glb.face_meshes``, as the export reads it, of a copy
    of the part as modelled, once, which leaves the part unmeshed; a turn moves no triangle's width. Every triangle
    of the face counts, including one the export's six decimals collapse and leave out. A face with no triangle is
    left out, so no rule decides it."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy  # noqa: PLC0415

    copy = BRepBuilderAPI_Copy(shape).Shape()
    found: dict[int, _Mesh] = {}
    for index, (face, meshed) in enumerate(zip(measure.faces_of(copy), glb.face_meshes(copy), strict=True)):
        if meshed is None or not meshed[1]:
            continue
        points, triangles = meshed
        corners = [(points[a], points[b], points[c]) for a, b, c in triangles]
        narrowest = min(_width(*each) for each in corners)
        found[index] = _Mesh(_sliver_turn(narrowest), _unit_normals(corners) if _round(face) else ())
    return found


def _slope(normal: Vector, bands: _Bands, tilt: float, slack: float = 0.0) -> str:
    """Whether ``normal``, turned by up to ``tilt`` either way, points down past the threshold, ``overhang``, short
    of it, ``clear``, or may lie on either side or within the band of it, ``ambiguous``: a tolerance never proves a
    face clear."""
    down, band = -_height(normal, bands), ANGLE_TOLERANCE + slack
    off = math.acos(max(-1.0, min(1.0, down)))
    if math.cos(min(math.pi, off + tilt)) > bands.sine + band:
        return OVERHANG
    if math.cos(max(0.0, off - tilt)) < bands.sine - band:
        return CLEAR
    return AMBIGUOUS


def _level(normal: Vector, bands: _Bands, tilt: float) -> bool:
    """Whether no vertical ray can enter a face with the one ``normal``, turned by up to ``tilt``: it points down by
    more than that."""
    return tilt < math.pi / 2 and _height(normal, bands) + math.sin(tilt) <= 0.0


def _stretch(found: rotation.Matrix) -> float:
    """A bound on how far ``found`` lengthens a vector: the square root of its largest column and row sums."""
    rows = max(math.fsum(abs(each) for each in row) for row in found)
    columns = max(math.fsum(abs(row[j]) for row in found) for j in range(3))
    return math.sqrt(rows * columns)


def _round_level(normal: Vector, axis: Vector, bands: _Bands, tilt: float) -> bool:
    """Whether no vertical ray can enter a cylinder or cone about ``axis`` whose outward normal at one point is
    ``normal``, turned by up to ``tilt``. Every normal of it makes one angle with the axis, so the highest any
    reaches in the print files is bounded over the whole face: along the axis by that angle, and across it by the
    part of the print files' up that lies across it."""
    if tilt >= math.pi / 2:
        return False
    placed = bands.placed or rotation.IDENTITY
    up = placed[2]
    along, cosine = _dot(up, axis), _dot(normal, axis)
    across = math.hypot(*(u - along * a for u, a in zip(up, axis, strict=True)))
    top = cosine * along + math.sqrt(max(0.0, 1.0 - cosine * cosine)) * across
    return top + math.sin(tilt) * _stretch(placed) <= 0.0


def _planar(index: int, face: Any, surface: Any, bands: _Bands, bed: float) -> _Face:
    """A planar face, decided by its one outward normal: a downward face lies on the bed only when its top is the
    bed's height exactly, in a map that turns the part as the print files do, and no turn of its mesh makes it
    ambiguous."""
    normal = _normal(face, surface.FirstUParameter(), surface.FirstVParameter())
    if normal is None:
        return _Face(index, face, CURVED)
    tilt = _tilt(index, face, 1.0, bands)
    slope = _slope(normal, bands, tilt)
    if slope == CLEAR:
        return _Face(index, face, CLEAR, vertical_only=_level(normal, bands, tilt))
    if slope == AMBIGUOUS:
        return _Face(index, face, AMBIGUOUS, vertical_only=_level(normal, bands, tilt))
    flat = abs(normal[0]) <= LATERAL_TOLERANCE and abs(normal[1]) <= LATERAL_TOLERANCE
    gap = measure.geometry_bounds_of(face)[5] - bed
    if flat and gap <= 0.0 and bands.placed is None:
        return _Face(index, face, CLEAR, vertical_only=True)
    if gap <= bands.bed_mm:
        return _Face(index, face, AMBIGUOUS, vertical_only=_level(normal, bands, tilt))
    return _Face(index, face, OVERHANG, tuple(measure.face_samples(face)), vertical_only=True)


def _facets(index: int, bands: _Bands) -> list[Vector]:
    """The outward unit normal of each triangle of the face's mesh, turned as the map turns the part."""
    meshed = bands.meshes.get(index)
    turned = rotation.turn(meshed.normals, bands.turn) if meshed is not None else []
    return [
        (x / length, y / length, z / length) for x, y, z in turned if (length := math.hypot(x, y, z)) > 0.0
    ]


def _axial(index: int, face: Any, axis: Any, bands: _Bands) -> _Face:
    """A cylinder or cone about a vertical ``axis``: one normal height all round, read at a sample, with the band
    widened by how far its axis may lean, and whether a vertical ray can enter it bounded over the whole face. Each
    triangle of its mesh is judged the same way, and the face takes a verdict only when all agree."""
    samples = measure.face_samples(face)
    facets = _facets(index, bands)
    if not samples or not facets:
        return _Face(index, face, AMBIGUOUS if samples else CURVED)
    normal, tilt = samples[0][1], _tilt(index, face, math.pi, bands)
    slopes = {_slope(each, bands, tilt, bands.axial) for each in (normal, *facets)}
    slope = slopes.pop() if len(slopes) == 1 else AMBIGUOUS
    if slope == OVERHANG:
        return _Face(index, face, OVERHANG, tuple(samples), vertical_only=True)
    level = _round_level(normal, (axis.X(), axis.Y(), axis.Z()), bands, tilt)
    return _Face(
        index, face, slope, vertical_only=level and all(_level(each, bands, tilt) for each in facets)
    )


def _decide(index: int, face: Any, bands: _Bands, bed: float) -> _Face:
    """Whether ``face`` needs support (see the module): ``ambiguous`` before any rule when the print files' mesh holds
    no triangle of it."""
    from OCP.BRepAdaptor import BRepAdaptor_Surface  # noqa: PLC0415
    from OCP.GeomAbs import GeomAbs_Cone, GeomAbs_Cylinder, GeomAbs_Plane  # noqa: PLC0415

    if index not in bands.meshes:
        return _Face(index, face, AMBIGUOUS)
    surface = BRepAdaptor_Surface(face, True)
    kind = surface.GetType()
    if kind == GeomAbs_Plane:
        return _planar(index, face, surface, bands, bed)
    if kind == GeomAbs_Cylinder and _along_z(axis := surface.Cylinder().Axis().Direction()):
        return _axial(index, face, axis, bands)
    if kind == GeomAbs_Cone and _along_z(axis := surface.Cone().Axis().Direction()):
        return _axial(index, face, axis, bands)
    over = tuple(
        (point, normal)
        for point, normal in measure.face_samples(face)
        if _slope(normal, bands, 0.0) == OVERHANG and point[2] > bed + bands.bed_mm
    )
    return _Face(index, face, OVERHANG, over) if over else _Face(index, face, CURVED)


class _Caster:
    """The landing rays of one turned part, against all its closed solids, cast along ``down``, the print files' -z."""

    def __init__(self, solids: Any, index: measure.FaceIndex, down: Vector) -> None:
        from OCP.IntCurvesFace import IntCurvesFace_ShapeIntersector  # noqa: PLC0415

        self._caster = IntCurvesFace_ShapeIntersector()
        self._caster.Load(solids, 1e-6)
        self._index = index
        self._down = down

    def land(self, point: Vector, normal: Vector) -> tuple[int, bool] | None:
        """The face the ray down from ``point`` first meets, and whether it lands there: met inside the face,
        entering the material, its outward normal against the ray. None when it meets no face."""
        from OCP.gp import gp_Dir, gp_Lin, gp_Pnt  # noqa: PLC0415
        from OCP.TopAbs import TopAbs_IN  # noqa: PLC0415

        start = gp_Pnt(*(c + n * RAY_LIFT_MM for c, n in zip(point, normal, strict=True)))
        caster = self._caster
        caster.PerformNearest(gp_Lin(start, gp_Dir(*self._down)), 0.0, 1e100)
        if caster.NbPnt() < 1:
            return None
        found = self._index.of(caster.Face(1))
        if found is None:
            return None
        met = _normal(caster.Face(1), caster.UParameter(1), caster.VParameter(1))
        entering = met is not None and -_dot(met, self._down) > LATERAL_TOLERANCE
        return found, caster.State(1) == TopAbs_IN and entering


def _shadowed(source: Any, target: Any, bed: float, down: Vector) -> bool:
    """Whether the projection of ``source`` along ``down``, the print files' -z, past the bed covers any of
    ``target``. A Boolean OCCT can't finish counts as covering, so nothing it can't tell is clean; a shared edge
    covers no area."""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Common  # noqa: PLC0415
    from OCP.BRepGProp import BRepGProp  # noqa: PLC0415
    from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism  # noqa: PLC0415
    from OCP.gp import gp_Vec  # noqa: PLC0415
    from OCP.GProp import GProp_GProps  # noqa: PLC0415

    reach = (measure.geometry_bounds_of(source)[5] - bed + 1.0) / -down[2]
    prism = BRepPrimAPI_MakePrism(source, gp_Vec(*(each * reach for each in down))).Shape()
    if measure.box(prism).IsOut(measure.box(target)):
        return False
    common = BRepAlgoAPI_Common(prism, target)
    if not common.IsDone():
        return True
    props = GProp_GProps()
    BRepGProp.SurfaceProperties_s(common.Shape(), props)
    return props.Mass() > 0.0


def _area(face: Any) -> float:
    from OCP.BRepGProp import BRepGProp  # noqa: PLC0415
    from OCP.GProp import GProp_GProps  # noqa: PLC0415

    props = GProp_GProps()
    BRepGProp.SurfaceProperties_s(face, props)
    return float(props.Mass())


def _land(found: Map, faces: Sequence[_Face], caster: _Caster) -> None:
    """Cast each overhang's rays and record where they land, or the faces they meet but can't land on."""
    for each in faces:
        if each.verdict != OVERHANG:
            continue
        for point, normal in each.samples:
            hit = caster.land(point, normal)
            if hit is None:
                continue
            face, lands = hit
            if lands:
                found.landings.setdefault(face, set()).add(each.index)
            else:
                found.unclassified.setdefault(face, BOUNDARY)


def _protected(found: Map, faces: Sequence[_Face], protected: set[int], bed: float, down: Vector) -> None:
    """Decide each protected face exactly: one that no overhang lists, no ray lands on and that can take a vertical
    ray is shadowed under the projection of an overhang or an undecided face."""
    sources = [each for each in faces if each.verdict in (OVERHANG, CURVED, AMBIGUOUS)]
    for each in faces:
        if each.index not in protected or each.vertical_only:
            continue
        if each.index in found.overhangs or each.index in found.landings or each.index in found.unclassified:
            continue
        if any(
            _shadowed(source.face, each.face, bed, down) for source in sources if source.index != each.index
        ):
            found.unclassified[each.index] = SHADOWED


def _orthonormal(found: rotation.Matrix) -> bool:
    """Whether ``found`` is a rotation to within float error: its rows orthonormal and its determinant positive."""
    for i, one in enumerate(found):
        for j, other in enumerate(found):
            dot = math.fsum(a * b for a, b in zip(one, other, strict=True))
            if abs(dot - (1.0 if i == j else 0.0)) > ORTHONORMAL:
                return False
    (a, b, c), (d, e, f), (g, h, i) = found
    return a * (e * i - f * h) - b * (d * i - f * g) + c * (d * h - e * g) > 0.0


def _inverse(found: rotation.Matrix) -> rotation.Matrix:
    (a, b, c), (d, e, f), (g, h, i) = found
    det = a * (e * i - f * h) - b * (d * i - f * g) + c * (d * h - e * g)
    return (
        ((e * i - f * h) / det, (c * h - b * i) / det, (b * f - c * e) / det),
        ((f * g - d * i) / det, (a * i - c * g) / det, (c * d - a * f) / det),
        ((d * h - e * g) / det, (b * g - a * h) / det, (a * e - b * d) / det),
    )


def _product(one: rotation.Matrix, other: rotation.Matrix) -> rotation.Matrix:
    a, b, c = (tuple(math.fsum(row[k] * other[k][j] for k in range(3)) for j in range(3)) for row in one)
    return ((a[0], a[1], a[2]), (b[0], b[1], b[2]), (c[0], c[1], c[2]))


def _transposed(found: rotation.Matrix) -> rotation.Matrix:
    (a, b, c), (d, e, f), (g, h, i) = found
    return ((a, d, g), (b, e, h), (c, f, i))


def _turning(
    shape: Any, turn: rotation.Matrix | None, sine: float, meshes: Mapping[int, _Mesh]
) -> tuple[rotation.Matrix, _Bands]:
    """The matrix the map turns the part by and the bands it reads the turned part with: the print files' own
    six-decimal matrix when it is a rotation, else the exact rotation, read through the linear map from it to the
    print files' placement (see the module). A normal ``n`` of the map is ``back^T n`` there, and their -z is
    ``back`` of it in the map."""
    exact = turn or rotation.IDENTITY
    written = rotation.rounded(exact)
    if _orthonormal(written):
        return written, _Bands(sine, meshes=meshes, turn=written)
    back = _product(exact, _inverse(written))
    x, y, z = (-row[2] for row in back)
    length = math.hypot(x, y, z)
    low, high = measure.bounds_of(shape)
    reach = math.fsum(max(abs(lo), abs(hi)) for lo, hi in zip(low, high, strict=True))
    shift = 4 * 0.5 * 10.0**-rotation.DECIMALS * reach + BED_TOLERANCE_MM
    return exact, _Bands(
        sine,
        ROUNDED_NORMAL,
        shift,
        _transposed(back),
        (x / length, y / length, z / length),
        meshes=meshes,
        turn=exact,
    )


def _map(shape: Any, turn: rotation.Matrix, bands: _Bands, protected: set[int]) -> Map:
    """The map of ``shape`` turned by ``turn``, read with ``bands``."""
    lying = skins.turned(shape, turn)
    solids = measure.compound(measure.closed_solids(lying))
    index = measure.FaceIndex(lying)
    bed = measure.geometry_bounds_of(solids)[2]
    faces: dict[int, _Face] = {}
    for face in measure.faces_of(solids):
        found = index.of(face)
        if found is not None and found not in faces:
            faces[found] = _decide(found, face, bands, bed)
    result = Map()
    for each in faces.values():
        if each.verdict == OVERHANG:
            result.overhangs[each.index] = _area(each.face)
        elif each.verdict in (CURVED, AMBIGUOUS):
            result.unclassified[each.index] = each.verdict
    for omitted in range(measure.count_faces(lying)):
        if omitted not in faces:
            result.unclassified[omitted] = AMBIGUOUS
    _land(result, list(faces.values()), _Caster(solids, index, bands.down))
    _protected(result, list(faces.values()), protected, bed, bands.down)
    return result


def _witness_normal(face: Any, point: Vector) -> Vector | None:
    """The outward normal of ``face`` at ``point``, which lies on it."""
    from OCP.BRep import BRep_Tool  # noqa: PLC0415
    from OCP.gp import gp_Pnt  # noqa: PLC0415
    from OCP.ShapeAnalysis import ShapeAnalysis_Surface  # noqa: PLC0415

    uv = ShapeAnalysis_Surface(BRep_Tool.Surface_s(face)).ValueOfUV(gp_Pnt(*point), WITNESS_MM)
    return _normal(face, uv.X(), uv.Y())


def _cosine(one: Sequence[float], other: Sequence[float]) -> float:
    lengths = math.hypot(*one) * math.hypot(*other)
    return sum(a * b for a, b in zip(one, other, strict=True)) / lengths if lengths > 0.0 else -1.0


def _resolve_one(shape: Any, name: str, feature: Mapping[str, Any] | None) -> dict[str, Any]:
    """One feature's faces: each witness on exactly one face whose outward normal there is the witness's."""
    if feature is None:
        return {"id": name, "unresolved": "features.json names no such feature of the part"}
    patches = feature["locator"]["patches"]
    points = [tuple(patch["point_mm"]) for patch in patches]
    faces = measure.faces_of(shape)
    held: set[int] = set()
    for number, (patch, on) in enumerate(
        zip(patches, measure.faces_at(shape, points, WITNESS_MM), strict=True)
    ):
        matching = []
        for index in on:
            normal = _witness_normal(faces[index], points[number])
            if normal is not None and _cosine(normal, patch["normal"]) >= NORMAL_COSINE:
                matching.append(index)
        if len(matching) != 1:
            why = f"patch {number} lies on {len(matching)} faces of the part's STEP with its normal, not one"
            return {"id": name, "unresolved": why}
        held.add(matching[0])
    return {"id": name, "faces": sorted(held)}


def _unmapped(shape: Any) -> str | None:
    """Why ``shape`` isn't mapped, None when it is: a face the map leaves out could need support or take it."""
    faces = measure.count_faces(shape)
    if faces > SUPPORT_FACES_MAX:
        return f"the part has {faces} faces, more than the {SUPPORT_FACES_MAX} the provider maps"
    solids = measure.closed_solids(shape)
    if not solids:
        return "the part holds no valid closed solid"
    outside = faces - measure.count_faces(measure.compound(solids))
    if outside > 0:
        return f"{outside} faces of the part's STEP lie outside its valid closed solids, which the map can't decide"
    return None


def _key(turn: rotation.Matrix, bands: _Bands) -> tuple[float, ...]:
    """What makes two maps the same: the part's direction that ``turn`` takes up, as a spin about z moves no normal
    height, no ray and no projection; the whole of ``turn`` where the print files' rounding reads it, which a spin
    changes."""
    rows = turn[2:] if bands.placed is None else turn
    return (float(bands.placed is None), *(each + 0.0 for row in rows for each in row))


def part_map(
    shape: Any,
    features: Mapping[str, Any],
    protect: Sequence[str],
    turns: Sequence[rotation.Matrix | None],
    overhang_max_deg: float,
) -> PartMap:
    """The support map of ``shape`` in each of ``turns`` (None as modelled), with the ``protect`` features resolved
    through ``features``, the part's entry of ``features.json`` by id. An unmapped part resolves none, so the face
    cap bounds the witnesses' work too."""
    why = _unmapped(shape)
    if why is not None:
        return PartMap(
            [{"id": name, "unresolved": f"the part isn't mapped: {why}"} for name in protect], reason=why
        )
    resolved = [_resolve_one(shape, name, features.get(name)) for name in protect]
    protected = {face for each in resolved for face in each.get("faces", ())}
    sine = math.sin(math.radians(overhang_max_deg))
    meshes = _meshes(shape)
    made: dict[tuple[float, ...], Map] = {}
    maps = []
    for turn in turns:
        matrix, bands = _turning(shape, turn, sine, meshes)
        key = _key(matrix, bands)
        if key not in made:
            made[key] = _map(shape, matrix, bands, protected)
        maps.append(made[key])
    return PartMap(resolved, maps)
