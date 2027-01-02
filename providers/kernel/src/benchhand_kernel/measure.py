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
- **Wall thickness.** A sample, taken in each valid closed solid of the shape against that solid's own boundary: a
  grid of points on each face, or one point inside a face the grid misses, a ray from each inward along the face's
  outward normal from a start inside the solid, and the distance to the first face it meets, counted only when that
  face's outward normal points along the ray (the ray leaves the material there). A face outside every valid closed
  solid, such as a loose face or an open shell, has no material to measure across, so it is never sampled and its
  shape's sample is indeterminate. A sample is a lower-bound witness, never a bound: a region between samples can be
  thinner than every sample. ``Wall.status`` says whether the sample can be read at all. A ``RayKind`` the caller
  gives sorts each ray that hit into ``Wall.apart``, as :mod:`benchhand_kernel.skins` sets a skin's own rays apart.
  A ``RibOf`` the caller gives names the rib a face belongs to, and a ray that starts on a face of one rib and leaves
  the material through a face of the same rib is a rib ray, counted in ``Wall.ribs`` apart from every other (bead
  bhn-gaqnh). A ray between two ribs of one rib set, such as one across a web at their common root, is no rib ray.
- **Strict Boolean check.** OCCT's ``BOPAlgo_ArgumentAnalyzer`` with every mode on, run on the shape as one Boolean
  argument. It reports what it finds and gates nothing."""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

Vector = tuple[float, float, float]
Bounds = tuple[Vector, Vector]

CURVE_DEFLECTION_MM = 0.01
"""How far a section drawing's polyline may stray from an edge."""
WALL_GRID = 5
"""Wall samples are taken on a grid of this many points along each parametric axis of a face."""
WALL_RAY_STARTS_MM = (1e-4, 1e-5, 1e-6)
"""How far inside the material a wall ray may start, so it doesn't meet the face it leaves: the first of these whose
start lies inside the solid and whose short segment from the surface point crosses no face, so a wall thinner than
the first is still crossed and a start is never taken across a boundary. A ray with no such start is unsampled."""
WALL_CLASSIFY_TOLERANCE_MM = 1e-7
"""The tolerance of the test that a ray's start lies inside its solid."""
WALL_MIN_HIT_PERCENT = 95
"""A wall sample is read only when at least this share of its rays hit an opposite face (design v8.7, section 14)."""


class MeasureError(Exception):
    """OCCT couldn't give a measurement the request asked for, such as a Boolean it stopped."""


@dataclass(frozen=True)
class Mass:
    """A shape's volume, its centre of mass and its inertia about that centre at unit density, in mm^5: the entries
    ``(xx, yy, zz, xy, xz, yz)`` of OCCT's matrix of inertia in the shape's axes, an off-diagonal one the negated
    product of inertia. Times a density in g/mm^3, it is the inertia tensor in g mm^2."""

    volume_mm3: float
    centre_mm: Vector
    inertia_mm5: tuple[float, float, float, float, float, float] = (0.0, 0.0, 0.0, 0.0, 0.0, 0.0)


@dataclass(frozen=True)
class Section:
    """What a plane cuts from some shapes: the total area and perimeter, and each cut edge as a polyline in the plane's
    own two axes (x to the right, y up), for the drawing."""

    area_mm2: float
    perimeter_mm: float
    polylines: tuple[tuple[tuple[float, float], ...], ...]


RAY_SKIN = "skin"
"""A ray a :data:`RayKind` sets apart: it runs from one face of a pair to the other."""
RAY_INSIDE = "inside"
"""A ray a :data:`RayKind` places inside a region it vouches for."""
RAY_ACROSS = "across"
"""A ray outside every region, that runs more across than up or down."""
RAY_UP = "up"
"""A ray outside every region, that runs at least as much up or down as across."""

RibOf = Callable[[Any], tuple[str, int] | None]
"""The rib a face of the sampled shape belongs to, by its rib set's feature id and the rib's index in it, or None for a
face of none."""
RayKind = Callable[[Any, Any, Vector, Vector], str]
"""What a ray that hit is, from the face it starts on, the face it leaves the material through, and its two ends:
one of ``RAY_SKIN``, ``RAY_INSIDE``, ``RAY_ACROSS`` and ``RAY_UP``."""


