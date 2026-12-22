# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The OCCT measurements behind ``kernel/inspect`` (spec 016, FR-034, FR-036, FR-037).

Every function takes OCCT ``TopoDS_Shape`` values, which both kernels carry as ``OCP``, and gives plain numbers, so
one set of functions serves CadQuery and build123d. Each imports OCCT when called, so this module imports in an
environment without a kernel. A measurement is a value with its unit in its name and never a verdict over a part.

- **Face index.** A face is named by its B-rep index: the position, counted from 0, of the face in the order
  ``TopExp.MapShapes_s`` gives the shape's faces. The order is OCCT's, and it is the same for the same STEP bytes.
- **Distance.** The exact minimum distance between two shapes' boundaries, from ``BRepExtrema_DistShapeShape``. A point
  inside a solid is as far from it as from its nearest face.
- **Section.** A plane's common area with the shape, so a plane through a bore leaves the bore out.
- **Wall thickness.** A sample: a grid of points on each face, a ray from each inward along the face's outward normal,
  and the distance to the first face it meets, counted only when that face's outward normal points along the ray (the
  ray leaves the material there). It is a lower-bound witness, never a bound: a region between samples can be thinner
  than every sample. ``wall_status`` says whether enough rays hit for the sample to be read at all.
- **Strict Boolean check.** OCCT's ``BOPAlgo_ArgumentAnalyzer`` with every mode on, run on the shape as one Boolean
  argument. It reports what it finds and gates nothing."""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

Vector = tuple[float, float, float]
Bounds = tuple[Vector, Vector]

CURVE_DEFLECTION_MM = 0.01
"""How far a section drawing's polyline may stray from an edge."""
WALL_GRID = 5
"""Wall samples are taken on a grid of this many points along each parametric axis of a face."""
WALL_RAY_START_MM = 1e-4
"""How far inside the material a wall ray starts, so it doesn't meet the face it leaves."""
WALL_MIN_HIT_PERCENT = 95
"""A wall sample is read only when at least this share of its rays hit an opposite face (design v8.7, section 14)."""


class MeasureError(Exception):
    """OCCT couldn't give a measurement the request asked for, such as a Boolean it stopped."""


@dataclass(frozen=True)
class Mass:
    """A shape's volume and its centre of mass."""

    volume_mm3: float
    centre_mm: Vector


@dataclass(frozen=True)
class Section:
    """What a plane cuts from some shapes: the total area and perimeter, and each cut edge as a polyline in the plane's
    own two axes (x to the right, y up), for the drawing."""

    area_mm2: float
    perimeter_mm: float
    polylines: tuple[tuple[tuple[float, float], ...], ...]


@dataclass(frozen=True)
class Wall:
    """One shape's wall sample: the rays cast, how many hit an opposite face, and the shortest hit with the point on
    its starting face. ``min_mm`` and ``at`` are None when no ray hit."""

    samples: int
    hits: int
    min_mm: float | None
    at: Vector | None

    @property
    def coverage(self) -> float:
        return self.hits / self.samples if self.samples else 0.0


def shape_map() -> Any:
    """A new indexed map of shapes: OCP 7.9 names it in ``TopTools``, OCP 8 in ``collections``."""
    try:
        from OCP.TopTools import TopTools_IndexedMapOfShape  # type: ignore[attr-defined]  # noqa: PLC0415

        return TopTools_IndexedMapOfShape()
    except ImportError:
        from OCP.collections import IndexedMap_TopoDS_Shape_TopTools_ShapeMapHasher  # type: ignore[attr-defined]  # noqa: PLC0415

        return IndexedMap_TopoDS_Shape_TopTools_ShapeMapHasher()


def _sub_shapes(shape: Any, kind: Any) -> Any:
    from OCP.TopExp import TopExp  # noqa: PLC0415

    found = shape_map()
    TopExp.MapShapes_s(shape, kind, found)
    return found


