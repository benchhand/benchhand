# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The readback of a print plate (design-v8.8 §14 M6.6a; the readback of M3.20 over a plate).

lib3mf reads the plate's 3MF and each item's own 3MF again, and the kernel reads the plate's STEP. Each field found
wrong is one failure, named for the field and, when it is one item's, for its part:

- ``plate.read``: lib3mf can't open the plate or an item's own 3MF, a mesh doesn't read, the plate isn't in
  millimetres, or a file is past the readback's limits (``print_readback.LIMITS``);
- ``plate.items``: the plate doesn't hold one build item per item, in the items' order, each placing an object named
  for its part;
- ``plate.transform``: an item's turn, the first three rows of its transform, isn't that of its part's own 3MF;
- ``plate.triangles``: an item's object, placed by the item's transform, doesn't hold the triangles of its part's
  own 3MF placed by that same transform;
- ``plate.bed``: an item's placed mesh has a corner outside 0 to the bed's X or Y, or below Z 0, by more than
  :data:`BED_TOLERANCE_MM`;
- ``plate.placement``: an item's placed mesh doesn't have its low corner at the X and Y the request asked for it
  (``at_mm``) and its lowest point on Z 0, within :data:`BED_TOLERANCE_MM`;
- ``plate.overlap``: an item's placed footprint, the X and Y extent of its placed mesh, shares an area wider than
  :data:`BED_TOLERANCE_MM` on both axes with an earlier item's, naming the later item's part;
- ``plate.step``: the STEP doesn't read back as one shape with every item's solids, within the bed.

lib3mf reads coordinates as binary32. An item whose model or placed coordinates reach a magnitude where that spacing
is past a quarter of :data:`BED_TOLERANCE_MM` can't be held to the tolerance: its placement, bed and overlap aren't
judged, and with no failure found elsewhere the readback is ``unknown`` with ``readback.not_compared`` and a
``plate.read`` finding naming its part. A real plate never gets near it: the bed and the build volume cap a part at a
few hundred millimetres.

Without lib3mf (Linux arm64) the 3MF isn't read: the readback is ``unknown`` with ``readback.oracle_missing``, unless
the STEP failed, which is a ``fail`` whatever else is known."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from benchhand_kernel import measure, print_readback, step
from benchhand_kernel.print_readback import LIMITS, MESSAGE_CHARS, ORACLE_MISSING, TRANSFORM_TOLERANCE

__all__ = ["BED_TOLERANCE_MM", "Expected", "read_back"]

BED_TOLERANCE_MM = 0.001
"""How far a placed corner may lie past the bed: the 3MF's last written decimal and lib3mf's 32-bit floats."""
STEP_TOLERANCE_MM = 0.01
"""How far the STEP's bounds may lie past the bed: OCCT's optimal box of a B-rep is within its tolerance."""

Failure = tuple[str, str | None, str]
"""A field, the part of the item it is found on or None, and what was found."""
NOT_COMPARED = "readback.not_compared"
"""The reason of a readback that couldn't hold an item to the tolerance."""


@dataclass(frozen=True)
class Expected:
    """What the plate must hold: each item's part, own 3MF and the X and Y its placed low corner was asked at, in
    order, the solids of its parts and the bed's X and Y in millimetres."""

    items: tuple[tuple[str, bytes, tuple[float, float]], ...]
    solids: int
    bed_mm: tuple[float, float]


@dataclass(frozen=True)
class _Item:
    """An item as lib3mf reads it: the name of its object, its mesh and its transform as four rows of three."""

    name: str
    vertices: Any
    faces: Any
    transform: Any


def _read(package: bytes, oracles: tuple[Any, Any, Any]) -> tuple[Any, list[_Item]]:
    """The model's unit and each build item of ``package``. ``print_readback.Unreadable`` or lib3mf's exception when
    it doesn't read."""
    _, wrapper, _ = oracles
    print_readback.package_size(package, LIMITS)
    model = wrapper.CreateModel()
    model.QueryReader("3mf").ReadFromBuffer(package)
    items = []
    for item in print_readback.build_items(model, LIMITS):
        vertices, faces = print_readback.mesh_of(model, item, LIMITS)
        name = model.GetMeshObjectByID(item.GetObjectResourceID()).GetName()
        items.append(_Item(name, vertices, faces, print_readback.transform_of(item)))
    return model.GetUnit(), items


def _placed(item: _Item, transform: Any) -> Any:
    return item.vertices @ transform[:3] + transform[3]