@dataclass(frozen=True)
class Apart:
    """A wall sample with the rays of a :data:`RayKind` sorted: the shortest ray that isn't ``RAY_SKIN``, None when
    none hit, and how many rays are ``RAY_ACROSS`` and ``RAY_UP``."""

    min_mm: float | None
    across: int
    up: int


@dataclass(frozen=True)
class RibRays:
    """A wall sample's rays a :data:`RibOf` set apart: how many run between two faces of one rib, the shortest of
    them and the shortest of every other ray that hit, each None when no such ray hit."""

    rays: int
    min_mm: float | None
    unribbed_min_mm: float | None


@dataclass(frozen=True)
class Wall:
    """One shape's wall sample: the rays cast, how many hit an opposite face, and the shortest hit with the point on
    its starting face. ``min_mm`` and ``at`` are None when no ray hit. ``loose_faces`` counts the faces outside every
    valid closed solid, which no ray starts from, and ``unsampled_faces`` the faces of those solids with no sample
    point. Either makes the sample indeterminate, as a whole face is missing from it. ``apart`` sorts the rays that
    hit by the :data:`RayKind` the sample was given, None without one."""

    samples: int
    hits: int
    min_mm: float | None
    at: Vector | None
    loose_faces: int = 0
    unsampled_faces: int = 0
    apart: Apart | None = None
    ribs: RibRays | None = None

    @property
    def coverage(self) -> float:
        return self.hits / self.samples if self.samples else 0.0

    @property
    def status(self) -> str:
        if self.loose_faces or self.unsampled_faces:
            return "indeterminate"
        return wall_status(self.hits, self.samples)

    @property
    def problem(self) -> str | None:
        """Why the sample is indeterminate, or None when it is sampled."""
        if self.loose_faces:
            return f"{self.loose_faces} of its faces belong to no valid closed solid"
        if self.unsampled_faces:
            return f"{self.unsampled_faces} of its faces have no sample point"
        if self.status == "indeterminate":
            return f"under {WALL_MIN_HIT_PERCENT} % of its rays hit an opposite face"
        return None


def shape_map() -> Any:
    """A new indexed map of shapes: OCP 7.9 names it in ``TopTools``, OCP 8 in ``collections``."""
    try:
        from OCP.TopTools import TopTools_IndexedMapOfShape  # type: ignore[attr-defined]  # noqa: PLC0415

        return TopTools_IndexedMapOfShape()
    except ImportError:
        from OCP.collections import IndexedMap_TopoDS_Shape_TopTools_ShapeMapHasher  # type: ignore[attr-defined]  # noqa: PLC0415

        return IndexedMap_TopoDS_Shape_TopTools_ShapeMapHasher()


def shape_list(shapes: Sequence[Any]) -> Any:
    """A new list of ``shapes``, for a Boolean's arguments or tools: OCP 7.9 names it in ``TopTools``, OCP 8 in
    ``collections``."""
    try:
        from OCP.TopTools import TopTools_ListOfShape  # type: ignore[attr-defined]  # noqa: PLC0415

        found = TopTools_ListOfShape()
    except ImportError:
        from OCP.collections import List_TopoDS_Shape  # type: ignore[attr-defined]  # noqa: PLC0415

        found = List_TopoDS_Shape()
    for shape in shapes:
        found.Append(shape)
    return found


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


def enclosing_bounds_of(shape: Any) -> Bounds:
    """Axis-aligned bounds, in mm, that hold every point of ``shape``: OCCT's box from its geometry alone, never from
    a triangulation, which holds a B-spline face by its poles and is grown by the shape's tolerance. It may be looser
    than :func:`bounds_of`, whose optimization can stop short of an extremum, but it never cuts the shape.
    ``MeasureError`` for a shape with no geometry."""
    from OCP.Bnd import Bnd_Box  # noqa: PLC0415
    from OCP.BRepBndLib import BRepBndLib  # noqa: PLC0415

    box = Bnd_Box()
    BRepBndLib.Add_s(shape, box, False)
    if box.IsVoid():
        raise MeasureError("the shape holds no geometry to bound")
    low, high = box.CornerMin(), box.CornerMax()
    return (low.X(), low.Y(), low.Z()), (high.X(), high.Y(), high.Z())


