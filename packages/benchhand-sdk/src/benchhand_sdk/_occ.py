# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The OCCT operations the SDK stands on (spec 016, FR-043, FR-044), on the OCP of the environment they run in.

OCP loads on first use, inside each function, never when this module is imported: every SDK module imports without
a kernel (FR-043). The same code runs on OCP 7.9 (CadQuery) and OCP 8.0 (build123d).

``boolean`` is the one Boolean the safe edits run, looked up on this module at call time. ``occupied`` fuses the
solids of a shape with a Boolean of its own, so the space overlapping members share counts once.
"""

# OCP, CadQuery and build123d come from the kernel environment the code runs in; the workspace one holds none.
# pyright: reportMissingImports=false

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from . import warnings

OPERATIONS = ("cut", "fuse", "common")

SLACK_RELATIVE = 1e-7
"""The volume slack's relative part: of the largest magnitude among the volumes compared."""
SLACK_FLOOR_MM3 = 1e-6
"""The volume slack's absolute floor: one millionth of a cubic millimetre."""
RESOLVED_MM3 = SLACK_FLOOR_MM3
"""The smallest volume a Boolean result is taken to hold: a solid it gives with more than this is a real difference or
overlap, whatever the size of the solids compared. It is the volume slack's absolute floor, a cube 0.01 mm on a side,
far above the (10 x 1e-7 mm)^3 of OCCT's linear tolerance and far below any feature a part is made with."""


class GeometryError(ValueError):
    """OCCT couldn't carry out an operation: a Boolean that failed or reported an error."""


def volume_slack(*volumes: float) -> float:
    """The tolerance of a volume comparison: ``SLACK_RELATIVE`` of the largest magnitude among ``volumes``, never
    below ``SLACK_FLOOR_MM3``. The volumes are not summed."""
    largest = max((abs(volume) for volume in volumes), default=0.0)
    return max(SLACK_FLOOR_MM3, SLACK_RELATIVE * largest)


def topods_shape(value: Any) -> Any | None:
    """``value`` as an OCCT shape when it is one or wraps one, else ``None``: a raw ``TopoDS_Shape``, a CadQuery or
    build123d shape (its ``wrapped``), a CadQuery workplane (its objects, as one compound when there are several)
    or a build123d part builder (its part)."""
    from OCP.TopoDS import TopoDS_Shape

    if isinstance(value, TopoDS_Shape):
        return value
    root = type(value).__module__.partition(".")[0]
    if root == "cadquery" and type(value).__name__ == "Workplane":
        shapes = [topods_shape(item) for item in value.vals()]
        if not shapes or any(shape is None for shape in shapes):
            return None
        return shapes[0] if len(shapes) == 1 else compound(shapes)
    if root == "build123d" and type(value).__name__ == "BuildPart":
        return topods_shape(value.part)
    wrapped = getattr(value, "wrapped", None)
    return wrapped if isinstance(wrapped, TopoDS_Shape) else None


def compound(shapes: Iterable[Any]) -> Any:
    """One compound holding ``shapes``."""
    from OCP.BRep import BRep_Builder
    from OCP.TopoDS import TopoDS_Compound

    builder, result = BRep_Builder(), TopoDS_Compound()
    builder.MakeCompound(result)
    for shape in shapes:
        builder.Add(result, shape)
    return result


def solids(shape: Any) -> list[Any]:
    """Every solid of ``shape``, in OCCT's exploration order."""
    from OCP.TopAbs import TopAbs_SOLID
    from OCP.TopExp import TopExp_Explorer

    found = []
    explorer = TopExp_Explorer(shape, TopAbs_SOLID)
    while explorer.More():
        found.append(explorer.Current())
        explorer.Next()
    return found


def volume(shape: Any) -> float:
    """The volume of ``shape`` in mm³, each solid counted on its own: negative for an inside-out solid."""
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps

    properties = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, properties)
    return float(properties.Mass())


def invalid_reason(shape: Any) -> str | None:
    """Why OCCT's B-rep check refuses ``shape``, or ``None`` when it passes."""
    from OCP.BRepCheck import BRepCheck_Analyzer

    if BRepCheck_Analyzer(shape).IsValid():
        return None
    return "OCCT's BRepCheck_Analyzer finds a faulty sub-shape"


def _shape_list(shapes: Iterable[Any]) -> Any:
    try:
        from OCP.TopTools import TopTools_ListOfShape as ShapeList
    except ImportError:  # OCP 8.0 moved it
        from OCP.collections import List_TopoDS_Shape as ShapeList

    found = ShapeList()
    for shape in shapes:
        found.Append(shape)
    return found


def _copy(shape: Any) -> Any:
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy

    return BRepBuilderAPI_Copy(shape).Shape()


