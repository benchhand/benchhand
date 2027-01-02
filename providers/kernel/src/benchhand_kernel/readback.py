# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The build-time read-back of a part (spec 016, FR-024, FR-025; prototype ``cadmodel/agreement.py``).

``check_solids`` is FR-025: a made part whose STEP file reads back as an invalid shape, or with another number of
solids than its record declares, fails the build.

``agreement`` is FR-024: whether a part's GLB depicts the STEP shape it is placed for. It never reports a pass it
can't stand behind. Its answer is one of:

- ``agree``: the two meshes lie within the reach of each other;
- ``disagree``: a sample of one mesh lies farther from the other than the reach, so the GLB shows another shape,
  another size or another place;
- ``unknown``: the data can't judge, with the reason: a mesh with no triangles or a non-finite coordinate, a reference
  mesh that lies beyond its budget from the B-rep, a point within reach of the reference only by the reference's own
  error, or two meshes too large to compare. Never a pass.

How it judges. The GLB is meshed at a linear deflection ``d`` (``benchhand_kernel.glb``). The STEP shape is meshed
again, on a copy, at ``d / 2``, a free-form face's interior at ``d`` (``FREE_FORM_INTERIOR_FACTOR``): the
*reference*, which stands for the B-rep. The reference holds its deflection only
if the mesher did, so the code measures it first: the largest triangles of each curved face, other than a plane, a
cylinder or a cone, whose chord sag is the mesher's own, are projected onto the face's surface, and a distance past
the budget, ``BUDGET_FACTOR * d``, makes the verdict unknown (the prototype's rule). The reach is
``REACH_MARGIN * (d + d / 2) + EPS_MM``: twice the sum of the two deflections, which a mesh of the same shape can't
exceed, plus 0.005 mm. Both meshes are then sampled, a few triangles of each primitive with their corners and centres,
and each sample's distance to the other mesh's triangles must be within the reach.

The reach allows the reference its own deflection, ``d / 2``, and no more, so the reference's own error past that is
debited before a distance to it credits a point (``excess_mm``): the largest error measured, and a free-form face's
interior deflection, ``d``. A point of the GLB within reach of the reference, but not by that much more, is credited
only by OCCT's distance to the trimmed B-rep face of its nearest triangle, and is unknown where that is beyond reach.
A sample of the reference there is moved onto its trimmed face first, so it is a point of the shape, and is measured
again. Without the debit, a coarser reference that sags toward a dented GLB could pass what a finer one fails."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Literal

from benchhand_kernel import glb, step

AGREE, DISAGREE, UNKNOWN = "agree", "disagree", "unknown"
REACH_MARGIN = 2.0
EPS_MM = 0.005
REFERENCE_FACTOR = 0.5
FREE_FORM_INTERIOR_FACTOR = 2.0
"""The deflection a reference holds a free-form face's interior to, as a share of its own: the GLB's deflection ``d``.
Meshing a long helical face's interior at ``d / 2`` is what makes a modelled thread's reference slow (bead bhn-zoiar).
It is safe because it is measured: ``face_deviations`` measures every free-form face, and the reference must still lie
within ``BUDGET_FACTOR * d`` of it, and a point within reach of the reference only by that deflection is credited by
the B-rep alone (``excess_mm``)."""
BUDGET_FACTOR = 1.25
"""The most a reference mesh may lie from its surface, as a share of the GLB's deflection."""
MAX_SAMPLES = 600
MAX_WORK = 400_000_000
"""The most sample-by-triangle distances one comparison computes; past it the verdict is unknown."""
PER_FACE = 4
SKIPPED_SURFACES = ("Plane", "Cylinder", "Cone")


class StepInvalid(Exception):
    """The STEP file a part wrote reads back as a shape the record can't credit."""

    code = "kernel.step_invalid"


class GlbDisagrees(Exception):
    """A part's GLB depicts another shape than its STEP file (FR-024): the part fails and nothing is staged."""

    code = "kernel.glb_disagrees"


@dataclass(frozen=True)
class Agreement:
    """The verdict of ``agreement`` and its reason, which is empty for ``agree``."""

    status: Literal["agree", "disagree", "unknown"]
    reason: str = ""


@dataclass(frozen=True)
class Reference:
    """The reference mesh of a shape: the meshed copy, its mesh in mm, one group a face of the copy, and how far it
    may lie from its surface past its own deflection (``excess_mm``)."""

    copy: Any
    mesh: glb.FaceMesh
    excess_mm: float


def check_valid(read: step.ReadBack) -> None:
    """``StepInvalid`` when the read-back shape isn't valid (FR-025)."""
    if not read.valid:
        raise StepInvalid("the STEP file reads back as an invalid shape (BRepCheck)")


def check_solids(read: step.ReadBack, expected: int) -> None:
    """``StepInvalid`` when the read-back shape isn't valid or hasn't ``expected`` solids (FR-025)."""
    check_valid(read)
    if read.solids != expected:
        solids = f"{read.solids} solid" + ("" if read.solids == 1 else "s")
        raise StepInvalid(f"the STEP file reads back with {solids}, not the {expected} the request expects")


def reach_mm(deflection_mm: float) -> float:
    """How far apart two meshes of one shape can lie when the GLB's deflection is ``deflection_mm``."""
    return REACH_MARGIN * (deflection_mm + REFERENCE_FACTOR * deflection_mm) + EPS_MM


def reference_mesh(shape: Any, linear_mm: float, budget_mm: float) -> tuple[Reference, str | None]:
    """The reference of ``shape`` at ``linear_mm``, in mm, and the reason it lies beyond ``budget_mm`` from the
    surface of a face, or None."""
    copy, mesh = remeshed(shape, linear_mm)
    measured = face_deviations(copy, mesh)
    return Reference(copy, mesh, excess_mm(copy, measured, linear_mm)), _deviation(measured, budget_mm)


def excess_mm(copy: Any, measured: list[tuple[float, int, str]], linear_mm: float) -> float:
    """How far the reference mesh of ``copy``, meshed at ``linear_mm``, may lie from its surface past ``linear_mm``,
    the error the reach allows it: the largest of the ``measured`` errors (``face_deviations``) and, where ``copy``
    has a free-form face, that face's interior deflection (``FREE_FORM_INTERIOR_FACTOR * linear_mm``). A point within
    reach of the reference by less than this is credited only by a distance to the B-rep."""
    worst = max((away for away, _, _ in measured if math.isfinite(away)), default=0.0)
    if any(_surface_name(face) in glb.FREE_FORM for face in glb.sub_shapes(copy, "Face")):
        worst = max(worst, FREE_FORM_INTERIOR_FACTOR * linear_mm)
    return max(0.0, worst - linear_mm)


def remeshed(shape: Any, linear_mm: float) -> tuple[Any, glb.FaceMesh]:
    """A copy of ``shape`` meshed at ``linear_mm``, and that mesh in mm, one group a face of the copy. A free-form
    face's interior is held to ``FREE_FORM_INTERIOR_FACTOR`` times ``linear_mm`` (``glb.mesh_shape``)."""
    import numpy as np  # noqa: PLC0415
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy  # noqa: PLC0415

    copy = BRepBuilderAPI_Copy(shape, True).Shape()
    glb.mesh_shape(copy, linear_mm, free_form_interior_mm=FREE_FORM_INTERIOR_FACTOR * linear_mm)
    points: list[Any] = []
    triangles: list[Any] = []
    groups: list[tuple[int, int]] = []
    offset = count = 0
    for face in glb.sub_shapes(copy, "Face"):
        local, indices = glb.face_triangles(face)
        meters = np.asarray(local, dtype=np.float64)
        points.append(np.stack([meters[:, 0], -meters[:, 2], meters[:, 1]], axis=1) * 1000.0)
        triangles.append(np.asarray(indices, dtype=np.int64) + offset)
        groups.append((count, count + len(indices)))
        offset += len(local)
        count += len(indices)
    return copy, glb.FaceMesh(np.concatenate(points), np.concatenate(triangles), groups, linear_mm)


def _surface_name(face: Any) -> str:
    from OCP.BRepAdaptor import BRepAdaptor_Surface  # noqa: PLC0415

    return str(BRepAdaptor_Surface(face).GetType()).rsplit("_", 1)[-1]


def _deviation(measured: list[tuple[float, int, str]], budget_mm: float) -> str | None:
    """The reason a reference mesh whose faces lie ``measured`` from their surfaces lies beyond ``budget_mm`` from
    one, or None."""
    worst = max(measured, default=None)
    if worst is not None and worst[0] > budget_mm:
        return (
            f"the reference mesh lies {worst[0]:.4f} mm from face {worst[1] + 1} ({worst[2]}), "
            f"beyond its {budget_mm:.4f} mm budget"
        )
    return None


def face_deviations(
    copy: Any, mesh: glb.FaceMesh, skipped: tuple[str, ...] = SKIPPED_SURFACES
) -> list[tuple[float, int, str]]:
    """How far ``mesh``, the mesh of ``copy``, lies from each face's surface other than those of a ``skipped`` kind
    (a plane, a cylinder or a cone by default), as measured at the centres of its ``PER_FACE`` largest triangles: the
    distance, the face's index in the mesh's groups and its surface's kind."""
    import numpy as np  # noqa: PLC0415
    from OCP.BRep import BRep_Tool  # noqa: PLC0415
    from OCP.GeomAPI import GeomAPI_ProjectPointOnSurf  # noqa: PLC0415
    from OCP.gp import gp_Pnt  # noqa: PLC0415

    found: list[tuple[float, int, str]] = []
    for number, face in enumerate(glb.sub_shapes(copy, "Face")):
        kind = _surface_name(face)
        start, end = mesh.groups[number]
        corners = mesh.points[mesh.triangles[start:end]]
        if kind in skipped or not len(corners):
            continue
        cross = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
        largest = np.argsort(-np.linalg.norm(cross, axis=1), kind="stable")[:PER_FACE]
        surface = BRep_Tool.Surface_s(face)
        distances = []
        for centre in corners[largest].mean(axis=1):
            projection = GeomAPI_ProjectPointOnSurf(gp_Pnt(*[float(each) for each in centre]), surface)
            if projection.NbPoints():
                distances.append(float(projection.LowerDistance()))
        if distances:
            found.append((max(distances), number, kind))
    return found


def _samples(mesh: glb.FaceMesh) -> tuple[Any, Any]:
    """The sample points of ``mesh``: the corners and the centre of a few triangles of each primitive, thinned by an
    even stride to ``MAX_SAMPLES`` when there are more; and the group of each."""
    import numpy as np  # noqa: PLC0415

    per_group = max(1, MAX_SAMPLES // (4 * max(1, len(mesh.groups))))
    chosen: list[Any] = []
    for start, end in mesh.groups:
        count = end - start
        if count:
            chosen.append(
                start + np.unique(np.linspace(0, count - 1, min(count, per_group)).astype(np.int64))
            )
    picked = np.concatenate(chosen)
    corners = mesh.points[mesh.triangles[picked]]
    group = owners(mesh.groups, len(mesh.triangles))[picked]
    found = np.concatenate([corners.reshape(-1, 3), corners.mean(axis=1)])
    of = np.concatenate([np.repeat(group, 3), group])
    if len(found) > MAX_SAMPLES:
        kept = np.linspace(0, len(found) - 1, MAX_SAMPLES).astype(np.int64)
        found, of = found[kept], of[kept]
    return found, of


def owners(groups: list[tuple[int, int]], count: int) -> Any:
    """The group of each of ``count`` triangles, -1 for one in none."""
    import numpy as np  # noqa: PLC0415

    owner = np.full(count, -1, dtype=np.int64)
    for number, (start, end) in enumerate(groups):
        owner[start:end] = number
    return owner


def on_face(point: Any, face: Any) -> tuple[float, Any] | None:
    """OCCT's distance from ``point`` to the trimmed B-rep ``face``, and the point of the face nearest it, both in
    the shape's frame; None when OCCT finds none."""
    import numpy as np  # noqa: PLC0415
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeVertex  # noqa: PLC0415
    from OCP.BRepExtrema import BRepExtrema_DistShapeShape  # noqa: PLC0415
    from OCP.gp import gp_Pnt  # noqa: PLC0415

    vertex = BRepBuilderAPI_MakeVertex(gp_Pnt(*[float(each) for each in point])).Vertex()
    found = BRepExtrema_DistShapeShape(vertex, face)
    if not found.IsDone() or found.NbSolution() < 1:
        return None
    nearest = found.PointOnShape2(1)
    return float(found.Value()), np.array([nearest.X(), nearest.Y(), nearest.Z()])


def farthest(points: Any, mesh: glb.FaceMesh) -> float:
    """The largest, over ``points``, of the distance to the nearest triangle of ``mesh``."""
    return float(nearest(points, mesh).max())


def nearest(points: Any, mesh: glb.FaceMesh) -> Any:
    """The distance from each of ``points`` to the nearest triangle of ``mesh``; infinite for a mesh of none, or for
    a point that isn't finite (``closest``)."""
    return closest(points, mesh)[0]


def closest(points: Any, mesh: glb.FaceMesh) -> tuple[Any, Any]:
    """The distance from each of ``points`` to the nearest triangle of ``mesh``, and that triangle's index: infinite
    and -1 for a mesh of none, or for a point that isn't finite. Each triangle lies within a sphere about its centre,
    as far as its farthest corner, so a triangle whose sphere is farther from a point than the nearest centre can't be
    the nearest, and only the others are measured."""
    import numpy as np  # noqa: PLC0415

    corners = mesh.points[mesh.triangles]
    found = np.full(len(points), np.inf)
    which = np.full(len(points), -1, dtype=np.int64)
    if not len(corners):
        return found, which
    centres = corners.mean(axis=1)
    radii = np.sqrt(((corners - centres[:, None, :]) ** 2).sum(axis=2).max(axis=1))
    for index, point in enumerate(points):
        away = np.sqrt(((centres - point) ** 2).sum(axis=1))
        near = np.flatnonzero(away - radii <= away.min() + EPS_MM)  # NaN is never within it
        if len(near):
            a, b, c = (corners[near, each][None, :, :] for each in range(3))
            distances = _triangle_distance(point[None, None, :], a, b, c)[0]
            found[index] = distances.min()
            which[index] = near[int(distances.argmin())]
    return found, which


def _triangle_distance(p: Any, a: Any, b: Any, c: Any) -> Any:
    """The distance from each point ``p`` (S, 1, 3) to each triangle ``a b c`` (1, T, 3): to its plane when the
    projection falls inside it, else to the nearest of its three edges."""
    import numpy as np  # noqa: PLC0415

    ab, ac = b - a, c - a
    normal = np.cross(ab, ac)
    area = (normal * normal).sum(axis=-1)
    flat = area > 0
    safe = np.where(flat, area, 1.0)
    height = ((p - a) * normal).sum(axis=-1) / np.sqrt(safe)
    foot = p - a - (((p - a) * normal).sum(axis=-1) / safe)[..., None] * normal
    d00, d01, d11 = (ab * ab).sum(-1), (ab * ac).sum(-1), (ac * ac).sum(-1)
    d20, d21 = (foot * ab).sum(-1), (foot * ac).sum(-1)
    denominator = np.where(flat, d00 * d11 - d01 * d01, 1.0)
    v = (d11 * d20 - d01 * d21) / denominator
    w = (d00 * d21 - d01 * d20) / denominator
    inside = flat & (v >= 0) & (w >= 0) & (v + w <= 1)
    edges = np.minimum(
        np.minimum(_distance_to_segment(p, a, b), _distance_to_segment(p, b, c)),
        _distance_to_segment(p, c, a),
    )
    return np.where(inside, np.abs(height), edges)


def _distance_to_segment(p: Any, a: Any, b: Any) -> Any:
    import numpy as np  # noqa: PLC0415

    edge = b - a
    length = (edge * edge).sum(axis=-1)
    along = np.clip(((p - a) * edge).sum(axis=-1) / np.where(length > 0, length, 1.0), 0.0, 1.0)
    return np.linalg.norm(p - (a + along[..., None] * edge), axis=-1)


def _glb_side(mesh: glb.FaceMesh, reference: Reference, reach: float) -> Agreement | None:
    """The GLB's samples against the reference: disagree when one lies beyond ``reach`` of it, unknown when one is
    within reach only by the reference's own error and OCCT doesn't put it within reach of the face of its nearest
    triangle, else None."""
    import numpy as np  # noqa: PLC0415

    points, _ = _samples(mesh)
    found, which = closest(points, reference.mesh)
    away = float(found.max())
    if not away <= reach:  # a NaN is never within it
        return Agreement(
            DISAGREE, f"a point of the GLB lies {away:.3f} mm from the STEP shape, beyond {reach:.3f} mm"
        )
    owner = owners(reference.mesh.groups, len(reference.mesh.triangles))
    faces = glb.sub_shapes(reference.copy, "Face")
    for index in np.flatnonzero(~(found + reference.excess_mm <= reach)):
        measured = on_face(points[index], faces[owner[which[index]]])
        if measured is None or not measured[0] <= reach:
            return Agreement(
                UNKNOWN,
                f"a point of the GLB lies {found[index]:.3f} mm from the STEP shape's reference mesh, within "
                f"{reach:.3f} mm only by the reference mesh's own error",
            )
    return None


def _step_side(mesh: glb.FaceMesh, reference: Reference, reach: float) -> Agreement | None:
    """The reference's samples against the GLB: disagree when one lies beyond ``reach`` of it, where a sample within
    reach only by the reference's own error is moved onto its trimmed face first, so it is a point of the shape;
    unknown when OCCT can't move it; else None."""
    import numpy as np  # noqa: PLC0415

    points, group = _samples(reference.mesh)
    found = nearest(points, mesh)
    faces = glb.sub_shapes(reference.copy, "Face")
    for index in np.flatnonzero((found <= reach) & ~(found + reference.excess_mm <= reach)):
        moved = on_face(points[index], faces[group[index]])
        if moved is None:
            return Agreement(
                UNKNOWN, "a point of the STEP shape's reference mesh can't be moved onto its face"
            )
        found[index] = nearest(moved[1][None, :], mesh)[0]
    away = float(found.max())
    if not away <= reach:
        return Agreement(
            DISAGREE, f"a point of the STEP shape lies {away:.3f} mm from the GLB, beyond {reach:.3f} mm"
        )
    return None


def agreement(shape: Any, data: bytes, *, budget_mm: float | None = None) -> Agreement:
    """Whether the GLB ``data`` of a part depicts ``shape``, the shape its STEP file reads back as (FR-024).
    ``budget_mm`` is how far the reference mesh may lie from the surface: ``BUDGET_FACTOR`` times the GLB's
    deflection when None."""
    import numpy as np  # noqa: PLC0415

    try:
        document, binary = glb.unpack(data)
        mesh = glb.read_face_mesh(document, binary)
    except glb.GlbError as error:
        return Agreement(UNKNOWN, f"the GLB can't be read: {error}")
    linear = mesh.deflection_mm
    if not linear > 0 or not np.isfinite(mesh.points).all() or not len(mesh.triangles):
        return Agreement(UNKNOWN, "the GLB has no triangle, no deflection or a coordinate that isn't finite")
    limit = BUDGET_FACTOR * linear if budget_mm is None else budget_mm
    reference, doubt = reference_mesh(shape, REFERENCE_FACTOR * linear, limit)
    if doubt is not None:
        return Agreement(UNKNOWN, doubt)
    if (
        len(mesh.triangles) * MAX_SAMPLES * 2 > MAX_WORK
        or len(reference.mesh.triangles) * MAX_SAMPLES > MAX_WORK
    ):
        return Agreement(UNKNOWN, "the meshes are too large to compare")
    reach = reach_mm(linear)
    return _glb_side(mesh, reference, reach) or _step_side(mesh, reference, reach) or Agreement(AGREE)
