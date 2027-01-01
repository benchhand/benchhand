# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``kernel/export`` hook: STL and 3MF for the parts of a built version (spec 016, FR-029 to FR-033, FR-065, FR-070).

``serve_export`` answers one request. The host resolved the version and sent each part's verified geometry
(``input.geometry``), the part's colour and material from that version's record (``input.parts``), the formats and one
destination per part and format under ``outDir`` (``input.outputs``). The provider reads each part's STEP once, from
its verified bytes, tessellates it once, and writes from that one mesh:

- the STL, binary, with a fixed header, so the same mesh gives the same bytes;
- the 3MF, through the kernel-free writer (``benchhand_kernel.threemf``), named for the part, with its material and
  colour as data. Its bytes follow the mesh, the name, the material and the colour and nothing else: a colour or a
  material change changes that part's 3MF alone, and the STL of the part and every other part's files stay as they
  were. The record's finish isn't in the request, so no finish change can reach a file (FR-032).

Whichever formats are asked for, both are made, read back and held against each other: the triangles of the 3MF as
``threemf.read`` gives them, placed by its build item's transform and held as the 32-bit floats a binary STL stores,
and those of the STL as ``mesh.read_stl`` gives them must be the same, or the export fails with ``kernel.export_failed`` and writes nothing. A part with a
``rotation``, its print orientation (M3.20a), has its STL's corners turned by it about the origin, and its 3MF keeps
the mesh as modelled with the rotation as its build item's transform (``benchhand_kernel.rotation``). A part
asked for in both formats has its files then read back by lib3mf and trimesh, each against the request's STEP
(``benchhand_kernel.print_readback``), and ``output.readback`` gives what they found for ``fdm.print_readback`` once
both files are written; a part asked for in one format has no readback, so no pair that wasn't delivered is
credited. It doesn't change the coverage. Each file asked for is then checked on its own (``mesh.measure``): a
mesh that is open, wound inward or cracked is listed in ``output.checks`` with the condition it breaks, and the
coverage is ``fail`` with the first such file named. The files are still written and listed, so the host can see
what the provider made and decide what to keep.

A request may carry ``plates`` (provider/protocol 2.29.0, M6.6a), with or without files of its own: each plate's 3MF
and STEP are written from its items' own 3MFs and its parts' shapes and read back (``benchhand_kernel.plates``), and
``output.plates`` lists both files and the readback of each. A part with no file asked isn't meshed.

The provider writes only the files the host named, through ``Context.write_artifact``, and a scratch folder it removes
before it answers. Without the ``artifacts`` feature it can write nothing: the coverage is ``unknown`` with the reason
and the output lists no file. It never writes the record, staging or ``.benchhand/sealed/`` (FR-055). An input file
that is missing, unreadable, too large or different from its digest gives that code (``kernel.input_missing`` and the
others, FR-070); a request the provider can't serve as asked, or a shape it can't mesh, gives ``kernel.export_failed``.
Each is coverage ``unknown`` with the code and the message as its reason, an output with no file and no check, and no
artifact: a request that is outside what the provider can judge is never a pass, and never a failed mesh."""

from __future__ import annotations

import struct
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from benchhand_contracts.models.provider.protocol_schema import (
    Artifact,
    Coverage,
    KernelExportInput,
    KernelExportOutput,
    KernelIdentity,
    Status,
)
from benchhand_provider import Context, HookParamsBase, HookResultBase

from benchhand_kernel import (
    glb,
    mesh,
    print_bodies,
    print_bound,
    print_readback,
    print_shapes,
    rotation,
    threemf,
)
from benchhand_kernel import plates as plating
from benchhand_kernel.inspection import Parts, Refusal, Work, scratch

EXPORT_FAILED = "kernel.export_failed"
STL_FORMAT, THREEMF_FORMAT = "stl", "3mf"
MEDIA_TYPES = {STL_FORMAT: "model/stl", THREEMF_FORMAT: "model/3mf"}
PAIR = frozenset(MEDIA_TYPES)
"""The formats of a print pair: a part's readback is sent only when both of its files were asked for and written."""