def filler_warnings(filler: Any) -> list[str]:
    """The warnings OCCT's intersection step reported, one text per distinct kind, with its count when it came more
    than once. For diagnosis only: nothing decides from them."""
    from OCP.Message import Message_Gravity

    counts: dict[str, int] = {}
    for alert in filler.GetReport().GetAlerts(Message_Gravity.Message_Warning):
        key = str(alert.GetMessageKey())
        counts[key] = counts.get(key, 0) + 1
    return [key if count == 1 else f"{key} (x{count})" for key, count in counts.items()]


def run_boolean(operation: str, argument: Any, tools: Iterable[Any]) -> Any:
    """One OCCT Boolean, ``cut``, ``fuse`` or ``common``, of ``argument`` with every shape of ``tools``, on copies, so
    the inputs are left as they were. Raises :class:`GeometryError` when OCCT reports it couldn't carry it out.

    The intersection step runs on a filler this function owns and hands to the algorithm, which is the work the
    algorithm does itself when it is given none, with every option at its default, the fuzzy value included. Owning
    the filler is what lets its warnings be read, and :func:`benchhand_sdk.warnings.record` keeps them (FR-046)."""
    from OCP.BOPAlgo import BOPAlgo_PaveFiller
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse

    algorithms = {"cut": BRepAlgoAPI_Cut, "fuse": BRepAlgoAPI_Fuse, "common": BRepAlgoAPI_Common}
    if operation not in algorithms:
        raise ValueError(f"no Boolean operation {operation!r}: one of {', '.join(OPERATIONS)}")
    arguments, copied = [_copy(argument)], [_copy(tool) for tool in tools]
    filler = BOPAlgo_PaveFiller()
    filler.SetArguments(_shape_list([*arguments, *copied]))
    filler.SetRunParallel(False)
    filler.Perform()
    warnings.record(f"{operation}: {text}" for text in filler_warnings(filler))
    algorithm = algorithms[operation](filler)
    algorithm.SetArguments(_shape_list(arguments))
    algorithm.SetTools(_shape_list(copied))
    algorithm.SetRunParallel(False)
    algorithm.Build()
    if not algorithm.IsDone():
        raise GeometryError(f"OCCT's {operation} failed")
    return algorithm.Shape()


def boolean(operation: str, argument: Any, tools: Iterable[Any]) -> Any:
    """The Boolean the safe edits run: :func:`run_boolean`."""
    return run_boolean(operation, argument, tools)


def occupied(shape: Any) -> tuple[Any, float]:
    """``shape`` with its solids fused, and the volume they occupy, so the space overlapping members share counts
    once. A shape with at most one solid is returned itself, with its volume."""
    members = solids(shape)
    if len(members) <= 1:
        return shape, volume(shape)
    fused = run_boolean("fuse", members[0], members[1:])
    return fused, volume(fused)


def subshapes(shape: Any, kind: str) -> list[Any]:
    """The sub-shape occurrences of ``kind`` (``SOLID``, ``SHELL``, ``FACE``, ``WIRE``, ``EDGE`` or ``VERTEX``) in
    ``shape``, in OCCT's exploration order.

    These are occurrences, not distinct shapes, as OCP 8.0 has no ``TopTools`` map classes. Solids, shells and faces
    occur once each in a manifold part, and edges and vertices repeat."""
    from OCP import TopAbs
    from OCP.TopExp import TopExp_Explorer

    found = []
    explorer = TopExp_Explorer(shape, getattr(TopAbs, f"TopAbs_{kind}"))
    while explorer.More():
        found.append(explorer.Current())
        explorer.Next()
    return found


def downcast(shape: Any, kind: str) -> Any:
    """``shape`` as ``TopoDS_<Kind>``: OCP 7.9 spells the cast ``TopoDS.Face_s``, OCP 8.0 ``TopoDS.Face``."""
    from OCP.TopoDS import TopoDS

    name = kind.capitalize()
    return (getattr(TopoDS, f"{name}_s", None) or getattr(TopoDS, name))(shape)


def _volume_properties(shape: Any) -> Any:
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps

    properties = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, properties)
    return properties


def mass_properties(shape: Any) -> tuple[float, tuple[float, float, float]]:
    """The volume of ``shape`` in mm³ and its centre of volume."""
    properties = _volume_properties(shape)
    centre = properties.CentreOfMass()
    return float(properties.Mass()), (centre.X(), centre.Y(), centre.Z())


def area(shape: Any) -> float:
    """The surface area of ``shape`` in mm²."""
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps

    properties = GProp_GProps()
    BRepGProp.SurfaceProperties_s(shape, properties)
    return float(properties.Mass())


def principal_moments(shape: Any) -> tuple[float, float, float]:
    """The principal moments of inertia of ``shape``'s volume at unit density (mm⁵), ascending. They don't change
    under a rigid motion, so two congruent solids share them (and so do mirror images)."""
    moments = sorted(float(moment) for moment in _volume_properties(shape).PrincipalProperties().Moments())
    return moments[0], moments[1], moments[2]


