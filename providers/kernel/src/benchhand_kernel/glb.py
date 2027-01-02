# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The GLB of a part, and the GLB container, for the kernel providers (spec 016, FR-023, FR-024, FR-058; research
R7).

``write_part_glb`` meshes a shape and writes its GLB (see below). The container half is on the standard library
only.

``unpack`` splits a binary glTF into its JSON document and its one binary chunk, and ``pack`` writes them back the
same way every time: JSON with sorted keys and no spaces, padded with spaces to four bytes, and the binary chunk
padded with zeros. ``check_nodes`` is the node check of IR-158: a node that names a mesh must name one that exists
and holds at least one primitive, whose accessors lie inside their own buffer views, which lie inside the binary
chunk, and a node with no mesh must have children or be marked as a group. A GLB that fails it is never written or read on."""

from __future__ import annotations

import json
import math
import struct
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from benchhand_kernel import measure

MAGIC = 0x46546C67
VERSION = 2
JSON_CHUNK = 0x4E4F534A
BIN_CHUNK = 0x004E4942
HEADER = struct.Struct("<III")
CHUNK = struct.Struct("<II")
COMPONENT_BYTES = {5120: 1, 5121: 1, 5122: 2, 5123: 2, 5125: 4, 5126: 4}
TYPE_COUNT = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}
GROUP = "group"
"""The ``extras.benchhand.kind`` of a node that only groups other nodes: an empty one is no error."""
JOINT = "joint"
"""The ``extras.benchhand.kind`` of a joint frame: a node with no mesh and no children, which is no error."""


class GlbError(ValueError):
    """A file that isn't a GLB this module reads, or one whose nodes fail ``check_nodes``."""


def _pad(data: bytes, fill: bytes) -> bytes:
    return data + fill * (-len(data) % 4)


def _chunks(data: bytes, length: int) -> Iterator[tuple[int, bytes]]:
    """The type and body of each chunk of the GLB ``data`` of ``length`` bytes, in file order."""
    offset = HEADER.size
    while offset < length:
        if offset + CHUNK.size > length:
            raise GlbError("a chunk header runs past the end of the file")
        size, kind = CHUNK.unpack_from(data, offset)
        offset += CHUNK.size
        body = data[offset : offset + size]
        if len(body) != size or size % 4:
            raise GlbError("a chunk runs past the end of the file or isn't four-byte aligned")
        offset += size
        yield kind, body


def _json(body: bytes) -> Any:
    try:
        return json.loads(body.decode("utf-8"))
    except ValueError as error:
        raise GlbError(f"the JSON chunk doesn't parse: {error}") from None


def unpack(data: bytes) -> tuple[dict[str, Any], bytes]:
    """The JSON document and the binary chunk (empty when there is none) of the GLB ``data``."""
    if len(data) < HEADER.size + CHUNK.size:
        raise GlbError("the file is too short for a GLB")
    magic, version, length = HEADER.unpack_from(data)
    if magic != MAGIC or version != VERSION or length != len(data):
        raise GlbError("the file isn't a version 2 GLB of the length its header gives")
    document: dict[str, Any] | None = None
    binary = b""
    for kind, body in _chunks(data, length):
        if kind == JSON_CHUNK and document is None:
            document = _json(body)
        elif kind == BIN_CHUNK and not binary:
            binary = body
    if not isinstance(document, dict):
        raise GlbError("the file has no JSON chunk holding an object")
    return document, binary


def pack(document: dict[str, Any], binary: bytes) -> bytes:
    """The GLB of ``document`` and ``binary``: the same bytes for the same input."""
    body = _pad(
        json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii"), b" "
    )
    chunks = CHUNK.pack(len(body), JSON_CHUNK) + body
    if binary:
        padded = _pad(binary, b"\0")
        chunks += CHUNK.pack(len(padded), BIN_CHUNK) + padded
    return HEADER.pack(MAGIC, VERSION, HEADER.size + len(chunks)) + chunks


def _list(document: dict[str, Any], key: str) -> list[Any]:
    found = document.get(key, [])
    if not isinstance(found, list):
        raise GlbError(f"{key} isn't a list")
    return found