def role_of(fmt: str) -> str:
    """The role an export file is listed under: ``export-stl`` or ``export-3mf``. A role starts with a letter."""
    return f"export-{fmt}"


NO_ARTIFACTS = "no mesh file was written: the host did not negotiate the artifacts feature"
STL_HEADER = b"benchhand-kernel binary STL".ljust(mesh.STL_HEADER_BYTES, b"\0")
"""The header of every STL this provider writes: fixed, and not starting with ``solid``, which an ASCII STL does."""
VERTEX_DECIMALS = glb.VERTEX_DECIMALS
"""Two corners of a face's mesh that agree to this many decimals are one vertex, as the 3MF's six decimals take them."""

Vertex = tuple[float, float, float]
Triangle = tuple[int, int, int]
Mesh = tuple[list[Vertex], list[Triangle]]


@dataclass(frozen=True)
class Written:
    """One file asked for: its destination, its bytes and its mesh report."""

    pn: str
    format: str
    path: str
    data: bytes
    report: mesh.MeshReport


def tessellate(shape: Any) -> Mesh:
    """The mesh of ``shape`` in mm as indexed triangles, wound outward. The faces are meshed serially at the
    deflection of the part's GLB, so one shape gives one mesh; corners that agree to ``VERTEX_DECIMALS`` decimals are
    one vertex, so faces that meet share their edge's corners. A triangle that two such corners collapse is left out:
    it has no area. ``glb.MeshError`` for a shape with no triangle, or a face with none (``glb.face_meshes``)."""
    index: dict[Vertex, int] = {}
    vertices: list[Vertex] = []
    triangles: list[Triangle] = []
    for number, meshed in enumerate(glb.face_meshes(shape)):
        if meshed is None:
            raise glb.no_triangle(number, glb.deflection_mm(shape))
        points, local = meshed
        slot = []
        for point in map(glb.rounded_mm, points):
            if point not in index:
                index[point] = len(vertices)
                vertices.append(point)
            slot.append(index[point])
        triangles.extend(
            (slot[a], slot[b], slot[c]) for a, b, c in local if len({slot[a], slot[b], slot[c]}) == 3
        )
    if not triangles:
        raise glb.MeshError("the shape has no triangle")
    return vertices, triangles


def _normal(a: Vertex, b: Vertex, c: Vertex) -> Vertex:
    ux, uy, uz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
    vx, vy, vz = c[0] - a[0], c[1] - a[1], c[2] - a[2]
    nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
    length = (nx * nx + ny * ny + nz * nz) ** 0.5 or 1.0
    return (nx / length, ny / length, nz / length)


def stl_bytes(vertices: Sequence[Vertex], triangles: Sequence[Triangle]) -> bytes:
    """The binary STL of an indexed mesh: the fixed header, the triangle count and each triangle's normal and corners
    as 32-bit floats, in the order given."""
    records = bytearray()
    for a, b, c in triangles:
        corners = (vertices[a], vertices[b], vertices[c])
        records += mesh.STL_RECORD.pack(
            *_normal(*corners), *(value for corner in corners for value in corner), 0
        )
    return STL_HEADER + struct.pack("<I", len(triangles)) + bytes(records)


def _package_mesh(package: bytes) -> Mesh:
    (written,) = threemf.read(package).objects
    return list(written.vertices), list(written.triangles)


def _placed_mesh(package: bytes) -> Mesh:
    """The 3MF's mesh placed by its one build item's transform, a row vector times the matrix, then the shift."""
    model = threemf.read(package)
    (written,) = model.objects
    (item,) = model.build
    if item.transform is None:
        return list(written.vertices), list(written.triangles)
    numbers = [float(each) for each in item.transform.split()]
    turned = rotation.turn(written.vertices, _columns(numbers))
    dx, dy, dz = numbers[9:12]
    return [(x + dx, y + dy, z + dz) for x, y, z in turned], list(written.triangles)


