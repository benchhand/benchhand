# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``fdm.print_readback``: a part's print files read back by libraries other than their writer (design-v8.7 §6 FDM,
§13 Libraries; C-12; M3.20a).

The export writes the 3MF with ``benchhand_kernel.threemf`` and the STL with ``export.stl_bytes``. ``read_back``
opens both again: lib3mf reads the 3MF, trimesh the STL. Each field found wrong is one failure, named for the field:

- ``3mf.read``: lib3mf can't open the package, its build item isn't a mesh, a corner isn't a finite number, or the
  package, what it unpacks to or its mesh is past the readback's ``Limits``;
- ``3mf.unit``: the model's unit isn't the millimetre;
- ``3mf.build_items``: the model has other than one build item (the first is read on);
- ``3mf.transform``: the build item's transform isn't the part's rotation as the export writes it, at six decimals,
  within ``TRANSFORM_TOLERANCE`` an entry, with no shift;
- ``3mf.volume``: the mesh's volume is farther from the STEP's than ``print_bodies.volume_tolerance`` allows;
- ``3mf.bodies``: the mesh, as modelled, doesn't hold the STEP's shells, each with its volume, centre and bounds
  (``print_bodies``) and each within reach of its shell's surface, both ways (``print_shapes``);
- ``stl.read``: the STL isn't the binary STL the export writes, it is past the ``Limits``, a corner isn't a finite
  number, or trimesh can't read a mesh from it;
- ``stl.closed``, ``stl.winding``, ``stl.degenerate``: the STL is open, wound inconsistently, or has a face of no area;
- ``stl.volume``: the STL's signed volume isn't positive, so its faces are wound inward;
- ``stl.bodies``: the STL, turned back by the part's rotation, doesn't hold the STEP's shells, as for the 3MF;
- ``stl.bounds``: a side of its bounding box is more than ``BOUNDS_TOLERANCE_MM`` from that of the 3MF mesh placed
  by the transform the 3MF carries;
- ``stl.triangles``: the STL and that placed 3MF mesh don't hold the same triangles (spec 016 FR-033).

Each file is held against the STEP the request named, so two files that agree with each other and are both wrong
fail, and the STL against the 3MF as the 3MF places it, so a transform that is a little off moves the 3MF away from
the STL.

