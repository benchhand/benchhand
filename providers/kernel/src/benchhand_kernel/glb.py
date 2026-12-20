# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The GLB container of the kernel providers (spec 016, FR-023, FR-024, FR-058; research R7), on the standard
library only.

``unpack`` splits a binary glTF into its JSON document and its one binary chunk, and ``pack`` writes them back the
same way every time: JSON with sorted keys and no spaces, padded with spaces to four bytes, and the binary chunk
padded with zeros. ``check_nodes`` is the node check of IR-158: a node that names a mesh must name one that exists
and holds at least one primitive, whose accessors lie inside the binary chunk, and a node with no mesh must have
children or be marked as a group. A GLB that fails it is never written or read on."""

from __future__ import annotations

import json
import struct
from typing import Any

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


class GlbError(ValueError):
    """A file that isn't a GLB this module reads, or one whose nodes fail ``check_nodes``."""


def _pad(data: bytes, fill: bytes) -> bytes:
    return data + fill * (-len(data) % 4)


def unpack(data: bytes) -> tuple[dict[str, Any], bytes]:
    """The JSON document and the binary chunk (empty when there is none) of the GLB ``data``."""
    if len(data) < HEADER.size + CHUNK.size:
        raise GlbError("the file is too short for a GLB")
    magic, version, length = HEADER.unpack_from(data)
    if magic != MAGIC or version != VERSION or length != len(data):
        raise GlbError("the file isn't a version 2 GLB of the length its header gives")
    document: dict[str, Any] | None = None
    binary = b""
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
        if kind == JSON_CHUNK and document is None:
            try:
                document = json.loads(body.decode("utf-8"))
            except ValueError as error:
                raise GlbError(f"the JSON chunk doesn't parse: {error}") from None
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


def _check_accessor(document: dict[str, Any], index: Any, length: int, where: str) -> None:
    accessors, views = _list(document, "accessors"), _list(document, "bufferViews")
    if not isinstance(index, int) or isinstance(index, bool) or not 0 <= index < len(accessors):
        raise GlbError(f"{where} names accessor {index!r}, which doesn't exist")
    accessor = accessors[index]
    view = accessor.get("bufferView")
    if not isinstance(view, int) or isinstance(view, bool) or not 0 <= view < len(views):
        raise GlbError(f"{where}: accessor {index} has no buffer view")
    unit = COMPONENT_BYTES.get(accessor.get("componentType"), 0) * TYPE_COUNT.get(accessor.get("type"), 0)
    count = accessor.get("count")
    if not unit or not isinstance(count, int) or count < 1:
        raise GlbError(f"{where}: accessor {index} has no element type or no elements")
    end = views[view].get("byteOffset", 0) + accessor.get("byteOffset", 0) + unit * count
    if end > length:
        raise GlbError(f"{where}: accessor {index} runs past the binary chunk")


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
    is a group, and the meshes' accessors lie inside a binary chunk of ``binary_length`` bytes (IR-158)."""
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
        elif not children and node.get("extras", {}).get("benchhand", {}).get("kind") != GROUP:
            raise GlbError(f"{where} has no mesh")
