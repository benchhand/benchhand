# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``fdm.print_readback``: a part's print files read back by libraries other than their writer (design-v8.7 §6 FDM,
§13 Libraries; C-12; M3.20a).

The export writes the 3MF with ``benchhand_kernel.threemf`` and the STL with ``export.stl_bytes``. ``read_back``
opens both again: lib3mf reads the 3MF, trimesh the STL. Each field found wrong is one failure, named for the field:

- ``3mf.read``: lib3mf can't open the package, or its build item isn't a mesh;
- ``3mf.unit``: the model's unit isn't the millimetre;
- ``3mf.build_items``: the model has other than one build item (the first is read on);
- ``3mf.transform``: the build item's transform isn't the part's rotation, within ``TRANSFORM_TOLERANCE`` an entry;
- ``3mf.volume``: the mesh's volume is farther from the STEP's than ``Expected.volume_tolerance_mm3``;
- ``stl.read``: trimesh can't read the STL, it holds no triangle, or a corner isn't a finite number (and
  ``3mf.read`` likewise for the 3MF);
- ``stl.closed``, ``stl.winding``, ``stl.degenerate``: the STL is open, wound inconsistently, or has a face of no area;
- ``stl.volume``: the STL's signed volume isn't positive, so its faces are wound inward;
- ``stl.bounds``: a side of its bounding box is more than ``BOUNDS_TOLERANCE_MM`` from the 3MF mesh's, turned by
  the part's rotation;
- ``stl.triangles``: the STL and that turned 3MF mesh don't hold the same triangles (spec 016 FR-033).

The STL is held against the 3MF mesh turned by the rotation the request names, not by the transform the 3MF
carries, so a wrong transform fails ``3mf.transform`` alone and a wrongly turned STL fails on its own fields.

The volume tolerance [E]: design-v8.7 gives 0.1 % of the STEP's volume, but a mesh lies up to its deflection from
the surface, so its volume can differ from the B-rep's by up to the surface area times the deflection: a 10 mm
cylinder's mesh holds 0.114 % less. The tolerance is the larger of the two, which still fails a mesh of another
part, another unit or a missing shell.

When lib3mf or trimesh isn't installed, as lib3mf isn't on Linux arm64, the readback is ``unknown`` with
``readback.oracle_missing`` and no failure: never a pass."""

from __future__ import annotations

import functools
import io
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from benchhand_kernel import mesh
from benchhand_kernel.rotation import Matrix

ORACLE_MISSING = "readback.oracle_missing"
TRANSFORM_TOLERANCE = 1e-6
"""How far an entry of the 3MF's transform may be from the rotation's: past the six decimals it is written with."""
BOUNDS_TOLERANCE_MM = 0.001
VOLUME_SHARE = 0.001
MESSAGE_CHARS = 500

Failure = tuple[str, str]


@dataclass(frozen=True)
class Expected:
    """What the part's files must hold: its ``rotation``, the STEP's ``volume_mm3``, and how far the 3MF mesh's
    volume may be from it."""

    rotation: Matrix
    volume_mm3: float
    volume_tolerance_mm3: float


def volume_tolerance(volume_mm3: float, area_mm2: float, deflection_mm: float) -> float:
    """The larger of ``VOLUME_SHARE`` of the volume and the area times the mesh's deflection."""
    return max(VOLUME_SHARE * abs(volume_mm3), area_mm2 * deflection_mm)


@functools.cache
def _wrapper() -> Any:
    import lib3mf  # noqa: PLC0415 - optional: Linux arm64 has no wheel

    return lib3mf.get_wrapper()


def _oracles() -> tuple[Any, Any, Any]:
    """lib3mf's module and wrapper, and trimesh; ``ImportError`` or ``OSError`` when one isn't installed."""
    import lib3mf  # noqa: PLC0415
    import trimesh  # noqa: PLC0415

    return lib3mf, _wrapper(), trimesh


def _build_items(model: Any) -> list[Any]:
    found = model.GetBuildItems()
    items = []
    while found.MoveNext():
        items.append(found.GetCurrent())
    return items


def _transform(item: Any) -> list[list[float]]:
    """The build item's transform as four rows of three, the identity when it has none."""
    if not item.HasObjectTransform():
        return [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0], [0.0, 0.0, 0.0]]
    fields = item.GetObjectTransform().Fields
    return [[float(fields[row][column]) for column in range(3)] for row in range(4)]


def _transform_failure(item: Any, expected: Matrix) -> Failure | None:
    """The 3MF multiplies a row vector by its transform, so its rows are the rotation's columns."""
    written = _transform(item)
    wanted = [[expected[column][row] for column in range(3)] for row in range(3)] + [[0.0, 0.0, 0.0]]
    pairs = (pair for got, want in zip(written, wanted, strict=True) for pair in zip(got, want, strict=True))
    if all(abs(a - b) <= TRANSFORM_TOLERANCE for a, b in pairs):  # a NaN entry is never within it
        return None
    return ("3mf.transform", f"the build item's transform {written} isn't the part's rotation {wanted}")


def _signed_volume(vertices: Any, faces: Any) -> float:
    import numpy  # noqa: PLC0415

    corners = vertices[faces]
    return float(numpy.einsum("ij,ij->i", corners[:, 0], numpy.cross(corners[:, 1], corners[:, 2])).sum() / 6)