@dataclass(frozen=True)
class SolidMeasure:
    """One solid of a shape: the box of its geometry, ``[xmin, ymin, zmin, xmax, ymax, zmax]`` in mm in the shape's
    frame, and its location there as a 4×4 row-major matrix."""

    bounds_mm: tuple[float, ...]
    pose: tuple[float, ...]


def geometry_bounds_of(shape: Any) -> tuple[float, ...]:
    """The box of ``shape``'s geometry alone, ``[xmin, ymin, zmin, xmax, ymax, zmax]`` in mm: no triangulation and
    no shape tolerance, as FreeCAD's ``optimalBoundingBox(False, False)`` reads it, so a mesh made of the shape
    since doesn't move it."""
    from OCP.Bnd import Bnd_Box  # noqa: PLC0415
    from OCP.BRepBndLib import BRepBndLib  # noqa: PLC0415

    box = Bnd_Box()
    BRepBndLib.AddOptimal_s(shape, box, False, False)
    low, high = box.CornerMin(), box.CornerMax()
    return (low.X(), low.Y(), low.Z(), high.X(), high.Y(), high.Z())


def pose_of(shape: Any) -> tuple[float, ...]:
    """``shape``'s location as a 4×4 row-major matrix."""
    moved = shape.Location().Transformation()
    rows = [moved.Value(row, column) for row in (1, 2, 3) for column in (1, 2, 3, 4)]
    return (*rows, 0.0, 0.0, 0.0, 1.0)


def solid_measures(shape: Any) -> tuple[SolidMeasure, ...]:
    """Each solid of ``shape``, in the order ``TopExp.MapShapes_s`` gives them (FreeCAD's ``Shape.Solids`` order):
    its geometry's box and its pose."""
    from OCP.TopAbs import TopAbs_SOLID  # noqa: PLC0415

    found = _sub_shapes(shape, TopAbs_SOLID)
    solids = [found.FindKey(number) for number in range(1, found.Extent() + 1)]
    return tuple(SolidMeasure(geometry_bounds_of(solid), pose_of(solid)) for solid in solids)


VOLUME_EPS = 1e-6
"""The relative error OCCT's adaptive integration holds a shape's volume, centre and inertia to. Its default, a fixed
Gauss rule per face, misses a long helical face's volume: a 68 mm tap's by 250 mm3 of 59,200, 0.4 % (beads bhn-36kjh,
bhn-skv2p)."""


def mass_of(shape: Any) -> Mass:
    """The volume of ``shape``, its centre of mass and its inertia about that centre at unit density, from one OCCT
    pass (``GProp_GProps.MatrixOfInertia``, about the centre of mass along the shape's axes), integrated to
    ``VOLUME_EPS``."""
    from OCP.BRepGProp import BRepGProp  # noqa: PLC0415
    from OCP.GProp import GProp_GProps  # noqa: PLC0415

    properties = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, properties, VOLUME_EPS)
    centre = properties.CentreOfMass()
    matrix = properties.MatrixOfInertia()
    xx, yy, zz, xy, xz, yz = (
        float(matrix.Value(row, column)) for row, column in ((1, 1), (2, 2), (3, 3), (1, 2), (1, 3), (2, 3))
    )
    return Mass(float(properties.Mass()), (centre.X(), centre.Y(), centre.Z()), (xx, yy, zz, xy, xz, yz))