def _as_stl(meshed: Mesh) -> Mesh:
    """``meshed`` with each corner at the 32-bit floats a binary STL stores it as. The STL is held to the 3MF by
    what it can hold: a corner 35 m from the origin is a 32-bit float up to 0.002 mm from its number."""
    vertices, triangles = meshed
    corner = struct.Struct("<3f")
    return [corner.unpack(corner.pack(*each)) for each in vertices], triangles


def _columns(numbers: Sequence[float]) -> rotation.Matrix:
    """The rotation whose columns are the rows of a 3MF transform."""
    a, b, c = ((numbers[row], numbers[row + 3], numbers[row + 6]) for row in range(3))
    return (a, b, c)


def _turn_of(pn: str, declared: Mapping[str, Any]) -> rotation.Matrix:
    """The part's rotation as a matrix, the identity when it has none. ``Refusal`` for one that can't be applied."""
    stated = declared.get("rotation")
    if stated is None:
        return rotation.IDENTITY
    found = rotation.matrix(stated["axis"], stated["deg"])
    if found is None:
        raise Refusal(EXPORT_FAILED, f"the rotation of {pn} is about an axis of no length")
    return found


def readback_expected(shape: Any, turn: rotation.Matrix) -> print_readback.Expected:
    """What the part's print files must hold, from the request's STEP and not from the files: the rotation as the
    export writes it, at six decimals, each shell of the B-rep and its reference mesh, vouched for by the export's own
    mesh of the STEP (``print_readback.vouched``) where that mesh is held to it at every point (``print_bound``), and the
    deflection the part is meshed at."""
    import numpy  # noqa: PLC0415

    deflection = glb.deflection_mm(shape)
    bodies = print_bodies.step_bodies(shape)
    vertices, triangles = tessellate(shape)
    own = (numpy.array(vertices, dtype=float), numpy.array(triangles, dtype=int))
    return print_readback.Expected(
        rotation.rounded(turn),
        bodies,
        print_readback.vouched(
            bodies,
            print_shapes.references(shape, deflection),
            own,
            deflection,
            bounds=print_bound.doubts(shape, deflection),
        ),
        deflection,
    )


def _readback(pn: str, made: tuple[bytes, bytes], shape: Any, turn: rotation.Matrix) -> dict[str, Any]:
    """The part's print-file readback, measuring its STEP only where the oracles can read the files."""
    if not print_readback.oracle_available():
        return print_readback.missing(pn)
    return print_readback.read_back(pn, *made, readback_expected(shape, turn))


def _both(pn: str, meshed: Mesh, declared: Mapping[str, Any], turn: rotation.Matrix) -> tuple[bytes, bytes]:
    """The STL and the 3MF of one part, made from its one mesh and held against each other. The STL's corners are
    turned by ``turn`` at the 3MF's six decimals, and the 3MF keeps the mesh and carries those numbers as its build
    item's transform. ``Refusal`` when the 3MF can't be written or doesn't hold the triangles of the STL."""
    vertices, triangles = meshed
    written = rotation.rounded(turn)
    stl = stl_bytes(rotation.turn(vertices, written), triangles)
    try:
        package = threemf.dumps(
            vertices,
            triangles,
            name=pn,
            material=declared.get("material"),
            color=declared.get("colour"),
            transform=rotation.transform_numbers(written),
        )
        difference = mesh.same_triangles(_as_stl(_placed_mesh(package)), mesh.read_stl(stl))
    except (threemf.ThreeMFError, mesh.MeshError) as failure:
        raise Refusal(EXPORT_FAILED, f"the 3MF of {pn} can't be written: {failure}") from None
    if difference is not None:
        raise Refusal(
            EXPORT_FAILED, f"the 3MF of {pn} and its STL don't hold the same triangles: {difference}"
        )
    return stl, package


