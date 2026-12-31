# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A scene GLB as the kernel's ``assemble`` stage writes one, for the host's tests: a group over one node per
occurrence, each marked with the generated model of ``viewer/glb-extras`` and holding a unit cube, so the viewer
reconciles its marks with the scene (``benchhand_core.viewer.marks``). The fake kernels write theirs with it, from
the scene tree they were sent, and the viewer's tests from the leaves they name. Standard library and the contracts
only: ``fixtures/fake_kernel_provider.py`` imports it in its own process."""

from __future__ import annotations

import json
import struct
from collections.abc import Callable, Mapping, Sequence
from typing import Any, NamedTuple

from benchhand_contracts.models.viewer.glb_extras_schema import GlbGroupMark, GlbJointMark, GlbOccurrenceMark

CUBE_CORNERS = [(x, y, z) for x in (0, 1) for y in (0, 1) for z in (0, 1)]
CUBE_TRIANGLES = [
    (0, 1, 3), (0, 3, 2), (4, 6, 7), (4, 7, 5), (0, 4, 5), (0, 5, 1),
    (2, 3, 7), (2, 7, 6), (0, 2, 6), (0, 6, 4), (1, 5, 7), (1, 7, 3),
]  # fmt: skip

Document = dict[str, Any]


class Leaf(NamedTuple):
    """One occurrence of a GLB: its part number, instance path and role, whether its mark starts it hidden, and its
    placement, a 4x4 row-major matrix in mm, Z up; by default :func:`placement_of` spaces the leaves along x."""

    pn: str
    path: str
    role: str = "make"
    hidden: bool = False
    placement: tuple[float, ...] | None = None


IDENTITY = (1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0)


def placement_of(leaf: Leaf, index: int) -> tuple[float, ...]:
    """The placement of ``leaf``, the ``index``-th of its GLB: its own, or else 2 m along x from the one before."""
    if leaf.placement is not None:
        return leaf.placement
    return (1.0, 0.0, 0.0, 2000.0 * index, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0)


def gltf_matrix(placement: Sequence[float], origin: Sequence[float] = (0.0, 0.0, 0.0)) -> list[float]:
    """The column-major glTF matrix, metres and Y up, of the frame at ``origin`` mm of ``placement``: a point
    (x, y, z) mm, Z up, is (x, z, -y) / 1000 in glTF space, so the rotation's rows and columns are renamed the same way
    and the translation is the placed origin, moved into glTF space."""
    rows = [list(placement[offset : offset + 4]) for offset in (0, 4, 8)]
    at = [sum(rows[i][k] * origin[k] for k in range(3)) + rows[i][3] for i in range(3)]
    axes = ((0, 1.0), (2, 1.0), (1, -1.0))  # glTF axis i is record axis axes[i][0], times axes[i][1]
    turned = [[axes[i][1] * axes[j][1] * rows[axes[i][0]][axes[j][0]] for j in range(3)] for i in range(3)]
    shifted = [axes[i][1] * at[axes[i][0]] / 1000.0 for i in range(3)]
    columns = [[turned[row][col] for row in range(3)] + [0.0] for col in range(3)]
    return [value for column in [*columns, [*shifted, 1.0]] for value in column]


def leaves_of(root: Mapping[str, Any]) -> list[Leaf]:
    """Each leaf of a tree node as a message carries it (``ExportTreeNode`` as JSON), in tree order, hidden when a
    node above it is, as the kernel marks it."""
    found: list[Leaf] = []
    stack: list[tuple[Mapping[str, Any], bool]] = [(root, False)]
    while stack:
        node, above = stack.pop()
        hidden = above or bool(node["hidden"])
        below = []
        for child in node["children"]:
            if "children" in child:
                below.append((child, hidden))
            else:
                found.append(
                    Leaf(
                        child["pn"],
                        child["occurrence"],
                        child.get("role", ""),
                        hidden,
                        tuple(child["placement"]),
                    )
                )
        stack.extend(reversed(below))
    return found


def _occurrence(leaf: Leaf) -> dict[str, Any]:
    mark = GlbOccurrenceMark.model_validate(
        {
            "kind": "occurrence",
            "pn": leaf.pn,
            "occurrence": leaf.path,
            "role": leaf.role,
            "hidden": leaf.hidden,
        }
    )
    return {"benchhand": mark.model_dump(mode="json")}


def joint_frames(
    joints: Sequence[Mapping[str, Any]], placed: Mapping[str, Sequence[float]]
) -> list[dict[str, Any]]:
    """The hidden ``[Joints]`` group of ``joints``, the scene's joints as a message carries them (``ExportTree``'s),
    then one node per joint marked with it, at its origin in its parent's placement of ``placed``, as the kernel
    writes them: the group's children are the nodes after it."""
    group = GlbGroupMark.model_validate({"kind": "group", "key": "joints", "hidden": True})
    nodes: list[dict[str, Any]] = [
        {"name": "[Joints]", "extras": {"benchhand": group.model_dump(mode="json")}}
    ]
    for each in joints:
        mark = GlbJointMark.model_validate({"kind": "joint", **each, "hidden": True})
        nodes.append(
            {
                "name": each["joint"],
                "matrix": gltf_matrix(placed[each["parent"]], each["origin"]),
                "extras": {"benchhand": mark.model_dump(mode="json")},
            }
        )
    return nodes