def count_solids(shape: Any) -> int:
    from OCP.TopAbs import TopAbs_SOLID  # noqa: PLC0415

    return int(_sub_shapes(shape, TopAbs_SOLID).Extent())


def count_faces(shape: Any) -> int:
    from OCP.TopAbs import TopAbs_FACE  # noqa: PLC0415

    return int(_sub_shapes(shape, TopAbs_FACE).Extent())


def face_at(shape: Any, index: int) -> Any | None:
    """The face at B-rep ``index`` of ``shape``, or None when the shape has fewer faces."""
    from OCP.TopAbs import TopAbs_FACE  # noqa: PLC0415

    faces = _sub_shapes(shape, TopAbs_FACE)
    return faces.FindKey(index + 1) if 0 <= index < faces.Extent() else None


def is_valid(shape: Any) -> bool:
    from OCP.BRepCheck import BRepCheck_Analyzer  # noqa: PLC0415

    return bool(BRepCheck_Analyzer(shape).IsValid())


def bounds_of(shape: Any) -> Bounds:
    """The tight axis-aligned bounds of ``shape``, in mm."""
    from OCP.Bnd import Bnd_Box  # noqa: PLC0415
    from OCP.BRepBndLib import BRepBndLib  # noqa: PLC0415

    box = Bnd_Box()
    BRepBndLib.AddOptimal_s(shape, box, True, False)
    low, high = box.CornerMin(), box.CornerMax()
    return (low.X(), low.Y(), low.Z()), (high.X(), high.Y(), high.Z())


def mass_of(shape: Any) -> Mass:
    """The volume of ``shape`` and its centre of mass."""
    from OCP.BRepGProp import BRepGProp  # noqa: PLC0415
    from OCP.GProp import GProp_GProps  # noqa: PLC0415

    properties = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, properties)
    centre = properties.CentreOfMass()
    return Mass(float(properties.Mass()), (centre.X(), centre.Y(), centre.Z()))


def vertex(point: Sequence[float]) -> Any:
    """A vertex at ``point``, for a distance to a point."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeVertex  # noqa: PLC0415
    from OCP.gp import gp_Pnt  # noqa: PLC0415

    return BRepBuilderAPI_MakeVertex(gp_Pnt(*point)).Vertex()


def distance(one: Any, other: Any) -> float:
    """The exact distance between two shapes, in mm."""
    from OCP.BRepExtrema import BRepExtrema_DistShapeShape  # noqa: PLC0415

    found = BRepExtrema_DistShapeShape(one, other)
    if not found.IsDone():
        raise MeasureError("OCCT couldn't measure the distance")
    return float(found.Value())


def compound(shapes: Sequence[Any]) -> Any:
    """One shape that holds ``shapes``, or the shape itself when there is one."""
    from OCP.BRep import BRep_Builder  # noqa: PLC0415
    from OCP.TopoDS import TopoDS_Compound  # noqa: PLC0415

    if len(shapes) == 1:
        return shapes[0]
    whole, builder = TopoDS_Compound(), BRep_Builder()
    builder.MakeCompound(whole)
    for each in shapes:
        builder.Add(whole, each)
    return whole


def placed(shape: Any, matrix: Sequence[float]) -> Any:
    """``shape`` moved by a 4 by 4 row-major ``matrix``. ``ValueError`` when the matrix isn't a placement: its last row
    isn't ``0 0 0 1``, or OCCT refuses its rotation."""
    from OCP.gp import gp_Trsf  # noqa: PLC0415
    from OCP.Standard import Standard_Failure  # noqa: PLC0415
    from OCP.TopLoc import TopLoc_Location  # noqa: PLC0415

    if list(matrix[12:]) != [0.0, 0.0, 0.0, 1.0]:
        raise ValueError("the last row of a placement is 0 0 0 1")
    transform = gp_Trsf()
    try:
        transform.SetValues(*matrix[:12])
    except Standard_Failure as failure:
        raise ValueError(f"OCCT refuses the placement: {failure}") from failure
    return shape.Moved(TopLoc_Location(transform))