def vertex(point: Sequence[float]) -> Any:
    """A vertex at ``point``, for a distance to a point."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeVertex  # noqa: PLC0415
    from OCP.gp import gp_Pnt  # noqa: PLC0415

    return BRepBuilderAPI_MakeVertex(gp_Pnt(*point)).Vertex()


def distance(one: Any, other: Any, *, parallel: bool = False) -> float:
    """The exact distance between two shapes, in mm. ``parallel`` spreads OCCT's search over its thread pool: the same
    exact distance, to the rounding of the order its candidates are compared in, for a caller that measures complex
    shapes many times."""
    from OCP.BRepExtrema import BRepExtrema_DistShapeShape  # noqa: PLC0415

    if parallel:
        found = BRepExtrema_DistShapeShape()
        found.SetMultiThread(True)
        found.LoadS1(one)
        found.LoadS2(other)
        found.Perform()
    else:
        found = BRepExtrema_DistShapeShape(one, other)
    if not found.IsDone():
        raise MeasureError("OCCT couldn't measure the distance")
    return float(found.Value())


def boundary_distance(shape: Any, point: Sequence[float]) -> float:
    """The exact distance in mm from ``point`` to the nearest face of a solid of ``shape``: 0 on a face, and the
    distance to the nearest one for a point in the open or inside a solid. It measures the faces and not the solid, so
    no inclusion test of OCCT's can read a point inside as 0. A face that belongs to no solid, a loose face or an open
    shell's, is no boundary of one and is never measured to. ``MeasureError`` when the shape holds no solid."""
    from OCP.TopAbs import TopAbs_SOLID  # noqa: PLC0415
    from OCP.TopoDS import TopoDS  # noqa: PLC0415

    cast = getattr(TopoDS, "Solid_s", None) or TopoDS.Solid
    found = _sub_shapes(shape, TopAbs_SOLID)
    solids = [cast(found.FindKey(n)) for n in range(1, found.Extent() + 1)]
    if not solids:
        raise MeasureError("the shape holds no solid to measure to")
    return distance(vertex(point), compound(faces_of(compound(solids))))


def faces_at(shape: Any, points: Sequence[Sequence[float]], tolerance_mm: float) -> list[list[int]]:
    """For each of ``points``, the B-rep indices of the faces of ``shape`` within ``tolerance_mm`` of it, in B-rep
    order. A face whose bounding box, from its surfaces and not a mesh, grown by the tolerance, leaves the point
    out is never measured. The box is the optimal one: the plain one of a toroidal face read back from a STEP can
    miss part of the face, which left a point on the face outside it."""
    from OCP.Bnd import Bnd_Box  # noqa: PLC0415
    from OCP.BRepBndLib import BRepBndLib  # noqa: PLC0415
    from OCP.gp import gp_Pnt  # noqa: PLC0415

    boxes = []
    for face in faces_of(shape):
        found = Bnd_Box()
        BRepBndLib.AddOptimal_s(face, found, False, False)
        found.Enlarge(tolerance_mm)
        boxes.append((face, found))
    return [
        [
            index
            for index, (face, found) in enumerate(boxes)
            if not found.IsOut(gp_Pnt(*point)) and distance(vertex(point), face) <= tolerance_mm
        ]
        for point in points
    ]


def normal_at(face: Any, point: Sequence[float], tolerance_mm: float) -> Vector | None:
    """The outward unit normal of ``face``, with its orientation in its shape, at the point of its surface nearest
    ``point``, found within ``tolerance_mm``, or None where the surface has no normal."""
    from OCP.BRep import BRep_Tool  # noqa: PLC0415
    from OCP.BRepGProp import BRepGProp_Face  # noqa: PLC0415
    from OCP.gp import gp_Pnt, gp_Vec  # noqa: PLC0415
    from OCP.ShapeAnalysis import ShapeAnalysis_Surface  # noqa: PLC0415

    uv = ShapeAnalysis_Surface(BRep_Tool.Surface_s(face)).ValueOfUV(gp_Pnt(*point), tolerance_mm)
    at, normal = gp_Pnt(), gp_Vec()
    BRepGProp_Face(face).Normal(uv.X(), uv.Y(), at, normal)
    if normal.Magnitude() <= 0.0:
        return None
    normal.Normalize()
    return normal.X(), normal.Y(), normal.Z()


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


@dataclass(frozen=True)
class Component:
    """One disjoint solid of an overlap: its volume and its tight axis-aligned bounds, in the shapes' own frame, and
    the solid itself, for a caller that reads it in another frame."""

    volume_mm3: float
    bounds: Bounds
    solid: Any = field(default=None, compare=False, repr=False)