def _mesh_of(model: Any, item: Any) -> tuple[Any, Any]:
    import numpy  # noqa: PLC0415

    found = model.GetMeshObjectByID(item.GetObjectResourceID())
    vertices = numpy.array([list(each.Coordinates) for each in found.GetVertices()], dtype=float)
    faces = numpy.array([list(each.Indices) for each in found.GetTriangleIndices()], dtype=int)
    if vertices.ndim != 2 or faces.ndim != 2 or len(faces) == 0:
        raise ValueError("the build item's mesh has no triangle")
    if not numpy.isfinite(vertices).all():
        raise ValueError("the build item's mesh has a corner that isn't a finite number")
    return vertices, faces


def _model_checks(model: Any, lib3mf: Any) -> tuple[list[Failure], Any | None]:
    """The unit and build item failures, and the one build item read on, None when there is none."""
    failures: list[Failure] = []
    unit = model.GetUnit()
    if unit != lib3mf.ModelUnit.MilliMeter:
        failures.append(("3mf.unit", f"the 3MF's unit is {unit.name}, not the millimetre"))
    items = _build_items(model)
    if len(items) != 1:
        failures.append(("3mf.build_items", f"the 3MF has {len(items)} build items, not one"))
    return failures, items[0] if items else None


def _read_3mf(package: bytes, expected: Expected, oracles: tuple[Any, Any, Any]) -> tuple[list[Failure], Any]:
    """The 3MF's failures, and its mesh turned by the part's rotation, or None when it can't be read."""
    lib3mf, wrapper, _ = oracles
    model = wrapper.CreateModel()
    try:
        model.QueryReader("3mf").ReadFromBuffer(package)
        failures, item = _model_checks(model, lib3mf)
        if item is None:
            return failures, None
        vertices, faces = _mesh_of(model, item)
    except (lib3mf.ELib3MFException, ValueError) as failure:
        return [("3mf.read", f"lib3mf can't read the 3MF's mesh: {failure}")], None
    wrong = _transform_failure(item, expected.rotation)
    failures += [wrong] if wrong is not None else []
    volume = _signed_volume(vertices, faces)
    if not abs(volume - expected.volume_mm3) <= expected.volume_tolerance_mm3:  # NaN is never within it
        failures.append(
            (
                "3mf.volume",
                f"the 3MF's volume is {volume:.6g} mm3 and the STEP's {expected.volume_mm3:.6g} mm3",
            )
        )
    turned = vertices @ [[row[column] for row in expected.rotation] for column in range(3)]
    return failures, (turned, faces)


def _load_stl(stl: bytes, trimesh: Any) -> Any | None:
    try:
        found = trimesh.load(io.BytesIO(stl), file_type="stl", process=False)
    except Exception:  # noqa: BLE001 - any failure to parse bytes is a file trimesh can't read
        return None
    if not isinstance(found, trimesh.Trimesh) or len(found.faces) == 0:
        return None
    found.merge_vertices()
    return found


def _stl_shape(found: Any) -> list[Failure]:
    failures: list[Failure] = []
    if not found.is_watertight:
        failures.append(("stl.closed", "trimesh finds the STL open"))
    if not found.is_winding_consistent:
        failures.append(("stl.winding", "trimesh finds the STL's faces wound inconsistently"))
    degenerate = int((~found.nondegenerate_faces()).sum())
    if degenerate:
        failures.append(("stl.degenerate", f"the STL has {degenerate} faces of no area"))
    volume = float(found.volume)
    if not volume > 0:
        failures.append(("stl.volume", f"the STL's signed volume is {volume:.6g} mm3, not positive"))
    return failures


def _against_3mf(found: Any, placed: tuple[Any, Any]) -> list[Failure]:
    vertices, faces = placed
    failures: list[Failure] = []
    low, high = vertices.min(axis=0), vertices.max(axis=0)
    off = float(max(abs(found.bounds[0] - low).max(), abs(found.bounds[1] - high).max()))
    if not off <= BOUNDS_TOLERANCE_MM:  # NaN is never within it
        failures.append(("stl.bounds", f"the STL's bounding box is {off:.6g} mm from the 3MF's"))
    difference = mesh.same_triangles(
        (found.vertices.tolist(), found.faces.tolist()), (vertices.tolist(), faces.tolist())
    )
    if difference is not None:
        failures.append(("stl.triangles", f"the STL and the 3MF don't hold the same triangles: {difference}"))
    return failures


def _read_stl(stl: bytes, placed: tuple[Any, Any] | None, trimesh: Any) -> list[Failure]:
    import numpy  # noqa: PLC0415

    found = _load_stl(stl, trimesh)
    if found is None:
        return [("stl.read", "trimesh can't read a mesh from the STL")]
    if not numpy.isfinite(found.vertices).all():
        return [("stl.read", "the STL has a corner that isn't a finite number")]
    return _stl_shape(found) + (_against_3mf(found, placed) if placed is not None else [])


def _row(pn: str, failures: Sequence[Failure]) -> dict[str, Any]:
    return {
        "pn": pn,
        "status": "fail" if failures else "pass",
        "failures": [{"field": field, "message": message[:MESSAGE_CHARS]} for field, message in failures],
    }


def read_back(pn: str, stl: bytes, package: bytes, expected: Expected) -> dict[str, Any]:
    """The ``KernelPrintReadback`` of part ``pn``'s STL and 3MF."""
    try:
        oracles = _oracles()
    except (ImportError, OSError):
        return {"pn": pn, "status": "unknown", "failures": [], "reason": ORACLE_MISSING}
    failures, placed = _read_3mf(package, expected, oracles)
    return _row(pn, failures + _read_stl(stl, placed, oracles[2]))
