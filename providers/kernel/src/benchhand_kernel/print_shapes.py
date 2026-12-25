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
a sample of the reference on it is moved onto the face, both by OCCT's ``BRepExtrema``. On such a shell the reference
is trusted no further than it was measured. Each of its faces is measured, a plane, a cylinder and a cone too, and a
distance taken to a triangle of a face counts that face's error both ways: a point passes only when the distance plus
the error is within reach, and fails only when the distance less the largest error is beyond it; between the two it
can't be judged. Every face of such a shell has a sample both ways. The reference's samples have one a face at least,
so a shell of more faces than ``MAX_POINTS`` can't be judged. The file's spread points are joined by the centres and
corners of triangles sampled at each face: each triangle of the file goes with the face of the reference triangle
whose centre is nearest its own, ``MAX_POINTS / CORNERED`` of them are spread over the faces, one a face at least, and
a face that no triangle goes with has the triangle nearest it.

The export's own mesh of the STEP misses its deflection on such a fillet too, by up to four times it. A file is that
mesh to the files' precision, so ``print_readback.vouched`` holds the mesh, unrounded, to the bare reach at the same
points: a shell where it fails, or that it can't be compared on, can't tell a correct file from a wrong one, and is
``NotCompared``, never a fail and never a pass.

A turn of a part about an axis it is symmetric about, such as a cylinder about its own, gives the same points, so it
passes: it prints the same part. A turn that moves any feature moves points off the other side.

The comparison is bounded: ``MAX_POINTS`` points a side and shell, and, on a shell measured on the B-rep, the
corners and centres of at most ``MAX_POINTS`` of the file's triangles sampled at its faces; and ``MAX_WORK``
point-by-triangle distances a file over all its shells, as for the GLB, each OCCT distance counted as ``OCCT_WORK`` of
them. A reference beyond its
budget from more faces than ``MAX_EXACT_FACES``, a distance OCCT can't measure, or a file past the work, can't be
judged: ``NotCompared``, and the readback is ``unknown`` with ``readback.not_compared``, never a pass.

What the samples don't bound. The points are samples, so a defect smaller than the spacing of the samples on a
sampled face, such as a pocket narrower than the triangles between two sampled ones, can lie between them and read as
a pass. That is the design limit of M3.20, for the GLB as for the print files. A shell measured on the B-rep keeps
every point main's comparison samples, and adds one at each face at least, both ways."""

from __future__ import annotations

import math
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
CORNERED = 4
"""The points of each sampled triangle of a file on a shell measured on the B-rep: its centre and its corners."""
OCCT_WORK = 1_000
"""The point-by-triangle distances that one OCCT distance to a B-rep face counts as toward ``MAX_WORK``: one takes
about as long as 800 of them on a fillet's torus."""


class NotCompared(Exception):
    """A shell and its piece that the bounded comparison can't judge, with the sentence that says why."""


@dataclass(frozen=True)
class Reference:
    """One STEP shell meshed at half the export's deflection, in mm in the part's frame, and why it can't stand for
    the B-rep (one it can't mesh, or the export's own mesh of it that the comparison would fail), or None. ``exact``
    holds each face the mesh lies beyond its budget from, by its group in the mesh, with the B-rep face: there
    distances are taken to the face itself. Where there is one, ``errors`` holds how far each group of the mesh lies
    from its face as measured (``readback.face_deviations``): 0 for a face in ``exact``, infinite for one that
    couldn't be measured."""

    mesh: glb.FaceMesh | None
    doubt: str | None
    exact: tuple[tuple[int, Any], ...] = ()
    errors: tuple[float, ...] = ()


def _errors(measured: Sequence[tuple[float, int, str]], groups: int, far: Sequence[int]) -> tuple[float, ...]:
    errors = [math.inf] * groups
    for away, number, _ in measured:
        if math.isfinite(away):
            errors[number] = away
    for number in far:
        errors[number] = 0.0
    return tuple(errors)


