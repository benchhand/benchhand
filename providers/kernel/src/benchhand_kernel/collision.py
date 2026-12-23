# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The collision model: one FCL bounding-volume tree per part, from the kernel's tessellation at a recorded linear
deflection (design-v8.7 §6 Motion sweeps, Kinematics and collision model; §14 M3.19; OA-18).

The model orders the pairs whose bounding boxes meet, nearest first, so the exact checks run where contact is
likeliest. It never clears one: a triangle distance can't prove two solids disjoint, because a closed solid inside
another has a positive mesh distance and a nonzero overlap, and a mesh only approximates the surface, with no proven
bound on how far [C-02, K-6]. Every overlap and
every distance a result reports is the kernel's exact one (``measure``). FCL's continuous collision isn't used.

``python-fcl`` is in the build123d lock only (design-v8.7 §13, Libraries); the cadquery lock gains none, so there
:func:`nearest_first` keeps the order it is given, which the exact results never depend on."""

from __future__ import annotations

import importlib.util
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Final

from benchhand_kernel import glb, placement

DEFLECTION_MM: Final = glb.LINEAR_CAP_MM
"""The linear deflection δ of every collision mesh, in mm: the coarsest a part's GLB is ever meshed at. It is
recorded, not a bound: OCCT meshes toward it and proves no distance from the exact surface to the mesh, and a mesh
distance says nothing of a solid inside another. So no mesh distance, less δ or any multiple of it, clears a pair or
credits a clearance [C-02, K-6]; the 200-pose qualification that would have measured such a bound is cut."""

AVAILABLE: Final = importlib.util.find_spec("fcl") is not None
"""Whether this environment holds ``python-fcl``: the build123d provider's does, the cadquery provider's doesn't."""


@dataclass(frozen=True)
class Mesh:
    """A part's tessellation in its own frame, in mm: the vertices and the triangles, wound outward."""

    vertices: tuple[tuple[float, float, float], ...]
    triangles: tuple[tuple[int, int, int], ...]
    deflection_mm: float


def tessellate(shape: Any, deflection_mm: float = DEFLECTION_MM) -> Mesh:
    """``shape``'s faces meshed at ``deflection_mm``, serially, on a copy, so the shape keeps the triangulation it
    had and the same shape gives the same mesh in every worker."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy  # noqa: PLC0415

    copy = BRepBuilderAPI_Copy(shape).Shape()
    glb.mesh_shape(copy, deflection_mm)
    vertices: list[tuple[float, float, float]] = []
    triangles: list[tuple[int, int, int]] = []
    for face in glb.sub_shapes(copy, "Face"):
        points, faces = glb.face_triangles(face, in_mm=True)
        offset = len(vertices)
        vertices.extend(points)
        triangles.extend((a + offset, b + offset, c + offset) for a, b, c in faces)
    return Mesh(tuple(vertices), tuple(triangles), deflection_mm)


def _tree(mesh: Mesh) -> Any:
    import fcl  # noqa: PLC0415
    import numpy as np  # noqa: PLC0415

    tree = fcl.BVHModel()
    tree.beginModel(len(mesh.vertices), len(mesh.triangles))
    tree.addSubModel(np.array(mesh.vertices, dtype=float), np.array(mesh.triangles, dtype=np.int64))
    tree.endModel()
    return tree


class CollisionModel:
    """One FCL tree per part, built once from :func:`tessellate` at :attr:`deflection_mm` and placed per
    occurrence. ``shape_of`` gives a part's shape in its own frame by its key."""

    def __init__(self, shape_of: Callable[[str], Any], deflection_mm: float = DEFLECTION_MM) -> None:
        self.deflection_mm = deflection_mm
        self._shape_of = shape_of
        self._trees: dict[str, Any] = {}

    def _object(self, part: str, matrix: Sequence[float]) -> Any:
        import fcl  # noqa: PLC0415
        import numpy as np  # noqa: PLC0415

        if part not in self._trees:
            self._trees[part] = _tree(tessellate(self._shape_of(part), self.deflection_mm))
        rotation, translation = placement.rigid(matrix, part)
        return fcl.CollisionObject(
            self._trees[part], fcl.Transform(np.array(rotation), np.array(translation))
        )

    def mesh_distance(self, one: tuple[str, Sequence[float]], other: tuple[str, Sequence[float]]) -> float:
        """The distance between two placed parts' meshes, each a part key and its 4x4 row-major placement: 0 when
        the meshes touch or cross. It orders pairs and never clears one."""
        import fcl  # noqa: PLC0415

        found = fcl.distance(
            self._object(*one), self._object(*other), fcl.DistanceRequest(), fcl.DistanceResult()
        )
        return max(float(found), 0.0)


def nearest_first[Pair](pairs: Sequence[Pair], distance: Callable[[Pair], float]) -> list[Pair]:
    """``pairs`` by their mesh ``distance``, nearest first, ties in the order given; as given where FCL isn't
    installed. Only the order of the exact checks changes, never which pairs they cover."""
    if not AVAILABLE:
        return list(pairs)
    keyed = [(distance(pair), index, pair) for index, pair in enumerate(pairs)]
    return [pair for _, _, pair in sorted(keyed, key=lambda each: (each[0], each[1]))]