def overlap_mm3(one: Any, other: Any) -> float:
    """The volume the two shapes share: 0 when their bounds are apart or their common part holds no solid, as for
    two shapes that only touch, and otherwise the common solid's volume, however small."""
    from OCP.Bnd import Bnd_Box  # noqa: PLC0415
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Common  # noqa: PLC0415
    from OCP.BRepBndLib import BRepBndLib  # noqa: PLC0415

    boxes = (Bnd_Box(), Bnd_Box())
    for box, shape in zip(boxes, (one, other), strict=True):
        BRepBndLib.Add_s(shape, box)
    if boxes[0].IsOut(boxes[1]):
        return 0.0
    common = BRepAlgoAPI_Common(one, other)
    if not common.IsDone():
        raise MeasureError("OCCT couldn't intersect the two shapes")
    shared = common.Shape()
    return mass_of(shared).volume_mm3 if count_solids(shared) else 0.0


def _boolean_volume(kind: str, one: Any, other: Any) -> float:
    """The volume of the common of ``one`` and ``other``, or of ``one`` cut by ``other``: 0 when the result holds no
    solid. ``MeasureError`` when OCCT reports the Boolean failed, or gives a negative volume."""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Cut  # noqa: PLC0415

    operation = BRepAlgoAPI_Common(one, other) if kind == "common" else BRepAlgoAPI_Cut(one, other)
    if not operation.IsDone():
        raise MeasureError(f"OCCT couldn't compute the {kind} of the two versions")
    result = operation.Shape()
    volume = mass_of(result).volume_mm3 if count_solids(result) else 0.0
    if volume < 0.0:
        raise MeasureError(f"OCCT gave the {kind} of the two versions a negative volume, {volume!r} mm3")
    return volume


def partition(a: Any, b: Any) -> tuple[float, float, float]:
    """The exact partition of two versions of a part, in mm3: the volume both hold (their common), the volume only
    ``a`` holds (``a`` cut by ``b``) and the volume only ``b`` holds (``b`` cut by ``a``)."""
    return _boolean_volume("common", a, b), _boolean_volume("cut", a, b), _boolean_volume("cut", b, a)


def _plane_frame(origin: Sequence[float], normal: Sequence[float]) -> Any:
    from OCP.gp import gp_Ax3, gp_Dir, gp_Pnt  # noqa: PLC0415

    return gp_Ax3(gp_Pnt(*origin), gp_Dir(*normal))


def _plane_face(frame: Any, shapes: Sequence[Any]) -> Any:
    """A square face of the plane, large enough to cover every shape."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace  # noqa: PLC0415
    from OCP.gp import gp_Pln  # noqa: PLC0415

    origin = frame.Location()
    reach = 1.0
    for shape in shapes:
        low, high = bounds_of(shape)
        for x in (low[0], high[0]):
            for y in (low[1], high[1]):
                for z in (low[2], high[2]):
                    reach = max(reach, math.dist((x, y, z), (origin.X(), origin.Y(), origin.Z())) + 1.0)
    return BRepBuilderAPI_MakeFace(gp_Pln(frame), -reach, reach, -reach, reach).Face()


def _edges(shape: Any) -> list[Any]:
    from OCP.TopAbs import TopAbs_EDGE  # noqa: PLC0415

    found = _sub_shapes(shape, TopAbs_EDGE)
    return [found.FindKey(i) for i in range(1, found.Extent() + 1)]


def _edge(shape: Any) -> Any:
    """``shape`` as a ``TopoDS_Edge``: OCP 7.9 names the cast ``Edge_s``, OCP 8 ``Edge``."""
    from OCP.TopoDS import TopoDS  # noqa: PLC0415

    cast = getattr(TopoDS, "Edge_s", None) or TopoDS.Edge
    return cast(shape)


def _polyline(edge: Any, frame: Any) -> tuple[tuple[float, float], ...]:
    """One edge as points in the plane's own axes."""
    from OCP.BRepAdaptor import BRepAdaptor_Curve  # noqa: PLC0415
    from OCP.GCPnts import GCPnts_QuasiUniformDeflection  # noqa: PLC0415

    curve = BRepAdaptor_Curve(_edge(edge))
    points = GCPnts_QuasiUniformDeflection(curve, CURVE_DEFLECTION_MM)
    x, y, origin = frame.XDirection(), frame.YDirection(), frame.Location()
    found = []
    for number in range(1, points.NbPoints() + 1):
        point = points.Value(number)
        dx, dy, dz = point.X() - origin.X(), point.Y() - origin.Y(), point.Z() - origin.Z()
        found.append((dx * x.X() + dy * x.Y() + dz * x.Z(), dx * y.X() + dy * y.Y() + dz * y.Z()))
    return tuple(found)


