# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Where a print file's body lies against its STEP shell (``fdm.print_readback``, design-v8.7 §6 FDM, C-12; M3.20a,
M3.20b).

``print_bodies`` pairs each STEP shell with a piece of the file by volume, centre and bounds, and those figures can
agree for another shape: a Ø1 mm bore left out of a Ø20 mm cylinder is within its curved area's volume allowance,
and a plate whose two holes are turned a quarter about its centre has the same volume, centre and bounds. So each pair
is also held together in space, both ways, as ``readback.agreement`` holds a GLB to its STEP: the shell is meshed
again at half the export's deflection ``d``, on a copy, as the *reference* (``readback.remeshed``). Points of each are
sampled, each the centre of a triangle: of the reference, the triangles of every face, so a face the file leaves out
has a point on it; of the file's piece, triangles spread over its own. Each point must lie within
``readback.reach_mm(d)``, plus twice the files' precision at that shell (``print_bodies.quantum``), of the other side.
Both sets are moved by the shell's low corner first, so the distances are taken in the shell's own frame.

The reference stands for the B-rep only where it lies within its budget, ``readback.BUDGET_FACTOR * d``, of a face
(``readback.face_deviations``). OCCT's mesher doesn't always hold its deflection on a small fillet's torus, whatever
deflection or angle it is given. For each face it lies beyond its budget from, up to ``MAX_EXACT_FACES``, the face
itself stands in: a point of the file that no other face's triangles hold within reach is measured to the face, and
a sample of the reference on it is moved onto the face, both by OCCT's ``BRepExtrema``.

The export's own mesh of the STEP misses its deflection on such a fillet too, by up to four times it. A file is that
mesh to the files' precision, so ``print_readback.vouched`` holds the mesh, unrounded, to the bare reach at the same
points: a shell where it fails can't tell a correct file from a wrong one, and is ``NotCompared``, never a fail.

A turn of a part about an axis it is symmetric about, such as a cylinder about its own, gives the same points, so it
passes: it prints the same part. A turn that moves any feature moves points off the other side.

The comparison is bounded: ``MAX_POINTS`` points a side and shell, and ``MAX_WORK`` point-by-triangle distances a
file over all its shells, as for the GLB. A reference beyond its budget from more faces than ``MAX_EXACT_FACES``, a
distance OCCT can't measure, or a file past the work, can't be judged: ``NotCompared``, and the readback is
``unknown`` with ``readback.not_compared``, never a pass."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from benchhand_kernel import glb, print_bodies, readback

NOT_COMPARED = "readback.not_compared"
MAX_POINTS = 600
MAX_WORK = readback.MAX_WORK
MAX_EXACT_FACES = 16
"""The most faces of one shell whose reference mesh lies beyond its budget that the readback measures on the B-rep
instead; past it the shell can't be judged."""


class NotCompared(Exception):
    """A shell and its piece that the bounded comparison can't judge, with the sentence that says why."""


@dataclass(frozen=True)
class Reference:
    """One STEP shell meshed at half the export's deflection, in mm in the part's frame, and why it can't stand for
    the B-rep (one it can't mesh, or the export's own mesh of it that the comparison would fail), or None. ``exact``
    holds each face the mesh lies beyond its budget from, by its group in the mesh, with the B-rep face: there
    distances are taken to the face itself."""

    mesh: glb.FaceMesh | None
    doubt: str | None
    exact: tuple[tuple[int, Any], ...] = ()


def _reference(shell: Any, deflection_mm: float) -> Reference:
    budget = readback.BUDGET_FACTOR * deflection_mm
    try:
        copy, found = readback.remeshed(shell, readback.REFERENCE_FACTOR * deflection_mm)
    except (glb.MeshError, ValueError) as failure:  # a face without a triangle, or a shell without a face
        return Reference(None, f"the STEP's shell can't be meshed again: {failure}")
    far = {number for away, number, _ in readback.face_deviations(copy, found) if not away <= budget}
    if len(far) > MAX_EXACT_FACES:
        return Reference(
            found,
            f"the reference mesh lies beyond its {budget:.4f} mm budget from {len(far)} faces, past the "
            f"{MAX_EXACT_FACES} the readback measures on the B-rep",
        )
    faces = glb.sub_shapes(copy, "Face")
    return Reference(found, None, tuple((number, faces[number]) for number in sorted(far)))