def _files(request: KernelExportInput, geometry: Parts) -> tuple[list[Written], list[dict[str, Any]]]:
    """Each file asked for, made from its part's one mesh, with its report, and each part's print-file readback. A
    part with no file asked, as a part of a request of plates alone, isn't meshed."""
    declared = {each.pn: each.model_dump(mode="json") for each in request.parts}
    wanted: dict[str, dict[str, str]] = {}
    for output in request.outputs:
        wanted.setdefault(output.pn, {})[output.format.value] = output.path
    found: list[Written] = []
    readback: list[dict[str, Any]] = []
    for pn in geometry.select([each for each in declared if each in wanted]):
        shape, turn = geometry.shape(pn), _turn_of(pn, declared[pn])
        try:
            meshed = tessellate(shape)
        except glb.MeshError as failure:
            raise Refusal(EXPORT_FAILED, f"{pn} can't be meshed: {failure}") from None
        stl, package = _both(pn, meshed, declared[pn], turn)
        if set(wanted.get(pn, {})) == PAIR:  # a part exported in one format has no print pair to credit
            readback.append(_readback(pn, (stl, package), shape, turn))
        made = {STL_FORMAT: (stl, mesh.read_stl(stl)), THREEMF_FORMAT: (package, _package_mesh(package))}
        for fmt, path in sorted(wanted.get(pn, {}).items()):
            data, indexed = made[fmt]
            found.append(Written(pn, fmt, path, data, mesh.measure(*indexed)))
    return found, readback


def _refuse_request(request: KernelExportInput) -> None:
    """``Refusal`` unless each part has one geometry and each (part, format) one destination, as the contract says."""
    pns = [each.pn for each in request.parts]
    if len(set(pns)) != len(pns) or sorted(pns) != sorted(each.pn for each in request.geometry):
        raise Refusal(
            EXPORT_FAILED, "the request's parts and its geometry don't name the same parts once each"
        )
    asked = sorted((each.pn, each.format.value) for each in request.outputs)
    expected = sorted((pn, fmt.value) for pn in pns for fmt in request.formats)
    if asked != expected:
        raise Refusal(EXPORT_FAILED, "the request's outputs aren't one destination per part and format")
    if not request.outputs and not request.plates:
        raise Refusal(EXPORT_FAILED, "the request asks no file and no plate")
    _refuse_plates(request, set(pns))


def _refuse_plates(request: KernelExportInput, pns: set[str]) -> None:
    """``Refusal`` unless each plate has its own name, one destination of each format, and items that are parts of
    the request. A part's items may repeat, on one plate or several: each is a copy of it, as the BOM counts them
    (bead bhn-tbmso), while the part is defined once, in ``parts`` and ``geometry``."""
    plates = request.plates or []
    names = [each.name for each in plates]
    items = {item.pn for each in plates for item in each.items}
    if len(set(names)) != len(names) or not items <= pns:
        raise Refusal(
            EXPORT_FAILED, "the request's plates don't each have their own name and parts of the request"
        )
    if any(sorted(out.format.value for out in each.outputs) != ["3mf", "step"] for each in plates):
        raise Refusal(EXPORT_FAILED, "a plate's outputs aren't one 3MF and one STEP")


def _entry(written: Written, artifact: Artifact) -> dict[str, Any]:
    return {
        "pn": written.pn,
        "format": written.format,
        "path": artifact.path,
        "sha256": artifact.sha256,
        "bytes": artifact.bytes,
    }


def _check_row(written: Written) -> dict[str, Any]:
    report = written.report
    row: dict[str, Any] = {
        "pn": written.pn,
        "format": written.format,
        "closed": report.closed,
        "outward": report.outward,
    }
    if report.crack is not None:
        row["crack"] = report.crack[:500]
    return row


def _broken(found: Sequence[Written]) -> str | None:
    """The first file whose mesh breaks a condition, named with its conditions, or None."""
    for each in found:
        broken = mesh.broken_conditions(each.report)
        if broken:
            return f"the {each.format} of {each.pn} breaks {', '.join(broken)}"
    return None


def _write(found: Sequence[Written], ctx: Context, out_dir: Path) -> list[Artifact]:
    artifacts = []
    for each in found:
        try:
            name = Path(each.path).relative_to(out_dir).as_posix()
        except ValueError:
            raise Refusal(EXPORT_FAILED, f"the destination of {each.pn} is not under outDir") from None
        artifacts.append(ctx.write_artifact(name, each.data, MEDIA_TYPES[each.format], role_of(each.format)))
    return artifacts


