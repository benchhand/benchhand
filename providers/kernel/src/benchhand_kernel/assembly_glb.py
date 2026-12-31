# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The product and scene GLB of an exported model (spec 016, FR-021, FR-058; spec 006 FR-034, FR-052), on the
standard library only.

``assemble_glb`` merges the verified GLB of each part a tree names into one GLB with the tree's occurrences: a
group node for each tree node, named by its label, and for each leaf a node named by the leaf's identity
(``benchhand_kernel.placement.identity``) that carries the placement and holds a copy of the part's nodes. A mesh
is shared by every occurrence of its part, so a standard part is one definition placed many times (FR-040). Each
node carries ``extras.benchhand``, a mark of the ``viewer/glb-extras`` contract, written from its generated model:
its kind, its tree key, or its part number, instance path and role, and ``hidden``, which is true for a leaf under
a hidden node, as the STEP file marks it. The mark is the assembly writer's alone: a part's node keeps its other
``extras`` in the copy, never a ``benchhand`` one. Nothing of a part is taken but its nodes, meshes, accessors and
buffer views: a material or a texture is left out.

glTF is in metres with Y up, and the tree in millimetres with Z up. The part's own vertices are already in glTF
space (``benchhand_kernel.glb``), so a placement moves into it as ``C M C^-1``, where ``C`` turns (x, y, z)
millimetres into (x, z, -y) / 1000 metres: the rotation becomes ``P R P^T`` and the translation ``P t / 1000``."""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from benchhand_contracts.models.viewer.glb_extras_schema import GlbGroupMark, GlbJointMark, GlbOccurrenceMark
from pydantic import ValidationError

from benchhand_kernel import glb
from benchhand_kernel.placement import Rotation, Vector, identity, is_identity, rigid

KEPT = ("name", "matrix", "translation", "rotation", "scale", "extras")
"""The keys of a part's node that an occurrence's copy keeps. Its ``extras`` lose ``benchhand``: that key is the
assembly writer's mark alone, so no mark a part's GLB carries reads as one of the assembly's."""
MARK = "benchhand"
DIGITS = 9
JOINTS_KEY, JOINTS_LABEL = "joints", "[Joints]"
"""The key and the name of the scene GLB's group of joint frames (spec 006 FR-041), hidden by default (FR-045)."""
_UNITS = {"revolute": "deg", "prismatic": "mm"}


@dataclass(frozen=True)
class _Template:
    nodes: list[dict[str, Any]]
    roots: list[int]
    meshes: dict[int, int]


def to_gltf(rotation: Rotation, translation: Vector) -> list[float]:
    """The column-major glTF matrix of a placement given in millimetres, Z up."""
    p = ((1.0, 0.0, 0.0), (0.0, 0.0, 1.0), (0.0, -1.0, 0.0))
    pr = [[sum(p[i][k] * rotation[k][j] for k in range(3)) for j in range(3)] for i in range(3)]
    moved = [[sum(pr[i][k] * p[j][k] for k in range(3)) for j in range(3)] for i in range(3)]
    shifted = [sum(p[i][k] * translation[k] for k in range(3)) / 1000.0 for i in range(3)]
    column_major = [moved[row][col] for col in range(3) for row in range(3)]
    flat = [*column_major[0:3], 0.0, *column_major[3:6], 0.0, *column_major[6:9], 0.0, *shifted, 1.0]
    return [round(value, DIGITS) + 0.0 for value in flat]