def scene_document(
    leaves: Sequence[Leaf], joints: Sequence[Mapping[str, Any]] = ()
) -> tuple[Document, bytes]:
    """The JSON and binary chunk of the GLB of ``leaves``: a group, then one node per leaf that holds the cube, at
    its placement (:func:`placement_of`), and with ``joints`` the group's last child, the ``[Joints]`` group of
    :func:`joint_frames`. No material and no normals, as in the kernel's own GLB."""
    positions = b"".join(struct.pack("<3f", *corner) for corner in CUBE_CORNERS)
    indices = b"".join(struct.pack("<H", index) for triangle in CUBE_TRIANGLES for index in triangle)
    group = GlbGroupMark.model_validate({"kind": "group", "key": "product", "hidden": False})
    nodes: list[dict[str, Any]] = [
        {
            "name": "product",
            "children": list(range(1, len(leaves) + 1)),
            "extras": {"benchhand": group.model_dump(mode="json")},
        }
    ]
    placed = {leaf.path: placement_of(leaf, index) for index, leaf in enumerate(leaves)}
    for leaf in leaves:
        node: dict[str, Any] = {
            "name": leaf.pn if leaf.path == leaf.pn.lower() else f"{leaf.pn}@{leaf.path}",
            "mesh": 0,
            "extras": _occurrence(leaf),
        }
        if placed[leaf.path] != IDENTITY:
            node["matrix"] = gltf_matrix(placed[leaf.path])
        nodes.append(node)
    if joints:
        at = len(nodes)
        frames = joint_frames(joints, placed)
        frames[0]["children"] = list(range(at + 1, at + len(frames)))
        nodes[0]["children"].append(at)
        nodes.extend(frames)
    document = {
        "asset": {"version": "2.0"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": nodes,
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "indices": 1}]}],
        "accessors": [
            {
                "bufferView": 0,
                "componentType": 5126,
                "count": 8,
                "type": "VEC3",
                "min": [0, 0, 0],
                "max": [1, 1, 1],
            },
            {"bufferView": 1, "componentType": 5123, "count": 36, "type": "SCALAR"},
        ],
        "bufferViews": [
            {"buffer": 0, "byteOffset": 0, "byteLength": len(positions)},
            {"buffer": 0, "byteOffset": len(positions), "byteLength": len(indices)},
        ],
        "buffers": [{"byteLength": len(positions + indices)}],
    }
    return document, positions + indices


def pack(document: Document, blob: bytes, *, declared: int | None = None) -> bytes:
    """A GLB 2.0 file of ``document`` and ``blob``; with ``declared`` its binary chunk declares that many bytes."""
    text = json.dumps(document).encode()
    text += b" " * (-len(text) % 4)
    blob += b"\0" * (-len(blob) % 4)
    length = len(blob) if declared is None else declared
    body = struct.pack("<II", len(text), 0x4E4F534A) + text + struct.pack("<II", length, 0x004E4942) + blob
    return struct.pack("<III", 0x46546C67, 2, 12 + len(body)) + body