def _imprecise(pn: str, item: _Item, own: _Item | None) -> Failure | None:
    """A ``plate.read`` finding when lib3mf's binary32 coordinates of the item can't be held to
    :data:`BED_TOLERANCE_MM`: its model's, its own 3MF's or its placed mesh's, or its shift, reach a magnitude where
    the spacing of binary32 is past a quarter of the tolerance."""
    import numpy  # noqa: PLC0415

    meshes = [item.vertices, _placed(item, item.transform), item.transform[3]]
    if own is not None:
        meshes.append(own.vertices)
    reach = max(float(numpy.abs(each).max(initial=0.0)) for each in meshes)
    spacing = float(numpy.spacing(numpy.float32(reach)))
    if spacing <= BED_TOLERANCE_MM / 4:  # a NaN or an infinity is no reach to trust either
        return None
    message = (
        f"{pn}'s item reaches {reach:g} mm, where lib3mf's 32-bit coordinates are {spacing:g} mm apart: "
        f"its placement can't be held to {BED_TOLERANCE_MM:g} mm"
    )
    return ("plate.read", pn, message)


def _against_own(pn: str, item: _Item, own: _Item) -> list[Failure]:
    """The item held against the one build item of its part's own 3MF: its turn, and its triangles under its own
    transform."""
    import numpy  # noqa: PLC0415

    found: list[Failure] = []
    if not bool((numpy.abs(item.transform[:3] - own.transform[:3]) <= TRANSFORM_TOLERANCE).all()):
        found.append(("plate.transform", pn, f"{pn}'s item isn't turned as its own 3MF turns it"))
    same = (
        item.faces.shape == own.faces.shape
        and item.vertices.shape == own.vertices.shape
        and bool((item.faces == own.faces).all())
        and bool((numpy.abs(_placed(item, item.transform) - _placed(own, item.transform)) <= 1e-9).all())
    )
    if not same:
        found.append(("plate.triangles", pn, f"{pn}'s item doesn't hold the triangles of its own 3MF"))
    return found


def _off_bed(pn: str, item: _Item, bed: tuple[float, float]) -> Failure | None:
    """``plate.bed`` when the item's placed mesh leaves the bed."""
    corners = _placed(item, item.transform)
    low, high = corners.min(axis=0), corners.max(axis=0)
    limits = (("X", 0, bed[0]), ("Y", 1, bed[1]))
    for axis, index, size in limits:
        if low[index] < -BED_TOLERANCE_MM or high[index] > size + BED_TOLERANCE_MM:
            message = f"{pn}'s item spans {axis} {low[index]:.3f} to {high[index]:.3f} mm, off the bed's 0 to {size:g}"
            return ("plate.bed", pn, message)
    if low[2] < -BED_TOLERANCE_MM:
        return ("plate.bed", pn, f"{pn}'s item reaches Z {low[2]:.3f} mm, below the bed")
    return None


def _misplaced(pn: str, item: _Item, at_mm: tuple[float, float]) -> Failure | None:
    """``plate.placement`` when the item's placed low corner isn't at ``at_mm`` on the plane Z 0."""
    low = _placed(item, item.transform).min(axis=0)
    wanted = (at_mm[0], at_mm[1], 0.0)
    if all(abs(float(low[axis]) - wanted[axis]) <= BED_TOLERANCE_MM for axis in range(3)):
        return None
    found = ", ".join(f"{float(each):.3f}" for each in low)
    message = f"{pn}'s item has its low corner at ({found}) mm, not at ({at_mm[0]:g}, {at_mm[1]:g}, 0)"
    return ("plate.placement", pn, message)


def _footprint(item: _Item) -> tuple[tuple[float, float], tuple[float, float]]:
    """The X and Y extent of the item's placed mesh: its low and high corners."""
    corners = _placed(item, item.transform)
    low, high = corners.min(axis=0), corners.max(axis=0)
    return (float(low[0]), float(low[1])), (float(high[0]), float(high[1]))


def _overlaps(items: Sequence[tuple[str, _Item]]) -> list[Failure]:
    """``plate.overlap`` for each item whose footprint shares an area with an earlier item's, past
    :data:`BED_TOLERANCE_MM` on both axes."""
    found: list[Failure] = []
    footprints = [(pn, _footprint(item)) for pn, item in items]
    for index, (pn, (low, high)) in enumerate(footprints):
        for other, (other_low, other_high) in footprints[:index]:
            shared = all(
                min(high[axis], other_high[axis]) - max(low[axis], other_low[axis]) > BED_TOLERANCE_MM
                for axis in (0, 1)
            )
            if shared:
                found.append(("plate.overlap", pn, f"{pn}'s item overlaps {other}'s on the bed"))
    return found


def _own(pn: str, data: bytes, oracles: tuple[Any, Any, Any]) -> _Item | Failure:
    try:
        _, items = _read(data, oracles)
    except (print_readback.Unreadable, oracles[0].ELib3MFException) as failure:
        return ("plate.read", pn, f"lib3mf can't read {pn}'s own 3MF: {failure}")
    if len(items) != 1:
        return ("plate.read", pn, f"{pn}'s own 3MF has {len(items)} build items, not one")
    return items[0]