class _Merged:
    """The accumulating GLB: one buffer, and the lists a glTF document holds."""

    def __init__(self) -> None:
        self.nodes: list[dict[str, Any]] = []
        self.meshes: list[dict[str, Any]] = []
        self.accessors: list[dict[str, Any]] = []
        self.views: list[dict[str, Any]] = []
        self.blob = bytearray()

    def add_part(self, document: dict[str, Any], binary: bytes, pn: str) -> _Template:
        """Copy the meshes of a part's GLB into the merge and give the template to place its nodes from."""
        base_view, base_accessor, base_mesh = len(self.views), len(self.accessors), len(self.meshes)
        self.blob += b"\0" * (-len(self.blob) % 4)
        shift = len(self.blob)
        self.blob += binary
        for view in document.get("bufferViews", []):
            self.views.append({**view, "buffer": 0, "byteOffset": shift + view.get("byteOffset", 0)})
        for accessor in document.get("accessors", []):
            self.accessors.append({**accessor, "bufferView": base_view + accessor["bufferView"]})
        for mesh in document.get("meshes", []):
            copied = {**mesh, "primitives": [_primitive(each, base_accessor) for each in mesh["primitives"]]}
            self.meshes.append(_unmark(copied))
        scenes = document.get("scenes", [])
        scene = scenes[document.get("scene", 0)] if scenes else {}
        roots = list(scene.get("nodes", range(len(document.get("nodes", [])))))
        if not roots:
            raise glb.GlbError(f"the GLB of {pn} has no node to place")
        return _Template(
            document.get("nodes", []),
            roots,
            {index: base_mesh + index for index in range(len(document.get("meshes", [])))},
        )

    def add(self, node: dict[str, Any]) -> int:
        self.nodes.append(node)
        return len(self.nodes) - 1

    def clone(self, template: _Template, index: int) -> int:
        """A copy of node ``index`` of a part and, below it, its children."""
        source = template.nodes[index]
        node = {key: source[key] for key in KEPT if key in source}
        _unmark(node)
        if "mesh" in source:
            node["mesh"] = template.meshes[source["mesh"]]
        children = [self.clone(template, child) for child in source.get("children", [])]
        if children:
            node["children"] = children
        return self.add(node)


def _unmark(held: dict[str, Any]) -> dict[str, Any]:
    """``held``, a copied node or mesh, with no ``benchhand`` key in its extras: that mark is the assembly writer's
    alone, and a viewer copies a mesh's extras to its object as it does a node's (PR #1443 review r2)."""
    extras = held.pop("extras", None)
    if isinstance(extras, Mapping) and any(key != MARK for key in extras):
        held["extras"] = {key: value for key, value in extras.items() if key != MARK}
    return held


def _primitive(source: Mapping[str, Any], base: int) -> dict[str, Any]:
    found = {key: value for key, value in source.items() if key not in ("material", "targets")}
    found["attributes"] = {
        name: base + each for name, each in source["attributes"].items() if name == "POSITION"
    }
    if "indices" in source:
        found["indices"] = base + source["indices"]
    return found


def _mark(
    model: type[GlbGroupMark] | type[GlbOccurrenceMark] | type[GlbJointMark], **fields: Any
) -> dict[str, Any]:
    """The ``extras`` of a node: its mark, validated against the generated model of the contract, so a leaf with no
    role or a value the contract refuses is a ``GlbError``, never a node the viewer can't read."""
    try:
        return {"benchhand": model.model_validate(fields).model_dump(mode="json", by_alias=True)}
    except ValidationError as error:
        problems = "; ".join(
            f"{'.'.join(str(at) for at in each['loc'])}: {each['msg']}" for each in error.errors()
        )
        raise glb.GlbError(f"the {fields['kind']} node's mark is refused: {problems}") from None


def _group(merged: _Merged, node: Mapping[str, Any], templates: Mapping[str, _Template], hidden: bool) -> int:
    hidden = hidden or bool(node["hidden"])
    children = [
        _group(merged, child, templates, hidden)
        if "children" in child
        else _leaf(merged, child, templates, hidden)
        for child in node["children"]
    ]
    mark = _mark(GlbGroupMark, kind=glb.GROUP, key=node["key"], hidden=bool(node["hidden"]))
    found: dict[str, Any] = {"name": node["label"], "extras": mark}
    if children:
        found["children"] = children
    return merged.add(found)


def _leaf(merged: _Merged, leaf: Mapping[str, Any], templates: Mapping[str, _Template], hidden: bool) -> int:
    who = identity(leaf)
    rotation, translation = rigid(leaf["placement"], who)
    template = templates[leaf["pn"]]
    found: dict[str, Any] = {
        "name": who,
        "children": [merged.clone(template, root) for root in template.roots],
        "extras": _mark(
            GlbOccurrenceMark,
            kind="occurrence",
            pn=leaf["pn"],
            occurrence=leaf["occurrence"],
            role=leaf.get("role"),
            hidden=hidden,
        ),
    }
    if not is_identity(rotation, translation):
        found["matrix"] = to_gltf(rotation, translation)
    return merged.add(found)


