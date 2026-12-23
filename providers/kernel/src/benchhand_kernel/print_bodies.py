# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The bodies of a print file held against the STEP's shells (``fdm.print_readback``, design-v8.7 §6 FDM, C-12;
M3.20a).

Two print files that agree with each other can both be wrong, so each one is also held against the part's STEP: the
geometry the request named, not the files. ``step_bodies`` measures each shell of the STEP's B-rep with OCCT: its
signed volume (an inner shell's is negative), its centre of mass, its bounding box, its area and the area of its faces
other than planes. ``mesh_bodies`` splits a mesh into its connected pieces, each one shell, and measures them alike.
``mismatch`` pairs each STEP shell with one piece of the same volume, centre and bounds, and names the first shell
that has none, or the piece left over.

How far a piece may be from its shell [E]. A mesh lies on its B-rep's planes and within the deflection ``d`` of its
other faces, so the volume between the two is at most the curved area times ``d``: ``deviation``. A piece's volume
may differ from its shell's by the larger of ``VOLUME_SHARE`` of the shell's and that deviation (the 0.1 % of
design-v8.7, which a curved part's mesh can miss: a 10 mm cylinder's holds 0.114 % less). Its centre may move by the
deviation times the shell's diagonal over its volume, and a side of its bounds by ``d`` when the shell has a curved
face. Every bound also takes ``BOUNDS_TOLERANCE_MM`` and the files' precision, ``quantum``: six decimals, and the
32-bit floats of the STL and of lib3mf. A plane meshes exactly, so a box's mesh must hold its volume to
``VOLUME_SHARE`` and its centre and bounds to about 0.001 mm, and a filled hole, a missing or extra solid, a part
shrunk by 1 %, a part in another unit, or one mirrored or turned before it was placed fails."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from benchhand_kernel import glb

Vertex = tuple[float, float, float]

VOLUME_SHARE = 0.001
BOUNDS_TOLERANCE_MM = 0.001
QUANTUM_FLOOR_MM = 2e-6
"""Two roundings to six decimals: the export's corners and the 3MF's numbers."""
FLOAT32_SHARE = 2.0**-23
"""One unit in the last place of a 32-bit float, as a share of its value: the STL's and lib3mf's corners."""


@dataclass(frozen=True)
class Body:
    """One shell of the STEP, or one connected piece of a mesh: its signed volume, centre of mass and bounding box,
    and, for a STEP shell, its area and the area of its faces other than planes."""

    volume_mm3: float
    centre: Vertex
    low: Vertex
    high: Vertex
    area_mm2: float = 0.0
    curved_area_mm2: float = 0.0


def _vertex(point: Any) -> Vertex:
    return (point.X(), point.Y(), point.Z())


def _areas(shell: Any) -> tuple[float, float]:
    """The area of ``shell`` and that of its faces other than planes."""
    from OCP.BRepAdaptor import BRepAdaptor_Surface  # noqa: PLC0415
    from OCP.BRepGProp import BRepGProp  # noqa: PLC0415
    from OCP.GeomAbs import GeomAbs_Plane  # noqa: PLC0415
    from OCP.GProp import GProp_GProps  # noqa: PLC0415

    total = curved = 0.0
    for face in glb.sub_shapes(shell, "Face"):
        props = GProp_GProps()
        BRepGProp.SurfaceProperties_s(face, props)
        total += props.Mass()
        if BRepAdaptor_Surface(face).GetType() != GeomAbs_Plane:
            curved += props.Mass()
    return total, curved


def _step_body(shell: Any) -> Body:
    from OCP.Bnd import Bnd_Box  # noqa: PLC0415
    from OCP.BRepBndLib import BRepBndLib  # noqa: PLC0415
    from OCP.BRepGProp import BRepGProp  # noqa: PLC0415
    from OCP.GProp import GProp_GProps  # noqa: PLC0415

    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(shell, props)
    box = Bnd_Box()
    BRepBndLib.AddOptimal_s(
        shell, box, False, False
    )  # from the surfaces, not the mesh the files were made from
    area, curved = _areas(shell)
    return Body(
        props.Mass(),
        _vertex(props.CentreOfMass()),
        _vertex(box.CornerMin()),
        _vertex(box.CornerMax()),
        area,
        curved,
    )


def step_bodies(shape: Any) -> tuple[Body, ...]:
    """Each shell of the B-rep ``shape``, in the order OCCT finds them."""
    from OCP.TopAbs import TopAbs_SHELL  # noqa: PLC0415
    from OCP.TopExp import TopExp_Explorer  # noqa: PLC0415

    found: list[Body] = []
    shells = TopExp_Explorer(shape, TopAbs_SHELL)
    while shells.More():
        found.append(_step_body(shells.Current()))
        shells.Next()
    return tuple(found)


def _pieces(vertices: Any, faces: Any) -> tuple[int, Any]:
    """The number of connected pieces of the mesh and each face's piece: faces that share a corner are one piece."""
    import numpy  # noqa: PLC0415
    import trimesh  # noqa: PLC0415 - one of the readback's oracles

    edges = numpy.column_stack([faces.ravel(), faces[:, [1, 2, 0]].ravel()])
    labels = trimesh.graph.connected_component_labels(edges, node_count=len(vertices))
    used, piece = numpy.unique(labels[faces[:, 0]], return_inverse=True)
    return len(used), piece


def mesh_bodies(vertices: Any, faces: Any) -> list[Body]:
    """Each connected piece of the mesh (``vertices`` an n by 3 array of floats, ``faces`` an m by 3 array of
    indices): its signed volume, centre of mass and bounds. The integrals are taken from each piece's low corner, so
    a part far from the origin loses no precision."""
    import numpy  # noqa: PLC0415

    count, piece = _pieces(vertices, faces)
    corners = vertices[faces]
    low = numpy.full((count, 3), numpy.inf)
    high = numpy.full((count, 3), -numpy.inf)
    for column in range(3):
        numpy.minimum.at(low, piece, corners[:, column])
        numpy.maximum.at(high, piece, corners[:, column])
    near = corners - low[piece][:, None, :]
    six = numpy.einsum("ij,ij->i", near[:, 0], numpy.cross(near[:, 1], near[:, 2]))
    volume = numpy.bincount(piece, six, count) / 6
    moment = numpy.stack(
        [numpy.bincount(piece, six * near[:, :, k].sum(axis=1), count) for k in range(3)], axis=1
    )
    with numpy.errstate(divide="ignore", invalid="ignore"):
        centre = low + moment / 24 / volume[:, None]
    return [
        Body(float(volume[i]), _triple(centre[i]), _triple(low[i]), _triple(high[i])) for i in range(count)
    ]


def _triple(values: Any) -> Vertex:
    return (float(values[0]), float(values[1]), float(values[2]))


def quantum(bodies: Sequence[Body]) -> float:
    """How far a corner of either file may lie from where the export meant it, from rounding alone."""
    reach = max((abs(value) for body in bodies for value in (*body.low, *body.high)), default=0.0)
    return QUANTUM_FLOOR_MM + math.sqrt(3) * reach * FLOAT32_SHARE


def deviation(body: Body, deflection_mm: float, precision_mm: float) -> float:
    """The most volume between a shell and its mesh: its curved area times the deflection, and its area times the
    files' precision."""
    return body.curved_area_mm2 * deflection_mm + body.area_mm2 * precision_mm


def volume_tolerance(body: Body, deflection_mm: float, precision_mm: float) -> float:
    """How far a mesh's volume may be from the shell's: ``VOLUME_SHARE`` of it or the curved deviation, the larger,
    and the precision's share."""
    return max(VOLUME_SHARE * abs(body.volume_mm3), body.curved_area_mm2 * deflection_mm) + (
        body.area_mm2 * precision_mm
    )


@dataclass(frozen=True)
class _Reach:
    volume: float
    centre: float
    bounds: float


def _reach(body: Body, deflection_mm: float, precision_mm: float) -> _Reach:
    off = deviation(body, deflection_mm, precision_mm)
    held = abs(body.volume_mm3) - off
    diagonal = math.dist(body.low, body.high)
    # The centre moves by at most the volume between the two times the shell's reach, over what is left; a shell no
    # larger than its deviation has no centre to hold, and its bounds and volume still must fit.
    centre = off * diagonal / held if held > 0 else math.inf
    edge = (deflection_mm if body.curved_area_mm2 > 0 else 0.0) + BOUNDS_TOLERANCE_MM + precision_mm
    return _Reach(
        volume_tolerance(body, deflection_mm, precision_mm), centre + BOUNDS_TOLERANCE_MM + precision_mm, edge
    )


def _within(left: Sequence[float], right: Sequence[float], reach: float) -> bool:
    return all(abs(a - b) <= reach for a, b in zip(left, right, strict=True))  # a NaN is never within it


def _fits(shell: Body, piece: Body, reach: _Reach) -> bool:
    return (
        abs(piece.volume_mm3 - shell.volume_mm3) <= reach.volume
        and _within(piece.centre, shell.centre, reach.centre)
        and _within(piece.low, shell.low, reach.bounds)
        and _within(piece.high, shell.high, reach.bounds)
    )


def _describe(body: Body) -> str:
    centre = ", ".join(f"{value:.6g}" for value in body.centre)
    return f"{body.volume_mm3:.6g} mm3 at ({centre})"


def _count(number: int, one: str, more: str) -> str:
    return f"{number} {one if number == 1 else more}"


def mismatch(shells: Sequence[Body], pieces: Sequence[Body], deflection_mm: float) -> str | None:
    """None when each STEP shell has its own piece of the mesh within reach, and no piece is left over; else a
    sentence naming the first shell without one, or the count that differs. The largest shells choose first, each
    the nearest piece that fits."""
    if len(pieces) != len(shells):
        return f"it holds {_count(len(pieces), 'body', 'bodies')} and the STEP {_count(len(shells), 'shell', 'shells')}"
    precision = quantum(shells)
    left = list(pieces)
    for shell in sorted(shells, key=lambda each: -abs(each.volume_mm3)):
        reach = _reach(shell, deflection_mm, precision)
        fitting = [each for each in left if _fits(shell, each, reach)]
        if not fitting:
            return f"no body of it matches the STEP's shell of {_describe(shell)}"
        left.remove(min(fitting, key=lambda each: math.dist(each.centre, shell.centre)))
    return None