def _output(
    kernel: KernelIdentity,
    files: list[dict[str, Any]],
    checks: list[dict[str, Any]],
    readback: list[dict[str, Any]],
    plates: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    found: dict[str, Any] = {
        "kernel": kernel.model_dump(mode="json"),
        "files": files,
        "checks": checks,
        "readback": readback,
    }
    if plates is not None:
        found["plates"] = plates
    return KernelExportOutput.model_validate(found).model_dump(mode="json", by_alias=True, exclude_none=True)


def _empty(coverage: Coverage, kernel: KernelIdentity) -> HookResultBase:
    return HookResultBase(coverage=coverage, artifacts=[], output=_output(kernel, [], [], []))


def _made_plates(request: KernelExportInput, geometry: Parts, work: Work) -> list[plating.Plate]:
    """The request's plates, each part on one turned by its rotation as its own 3MF is."""
    if not request.plates:
        return []
    declared = {each.pn: each.model_dump(mode="json") for each in request.parts}
    turns = {pn: rotation.rounded(_turn_of(pn, declared[pn])) for pn in declared}
    return plating.make_plates(request.plates, geometry, turns, work)


def _write_plates(
    made: Sequence[plating.Plate], ctx: Context, out_dir: Path
) -> tuple[list[Artifact], list[dict[str, Any]]]:
    """Write each plate's files and give their artifacts and each plate's result row."""
    artifacts: list[Artifact] = []
    rows: list[dict[str, Any]] = []
    for plate in made:
        files = []
        for each in plate.files:
            try:
                name = Path(each.path).relative_to(out_dir).as_posix()
            except ValueError:
                raise Refusal(
                    EXPORT_FAILED, f"a destination of plate {plate.name} is not under outDir"
                ) from None
            artifact = ctx.write_artifact(
                name, each.data, plating.MEDIA_TYPES[each.format], plating.role_of(each.format)
            )
            artifacts.append(artifact)
            files.append(
                {
                    "format": each.format,
                    "path": artifact.path,
                    "sha256": artifact.sha256,
                    "bytes": artifact.bytes,
                }
            )
        rows.append({"name": plate.name, "files": files, "readback": plate.readback})
    return artifacts, rows


def serve_export(
    request: KernelExportInput, params: HookParamsBase, ctx: Context, kernel: KernelIdentity
) -> HookResultBase:
    """Answer the ``kernel/export`` request."""
    out_dir = Path(params.out_dir)
    try:
        _refuse_request(request)
        with scratch(out_dir, Path(params.project_root)) as work:
            geometry = Parts(request.geometry, work)
            found, readback = _files(request, geometry)
            made = _made_plates(request, geometry, work)
        if not ctx.artifacts:
            return _empty(Coverage(status=Status.unknown, reason=NO_ARTIFACTS), kernel)
        artifacts = _write(found, ctx, out_dir)
        plated, plates = _write_plates(made, ctx, out_dir)
    except Refusal as refusal:
        return _empty(
            Coverage(status=Status.unknown, reason=f"{refusal.code}: {refusal.message}"[:4000]), kernel
        )
    broken = _broken(found)
    coverage = Coverage(status=Status.fail, reason=broken) if broken else Coverage(status=Status.pass_)
    files = [_entry(each, artifact) for each, artifact in zip(found, artifacts, strict=True)]
    checks = [_check_row(each) for each in found]
    return HookResultBase(
        coverage=coverage,
        artifacts=[*artifacts, *plated],
        output=_output(
            kernel, files, checks, _delivered(readback, found), plates if request.plates else None
        ),
    )


def _delivered(readback: Sequence[dict[str, Any]], found: Sequence[Written]) -> list[dict[str, Any]]:
    """The readback of each part whose STL and 3MF were both written."""
    formats: dict[str, set[str]] = {}
    for each in found:
        formats.setdefault(each.pn, set()).add(each.format)
    return [row for row in readback if formats.get(row["pn"]) == PAIR]