def _item_failures(
    asked: tuple[str, bytes, tuple[float, float]], item: _Item, expected: Expected, oracles: Any
) -> tuple[list[Failure], Failure | None]:
    """The failures of one item, and the finding that its coordinates are too large to judge, if they are."""
    pn, own, at_mm = asked
    if item.name != pn:
        return [("plate.items", pn, f"the build item of {pn} places the object {item.name!r}")], None
    found = _own(pn, own, oracles)
    if isinstance(found, tuple):
        return [found], None
    unjudged = _imprecise(pn, item, found)
    if unjudged is not None:
        return _against_own(pn, item, found), unjudged
    wrong = [_misplaced(pn, item, at_mm), _off_bed(pn, item, expected.bed_mm)]
    return [*_against_own(pn, item, found), *(each for each in wrong if each is not None)], None


def _plate_failures(
    package: bytes, expected: Expected, oracles: tuple[Any, Any, Any]
) -> tuple[list[Failure], list[Failure]]:
    """The failures lib3mf finds in the plate's 3MF, and the findings of the items it can't judge."""
    lib3mf = oracles[0]
    try:
        unit, items = _read(package, oracles)
    except (print_readback.Unreadable, lib3mf.ELib3MFException) as failure:
        return [("plate.read", None, f"lib3mf can't read the plate's 3MF: {failure}")], []
    if unit != lib3mf.ModelUnit.MilliMeter:
        return [("plate.read", None, f"the plate's unit is {unit.name}, not the millimetre")], []
    if len(items) != len(expected.items):
        return [
            ("plate.items", None, f"the plate has {len(items)} build items, not {len(expected.items)}")
        ], []
    found: list[Failure] = []
    unjudged: list[Failure] = []
    judged = []
    for item, asked in zip(items, expected.items, strict=True):
        failures, imprecise = _item_failures(asked, item, expected, oracles)
        found += failures
        if imprecise is not None:
            unjudged.append(imprecise)
        elif item.name == asked[0]:
            judged.append((asked[0], item))
    return [*found, *_overlaps(judged)], unjudged


def _step_failures(path: Path, expected: Expected) -> list[Failure]:
    """The failures of the plate's STEP read back: one shape, every item's solids, within the bed."""
    try:
        (_, shape), *rest = step.read_shapes(path)
    except step.StepError as failure:
        return [("plate.step", None, f"the plate's STEP doesn't read back: {failure}")]
    if rest:
        return [("plate.step", None, f"the plate's STEP holds {len(rest) + 1} shapes, not one")]
    solids = measure.count_solids(shape)
    if solids != expected.solids:
        return [("plate.step", None, f"the plate's STEP holds {solids} solids, its items {expected.solids}")]
    low, high = measure.bounds_of(shape)
    width, depth = expected.bed_mm
    inside = (
        min(low[0], low[1], low[2]) >= -STEP_TOLERANCE_MM
        and high[0] <= width + STEP_TOLERANCE_MM
        and high[1] <= depth + STEP_TOLERANCE_MM
    )
    if not inside:
        return [("plate.step", None, f"the plate's STEP spans {low} to {high} mm, off the bed")]
    return []


def _row(found: Sequence[Failure], reason: str | None, unjudged: Sequence[Failure] = ()) -> dict[str, Any]:
    """``fail`` with ``found``, else ``unknown`` with ``reason``, else ``unknown`` with the findings of the items
    ``unjudged``, else ``pass``."""

    def rows(each: Sequence[Failure]) -> list[dict[str, Any]]:
        return [
            {"field": field, **({"pn": pn} if pn is not None else {}), "message": message[:MESSAGE_CHARS]}
            for field, pn, message in each
        ]

    if found:
        return {"status": "fail", "failures": rows(found)}
    if reason is not None:
        return {"status": "unknown", "failures": [], "reason": reason}
    if unjudged:
        return {"status": "unknown", "failures": rows(unjudged), "reason": NOT_COMPARED}
    return {"status": "pass", "failures": []}


def read_back(package: bytes, step_path: Path, expected: Expected) -> dict[str, Any]:
    """The plate's readback row: lib3mf over its 3MF and its items' own 3MFs, where it is installed, and the
    kernel over its STEP."""
    found = _step_failures(step_path, expected)
    if not print_readback.oracle_available():
        return _row(found, ORACLE_MISSING)
    try:
        oracles = print_readback.oracles()
    except (ImportError, OSError, AttributeError):
        return _row(found, ORACLE_MISSING)
    failures, unjudged = _plate_failures(package, expected, oracles)
    return _row([*failures, *found], None, unjudged)