def box(shape: Any) -> Any:
    """``shape``'s OCCT bounding box, the one :func:`overlap_components` rejects a pair on."""
    from OCP.Bnd import Bnd_Box  # noqa: PLC0415
    from OCP.BRepBndLib import BRepBndLib  # noqa: PLC0415

    found = Bnd_Box()
    BRepBndLib.Add_s(shape, found)
    return found


def overlap_components(one: Any, other: Any) -> list[Component]:
    """The solids the two shapes share, the largest first: none when their bounds are apart or their common part
    holds no solid, as for two shapes that only touch. A shape inside the other's material gives itself, and one in
    the other's void gives none, as the Boolean decides. Only disjoint bounds clear a pair without it (design-v8.7 §6,
    C-02): a mesh distance can't prove two solids disjoint. A component's volume is never rounded away, however small."""
    return overlap(one, other).components


@dataclass(frozen=True)
class Overlap:
    """The components of two shapes' overlap (:func:`overlap_components`) and the Boolean that made them, whose history
    says which face of an argument each face of a component comes from: None when their bounds are apart."""

    components: list[Component]
    common: Any = field(default=None, compare=False, repr=False)

    def images(self, faces: Sequence[Any]) -> Any:
        """The faces of the common part that come from ``faces``, faces of either argument as it was given: each piece
        the Boolean split one into, or the face itself where it kept it whole, in an indexed map (:func:`shape_map`)."""
        found = shape_map()
        if self.common is None:
            return found
        for face in faces:
            if self.common.IsDeleted(face):
                continue
            pieces = self.common.Modified(face)
            if pieces.Size() == 0:
                found.Add(face)
            for piece in pieces:
                found.Add(piece)
        return found


OVERLAP_FUZZY_MM = 1e-4
"""The fuzzy value of the Boolean ``overlap`` takes: faces of the two shapes within it of each other are one. A
modelled thread's helical face that lies on its tap's, as a rod's in its tapped block, took OCCT's exact Boolean 443 s
to find they only touch, and 24 s with this (bead bhn-7i2ds); 1e-5 mm didn't speed it. An overlap thinner than 0.1 um
is no interference a part can have."""


def overlap(one: Any, other: Any) -> Overlap:
    """The overlap of two shapes, as :func:`overlap_components` gives it, with the Boolean's history. The Boolean is
    fuzzy by ``OVERLAP_FUZZY_MM``, and leaves both shapes as they were: a shape is overlapped with the next."""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Common  # noqa: PLC0415
    from OCP.TopAbs import TopAbs_SOLID  # noqa: PLC0415

    if box(one).IsOut(box(other)):
        return Overlap([])
    common = BRepAlgoAPI_Common()
    common.SetArguments(shape_list([one]))
    common.SetTools(shape_list([other]))
    common.SetFuzzyValue(OVERLAP_FUZZY_MM)
    common.SetNonDestructive(True)  # a fuzzy Boolean grows its arguments' tolerances in place otherwise
    common.Build()
    if not common.IsDone():
        raise MeasureError("OCCT couldn't intersect the two shapes")
    solids = _sub_shapes(common.Shape(), TopAbs_SOLID)
    found = [
        Component(mass_of(solid).volume_mm3, bounds_of(solid), solid)
        for solid in (solids.FindKey(index) for index in range(1, int(solids.Extent()) + 1))
    ]
    return Overlap(sorted(found, key=lambda each: -each.volume_mm3), common)


def cut_box(shape: Any, low: Sequence[float], high: Sequence[float]) -> Any | None:
    """``shape`` less the box from ``low`` to ``high``, in its own frame: None when nothing of it is left.
    ``MeasureError`` when the box has no volume, or OCCT's Boolean fails or gives an invalid shape."""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut  # noqa: PLC0415
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox  # noqa: PLC0415
    from OCP.gp import gp_Pnt  # noqa: PLC0415

    if not all(math.isfinite(each) for each in (*low, *high)) or any(
        top <= bottom for bottom, top in zip(low, high, strict=True)
    ):
        raise MeasureError("the box to cut has no volume")
    tool = BRepPrimAPI_MakeBox(gp_Pnt(*low), gp_Pnt(*high)).Shape()
    operation = BRepAlgoAPI_Cut(shape, tool)
    if not operation.IsDone():
        raise MeasureError("OCCT couldn't cut the box from the shape")
    result = operation.Shape()
    if not count_solids(result):
        return None
    if not is_valid(result):
        raise MeasureError("OCCT gave the cut an invalid shape")
    return result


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