def section(shapes: Sequence[Any], origin: Sequence[float], normal: Sequence[float]) -> Section:
    """What the plane through ``origin`` with ``normal`` cuts from ``shapes``: area, perimeter and the cut's edges.
    ``ValueError`` for a zero normal."""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Common  # noqa: PLC0415
    from OCP.BRepGProp import BRepGProp  # noqa: PLC0415
    from OCP.GProp import GProp_GProps  # noqa: PLC0415

    if math.hypot(*normal) == 0.0:
        raise ValueError("the plane's normal is zero")
    frame = _plane_frame(origin, normal)
    face = _plane_face(frame, shapes)
    area = perimeter = 0.0
    lines: list[tuple[tuple[float, float], ...]] = []
    for shape in shapes:
        common = BRepAlgoAPI_Common(face, shape)
        if not common.IsDone():
            raise MeasureError("OCCT couldn't cut the shape with the plane")
        cut = common.Shape()
        surface, outline = GProp_GProps(), GProp_GProps()
        BRepGProp.SurfaceProperties_s(cut, surface)
        BRepGProp.LinearProperties_s(cut, outline)
        area += surface.Mass()
        perimeter += outline.Mass()
        lines.extend(_polyline(edge, frame) for edge in _edges(cut))
    return Section(area, perimeter, tuple(lines))


def wall_status(hits: int, samples: int) -> str:
    """``"sampled"`` when at least ``WALL_MIN_HIT_PERCENT`` of the ``samples`` rays hit an opposite face, and
    ``"indeterminate"`` below that or with no ray at all."""
    return "sampled" if samples > 0 and hits * 100 >= WALL_MIN_HIT_PERCENT * samples else "indeterminate"


def _faces(shape: Any) -> list[Any]:
    """The faces of ``shape`` as ``TopoDS_Face``, in B-rep order: OCP 7.9 names the cast ``Face_s``, OCP 8 ``Face``."""
    from OCP.TopAbs import TopAbs_FACE  # noqa: PLC0415
    from OCP.TopoDS import TopoDS  # noqa: PLC0415

    cast = getattr(TopoDS, "Face_s", None) or TopoDS.Face
    found = _sub_shapes(shape, TopAbs_FACE)
    return [cast(found.FindKey(n)) for n in range(1, found.Extent() + 1)]


def _face_samples(face: Any) -> list[tuple[Vector, Vector]]:
    """The sample points of one face, each with the face's outward unit normal there: the centres of a
    ``WALL_GRID`` by ``WALL_GRID`` grid of its parametric range that lie on the face."""
    from OCP.BRepAdaptor import BRepAdaptor_Surface  # noqa: PLC0415
    from OCP.BRepClass import BRepClass_FaceClassifier  # noqa: PLC0415
    from OCP.BRepGProp import BRepGProp_Face  # noqa: PLC0415
    from OCP.gp import gp_Pnt, gp_Pnt2d, gp_Vec  # noqa: PLC0415
    from OCP.TopAbs import TopAbs_IN  # noqa: PLC0415

    surface = BRepAdaptor_Surface(face, True)
    u0, u1 = surface.FirstUParameter(), surface.LastUParameter()
    v0, v1 = surface.FirstVParameter(), surface.LastVParameter()
    properties = BRepGProp_Face(face)
    found: list[tuple[Vector, Vector]] = []
    for i in range(WALL_GRID):
        for j in range(WALL_GRID):
            u, v = u0 + (u1 - u0) * (i + 0.5) / WALL_GRID, v0 + (v1 - v0) * (j + 0.5) / WALL_GRID
            if BRepClass_FaceClassifier(face, gp_Pnt2d(u, v), 1e-7).State() != TopAbs_IN:
                continue
            point, normal = gp_Pnt(), gp_Vec()
            properties.Normal(u, v, point, normal)
            if normal.Magnitude() > 0.0:
                normal.Normalize()
                found.append(((point.X(), point.Y(), point.Z()), (normal.X(), normal.Y(), normal.Z())))
    return found