def _is_index(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _view_span(view: Any, length: int, where: str) -> tuple[int, int, int | None]:
    """The offset, length and stride of a buffer view. ``GlbError`` unless it lies inside a binary chunk of
    ``length`` bytes."""
    if not isinstance(view, dict):
        raise GlbError(f"{where}: its buffer view isn't an object")
    offset, size, stride = view.get("byteOffset", 0), view.get("byteLength"), view.get("byteStride")
    if not (_is_index(offset) and offset >= 0 and _is_index(size) and size >= 1):
        raise GlbError(f"{where}: its buffer view has no byte offset or no length")
    if stride is not None and not (_is_index(stride) and stride >= 1):
        raise GlbError(f"{where}: its buffer view's byte stride isn't a positive integer")
    if offset + size > length:
        raise GlbError(f"{where}: its buffer view runs past the binary chunk")
    return offset, size, stride


def _check_accessor(document: dict[str, Any], index: Any, length: int, where: str) -> None:
    """``GlbError`` unless accessor ``index`` exists and its elements lie inside its own buffer view, which lies
    inside the binary chunk of ``length`` bytes."""
    accessors, views = _list(document, "accessors"), _list(document, "bufferViews")
    if not _is_index(index) or not 0 <= index < len(accessors):
        raise GlbError(f"{where} names accessor {index!r}, which doesn't exist")
    accessor = accessors[index]
    view = accessor.get("bufferView")
    if not _is_index(view) or not 0 <= view < len(views):
        raise GlbError(f"{where}: accessor {index} has no buffer view")
    unit = COMPONENT_BYTES.get(accessor.get("componentType"), 0) * TYPE_COUNT.get(accessor.get("type"), 0)
    count, start = accessor.get("count"), accessor.get("byteOffset", 0)
    if not unit or not _is_index(count) or count < 1 or not _is_index(start) or start < 0:
        raise GlbError(f"{where}: accessor {index} has no element type, no elements or no byte offset")
    _, size, stride = _view_span(views[view], length, f"{where}: accessor {index}")
    if stride is not None and stride < unit:
        raise GlbError(
            f"{where}: accessor {index}'s elements overlap: its buffer view's byte stride is under {unit}"
        )
    if start + (stride or unit) * (count - 1) + unit > size:
        raise GlbError(f"{where}: accessor {index} runs past its buffer view")


def _check_mesh(document: dict[str, Any], index: int, length: int, where: str) -> None:
    meshes = _list(document, "meshes")
    if not 0 <= index < len(meshes):
        raise GlbError(f"{where} names mesh {index}, which doesn't exist")
    primitives = meshes[index].get("primitives")
    if not isinstance(primitives, list) or not primitives:
        raise GlbError(f"{where}: mesh {index} has no primitive")
    for number, primitive in enumerate(primitives):
        here = f"mesh {index} primitive {number}"
        _check_accessor(document, primitive.get("attributes", {}).get("POSITION"), length, here)
        if "indices" in primitive:
            _check_accessor(document, primitive["indices"], length, here)


def check_nodes(document: dict[str, Any], binary_length: int) -> None:
    """``GlbError`` unless every node of ``document`` names an existing mesh with a primitive, or has children, or
    is a group, and the meshes' accessors lie inside their buffer views, and those inside a binary chunk of
    ``binary_length`` bytes (IR-158)."""
    nodes = _list(document, "nodes")
    for index, node in enumerate(nodes):
        where = f"node {index} ({node.get('name', '')})"
        mesh, children = node.get("mesh"), node.get("children", [])
        for child in children:
            if not isinstance(child, int) or not 0 <= child < len(nodes):
                raise GlbError(f"{where} names child {child!r}, which doesn't exist")
        if mesh is not None:
            if not isinstance(mesh, int):
                raise GlbError(f"{where} names mesh {mesh!r}, which isn't an index")
            _check_mesh(document, mesh, binary_length, where)
        elif not children and node.get("extras", {}).get("benchhand", {}).get("kind") not in (GROUP, JOINT):
            raise GlbError(f"{where} has no mesh")


# ---- A part's GLB ---------------------------------------------------------------------------------------------

LINEAR_FACTOR = 0.0005
"""The linear deflection of a part's mesh, as a share of the diagonal of its bounds."""
LINEAR_CAP_MM = 0.05
"""The most a mesh deviates from the B-rep, in mm: a large assembly's deflection stops here, so the agreement's
reach (``benchhand_kernel.readback``) stays within 0.155 mm."""
LINEAR_FLOOR_MM = 0.001
REFINEMENTS = 4
"""How many times ``mesh_shape`` halves its deflection to give a sliver face a triangle, before the shape is refused."""
ANGULAR_RAD = 0.25
FREE_FORM = ("BSplineSurface", "BezierSurface")
"""The surfaces ``mesh_shape`` can mesh with a coarser interior: a sweep's, such as a modelled thread's helix."""
FACES, EDGES = "faces", "edges"
"""The names of a part GLB's two nodes: the face mesh, one primitive per B-rep face, and the edge layer, one LINES
primitive per B-rep edge."""
ARRAY_BUFFER, ELEMENT_ARRAY_BUFFER = 34962, 34963
FLOAT, UNSIGNED_INT = 5126, 5125
LINES = 1


class MeshError(Exception):
    """A shape that doesn't mesh: a face with no triangle, or none with an edge to draw."""

    code = "kernel.glb_invalid"


@dataclass(frozen=True)
class Layout:
    """What the record keeps of a part's GLB (``PartBuildGlbLayout``): the B-rep face count, which is the face mesh's
    primitive count, the node index of the edge layer, and the linear deflection the mesh was made at."""

    faces: int
    edges_node: int
    deflection_mm: float


def deflection_mm(shape: Any) -> float:
    """The linear deflection for ``shape``: ``LINEAR_FACTOR`` of its bounds' diagonal, at most ``LINEAR_CAP_MM``."""
    from OCP.Bnd import Bnd_Box  # noqa: PLC0415
    from OCP.BRepBndLib import BRepBndLib  # noqa: PLC0415

    box = Bnd_Box()
    BRepBndLib.AddOptimal_s(shape, box, True, False)
    low, high = box.CornerMin(), box.CornerMax()
    diagonal = math.dist((low.X(), low.Y(), low.Z()), (high.X(), high.Y(), high.Z()))
    return min(LINEAR_CAP_MM, max(LINEAR_FLOOR_MM, LINEAR_FACTOR * diagonal))


def _parameters(linear_mm: float, interior_mm: float | None = None) -> Any:
    from OCP.IMeshTools import IMeshTools_Parameters  # noqa: PLC0415

    parameters = IMeshTools_Parameters()
    parameters.Deflection = linear_mm
    if interior_mm is not None:
        parameters.DeflectionInterior = interior_mm
    parameters.Angle = ANGULAR_RAD
    parameters.Relative = False
    parameters.InParallel = False
    parameters.ControlSurfaceDeflection = True
    return parameters


def _mesh_once(shape: Any, linear_mm: float, free_form_interior_mm: float | None = None) -> None:
    from OCP.BRepAdaptor import BRepAdaptor_Surface  # noqa: PLC0415
    from OCP.BRepMesh import BRepMesh_IncrementalMesh  # noqa: PLC0415

    if free_form_interior_mm is not None:
        free = _parameters(linear_mm, free_form_interior_mm)
        for face in sub_shapes(shape, "Face"):
            if BRepAdaptor_Surface(face).GetType().name.removeprefix("GeomAbs_") in FREE_FORM:
                BRepMesh_IncrementalMesh(face, free)
    # a face meshed above keeps its triangulation: its deflection on the boundary is linear_mm's
    BRepMesh_IncrementalMesh(shape, _parameters(linear_mm))


def _every_face_has_a_triangle(shape: Any) -> bool:
    from OCP.BRep import BRep_Tool  # noqa: PLC0415
    from OCP.TopLoc import TopLoc_Location  # noqa: PLC0415

    for face in sub_shapes(shape, "Face"):
        triangulation = BRep_Tool.Triangulation_s(face, TopLoc_Location())
        if triangulation is None or triangulation.NbTriangles() < 1:
            return False
    return True


def mesh_shape(shape: Any, linear_mm: float, *, free_form_interior_mm: float | None = None) -> None:
    """Triangulate the faces of ``shape`` in place, serially, so the same shape gives the same mesh in every worker.
    The surface deflection is controlled on every surface, which holds a torus fillet to its deflection. A sliver
    face thinner than ``linear_mm`` can come out with no triangle: the whole shape is then meshed again at half the
    deflection, up to ``REFINEMENTS`` times, so the faces still share their edges' points. A finer mesh is within
    ``linear_mm`` too. A face still without a triangle after that is the caller's to refuse.

    With ``free_form_interior_mm``, each B-spline or Bézier face (``FREE_FORM``), a modelled thread's helical face
    among them, is meshed first, alone, with its interior held to that deflection and its boundary to
    ``linear_mm``: OCCT's surface control on a long helical face is superlinear in its length at a fine deflection
    (bead bhn-zoiar). The caller measures how far such a mesh lies from its surface."""
    from OCP.BRepTools import BRepTools  # noqa: PLC0415

    finer = linear_mm
    _mesh_once(shape, finer, free_form_interior_mm)
    for _ in range(REFINEMENTS):
        if _every_face_has_a_triangle(shape):
            return
        BRepTools.Clean_s(shape)
        finer /= 2.0
        interior = None if free_form_interior_mm is None else free_form_interior_mm * finer / linear_mm
        _mesh_once(shape, finer, interior)


def no_triangle(number: int, linear_mm: float) -> MeshError:
    """The refusal of a shape whose face ``number`` (its index in ``sub_shapes``) has no triangle at ``linear_mm``,
    nor at any finer deflection ``mesh_shape`` tried: a sliver too thin to mesh."""
    return MeshError(
        f"face {number} has no triangle at a deflection of {linear_mm:g} mm, nor when meshed finer, down to "
        f"{linear_mm / 2**REFINEMENTS:g} mm: it is a sliver too thin to mesh, so the part isn't exported"
    )


def sub_shapes(shape: Any, kind: str) -> list[Any]:
    """The faces (``"Face"``) or edges (``"Edge"``) of ``shape`` in the order of OCCT's indexed map, each cast to
    its own type: face ``i`` is primitive ``i`` of the face mesh."""
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE  # noqa: PLC0415
    from OCP.TopExp import TopExp  # noqa: PLC0415
    from OCP.TopoDS import TopoDS  # noqa: PLC0415

    found = measure.shape_map()
    TopExp.MapShapes_s(shape, TopAbs_FACE if kind == "Face" else TopAbs_EDGE, found)
    cast = getattr(TopoDS, f"{kind}_s", None) or getattr(TopoDS, kind)
    return [cast(found.FindKey(index)) for index in range(1, found.Extent() + 1)]


def _to_gltf(point: Any) -> tuple[float, float, float]:
    """A point in mm, Z up, as glTF has it, in metres with Y up."""
    return (point.X() / 1000.0 + 0.0, point.Z() / 1000.0 + 0.0, -point.Y() / 1000.0 + 0.0)


def _to_mm(point: Any) -> tuple[float, float, float]:
    """A point in mm, in the part's own frame."""
    return (point.X(), point.Y(), point.Z())


VERTEX_DECIMALS = 6
"""The decimals the print files hold a corner to: two corners of a face's mesh that agree to them are one vertex, as
the 3MF's six decimals take them."""


def rounded_mm(point: Sequence[float]) -> tuple[float, float, float]:
    """A corner in mm as the print files write it, to ``VERTEX_DECIMALS`` decimals, with no negative zero."""
    x, y, z = (round(value, VERTEX_DECIMALS) + 0.0 for value in point)
    return (x, y, z)


def face_triangles(
    face: Any, *, in_mm: bool = False
) -> tuple[list[tuple[float, float, float]], list[tuple[int, int, int]]]:
    """The vertices of ``face``'s triangulation in glTF space, or in mm in the part's frame with ``in_mm``, and its
    triangles wound outward. ``MeshError`` for a face with none."""
    from OCP.BRep import BRep_Tool  # noqa: PLC0415
    from OCP.TopAbs import TopAbs_REVERSED  # noqa: PLC0415
    from OCP.TopLoc import TopLoc_Location  # noqa: PLC0415

    location = TopLoc_Location()
    triangulation = BRep_Tool.Triangulation_s(face, location)
    if triangulation is None or triangulation.NbTriangles() < 1:
        raise MeshError("a face has no triangle")
    trsf = location.Transformation()
    convert = _to_mm if in_mm else _to_gltf
    points = [convert(triangulation.Node(i).Transformed(trsf)) for i in range(1, triangulation.NbNodes() + 1)]
    reversed_face = face.Orientation() == TopAbs_REVERSED
    triangles = []
    for number in range(1, triangulation.NbTriangles() + 1):
        a, b, c = triangulation.Triangle(number).Get()
        triangles.append((a - 1, c - 1, b - 1) if reversed_face else (a - 1, b - 1, c - 1))
    return points, triangles


def face_meshes(
    shape: Any,
) -> list[tuple[list[tuple[float, float, float]], list[tuple[int, int, int]]] | None]:
    """The print files' mesh of ``shape``, one entry per face in B-rep order (``sub_shapes``): ``shape`` meshed in
    place at the deflection of its GLB, and each face's vertices in mm in the part's frame with its triangles wound
    outward, or None for a face with no triangle. The export and the support map both read it, so the map measures
    the triangles the print files hold."""
    mesh_shape(shape, deflection_mm(shape))
    found: list[tuple[list[tuple[float, float, float]], list[tuple[int, int, int]]] | None] = []
    for face in sub_shapes(shape, "Face"):
        try:
            found.append(face_triangles(face, in_mm=True))
        except MeshError:
            found.append(None)
    return found


def edge_polyline(edge: Any, linear_mm: float) -> list[tuple[float, float, float]]:
    """The points of ``edge``, in glTF space, spaced so the polyline stays within ``linear_mm`` of the curve."""
    from OCP.BRepAdaptor import BRepAdaptor_Curve  # noqa: PLC0415
    from OCP.GCPnts import GCPnts_TangentialDeflection  # noqa: PLC0415

    sampled = GCPnts_TangentialDeflection(BRepAdaptor_Curve(edge), ANGULAR_RAD, linear_mm)
    return [_to_gltf(sampled.Value(index)) for index in range(1, sampled.NbPoints() + 1)]


class _Buffer:
    """The binary chunk and the views and accessors that describe it."""

    def __init__(self) -> None:
        self.blob = bytearray()
        self.views: list[dict[str, Any]] = []
        self.accessors: list[dict[str, Any]] = []

    def _view(self, data: bytes, target: int) -> int:
        self.views.append(
            {"buffer": 0, "byteOffset": len(self.blob), "byteLength": len(data), "target": target}
        )
        self.blob += data
        return len(self.views) - 1

    def positions(self, points: list[tuple[float, float, float]]) -> int:
        flat = [value for point in points for value in point]
        view = self._view(struct.pack(f"<{len(flat)}f", *flat), ARRAY_BUFFER)
        columns = list(zip(*points, strict=True))
        low = [struct.unpack("<f", struct.pack("<f", min(column)))[0] for column in columns]
        high = [struct.unpack("<f", struct.pack("<f", max(column)))[0] for column in columns]
        self.accessors.append(
            {
                "bufferView": view,
                "componentType": FLOAT,
                "count": len(points),
                "type": "VEC3",
                "min": low,
                "max": high,
            }
        )
        return len(self.accessors) - 1

    def indices(self, flat: list[int]) -> int:
        view = self._view(struct.pack(f"<{len(flat)}I", *flat), ELEMENT_ARRAY_BUFFER)
        self.accessors.append(
            {"bufferView": view, "componentType": UNSIGNED_INT, "count": len(flat), "type": "SCALAR"}
        )
        return len(self.accessors) - 1


def part_glb(shape: Any, linear_mm: float) -> tuple[bytes, Layout]:
    """The GLB of ``shape`` meshed at ``linear_mm``, and its layout. Two meshes: ``faces``, with one primitive per
    B-rep face, in the order of ``sub_shapes(shape, "Face")``, and ``edges``, with one LINES primitive per edge.
    ``MeshError`` when a face has no triangle or the shape has no edge. The same shape gives the same bytes."""
    mesh_shape(shape, linear_mm)
    buffer = _Buffer()
    faces: list[dict[str, Any]] = []
    for number, face in enumerate(sub_shapes(shape, "Face")):
        try:
            points, triangles = face_triangles(face)
        except MeshError:
            raise no_triangle(number, linear_mm) from None
        faces.append(
            {
                "attributes": {"POSITION": buffer.positions(points)},
                "indices": buffer.indices([index for triangle in triangles for index in triangle]),
                "mode": 4,
            }
        )
    lines = []
    for edge in sub_shapes(shape, "Edge"):
        points = edge_polyline(edge, linear_mm)
        if len(points) < 2:
            continue
        segments = [index for start in range(len(points) - 1) for index in (start, start + 1)]
        lines.append(
            {
                "attributes": {"POSITION": buffer.positions(points)},
                "indices": buffer.indices(segments),
                "mode": LINES,
            }
        )
    if not faces or not lines:
        raise MeshError("the shape has no face or no edge to draw")
    layout = Layout(len(faces), 1, linear_mm)
    document = {
        "asset": {"version": "2.0", "generator": "benchhand-kernel"},
        "scene": 0,
        "scenes": [
            {
                "nodes": [0, 1],
                "extras": {"benchhand": {"linear_deflection_mm": linear_mm, "faces": len(faces)}},
            }
        ],
        "nodes": [{"name": FACES, "mesh": 0}, {"name": EDGES, "mesh": 1}],
        "meshes": [{"name": FACES, "primitives": faces}, {"name": EDGES, "primitives": lines}],
        "accessors": buffer.accessors,
        "bufferViews": buffer.views,
        "buffers": [{"byteLength": len(buffer.blob)}],
    }
    check_nodes(document, len(buffer.blob))
    return pack(document, bytes(buffer.blob)), layout


def write_part_glb(shape: Any, path: Path) -> Layout:
    """Write the GLB of ``shape`` to ``path`` at the deflection ``deflection_mm`` gives, and give its layout."""
    data, layout = part_glb(shape, deflection_mm(shape))
    path.write_bytes(data)
    return layout


@dataclass(frozen=True)
class FaceMesh:
    """The face mesh of a part's GLB in mm, Z up: ``points`` (N, 3), ``triangles`` (M, 3) indices into them, one
    ``groups`` range of triangles for each primitive, and the deflection the mesh was made at."""

    points: Any
    triangles: Any
    groups: list[tuple[int, int]]
    deflection_mm: float


def read_face_mesh(document: dict[str, Any], binary: bytes) -> FaceMesh:
    """The ``faces`` mesh of a part GLB. ``GlbError`` when it has none or its accessors aren't float positions and
    unsigned integer indices."""
    import numpy as np  # noqa: PLC0415 - both kernels install it

    node = next((each for each in document.get("nodes", []) if each.get("name") == FACES), None)
    if node is None or "mesh" not in node:
        raise GlbError("the GLB has no faces mesh")
    check_nodes(document, len(binary))
    points: list[Any] = []
    triangles: list[Any] = []
    groups: list[tuple[int, int]] = []
    offset = triangle_count = 0
    for primitive in document["meshes"][node["mesh"]]["primitives"]:
        positions = _array(document, binary, primitive["attributes"]["POSITION"], np.float32, 3)
        indices = _array(document, binary, primitive["indices"], np.uint32, 3)
        points.append(positions.astype(np.float64))
        triangles.append(indices.astype(np.int64) + offset)
        groups.append((triangle_count, triangle_count + len(indices)))
        offset += len(positions)
        triangle_count += len(indices)
    meters = np.concatenate(points)
    millimetres = np.stack([meters[:, 0], -meters[:, 2], meters[:, 1]], axis=1) * 1000.0
    extras = document.get("scenes", [{}])[0].get("extras", {}).get("benchhand", {})
    return FaceMesh(
        millimetres, np.concatenate(triangles), groups, float(extras.get("linear_deflection_mm", 0.0))
    )


def _array(document: dict[str, Any], binary: bytes, index: int, kind: Any, columns: int) -> Any:
    import numpy as np  # noqa: PLC0415

    accessor = document["accessors"][index]
    view = document["bufferViews"][accessor["bufferView"]]
    if COMPONENT_BYTES.get(accessor["componentType"]) != np.dtype(kind).itemsize:
        raise GlbError(f"accessor {index} doesn't hold {np.dtype(kind).name} values")
    start = view.get("byteOffset", 0) + accessor.get("byteOffset", 0)
    count = accessor["count"] * TYPE_COUNT[accessor["type"]]
    flat = np.frombuffer(binary, dtype=np.dtype(kind).newbyteorder("<"), count=count, offset=start)
    return flat.reshape(-1, columns)