def faces_of(shape: Any) -> list[Any]:
    """The faces of ``shape`` as ``TopoDS_Face``, in B-rep order: OCP 7.9 names the cast ``Face_s``, OCP 8 ``Face``."""
    from OCP.TopAbs import TopAbs_FACE  # noqa: PLC0415
    from OCP.TopoDS import TopoDS  # noqa: PLC0415

    cast = getattr(TopoDS, "Face_s", None) or TopoDS.Face
    found = _sub_shapes(shape, TopAbs_FACE)
    return [cast(found.FindKey(n)) for n in range(1, found.Extent() + 1)]


class FaceIndex:
    """The B-rep indices of a shape's faces, counted from 0 as :func:`face_at` counts, from one map of them."""

    def __init__(self, shape: Any) -> None:
        from OCP.TopAbs import TopAbs_FACE  # noqa: PLC0415

        self._faces = _sub_shapes(shape, TopAbs_FACE)

    def of(self, face: Any) -> int | None:
        """The index of ``face``, or None when it isn't a face of the shape."""
        found = self._faces.FindIndex(face)
        return found - 1 if found > 0 else None


def _face_point(face: Any, uv: tuple[float, float]) -> tuple[Vector, Vector] | None:
    """The point of ``face`` at ``uv`` with the face's outward unit normal there, or None when ``uv`` isn't inside
    the face or the normal there is zero."""
    from OCP.BRepClass import BRepClass_FaceClassifier  # noqa: PLC0415
    from OCP.BRepGProp import BRepGProp_Face  # noqa: PLC0415
    from OCP.gp import gp_Pnt, gp_Pnt2d, gp_Vec  # noqa: PLC0415
    from OCP.TopAbs import TopAbs_IN  # noqa: PLC0415

    if BRepClass_FaceClassifier(face, gp_Pnt2d(*uv), WALL_CLASSIFY_TOLERANCE_MM).State() != TopAbs_IN:
        return None
    point, normal = gp_Pnt(), gp_Vec()
    BRepGProp_Face(face).Normal(*uv, point, normal)
    if normal.Magnitude() <= 0.0:
        return None
    normal.Normalize()
    return (point.X(), point.Y(), point.Z()), (normal.X(), normal.Y(), normal.Z())


def _interior_uv(face: Any) -> tuple[float, float] | None:
    """One parameter pair inside ``face`` from OCCT's point finder, for a face too narrow for the grid, or None when
    it finds none."""
    from OCP.BRep import BRep_Tool  # noqa: PLC0415
    from OCP.BRepClass3d import BRepClass3d_SolidExplorer  # noqa: PLC0415
    from OCP.gp import gp_Pnt  # noqa: PLC0415
    from OCP.ShapeAnalysis import ShapeAnalysis_Surface  # noqa: PLC0415

    point = gp_Pnt()
    if not BRepClass3d_SolidExplorer.FindAPointInTheFace_s(face, point):
        return None
    uv = ShapeAnalysis_Surface(BRep_Tool.Surface_s(face)).ValueOfUV(point, WALL_CLASSIFY_TOLERANCE_MM)
    return uv.X(), uv.Y()