def product_glb(leaves: Sequence[Leaf] | None = None) -> bytes:
    """The GLB of ``leaves``; by default two make occurrences, of LMP-0001 and LMP-0004."""
    named = [Leaf(pn, pn.lower()) for pn in ("LMP-0001", "LMP-0004")] if leaves is None else list(leaves)
    return pack(*scene_document(named))


def wrong_role(document: Document) -> None:
    """The first occurrence marked with another role than the scene gives it."""
    mark = document["nodes"][1]["extras"]["benchhand"]
    mark["role"] = "context" if mark["role"] != "context" else "make"


def phantom(document: Document) -> None:
    """One more occurrence, of a part the scene doesn't place, beside the others."""
    document["nodes"][0]["children"].append(len(document["nodes"]))
    document["nodes"].append(
        {"name": "LMP-0999@ghost", "mesh": 0, "extras": _occurrence(Leaf("LMP-0999", "ghost"))}
    )


def nested(document: Document) -> None:
    """The first occurrence holding a node copied from a part GLB that still carries that part's own occurrence mark,
    as a kernel that copies a part's ``extras`` whole writes it."""
    owner = document["nodes"][1]
    copied = {"name": "faces", "mesh": 0, "extras": _occurrence(Leaf("LMP-0999", "ghost"))}
    owner["children"] = [len(document["nodes"])]
    document["nodes"].append(copied)


def unmarked(document: Document) -> None:
    """A triangle of the cube's mesh with no mark, at the top of the scene beside the product group."""
    document["scenes"][0]["nodes"].append(len(document["nodes"]))
    document["nodes"].append({"name": "stray", "mesh": 0})


def meshless(document: Document) -> None:
    """The first occurrence with its mark intact and no mesh, so the page would list a part that draws nothing."""
    del document["nodes"][1]["mesh"]


def coerced(document: Document) -> None:
    """The first occurrence's ``hidden`` flag given as ``0``, which a coercing reader takes for false and the page
    refuses."""
    document["nodes"][1]["extras"]["benchhand"]["hidden"] = 0


def scalar_child(document: Document) -> None:
    """The first occurrence's sole child, an unmarked node with the cube, given as a bare index, not a list."""
    document["nodes"][1]["children"] = len(document["nodes"])
    document["nodes"].append({"name": "faces", "mesh": 0})


TAMPERED: dict[str, Callable[[Document], None]] = {
    "wrong-role": wrong_role,
    "phantom": phantom,
    "nested-mark": nested,
    "unmarked": unmarked,
    "mark-without-mesh": meshless,
    "hidden-0": coerced,
    "scalar-child": scalar_child,
}
"""The ways a correctly hashed scene GLB fails to depict its scene, by name (PR #1443 reviews r1 and r2)."""

_GHOST = _occurrence(Leaf("LMP-0999", "ghost"))


def scene_wrapper_mark(document: Document) -> None:
    """An occurrence mark on the scene, not on a node: three.js copies it to the scene's object, which the page
    must never take for an occurrence."""
    document["scenes"][0]["extras"] = dict(_GHOST)


def mesh_mark(document: Document, owner: int) -> None:
    """Node ``owner``'s cube moved to an unmarked child node, whose mesh, a copy of the cube, carries an occurrence
    mark in its own extras. The scene draws as before; three.js copies the mark to the child's object."""
    del document["nodes"][owner]["mesh"]
    document["nodes"][owner]["children"] = [len(document["nodes"])]
    document["nodes"].append({"name": "faces", "mesh": len(document["meshes"])})
    document["meshes"].append({**document["meshes"][0], "extras": dict(_GHOST)})


def scene_glb(
    root: Mapping[str, Any], tampered: str | None = None, joints: Sequence[Mapping[str, Any]] = ()
) -> bytes:
    """The GLB of the scene tree ``root`` as a message carries it, with the frames of ``joints``, tampered as
    ``TAMPERED[tampered]`` when given."""
    document, blob = scene_document(leaves_of(root), joints)
    if tampered is not None:
        TAMPERED[tampered](document)
    return pack(document, blob)