def _placements(root: Mapping[str, Any]) -> Iterator[tuple[str, Sequence[float]]]:
    """Each leaf of the tree ``root`` as its instance path and its placement."""
    stack = [root]
    while stack:
        for child in stack.pop()["children"]:
            if "children" in child:
                stack.append(child)
            else:
                yield child["occurrence"], child["placement"]


def _joint_name(joint: Mapping[str, Any]) -> str:
    """A joint frame's node name: the joint, its type and its limits (spec 006 FR-041)."""
    if joint["type"] not in _UNITS:
        return f"{joint['joint']} ({joint['type']})"
    low, high = joint["range"]
    return f"{joint['joint']} ({joint['type']}, {low:g} to {high:g} {_UNITS[joint['type']]})"


def _joint(merged: _Merged, joint: Mapping[str, Any], placed: Mapping[str, Sequence[float]]) -> int:
    """The node of one joint frame: at the joint's ``origin`` in its parent's placement, turned as the parent is, so
    its ``axis`` is in the node's own frame, and marked with the whole joint. ``GlbError`` when its parent places no
    leaf of the tree."""
    if joint["parent"] not in placed:
        raise glb.GlbError(
            f"the parent of joint {joint['joint']}, {joint['parent']}, is no leaf of the scene"
        )
    rotation, translation = rigid(placed[joint["parent"]], joint["parent"])
    x, y, z = (sum(rotation[i][k] * joint["origin"][k] for k in range(3)) + translation[i] for i in range(3))
    at: Vector = (x, y, z)
    fields = {
        key: joint[key] for key in ("joint", "type", "parent", "child", "axis", "origin", "nominal", "range")
    }
    mark = _mark(GlbJointMark, kind="joint", hidden=True, **fields)
    found: dict[str, Any] = {"name": _joint_name(joint), "extras": mark}
    if not is_identity(rotation, at):
        found["matrix"] = to_gltf(rotation, at)
    return merged.add(found)


def _joints(merged: _Merged, root: Mapping[str, Any], joints: Sequence[Mapping[str, Any]]) -> int:
    """The hidden ``[Joints]`` group of the scene: one joint frame for each of ``joints``, in their order."""
    placed = dict(_placements(root))
    children = [_joint(merged, each, placed) for each in joints]
    mark = _mark(GlbGroupMark, kind=glb.GROUP, key=JOINTS_KEY, hidden=True)
    return merged.add({"name": JOINTS_LABEL, "extras": mark, "children": children})


def assemble_glb(
    root: Mapping[str, Any],
    parts: Mapping[str, tuple[dict[str, Any], bytes]],
    joints: Sequence[Mapping[str, Any]] = (),
) -> bytes:
    """The GLB of the tree ``root``, a tree node as the message carries it, from ``parts``, each part number's GLB
    document and binary chunk. A tree with no leaf, such as an empty product root, gives groups alone: no buffer and
    no binary chunk, since glTF 2.0 allows no buffer of zero bytes. With ``joints``, the scene's joints as the message
    carries them, the root's last child is a hidden ``[Joints]`` group of one joint frame each, which a viewer poses
    the scene from (design-v8.8 M6.3b). ``GlbError`` when a part's GLB has nothing to place, a joint's parent is no
    leaf of ``root``, or the result fails ``glb.check_nodes``; ``PlacementError`` for a placement that isn't rigid."""
    merged = _Merged()
    templates = {pn: merged.add_part(document, binary, pn) for pn, (document, binary) in parts.items()}
    top = _group(merged, root, templates, False)
    if joints:
        merged.nodes[top].setdefault("children", []).append(_joints(merged, root, joints))
    document: dict[str, Any] = {
        "asset": {"version": "2.0", "generator": "benchhand-kernel"},
        "scene": 0,
        "scenes": [{"name": root["label"], "nodes": [top]}],
        "nodes": merged.nodes,
        "meshes": merged.meshes,
        "accessors": merged.accessors,
        "bufferViews": merged.views,
        "buffers": [{"byteLength": len(merged.blob)}] if merged.blob else [],
    }
    glb.check_nodes(document, len(merged.blob))
    return glb.pack({key: value for key, value in document.items() if value != []}, bytes(merged.blob))
