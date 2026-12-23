# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Where a print file's body lies against its STEP shell (``fdm.print_readback``, design-v8.7 §6 FDM, C-12; M3.20a).

``print_bodies`` pairs each STEP shell with a piece of the file by volume, centre and bounds, and those figures can
agree for another shape: a Ø1 mm bore left out of a Ø20 mm cylinder is within its curved area's volume allowance,
and a plate whose two holes are turned a quarter about its centre has the same volume, centre and bounds. So each pair
is also held together in space, both ways, as ``readback.agreement`` holds a GLB to its STEP: the shell is meshed
again at half the export's deflection ``d``, on a copy, as the *reference* (``readback.reference_mesh``), which must
lie within its budget of the B-rep. Points of each are sampled, each the centre of a triangle: of the reference, the
triangles of every face, so a face the file leaves out has a point on it; of the file's piece, triangles spread over
its own. Each point must lie within ``readback.reach_mm(d)``, plus twice the files' precision at that shell
(``print_bodies.quantum``), of the other mesh. Both sets are moved by the shell's low corner first, so the distances
are taken in the shell's own frame.

A turn of a part about an axis it is symmetric about, such as a cylinder about its own, gives the same points, so it
passes: it prints the same part. A turn that moves any feature moves points off the other mesh.

The comparison is bounded: ``MAX_POINTS`` points a side and shell, and ``MAX_WORK`` point-by-triangle distances a
file over all its shells, as for the GLB. A reference beyond its budget, or a file past the work, can't be judged:
``NotCompared``, and the readback is ``unknown`` with ``readback.not_compared``, never a pass."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from benchhand_kernel import glb, print_bodies, readback

NOT_COMPARED = "readback.not_compared"
MAX_POINTS = 600
MAX_WORK = readback.MAX_WORK


class NotCompared(Exception):
    """A shell and its piece that the bounded comparison can't judge, with the sentence that says why."""


@dataclass(frozen=True)
class Reference:
    """One STEP shell meshed at half the export's deflection, in mm in the part's frame, and why it can't stand for
    the B-rep (a face it lies beyond its budget from, or one it can't mesh), or None."""

    mesh: glb.FaceMesh | None
    doubt: str | None


def _reference(shell: Any, deflection_mm: float) -> Reference:
    try:
        found, doubt = readback.reference_mesh(
            shell, readback.REFERENCE_FACTOR * deflection_mm, readback.BUDGET_FACTOR * deflection_mm
        )
    except (glb.MeshError, ValueError) as failure:  # a face without a triangle, or a shell without a face
        return Reference(None, f"the STEP's shell can't be meshed again: {failure}")
    return Reference(found, doubt)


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


def _spread(points: Any, triangles: Any, groups: Sequence[tuple[int, int]]) -> Any:
    """The centres of triangles spread evenly over each group of ``triangles``, at most ``MAX_POINTS``: each group
    has one while there are no more groups than points."""
    import numpy as np  # noqa: PLC0415

    each = max(1, MAX_POINTS // max(1, len(groups)))
    chosen = [
        start + np.unique(np.linspace(0, end - start - 1, min(end - start, each)).astype(np.int64))
        for start, end in groups
        if end > start
    ]
    centres = points[triangles[np.concatenate(chosen)]].mean(axis=1)
    if len(centres) > MAX_POINTS:
        centres = centres[np.linspace(0, len(centres) - 1, MAX_POINTS).astype(np.int64)]
    return centres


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


def _apart(pair: Pair, deflection_mm: float) -> str | None:
    reference, piece = _local(pair)
    reach = readback.reach_mm(deflection_mm) + 2 * print_bodies.quantum([pair.shell])
    away = readback.farthest(_spread(piece.points, piece.triangles, piece.groups), reference)
    if not away <= reach:  # a NaN is never within it
        return (
            f"a point of it lies {away:.3f} mm from the STEP's shell of {print_bodies.describe(pair.shell)}, "
            f"beyond {reach:.3f} mm"
        )
    away = readback.farthest(_spread(reference.points, reference.triangles, reference.groups), piece)
    if not away <= reach:
        return (
            f"a point of the STEP's shell of {print_bodies.describe(pair.shell)} lies {away:.3f} mm from it, "
            f"beyond {reach:.3f} mm"
        )
    return None


def apart(pairs: Sequence[Pair], deflection_mm: float) -> str | None:
    """None when each piece lies within reach of its shell, both ways; else a sentence naming the first pair that
    doesn't. ``NotCompared`` when a reference can't stand for its shell or the pairs are past ``MAX_WORK``, before
    anything is compared."""
    for pair in pairs:
        if pair.reference.doubt is not None or pair.reference.mesh is None:
            raise NotCompared(pair.reference.doubt or "the STEP's shell has no reference mesh")
    work = sum(_work(pair) for pair in pairs)
    if work > MAX_WORK:
        raise NotCompared(f"the comparison takes {work} distances, past the readback's {MAX_WORK}")
    for pair in pairs:
        found = _apart(pair, deflection_mm)
        if found is not None:
            return found
    return None
