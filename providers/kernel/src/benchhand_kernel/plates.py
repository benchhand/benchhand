# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Print plates of ``kernel/export`` (design-v8.8 §14 M6.6a; provider/protocol 2.29.0).

The host lays the plate out: each item is a part, its own published 3MF (``print``) and the X and Y on the bed where
the low corner of the part's turned bounding box goes (``at_mm``). The provider writes from that, and nothing else:

- **the 3MF** (``threemf.dumps_plate``): one object per item, the one object of the part's own 3MF as modelled, named
  for the part, and one build item each, in the items' order. The item's transform is the part's rotation, from the
  request's ``parts``, at the six decimals the export writes it, then the shift that sets the turned mesh's low
  corner at ``at_mm`` and its lowest point on the plane Z 0, also at six decimals;
- **the STEP** (``step.write_step``): one product named for the plate, a compound of each part's shape from its
  verified STEP, turned by that rotation and moved by that shift.

Both follow their inputs alone, so two builds of one layout give the same bytes. Each plate is then read back
(:mod:`benchhand_kernel.plate_readback`). An item whose own 3MF doesn't read as one object with one build item, or a
part with no shape, refuses the request with ``kernel.export_failed``."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from benchhand_contracts.models.provider.protocol_schema import KernelExportPlate, KernelPlateItem

from benchhand_kernel import measure, plate_readback, rotation, step, threemf
from benchhand_kernel.inspection import Parts, Refusal, Work, read_verified

__all__ = ["MEDIA_TYPES", "Plate", "PlateFile", "make_plates", "role_of"]

EXPORT_FAILED = "kernel.export_failed"
MEDIA_TYPES = {"3mf": "model/3mf", "step": "model/step"}


def role_of(fmt: str) -> str:
    """The role a plate file is listed under: ``plate-3mf`` or ``plate-step``."""
    return f"plate-{fmt}"


@dataclass(frozen=True)
class PlateFile:
    """One file of a plate: its format, destination and bytes."""

    format: str
    path: str
    data: bytes


@dataclass(frozen=True)
class Plate:
    """A plate as written: its name, both files and its readback row."""

    name: str
    files: tuple[PlateFile, ...]
    readback: dict[str, Any]


@dataclass(frozen=True)
class _Placed:
    """One item placed: its part, its own 3MF's bytes, its object as the plate writes it, and the matrix and shift
    its shape is moved by."""

    pn: str
    print: bytes
    object: threemf.PlateObject
    turn: rotation.Matrix
    shift: tuple[float, float, float]


def _own_mesh(pn: str, data: bytes) -> tuple[list[threemf.Vertex], list[threemf.Triangle]]:
    """The one object of a part's own 3MF, as modelled. ``Refusal`` for one that doesn't read as one object with
    one build item."""
    try:
        model = threemf.read(data)
    except threemf.ThreeMFError as failure:
        raise Refusal(EXPORT_FAILED, f"the 3MF of {pn} doesn't read: {failure}") from None
    if len(model.objects) != 1 or len(model.build) != 1:
        raise Refusal(EXPORT_FAILED, f"the 3MF of {pn} isn't one object with one build item")
    (found,) = model.objects
    return found.vertices, found.triangles


def _rounded(value: float) -> float:
    return round(value, rotation.DECIMALS) + 0.0


def _placed(item: KernelPlateItem, turn: rotation.Matrix, root: Path) -> _Placed:
    """The item's object and transform: the mesh of its own 3MF, turned by ``turn``, with its low corner at the
    item's ``at_mm`` and its lowest point on the bed."""
    data = read_verified(item.print, f"the 3MF of {item.pn}", root)
    vertices, triangles = _own_mesh(item.pn, data)
    turned = rotation.turn(vertices, turn)
    low = [min(each[axis] for each in turned) for axis in range(3)]
    at_x, at_y = (each.root for each in item.at_mm)
    shift = (_rounded(at_x - low[0]), _rounded(at_y - low[1]), _rounded(-low[2]))
    numbers = [turn[row][column] for column in range(3) for row in range(3)] + list(shift)
    return _Placed(item.pn, data, threemf.PlateObject(item.pn, vertices, triangles, numbers), turn, shift)


def _moved(shape: Any, turn: rotation.Matrix, shift: Sequence[float]) -> Any:
    """A copy of ``shape`` turned by ``turn`` about the origin, then moved by ``shift``."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform  # noqa: PLC0415
    from OCP.gp import gp_Trsf  # noqa: PLC0415

    moved = gp_Trsf()
    (a, b, c), (d, e, f), (g, h, i) = turn
    moved.SetValues(a, b, c, shift[0], d, e, f, shift[1], g, h, i, shift[2])
    return BRepBuilderAPI_Transform(getattr(shape, "wrapped", shape), moved, True).Shape()


def _compound(shapes: Sequence[Any]) -> Any:
    from OCP.BRep import BRep_Builder  # noqa: PLC0415
    from OCP.TopoDS import TopoDS_Compound  # noqa: PLC0415

    compound = TopoDS_Compound()
    builder = BRep_Builder()
    builder.MakeCompound(compound)
    for each in shapes:
        builder.Add(compound, each)
    return compound


def _step_bytes(name: str, shapes: Sequence[Any], work: Work) -> bytes:
    path = work.folder / f"{name}.step"
    try:
        step.write_step(_compound(shapes), name, path)
    except step.StepError as failure:
        raise Refusal(EXPORT_FAILED, f"the STEP of plate {name} can't be written: {failure}") from None
    return path.read_bytes()


def _plate(
    plate: KernelExportPlate, geometry: Parts, turns: Mapping[str, rotation.Matrix], work: Work
) -> Plate:
    placed = [_placed(item, turns[item.pn], work.root) for item in plate.items]
    try:
        package = threemf.dumps_plate([each.object for each in placed], material=plate.material)
    except threemf.ThreeMFError as failure:
        raise Refusal(EXPORT_FAILED, f"the 3MF of plate {plate.name} can't be written: {failure}") from None
    shapes = [_moved(geometry.shape(each.pn), each.turn, each.shift) for each in placed]
    stepped = _step_bytes(plate.name, shapes, work)
    paths = {each.format.value: each.path for each in plate.outputs}
    bed = (plate.bed_mm[0].root, plate.bed_mm[1].root)
    expected = plate_readback.Expected(
        tuple(
            (each.pn, each.print, (item.at_mm[0].root, item.at_mm[1].root))
            for each, item in zip(placed, plate.items, strict=True)
        ),
        sum(measure.count_solids(each) for each in shapes),
        bed,
    )
    found = plate_readback.read_back(package, work.folder / f"{plate.name}.step", expected)
    files = (PlateFile("3mf", paths["3mf"], package), PlateFile("step", paths["step"], stepped))
    return Plate(plate.name, files, found)


def make_plates(
    plates: Sequence[KernelExportPlate], geometry: Parts, turns: Mapping[str, rotation.Matrix], work: Work
) -> list[Plate]:
    """Each plate of the request, written in ``work`` from its items' own 3MFs and its parts' shapes in
    ``geometry``, each turned by its part's matrix in ``turns``, and read back."""
    return [_plate(each, geometry, turns, work) for each in plates]