def _principal_frames(shape: Any) -> list[Any]:
    """The four right-handed frames (``gp_Ax3``) at the centre of volume of ``shape`` whose main direction runs along
    its principal axis of the smallest moment and whose X direction along that of the middle one, one per choice of
    the two axes' senses."""
    from OCP.gp import gp_Ax3, gp_Dir

    properties = _volume_properties(shape)
    principal = properties.PrincipalProperties()
    moments = list(principal.Moments())
    axes = [principal.FirstAxisOfInertia(), principal.SecondAxisOfInertia(), principal.ThirdAxisOfInertia()]
    smallest, middle, _ = sorted(range(3), key=lambda i: moments[i])
    main, x = axes[smallest], axes[middle]
    centre = properties.CentreOfMass()
    return [
        gp_Ax3(centre, gp_Dir(main.Multiplied(a)), gp_Dir(x.Multiplied(b)))
        for a in (1.0, -1.0)
        for b in (1.0, -1.0)
    ]


def rigid_images(shape: Any, onto: Any) -> list[Any]:
    """``shape`` moved by each rigid motion tried to lay it onto ``onto``: the translation that takes its centre of
    volume onto that of ``onto``, then the four motions that take its principal frame onto that of ``onto``, one per
    choice of the senses of its axes. No motion mirrors it."""
    from OCP.gp import gp_Trsf, gp_Vec
    from OCP.TopLoc import TopLoc_Location

    target = _principal_frames(onto)[0]
    source = _principal_frames(shape)
    shift = gp_Trsf()
    shift.SetTranslation(gp_Vec(source[0].Location(), target.Location()))
    motions = [shift]
    for frame in source:
        motion = gp_Trsf()
        motion.SetDisplacement(frame, target)
        motions.append(motion)
    return [shape.Moved(TopLoc_Location(motion)) for motion in motions]


def resolved_volume(shape: Any) -> float:
    """The volume in mm³ of the solids of a Boolean result, each counted by its magnitude, so no inside-out sliver
    cancels another: 0 for an empty result."""
    return sum(abs(volume(solid)) for solid in solids(shape))


def symmetric_difference(a: Any, b: Any) -> float:
    """The volume in mm³ that lies in exactly one of ``a`` and ``b``: the :func:`resolved_volume` of ``a`` cut by
    ``b`` and of ``b`` cut by ``a``. Raises :class:`GeometryError` when OCCT can't carry out either Boolean."""
    return resolved_volume(run_boolean("cut", a, [b])) + resolved_volume(run_boolean("cut", b, [a]))


def bbox(shape: Any) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
    """The tight axis-aligned box of ``shape`` from its exact geometry, without tolerance enlargement. Raises
    :class:`GeometryError` for a shape with no extent."""
    from OCP.Bnd import Bnd_Box
    from OCP.BRepBndLib import BRepBndLib

    box = Bnd_Box()
    BRepBndLib.AddOptimal_s(shape, box, False, False)
    if box.IsVoid():
        raise GeometryError("shape has no extent")
    low, high = box.CornerMin(), box.CornerMax()
    return (low.X(), low.Y(), low.Z()), (high.X(), high.Y(), high.Z())


def classify(solid: Any, point: tuple[float, float, float], tolerance: float) -> str:
    """Where ``point`` lies against ``solid``: ``in``, ``on`` (within ``tolerance`` of its boundary), ``out`` or
    ``unknown``."""
    from OCP import TopAbs
    from OCP.BRepClass3d import BRepClass3d_SolidClassifier
    from OCP.gp import gp_Pnt

    state = BRepClass3d_SolidClassifier(solid, gp_Pnt(*point), tolerance).State()
    return {TopAbs.TopAbs_IN: "in", TopAbs.TopAbs_ON: "on", TopAbs.TopAbs_OUT: "out"}.get(state, "unknown")


class Adjacency:
    """The faces of a shape, in :func:`subshapes` order, indexed by their edges, to find the faces across an edge.

    OCP 8.0 hashes a shape by its ``TShape`` and ``Location``, so both orientations of a shared edge land in one
    bucket, and ``IsSame`` then picks the edge out of it."""

    def __init__(self, shape: Any) -> None:
        self.faces = [downcast(item, "FACE") for item in subshapes(shape, "FACE")]
        self._by_edge: dict[int, list[tuple[Any, int]]] = {}
        for index, face in enumerate(self.faces):
            for edge in subshapes(face, "EDGE"):
                self._by_edge.setdefault(hash(edge), []).append((edge, index))

    def across(self, edge: Any, face: Any) -> list[Any]:
        """The other faces that share ``edge`` with ``face``."""
        indices = {
            index
            for other, index in self._by_edge.get(hash(edge), [])
            if other.IsSame(edge) and not self.faces[index].IsSame(face)
        }
        return [self.faces[index] for index in sorted(indices)]