def _reference(shell: Any, deflection_mm: float) -> Reference:
    budget = readback.BUDGET_FACTOR * deflection_mm
    try:
        copy, found = readback.remeshed(shell, readback.REFERENCE_FACTOR * deflection_mm)
    except (glb.MeshError, ValueError) as failure:  # a face without a triangle, or a shell without a face
        return Reference(None, f"the STEP's shell can't be meshed again: {failure}")
    measured = readback.face_deviations(copy, found, skipped=())
    far = sorted(
        {
            number
            for away, number, kind in measured
            if kind not in readback.SKIPPED_SURFACES and not away <= budget
        }
    )
    if len(far) > MAX_EXACT_FACES:
        return Reference(
            found,
            f"the reference mesh lies beyond its {budget:.4f} mm budget from {len(far)} faces, past the "
            f"{MAX_EXACT_FACES} the readback measures on the B-rep",
        )
    if not far:
        return Reference(found, None)
    faces = sum(1 for start, end in found.groups if end > start)
    if faces > MAX_POINTS:
        return Reference(
            found,
            f"the STEP's shell has {faces} faces, past the {MAX_POINTS} points the readback samples a side, and "
            "each face of a shell measured on the B-rep needs one",
        )
    shapes = glb.sub_shapes(copy, "Face")
    return Reference(
        found,
        None,
        tuple((number, shapes[number]) for number in far),
        _errors(measured, len(found.groups), far),
    )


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