def face_samples(face: Any) -> list[tuple[Vector, Vector]]:
    """The sample points of one face, each with the face's outward unit normal there: the centres of a
    ``WALL_GRID`` by ``WALL_GRID`` grid of its parametric range that lie on the face, or, when none does, as on a
    narrow ring, one point inside the face. Empty when the face has neither."""
    from OCP.BRepAdaptor import BRepAdaptor_Surface  # noqa: PLC0415

    surface = BRepAdaptor_Surface(face, True)
    u0, u1 = surface.FirstUParameter(), surface.LastUParameter()
    v0, v1 = surface.FirstVParameter(), surface.LastVParameter()
    grid = [
        (u0 + (u1 - u0) * (i + 0.5) / WALL_GRID, v0 + (v1 - v0) * (j + 0.5) / WALL_GRID)
        for i in range(WALL_GRID)
        for j in range(WALL_GRID)
    ]
    found = [sample for uv in grid if (sample := _face_point(face, uv)) is not None]
    if found:
        return found
    inside = _interior_uv(face)
    sample = _face_point(face, inside) if inside is not None else None
    return [sample] if sample is not None else []


def _exit(caster: Any, start: Any, inward: Any) -> tuple[float, Any] | None:
    """How far the ray from ``start`` along ``inward`` goes to the first face it meets, and that face, when it leaves
    the material there; None when it meets no face, or meets one it enters through, which is no opposite wall."""
    from OCP.BRepGProp import BRepGProp_Face  # noqa: PLC0415
    from OCP.gp import gp_Lin, gp_Pnt, gp_Vec  # noqa: PLC0415

    caster.PerformNearest(gp_Lin(start, inward), 0.0, 1e100)
    if caster.NbPnt() < 1:
        return None
    out = gp_Vec()
    face = caster.Face(1)
    BRepGProp_Face(face).Normal(caster.UParameter(1), caster.VParameter(1), gp_Pnt(), out)
    return (float(caster.WParameter(1)), face) if out.Dot(gp_Vec(inward)) > 0.0 else None


def _clear_run(caster: Any, point: Vector, inward: Any, advance: float) -> bool:
    """Whether the segment of length ``advance`` from ``point`` along ``inward`` meets no face of the solid beyond
    the one ``point`` lies on, so a start at its end is in the same stretch of material."""
    from OCP.gp import gp_Lin, gp_Pnt  # noqa: PLC0415

    caster.Perform(gp_Lin(gp_Pnt(*point), inward), 0.0, advance + WALL_CLASSIFY_TOLERANCE_MM)
    return all(caster.WParameter(n) <= WALL_CLASSIFY_TOLERANCE_MM for n in range(1, caster.NbPnt() + 1))


def _ray(caster: Any, inside: Any, point: Vector, normal: Vector) -> tuple[float, Any] | None:
    """How far the ray inward from ``point`` goes before it leaves the solid, and the face it leaves through, from
    the first start of ``WALL_RAY_STARTS_MM`` that ``inside`` (the solid's classifier) places in the material with no
    face between it and ``point``. None when the ray leaves through no face, or no start qualifies: the ray is
    unsampled and never credits a hit."""
    from OCP.gp import gp_Dir, gp_Pnt  # noqa: PLC0415
    from OCP.TopAbs import TopAbs_IN  # noqa: PLC0415

    inward = gp_Dir(-normal[0], -normal[1], -normal[2])
    for advance in WALL_RAY_STARTS_MM:
        start = gp_Pnt(*(c - n * advance for c, n in zip(point, normal, strict=True)))
        inside.Perform(start, WALL_CLASSIFY_TOLERANCE_MM)
        if inside.State() == TopAbs_IN and _clear_run(caster, point, inward, advance):
            found = _exit(caster, start, inward)
            return None if found is None else (found[0] + advance, found[1])
    return None


def _ray_length(caster: Any, inside: Any, point: Vector, normal: Vector) -> float | None:
    """The length :func:`_ray` gives the ray inward from ``point``, None when it is unsampled."""
    found = _ray(caster, inside, point, normal)
    return None if found is None else found[0]