def _ray_length(caster: Any, point: Vector, normal: Vector) -> float | None:
    """How far the ray inward from ``point`` goes before it leaves the material through a face, or None when it
    meets no face, or meets one it enters through, which is no opposite wall."""
    from OCP.BRepGProp import BRepGProp_Face  # noqa: PLC0415
    from OCP.gp import gp_Dir, gp_Lin, gp_Pnt, gp_Vec  # noqa: PLC0415

    inward = gp_Dir(-normal[0], -normal[1], -normal[2])
    start = gp_Pnt(
        *(c + d * WALL_RAY_START_MM for c, d in zip(point, (inward.X(), inward.Y(), inward.Z()), strict=True))
    )
    caster.PerformNearest(gp_Lin(start, inward), 0.0, 1e100)
    if caster.NbPnt() < 1:
        return None
    hit, out = caster.Face(1), gp_Vec()
    BRepGProp_Face(hit).Normal(caster.UParameter(1), caster.VParameter(1), gp_Pnt(), out)
    if out.Dot(gp_Vec(inward)) <= 0.0:
        return None
    return float(caster.WParameter(1)) + WALL_RAY_START_MM


def wall_thickness(shape: Any) -> Wall:
    """The wall sample of ``shape``: rays cast inward from every sample point of every face."""
    from OCP.IntCurvesFace import IntCurvesFace_ShapeIntersector  # noqa: PLC0415

    caster = IntCurvesFace_ShapeIntersector()
    caster.Load(shape, 1e-6)
    samples = hits = 0
    shortest: tuple[float, Vector] | None = None
    for face in _faces(shape):
        for point, normal in _face_samples(face):
            samples += 1
            length = _ray_length(caster, point, normal)
            if length is None:
                continue
            hits += 1
            if shortest is None or length < shortest[0]:
                shortest = (length, point)
    return Wall(samples, hits, shortest[0] if shortest else None, shortest[1] if shortest else None)


def strict_boolean(shape: Any, solids: int) -> tuple[str, list[str]]:
    """OCCT's strict Boolean argument check of ``shape``, which holds ``solids`` solids: ``("pass", [])``,
    ``("fail", failures)`` with one line per kind of fault and how many it found, or ``("not_run", [])`` for a shape
    with no solid, which no Boolean takes as an argument to check."""
    from OCP.BOPAlgo import BOPAlgo_ArgumentAnalyzer  # noqa: PLC0415

    if solids == 0:
        return "not_run", []
    analyzer = BOPAlgo_ArgumentAnalyzer()
    analyzer.SetShape1(shape)
    for mode in (
        "ArgumentTypeMode",
        "SelfInterMode",
        "SmallEdgeMode",
        "RebuildFaceMode",
        "TangentMode",
        "MergeVertexMode",
        "MergeEdgeMode",
        "ContinuityMode",
        "CurveOnSurfaceMode",
    ):
        setattr(analyzer, mode, True)
    analyzer.Perform()
    if not analyzer.HasFaulty():
        return "pass", []
    found = Counter(
        result.GetCheckStatus().name.removeprefix("BOPAlgo_") for result in analyzer.GetCheckResult()
    )
    return "fail", [f"{name}: {number} found" for name, number in sorted(found.items())]