def _chosen(groups: Sequence[tuple[int, int]], most: int = MAX_POINTS) -> Any:
    """The indices of triangles spread evenly over each group, about ``most`` in all and at most ``MAX_POINTS``: each
    group has one while there are no more groups than ``MAX_POINTS``."""
    import numpy as np  # noqa: PLC0415

    each = max(1, most // max(1, len(groups)))
    chosen = np.concatenate(
        [
            start + np.unique(np.linspace(0, end - start - 1, min(end - start, each)).astype(np.int64))
            for start, end in groups
            if end > start
        ]
        or [np.zeros(0, dtype=np.int64)]
    )
    if len(chosen) > MAX_POINTS:
        chosen = chosen[np.linspace(0, len(chosen) - 1, MAX_POINTS).astype(np.int64)]
    return chosen


def _spread(points: Any, triangles: Any, groups: Sequence[tuple[int, int]]) -> Any:
    """The centres of the triangles ``_chosen`` picks."""
    return points[triangles[_chosen(groups)]].mean(axis=1)


def _owners(groups: Sequence[tuple[int, int]], count: int) -> Any:
    """The group of each of ``count`` triangles."""
    import numpy as np  # noqa: PLC0415

    owner = np.full(count, -1, dtype=np.int64)
    for number, (start, end) in enumerate(groups):
        owner[start:end] = number
    return owner


def _by_face(reference: glb.FaceMesh, piece: glb.FaceMesh) -> Any:
    """The piece's triangles sampled at each face of the reference. Each triangle of the piece goes with the face of
    the reference triangle whose centre is nearest its own, and ``_chosen`` spreads ``MAX_POINTS / CORNERED`` over
    the faces, at least one a face. A face no triangle goes with has the triangle nearest a centre of its own."""
    import numpy as np  # noqa: PLC0415
    from scipy.spatial import cKDTree  # noqa: PLC0415

    owner = _owners(reference.groups, len(reference.triangles))
    centres = reference.points[reference.triangles].mean(axis=1)
    own = piece.points[piece.triangles].mean(axis=1)
    face = owner[cKDTree(centres).query(own)[1]]
    order = np.argsort(face, kind="stable")
    counts = np.bincount(face, minlength=len(reference.groups))
    ends = np.cumsum(counts)
    groups = list(zip((ends - counts).tolist(), ends.tolist(), strict=True))
    chosen = [order[_chosen(groups, MAX_POINTS // CORNERED)]]
    empty = [
        (start, end)
        for number, (start, end) in enumerate(reference.groups)
        if end > start and not counts[number]
    ]
    if empty:
        mine = cKDTree(own)
        for start, end in empty:
            away, which = mine.query(centres[start:end])
            chosen.append(np.array([which[int(np.argmin(away))]], dtype=np.int64))
    return np.concatenate(chosen)


def _cornered(piece: glb.FaceMesh, chosen: Any) -> Any:
    """The centres and the corners of the piece's ``chosen`` triangles."""
    import numpy as np  # noqa: PLC0415

    corners = piece.points[piece.triangles[chosen]]
    return np.concatenate([corners.mean(axis=1), corners.reshape(-1, 3)])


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
    """The distance from each of ``points``, in the part's frame, to each of the B-rep ``faces``: a row a point."""
    import numpy as np  # noqa: PLC0415

    return np.array([[_extrema(point, face).Value() for face in faces] for point in points], dtype=float)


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


@dataclass(frozen=True)
class _Measured:
    """The points of one side against the other: the farthest any may lie (``upper``) and the farthest one surely
    lies (``lower``), the same where the distances are to the B-rep or to a reference that stands for all of it."""

    upper: float
    lower: float


def _work(pair: Pair) -> int:
    """The point-by-triangle distances the pair's comparison takes at most, each OCCT distance as ``OCCT_WORK``, and
    one for each triangle sorted to a face."""
    if pair.reference.mesh is None:
        return 0
    triangles = len(pair.reference.mesh.triangles)
    corners = len(pair.corners)
    if not pair.reference.exact:
        return min(MAX_POINTS, triangles) * corners + min(MAX_POINTS, corners) * triangles
    points = (1 + CORNERED) * min(MAX_POINTS, corners)
    queries = points * len(pair.reference.exact) + min(MAX_POINTS, triangles)
    return (
        min(MAX_POINTS, triangles) * corners + points * triangles + OCCT_WORK * queries + corners + triangles
    )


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


def _held(points: Any, pair: Pair, reference: glb.FaceMesh) -> tuple[Any, Any]:
    """The distance from each of ``points`` to the nearest triangle of a face the reference stands for, plus that
    face's error, and less the largest such error."""
    import numpy as np  # noqa: PLC0415

    errors = np.array(pair.reference.errors, dtype=float)
    owner = _owners(reference.groups, len(reference.triangles))
    kept = np.flatnonzero(~np.isin(owner, [number for number, _ in pair.reference.exact]))
    found, which = readback.closest(
        points, glb.FaceMesh(reference.points, reference.triangles[kept], [], 0.0)
    )
    spread = np.full(len(points), np.inf)
    near = which >= 0
    spread[near] = errors[owner[kept][which[near]]]
    worst = float(errors[np.unique(owner[kept])].max()) if len(kept) else math.inf
    return found + spread, np.where(np.isfinite(found), found - worst, found)


def _forward(pair: Pair, reference: glb.FaceMesh, piece: glb.FaceMesh, reach: float) -> _Measured:
    """The piece's sample points against the shell: the centres of triangles spread over the piece, against the
    reference's triangles. On a shell measured on the B-rep, the centres and the corners of the triangles
    ``_by_face`` samples at each face join them, so each face has a point, and each point is held against the
    reference's triangles with their error, but for a face the reference lies beyond its budget from, against the
    face itself, for each point that no other face's triangles hold within ``reach``."""
    import numpy as np  # noqa: PLC0415

    spread = _spread(piece.points, piece.triangles, piece.groups)
    if not pair.reference.exact:
        away = readback.farthest(spread, reference)
        return _Measured(away, away)
    points = np.concatenate([spread, _cornered(piece, _by_face(reference, piece))])
    upper, lower = _held(points, pair, reference)
    far = ~(upper <= reach)
    if far.any():
        faces = [face for _, face in pair.reference.exact]
        nearest = _to_faces(points[far] + np.array(pair.shell.low), faces).min(axis=1)
        upper[far] = np.minimum(upper[far], nearest)
        lower[far] = np.minimum(lower[far], nearest)
    return _Measured(float(upper.max()), float(lower.max()))


def _reverse(pair: Pair, reference: glb.FaceMesh, piece: glb.FaceMesh) -> _Measured:
    """The shell's sample points against the piece: the centres of the reference's triangles ``_chosen`` picks, one
    a face at least. On a shell measured on the B-rep, each point of a face the reference lies beyond its budget from
    is moved onto that face, and each other is held with its face's error."""
    import numpy as np  # noqa: PLC0415

    chosen = _chosen(reference.groups)
    points = reference.points[reference.triangles[chosen]].mean(axis=1)
    if not pair.reference.exact:
        away = readback.farthest(points, piece)
        return _Measured(away, away)
    group = _owners(reference.groups, len(reference.triangles))[chosen]
    low = np.array(pair.shell.low)
    for number, face in pair.reference.exact:
        for index in np.flatnonzero(group == number):
            points[index] = _onto(points[index] + low, face) - low
    errors = np.array(pair.reference.errors, dtype=float)[group]
    found = readback.nearest(points, piece)
    return _Measured(float((found + errors).max()), float((found - errors).max()))


def _apart(pair: Pair, deflection_mm: float, slack: bool) -> str | None:
    """The sentence of the first side of the pair a point of which surely lies beyond reach of the other, or None;
    ``NotCompared`` when none does but a point may, by the reference's own error."""
    reference, piece = _local(pair)
    reach = readback.reach_mm(deflection_mm) + (2 * print_bodies.quantum([pair.shell]) if slack else 0.0)
    shell = print_bodies.describe(pair.shell)
    forward = _forward(pair, reference, piece, reach)
    if not forward.lower <= reach:  # a NaN is never within it
        return f"a point of it lies {forward.lower:.3f} mm from the STEP's shell of {shell}, beyond {reach:.3f} mm"
    reverse = _reverse(pair, reference, piece)
    if not reverse.lower <= reach:
        return f"a point of the STEP's shell of {shell} lies {reverse.lower:.3f} mm from it, beyond {reach:.3f} mm"
    if not max(forward.upper, reverse.upper) <= reach:
        raise NotCompared(
            f"a point lies up to {max(forward.upper, reverse.upper):.3f} mm from the other side at the STEP's shell "
            f"of {shell}, beyond {reach:.3f} mm only by the reference mesh's own error"
        )
    return None


def within_work(pairs: Sequence[Pair]) -> None:
    """``NotCompared`` when comparing ``pairs`` takes more than ``MAX_WORK``, one allowance over all of them."""
    work = sum(_work(pair) for pair in pairs)
    if work > MAX_WORK:
        raise NotCompared(f"the comparison takes {work} distances, past the readback's {MAX_WORK}")


def apart(pairs: Sequence[Pair], deflection_mm: float, *, slack: bool = True) -> str | None:
    """None when each piece lies within reach of its shell, both ways; else a sentence naming the first pair that
    doesn't. ``NotCompared`` when a reference can't stand for its shell or the pairs are past ``MAX_WORK``, before
    anything is compared, or when OCCT can't measure a distance to a face, a point lies within reach only by the
    reference's error, or a face has no sampled point. ``slack`` adds twice the files' precision to the reach; the
    export's own mesh, unrounded, is held without it (``print_readback.vouched``)."""
    for pair in pairs:
        if pair.reference.doubt is not None or pair.reference.mesh is None:
            raise NotCompared(pair.reference.doubt or "the STEP's shell has no reference mesh")
    within_work(pairs)
    for pair in pairs:
        found = _apart(pair, deflection_mm, slack)
        if found is not None:
            return found
    return None