def references(shape: Any, deflection_mm: float) -> tuple[Reference, ...]:
    """The reference mesh of each shell of the B-rep ``shape``, in the order ``print_bodies.step_bodies`` measures
    them."""
    from OCP.TopAbs import TopAbs_SHELL  # noqa: PLC0415
    from OCP.TopExp import TopExp_Explorer  # noqa: PLC0415

    found: list[Reference] = []
    shells = TopExp_Explorer(shape, TopAbs_SHELL)
    while shells.More():
        found.append(_reference(shells.Current(), deflection_mm))
        shells.Next()
    return tuple(found)


def _chosen(groups: Sequence[tuple[int, int]]) -> Any:
    """The indices of triangles spread evenly over each group, at most ``MAX_POINTS``: each group has one while there
    are no more groups than points."""
    import numpy as np  # noqa: PLC0415

    each = max(1, MAX_POINTS // max(1, len(groups)))
    chosen = np.concatenate(
        [
            start + np.unique(np.linspace(0, end - start - 1, min(end - start, each)).astype(np.int64))
            for start, end in groups
            if end > start
        ]
    )
    if len(chosen) > MAX_POINTS:
        chosen = chosen[np.linspace(0, len(chosen) - 1, MAX_POINTS).astype(np.int64)]
    return chosen


def _spread(points: Any, triangles: Any, groups: Sequence[tuple[int, int]]) -> Any:
    """The centres of the triangles ``_chosen`` picks."""
    return points[triangles[_chosen(groups)]].mean(axis=1)


def _vertex(point: Any) -> Any:
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeVertex  # noqa: PLC0415
    from OCP.gp import gp_Pnt  # noqa: PLC0415

    return BRepBuilderAPI_MakeVertex(gp_Pnt(*[float(each) for each in point])).Vertex()


def _extrema(point: Any, face: Any) -> Any:
    """OCCT's distance from ``point`` to the B-rep ``face``; ``NotCompared`` when it finds none."""
    from OCP.BRepExtrema import BRepExtrema_DistShapeShape  # noqa: PLC0415

    found = BRepExtrema_DistShapeShape(_vertex(point), face)
    if not found.IsDone() or found.NbSolution() < 1:
        raise NotCompared("the distance to a face of the STEP's shell can't be measured")
    return found


def _to_faces(points: Any, faces: Sequence[Any]) -> Any:
    """The distance from each of ``points``, in the part's frame, to the nearest of the B-rep ``faces``."""
    import numpy as np  # noqa: PLC0415

    return np.array([min(_extrema(point, face).Value() for face in faces) for point in points], dtype=float)


def _onto(point: Any, face: Any) -> Any:
    """The point of the B-rep ``face`` nearest ``point``, both in the part's frame."""
    import numpy as np  # noqa: PLC0415

    found = _extrema(point, face).PointOnShape2(1)
    return np.array([found.X(), found.Y(), found.Z()])


@dataclass(frozen=True)
class Pair:
    """A STEP shell, its reference mesh, and the corners of the triangles of the piece of a file paired with it, an
    m by 3 by 3 array in the part's frame as modelled."""

    shell: print_bodies.Body
    reference: Reference
    corners: Any


def _work(pair: Pair) -> int:
    if pair.reference.mesh is None:
        return 0
    triangles = len(pair.reference.mesh.triangles)
    return min(MAX_POINTS, triangles) * len(pair.corners) + min(MAX_POINTS, len(pair.corners)) * triangles


def _local(pair: Pair) -> tuple[glb.FaceMesh, glb.FaceMesh]:
    """The reference and the piece as face meshes, moved by the shell's low corner."""
    import numpy as np  # noqa: PLC0415

    assert pair.reference.mesh is not None  # noqa: S101 - refused by ``apart`` first
    low = np.array(pair.shell.low)
    reference = pair.reference.mesh
    moved = glb.FaceMesh(
        reference.points - low, reference.triangles, reference.groups, reference.deflection_mm
    )
    corners = pair.corners.reshape(-1, 3) - low
    count = len(pair.corners)
    piece = glb.FaceMesh(corners, np.arange(3 * count).reshape(count, 3), [(0, count)], moved.deflection_mm)
    return moved, piece


def _forward(points: Any, pair: Pair, reference: glb.FaceMesh, reach: float) -> float:
    """The farthest of the piece's ``points`` from the shell: from the reference's triangles, but for a face the
    reference lies beyond its budget from, from the face itself, for each point that no other face's triangles
    hold within ``reach``."""
    import numpy as np  # noqa: PLC0415

    if not pair.reference.exact:
        return readback.farthest(points, reference)
    exact = {number for number, _ in pair.reference.exact}
    kept = np.concatenate(
        [np.arange(start, end) for number, (start, end) in enumerate(reference.groups) if number not in exact]
        or [np.zeros(0, dtype=np.int64)]
    )
    found = readback.nearest(points, glb.FaceMesh(reference.points, reference.triangles[kept], [], 0.0))
    far = ~(found <= reach)
    if far.any():
        faces = [face for _, face in pair.reference.exact]
        found[far] = np.minimum(found[far], _to_faces(points[far] + np.array(pair.shell.low), faces))
    return float(found.max())


def _shell_points(pair: Pair, reference: glb.FaceMesh) -> Any:
    """The shell's sample points: the centres of the reference's triangles ``_chosen`` picks, each of a face the
    reference lies beyond its budget from moved onto that face."""
    import numpy as np  # noqa: PLC0415

    chosen = _chosen(reference.groups)
    points = reference.points[reference.triangles[chosen]].mean(axis=1)
    low = np.array(pair.shell.low)
    for number, face in pair.reference.exact:
        start, end = reference.groups[number]
        for index in np.flatnonzero((chosen >= start) & (chosen < end)):
            points[index] = _onto(points[index] + low, face) - low
    return points


def _apart(pair: Pair, deflection_mm: float, slack: bool) -> str | None:
    reference, piece = _local(pair)
    reach = readback.reach_mm(deflection_mm) + (2 * print_bodies.quantum([pair.shell]) if slack else 0.0)
    away = _forward(_spread(piece.points, piece.triangles, piece.groups), pair, reference, reach)
    if not away <= reach:  # a NaN is never within it
        return (
            f"a point of it lies {away:.3f} mm from the STEP's shell of {print_bodies.describe(pair.shell)}, "
            f"beyond {reach:.3f} mm"
        )
    away = readback.farthest(_shell_points(pair, reference), piece)
    if not away <= reach:
        return (
            f"a point of the STEP's shell of {print_bodies.describe(pair.shell)} lies {away:.3f} mm from it, "
            f"beyond {reach:.3f} mm"
        )
    return None


def apart(pairs: Sequence[Pair], deflection_mm: float, *, slack: bool = True) -> str | None:
    """None when each piece lies within reach of its shell, both ways; else a sentence naming the first pair that
    doesn't. ``NotCompared`` when a reference can't stand for its shell or the pairs are past ``MAX_WORK``, before
    anything is compared, or when OCCT can't measure a distance to a face. ``slack`` adds twice the files' precision
    to the reach; the export's own mesh, unrounded, is held without it (``print_readback.vouched``)."""
    for pair in pairs:
        if pair.reference.doubt is not None or pair.reference.mesh is None:
            raise NotCompared(pair.reference.doubt or "the STEP's shell has no reference mesh")
    work = sum(_work(pair) for pair in pairs)
    if work > MAX_WORK:
        raise NotCompared(f"the comparison takes {work} distances, past the readback's {MAX_WORK}")
    for pair in pairs:
        found = _apart(pair, deflection_mm, slack)
        if found is not None:
            return found
    return None