The oracles. lib3mf is the official ``lib3mf`` distribution, and on Linux arm64, which has no wheel of it, ``py-lib3mf``
that build123d installs there: both ship the same generated ``Lib3MF`` binding over the same lib3mf 2.5 library, and
differ only in the package around it (``lib3mf.get_wrapper`` is the official one's). So wherever neither lib3mf
distribution, or no ``trimesh``, is installed or loads, the readback is ``unknown`` with
``readback.oracle_missing`` and no failure, and the files are still written: never a pass. A file with no failure whose
bodies the bounded comparison can't judge (``print_shapes.NotCompared``) is ``unknown`` with
``readback.not_compared``."""

from __future__ import annotations

import importlib.metadata
import io
import struct
import zipfile
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Any

from benchhand_kernel import mesh, print_bodies, print_shapes
from benchhand_kernel.rotation import Matrix

ORACLE_MISSING = "readback.oracle_missing"
NOT_COMPARED = print_shapes.NOT_COMPARED
"""The reason of a readback whose bodies the bounded comparison couldn't judge, and the field of that row until the
readback's row is made: never a field of a ``KernelPrintReadback``."""
LIB3MF_DISTRIBUTIONS = ("lib3mf", "py-lib3mf")
"""The distributions that give the ``lib3mf`` module, by their own names: the official one, and ``py-lib3mf`` where the
official one has no wheel (Linux arm64). One of them is needed."""
TRIMESH_DISTRIBUTION = "trimesh"
"""The distribution of the STL's reader, by its own name, not its module's."""
TRANSFORM_TOLERANCE = 1e-7
"""How far an entry of the 3MF's transform, as lib3mf's 32-bit floats give it, may be from the rotation at the six
decimals it is written with: a 32-bit float lies within 6e-8 of a number up to 1."""
BOUNDS_TOLERANCE_MM = 0.001
MESSAGE_CHARS = 500
STL_HEADER = 84
STL_RECORD = 50

Failure = tuple[str, str]


@dataclass(frozen=True)
class Limits:
    """The most the readback reads [E]: the bytes of each file and what the 3MF unpacks to (1 GiB, the bound on a
    provider's file), the 3MF's entries and build items, the triangles and corners of a mesh, and the bodies one is
    split into. A file past one fails on its field. The bytes and what the 3MF unpacks to are checked before lib3mf
    parses it, and the STL's size, triangle count and corners before trimesh reads it. lib3mf then builds its whole
    model, the native parser's own allocation, bounded only by those bytes; its build items and the mesh's triangles
    and corners are checked before the readback copies a corner. The bodies are counted before any is measured."""

    file_bytes: int = 1 << 30
    unpacked_bytes: int = 1 << 30
    entries: int = 64
    build_items: int = 64
    triangles: int = 20_000_000
    bodies: int = 1024


LIMITS = Limits()


@dataclass(frozen=True)
class Expected:
    """What the part's files must hold: the ``rotation`` as the export writes it (``rotation.rounded``), the STEP's
    shells, the reference mesh of each, in the same order, and the deflection the export meshed it at."""

    rotation: Matrix
    bodies: tuple[print_bodies.Body, ...]
    references: tuple[print_shapes.Reference, ...]
    deflection_mm: float


class Unreadable(Exception):
    """A file the readback doesn't read on, with the sentence that says why."""


def _installed(name: str) -> bool:
    try:
        importlib.metadata.distribution(name)
    except importlib.metadata.PackageNotFoundError:
        return False
    return True


def oracle_available() -> bool:
    """Whether lib3mf and trimesh can read the files here: where ``trimesh`` and one of the ``lib3mf`` distributions
    are installed. Whether they load is ``oracles()``'s."""
    return _installed(TRIMESH_DISTRIBUTION) and any(_installed(name) for name in LIB3MF_DISTRIBUTIONS)


def oracles() -> tuple[Any, Any, Any]:
    """lib3mf's binding module and wrapper, and trimesh; ``ImportError``, ``OSError`` or ``AttributeError`` when one
    doesn't load. The binding, ``lib3mf.Lib3MF``, is the same in the official ``lib3mf`` and in ``py-lib3mf``, and
    its ``Wrapper()`` opens the library beside it, and raises its own exception when it can't, which is an ``OSError``
    here."""
    import trimesh  # noqa: PLC0415
    from lib3mf import Lib3MF  # noqa: PLC0415 - optional: whichever lib3mf distribution the lock gives the host

    try:
        return Lib3MF, Lib3MF.Wrapper(), trimesh
    except Lib3MF.ELib3MFException as failure:
        raise OSError(f"the 3MF reader (lib3mf) doesn't load: {failure}") from None


def package_size(package: bytes, limits: Limits) -> None:
    if len(package) > limits.file_bytes:
        raise Unreadable(f"the 3MF is {len(package)} bytes, past the readback's {limits.file_bytes}")
    try:
        with zipfile.ZipFile(io.BytesIO(package)) as archive:
            entries = archive.infolist()
    except zipfile.BadZipFile as failure:
        raise Unreadable(f"the 3MF isn't a zip archive: {failure}") from None
    if len(entries) > limits.entries:
        raise Unreadable(f"the 3MF holds {len(entries)} entries, past the readback's {limits.entries}")
    unpacked = sum(each.file_size for each in entries)
    if unpacked > limits.unpacked_bytes:
        raise Unreadable(f"the 3MF unpacks to {unpacked} bytes, past the readback's {limits.unpacked_bytes}")


def build_items(model: Any, limits: Limits) -> list[Any]:
    found = model.GetBuildItems()
    if found.Count() > limits.build_items:
        raise Unreadable(f"the 3MF has {found.Count()} build items, past the readback's {limits.build_items}")
    items = []
    while found.MoveNext():
        items.append(found.GetCurrent())
    return items


def transform_of(item: Any) -> Any:
    """The build item's transform as four rows of three, the identity when it has none. It is read whatever
    ``HasObjectTransform`` says, which is false for a transform within lib3mf's own tolerance of the identity."""
    import numpy  # noqa: PLC0415

    fields = item.GetObjectTransform().Fields
    return numpy.array([[float(fields[row][column]) for column in range(3)] for row in range(4)])


def written_transform(rotation: Matrix) -> Any:
    """The four rows of three of a 3MF transform that places a mesh as ``rotation`` turns it: a row vector times the
    rows, which are the rotation's columns, then no shift."""
    import numpy  # noqa: PLC0415

    return numpy.vstack([numpy.array(rotation, dtype=float).T, numpy.zeros(3)])


def _transform_failure(written: Any, expected: Matrix) -> Failure | None:
    import numpy  # noqa: PLC0415

    wanted = written_transform(expected)
    if bool((numpy.abs(written - wanted) <= TRANSFORM_TOLERANCE).all()):  # a NaN entry is never within it
        return None
    return (
        "3mf.transform",
        f"the build item's transform {written.tolist()} isn't the part's rotation {wanted.tolist()}",
    )


def mesh_of(model: Any, item: Any, limits: Limits) -> tuple[Any, Any]:
    import numpy  # noqa: PLC0415

    found = model.GetMeshObjectByID(item.GetObjectResourceID())
    triangles, corners = found.GetTriangleCount(), found.GetVertexCount()
    if max(triangles, corners) > limits.triangles:
        raise Unreadable(
            f"the 3MF's mesh has {triangles} triangles and {corners} corners, past {limits.triangles}"
        )
    vertices = numpy.array([list(each.Coordinates) for each in found.GetVertices()], dtype=float)
    faces = numpy.array([list(each.Indices) for each in found.GetTriangleIndices()], dtype=int)
    if vertices.ndim != 2 or faces.ndim != 2 or len(faces) == 0:
        raise Unreadable("the build item's mesh has no triangle")
    if not numpy.isfinite(vertices).all():
        raise Unreadable("the build item's mesh has a corner that isn't a finite number")
    return vertices, faces


def _model_checks(model: Any, lib3mf: Any, limits: Limits) -> tuple[list[Failure], Any | None]:
    """The unit and build item failures, and the one build item read on, None when there is none."""
    failures: list[Failure] = []
    unit = model.GetUnit()
    if unit != lib3mf.ModelUnit.MilliMeter:
        failures.append(("3mf.unit", f"the 3MF is in {unit.name}, not millimetres"))
    items = build_items(model, limits)
    if len(items) != 1:
        failures.append(("3mf.build_items", f"the 3MF has {len(items)} build items, not one"))
    return failures, items[0] if items else None


def _bodies_failure(
    field: str, vertices: Any, faces: Any, expected: Expected, limits: Limits
) -> Failure | None:
    """The failure of a file whose mesh, as modelled, doesn't hold the STEP's shells, by their figures or in space;
    a ``NOT_COMPARED`` row when the bounded comparison can't judge them."""
    pieces = print_bodies.mesh_bodies(vertices, faces, limits.bodies)
    if isinstance(pieces, int):
        return (field, f"the file holds {pieces} bodies, past the readback's {limits.bodies}")
    difference, pairs = print_bodies.pair_up(expected.bodies, pieces.bodies, expected.deflection_mm)
    if difference is None:
        held = [
            print_shapes.Pair(expected.bodies[shell], expected.references[shell], pieces.corners_of(piece))
            for shell, piece in pairs
        ]
        try:
            difference = print_shapes.apart(held, expected.deflection_mm)
        except print_shapes.NotCompared as doubt:
            return (NOT_COMPARED, f"{field}: {doubt}")
    return None if difference is None else (field, f"the file isn't the STEP's geometry: {difference}")


def _volume_failure(vertices: Any, faces: Any, expected: Expected) -> Failure | None:
    volume = print_bodies.signed_volume(vertices, faces)
    step = sum(each.volume_mm3 for each in expected.bodies)
    tolerance = print_bodies.whole_tolerance(expected.bodies, expected.deflection_mm)
    if abs(volume - step) <= tolerance:  # NaN is never within it
        return None
    return ("3mf.volume", f"the 3MF's volume is {volume:.6g} mm3 and the STEP's {step:.6g} mm3")


def _read_model(
    package: bytes, oracles: tuple[Any, Any, Any], limits: Limits
) -> tuple[list[Failure], Any, Any]:
    """The 3MF's unit and build item failures, its one build item and its model; ``Unreadable`` when it can't be
    read on."""
    lib3mf, wrapper, _ = oracles
    package_size(package, limits)
    model = wrapper.CreateModel()
    try:
        model.QueryReader("3mf").ReadFromBuffer(package)
        failures, item = _model_checks(model, lib3mf, limits)
    except lib3mf.ELib3MFException as failure:
        raise Unreadable(f"the 3MF can't be read: {failure}") from None
    return failures, item, model


def _read_3mf(
    package: bytes, expected: Expected, oracles: tuple[Any, Any, Any], limits: Limits
) -> tuple[list[Failure], tuple[Any, Any] | None]:
    """The 3MF's failures, and its mesh placed by the transform it carries, or None when it can't be placed."""
    import numpy  # noqa: PLC0415

    try:
        failures, item, model = _read_model(package, oracles, limits)
        if item is None:
            return failures, None
        vertices, faces = mesh_of(model, item, limits)
    except (Unreadable, oracles[0].ELib3MFException) as failure:
        return [("3mf.read", f"the 3MF's mesh can't be read: {failure}")], None
    written = transform_of(item)
    found = [
        _transform_failure(written, expected.rotation),
        _volume_failure(vertices, faces, expected),
        _bodies_failure("3mf.bodies", vertices, faces, expected, limits),
    ]
    failures += [each for each in found if each is not None]
    if not numpy.isfinite(written).all():
        return failures, None
    return failures, (vertices @ written[:3] + written[3], faces)


def _stl_corners(stl: bytes, limits: Limits) -> None:
    """Refuse an STL that isn't the binary STL the export writes, or is past the limits, or has a corner that isn't
    a finite number, before trimesh allocates its mesh."""
    import numpy  # noqa: PLC0415

    if len(stl) > limits.file_bytes:
        raise Unreadable(f"the STL is {len(stl)} bytes, past the readback's {limits.file_bytes}")
    if len(stl) < STL_HEADER:
        raise Unreadable("the STL is shorter than a binary STL's header")
    (count,) = struct.unpack_from("<I", stl, STL_HEADER - 4)
    if count > limits.triangles:
        raise Unreadable(f"the STL has {count} triangles, past the readback's {limits.triangles}")
    if len(stl) != STL_HEADER + STL_RECORD * count:
        raise Unreadable(
            f"the STL is {len(stl)} bytes, and a binary STL of {count} triangles is another size"
        )
    records = numpy.frombuffer(stl, dtype=numpy.uint8, offset=STL_HEADER).reshape(count, STL_RECORD)
    if not numpy.isfinite(records[:, 12:48].copy().view("<f4")).all():
        raise Unreadable("the STL has a corner that isn't a finite number")


def _load_stl(stl: bytes, trimesh: Any, limits: Limits) -> Any:
    _stl_corners(stl, limits)
    try:
        found = trimesh.load(io.BytesIO(stl), file_type="stl", process=False)
    except Exception as failure:  # noqa: BLE001 - any failure to parse bytes is a file trimesh can't read
        raise Unreadable(f"the STL's mesh can't be read: {failure}") from None
    if not isinstance(found, trimesh.Trimesh) or len(found.faces) == 0:
        raise Unreadable("the STL's mesh can't be read")
    found.merge_vertices()
    return found


def _stl_shape(found: Any) -> list[Failure]:
    failures: list[Failure] = []
    if not found.is_watertight:
        failures.append(("stl.closed", "the STL's surface has holes, so it isn't a closed solid"))
    if not found.is_winding_consistent:
        failures.append(("stl.winding", "the STL's faces don't all face the same way, so some point inward"))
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
        failures.append(("stl.bounds", f"the STL's bounding box is {off:.6g} mm from the placed 3MF's"))
    difference = mesh.same_triangles(
        (found.vertices.tolist(), found.faces.tolist()), (vertices.tolist(), faces.tolist())
    )
    if difference is not None:
        failures.append(
            ("stl.triangles", f"the STL and the placed 3MF don't hold the same triangles: {difference}")
        )
    return failures


def _unplaced(found: Any, expected: Expected) -> Any:
    """The STL's corners turned back by the part's rotation as written: row vectors times its inverse's columns."""
    import numpy  # noqa: PLC0415

    return numpy.asarray(found.vertices, dtype=float) @ numpy.linalg.inv(numpy.array(expected.rotation)).T


def _read_stl(
    stl: bytes, placed: tuple[Any, Any] | None, expected: Expected, trimesh: Any, limits: Limits
) -> list[Failure]:
    try:
        found = _load_stl(stl, trimesh, limits)
    except Unreadable as failure:
        return [("stl.read", str(failure))]
    bodies = _bodies_failure("stl.bodies", _unplaced(found, expected), _faces(found), expected, limits)
    failures = _stl_shape(found) + ([bodies] if bodies is not None else [])
    return failures + (_against_3mf(found, placed) if placed is not None else [])


def _faces(found: Any) -> Any:
    """A trimesh mesh's faces as an array of indices."""
    import numpy  # noqa: PLC0415

    return numpy.asarray(found.faces, dtype=int)


def _row(pn: str, found: Sequence[Failure]) -> dict[str, Any]:
    """A fail with each field found wrong; else unknown when a file's bodies couldn't be judged; else a pass."""
    failures = [each for each in found if each[0] != NOT_COMPARED]
    row: dict[str, Any] = {
        "pn": pn,
        "status": "fail" if failures else "pass",
        "failures": [{"field": field, "message": message[:MESSAGE_CHARS]} for field, message in failures],
    }
    if not failures and len(found) > len(failures):
        row.update(status="unknown", reason=NOT_COMPARED)
    return row


def _vouch(pair: print_shapes.Pair, deflection_mm: float) -> str | None:
    """Why the export's own mesh can't vouch for the pair's reference: a doubt the reference has, the comparison
    the mesh fails, or why the mesh can't be compared; None when it passes."""
    try:
        apart = print_shapes.apart([pair], deflection_mm, slack=False)
    except print_shapes.NotCompared as doubt:
        return pair.reference.doubt or f"the export's own mesh of the STEP can't be compared: {doubt}"
    return None if apart is None else f"the export's own mesh of the STEP fails its comparison: {apart}"


def _bounded(references: Sequence[print_shapes.Reference], bounds: Sequence[str | None]) -> list[str | None]:
    """The doubt ``print_bound`` gives each reference's shell, as the vouch words it, or None where it holds."""
    if len(bounds) != len(references):
        return [f"the bound holds {len(bounds)} shells, not the STEP's {len(references)}"] * len(references)
    held = "the export's own mesh of the STEP can't be held within reach of it everywhere"
    return [None if bound is None else f"{held}: {bound}" for bound in bounds]


def vouched(
    bodies: Sequence[print_bodies.Body],
    references: Sequence[print_shapes.Reference],
    own: tuple[Any, Any],
    deflection_mm: float,
    *,
    bounds: Sequence[str | None],
) -> tuple[print_shapes.Reference, ...]:
    """The ``references``, each that the export's own mesh of the STEP (``own``, its corners and faces, unrounded)
    doesn't pass against given the doubt why. A file holds that mesh to the files' precision, so where the mesh
    fails the bare reach, as the mesher can on a small fillet, a correct file could fail too; and where the mesh
    can't be compared, nothing shows a correct file would pass. The comparison samples, so the mesh must also lie
    within the bare reach of its shell at every point, both ways: ``bounds`` holds why it can't be shown to for each
    shell, or None, from ``print_bound.doubts`` (bhn-iradr). A shell it can't is not compared at all. Such a shell is
    ``NotCompared``, never a fail, and never a pass. When the mesh doesn't pair with the shells, or comparing it takes
    more than the one ``print_shapes.MAX_WORK`` allowance over all the shells, none is vouched."""
    bounded = _bounded(references, bounds)
    references = [
        each if bound is None else replace(each, doubt=each.doubt or bound)
        for each, bound in zip(references, bounded, strict=True)
    ]
    pieces = print_bodies.mesh_bodies(*own, LIMITS.bodies)
    if isinstance(pieces, int):
        difference, pairs = f"it holds {pieces} bodies", []
    else:
        difference, pairs = print_bodies.pair_up(bodies, pieces.bodies, deflection_mm)
    if difference is not None or isinstance(pieces, int):
        doubt = f"the export's own mesh of the STEP doesn't pair with its shells: {difference}"
        return tuple(replace(each, doubt=each.doubt or doubt) for each in references)
    held = {
        shell: print_shapes.Pair(bodies[shell], references[shell], pieces.corners_of(piece))
        for shell, piece in pairs
        if bounded[shell] is None
    }
    try:
        print_shapes.within_work(list(held.values()))
    except print_shapes.NotCompared as past:
        doubt = f"the export's own mesh of the STEP can't be compared: {past}"
        return tuple(replace(each, doubt=each.doubt or doubt) for each in references)
    return tuple(
        replace(each, doubt=_vouch(held[shell], deflection_mm)) if shell in held else each
        for shell, each in enumerate(references)
    )


def missing(pn: str) -> dict[str, Any]:
    """The readback of a part on a host without the oracles: unknown, and never a pass."""
    return {"pn": pn, "status": "unknown", "failures": [], "reason": ORACLE_MISSING}


def read_back(
    pn: str, stl: bytes, package: bytes, expected: Expected, limits: Limits = LIMITS
) -> dict[str, Any]:
    """The ``KernelPrintReadback`` of part ``pn``'s STL and 3MF."""
    if not oracle_available():
        return missing(pn)
    try:
        loaded = oracles()
    except (ImportError, OSError, AttributeError):
        return missing(pn)
    failures, placed = _read_3mf(package, expected, loaded, limits)
    return _row(pn, failures + _read_stl(stl, placed, expected, loaded[2], limits))