def closed_solids(shape: Any) -> list[Any]:
    """The solids of ``shape`` that are valid, closed in every shell and of positive volume: the only boundaries a
    wall ray may cross material between."""
    from OCP.BRep import BRep_Tool  # noqa: PLC0415
    from OCP.TopAbs import TopAbs_SHELL, TopAbs_SOLID  # noqa: PLC0415

    found = _sub_shapes(shape, TopAbs_SOLID)
    closed = []
    for solid in (found.FindKey(n) for n in range(1, found.Extent() + 1)):
        shells = _sub_shapes(solid, TopAbs_SHELL)
        if not shells.Extent() or not is_valid(solid):
            continue
        if all(BRep_Tool.IsClosed_s(shells.FindKey(n)) for n in range(1, shells.Extent() + 1)):
            if mass_of(solid).volume_mm3 > 0.0:
                closed.append(solid)
    return closed


@dataclass
class _Tally:
    kind: RayKind | None = None
    samples: int = 0
    hits: int = 0
    unsampled: int = 0
    shortest: tuple[float, Vector] | None = None
    kinds: Counter[str] = field(default_factory=Counter)
    unskinned: float | None = None
    rib_of: RibOf | None = None
    rib_rays: int = 0
    rib_min: float | None = None
    unribbed: float | None = None

    def rib(self, face: Any, out: Any, length: float) -> None:
        """Count one ray that hit as a rib ray when it starts and ends on faces of one rib, else as another."""
        if self.rib_of is None:
            return
        held = self.rib_of(face)
        if held is not None and held == self.rib_of(out):
            self.rib_rays += 1
            self.rib_min = length if self.rib_min is None else min(self.rib_min, length)
        else:
            self.unribbed = length if self.unribbed is None else min(self.unribbed, length)

    def ribbed(self) -> RibRays | None:
        return None if self.rib_of is None else RibRays(self.rib_rays, self.rib_min, self.unribbed)

    def sort(self, face: Any, ray: tuple[float, Any], point: Vector, normal: Vector) -> None:
        """Sort one ray that hit by the tally's kind, when it has one."""
        if self.kind is None:
            return
        length, out = ray
        end = (point[0] - normal[0] * length, point[1] - normal[1] * length, point[2] - normal[2] * length)
        kind = self.kind(face, out, point, end)
        self.kinds[kind] += 1
        if kind != RAY_SKIN and (self.unskinned is None or length < self.unskinned):
            self.unskinned = length

    def apart(self) -> Apart | None:
        if self.kind is None:
            return None
        return Apart(self.unskinned, self.kinds[RAY_ACROSS], self.kinds[RAY_UP])

    def solid(self, solid: Any) -> None:
        """Cast the rays of every face of ``solid`` against its own boundary."""
        from OCP.BRepClass3d import BRepClass3d_SolidClassifier  # noqa: PLC0415
        from OCP.IntCurvesFace import IntCurvesFace_ShapeIntersector  # noqa: PLC0415

        caster = IntCurvesFace_ShapeIntersector()
        caster.Load(solid, 1e-6)
        inside = BRepClass3d_SolidClassifier(solid)
        for face in faces_of(solid):
            points = face_samples(face)
            self.unsampled += not points
            for point, normal in points:
                self.samples += 1
                ray = _ray(caster, inside, point, normal)
                if ray is not None:
                    self.hits += 1
                    if self.shortest is None or ray[0] < self.shortest[0]:
                        self.shortest = (ray[0], point)
                    self.sort(face, ray, point, normal)
                    self.rib(face, ray[1], ray[0])


def wall_thickness(shape: Any, kind: RayKind | None = None, rib_of: RibOf | None = None) -> Wall:
    """The wall sample of ``shape``: rays cast inward from the sample points of every face of each valid closed
    solid, against that solid alone, so a disjoint compound of solids is measured part by part. ``kind``, when given,
    sorts each ray that hit into the sample's ``apart``, and ``rib_of`` sets the rib rays apart into its ``ribs``."""
    solids = closed_solids(shape)
    tally = _Tally(kind, rib_of=rib_of)
    for solid in solids:
        tally.solid(solid)
    loose = count_faces(shape) - (count_faces(compound(solids)) if solids else 0)
    shortest = tally.shortest
    return Wall(
        tally.samples,
        tally.hits,
        shortest[0] if shortest else None,
        shortest[1] if shortest else None,
        loose_faces=loose,
        unsampled_faces=tally.unsampled,
        apart=tally.apart(),
        ribs=tally.ribbed(),
    )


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
