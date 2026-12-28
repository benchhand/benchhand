# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Whether a scene GLB depicts the scene a build pinned (M6.3a; PR #1443 review r1).

A GLB whose sha256 the ``assemble`` stage verified is the kernel's file, not proof that it shows the scene. The
viewer reads each node's ``extras.benchhand`` mark (``viewer/glb-extras``) and nothing else, so the page is only as
true as the marks. :func:`mark_problem` walks the nodes the GLB's scene reaches and holds them to the scene:

- every mark is whole by the contract, and no node inside an occurrence carries one, so no part's own GLB can
  slip an occurrence of its own into the assembly;
- every node with a mesh is an occurrence or inside one, so no geometry shows that no occurrence owns, and a
  role's switch hides every mesh of that role;
- every occurrence owns at least one mesh, and every mesh a node names is one the GLB holds, with primitives to
  draw, so no occurrence is listed that draws nothing and no reference stops the page loading;
- every mark is read as the page reads it, with no coercion (``hidden: 0`` is no boolean), and every node's
  ``children`` is a list (PR #1443 review r2);
- no node is reached twice, so an occurrence's geometry isn't drawn in two places;
- the occurrences, each as its ``(occurrence, pn, role, hidden)``, are the scene's, as many of each, no more and
  no fewer;
- the joint frames, each mark whole, are the scene's joints, one each, no more and no fewer (M6.3b), so the
  viewer poses no joint the scene doesn't have, and from no other axis, origin or range than the record's;
- each joint frame is a leaf of the hidden ``[Joints]`` group, with no mesh and no children (PR #1464 review r1);
- each occurrence's world matrix, the product of its node's and its ancestors' transforms as three.js composes
  them, is the one its placement gives it, and each joint frame's the one its parent's placement gives its
  ``origin``, to the kernel's rounding (:mod:`~benchhand_core.viewer.frames`; PR #1464 review r1). The page turns a
  joint about its parent occurrence's world matrix, so a GLB that keeps every mark and drops a rotation would
  otherwise turn the child about another axis.

:func:`scene_marks` gives the scene's own list from the tree the ``assemble`` stage was sent: each leaf's instance
path, part number, role and placement, and ``hidden`` when any node above it is hidden, as the kernel marks it.
:func:`scene_joints` gives the joint marks of the tree's ``joints``, each hidden, as the kernel writes them under
the hidden ``[Joints]`` group."""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Mapping, Sequence
from typing import NamedTuple

from benchhand_contracts.models.provider.protocol_schema import ExportTree, ExportTreeLeaf, ExportTreeNode
from benchhand_contracts.models.viewer.glb_extras_schema import (
    GlbGroupMark,
    GlbJointMark,
    GlbMark,
    GlbOccurrenceMark,
)
from pydantic import ValidationError

from benchhand_core.viewer.frames import IDENTITY, Matrix, local, near, pinned, product, rigid

__all__ = ["SceneMark", "mark_problem", "scene_joints", "scene_marks"]

_MARK = "benchhand"
_NAME_MAX = 64
_JOINTS = "joints"
"""The key of the scene GLB's group of joint frames, as ``benchhand_kernel.assembly_glb.JOINTS_KEY`` writes it."""


class _Shown(NamedTuple):
    """What an occurrence's mark says of it: its instance path, part number, role, and whether it starts hidden."""

    occurrence: str
    pn: str
    role: str
    hidden: bool


class SceneMark(NamedTuple):
    """One occurrence as the viewer shows it: its instance path, part number, role, whether it starts hidden, and its
    placement, the leaf's 4x4 row-major matrix in mm, Z up."""

    occurrence: str
    pn: str
    role: str
    hidden: bool
    placement: tuple[float, ...]

    def shown(self) -> _Shown:
        return _Shown(self.occurrence, self.pn, self.role, self.hidden)


def scene_marks(root: ExportTreeNode) -> list[SceneMark]:
    """The mark of each leaf of the tree ``root``, in tree order, ``hidden`` when a node above it is."""
    found: list[SceneMark] = []
    stack: list[tuple[ExportTreeNode, bool]] = [(root, False)]
    while stack:
        node, above = stack.pop()
        hidden = above or node.hidden
        below: list[tuple[ExportTreeNode, bool]] = []
        for child in node.children:
            if isinstance(child, ExportTreeLeaf):
                role = child.role.value if child.role is not None else ""
                found.append(SceneMark(child.occurrence, child.pn, role, hidden, tuple(child.placement)))
            else:
                below.append((child, hidden))
        stack.extend(reversed(below))
    return found


def _named(index: int, node: Mapping[str, object]) -> str:
    name = node.get("name")
    return f"node {index}" + (f" ({str(name)[:_NAME_MAX]!r})" if isinstance(name, str) else "")


class _Refused(Exception):
    """Why the GLB's nodes can't be shown as the scene: the clause after "the scene GLB"."""


def _roots(document: Mapping[str, object]) -> list[object]:
    scenes, chosen = document.get("scenes"), document.get("scene", 0)
    if not isinstance(scenes, list) or not isinstance(chosen, int) or not 0 <= chosen < len(scenes):
        raise _Refused("names no scene to show")
    scene = scenes[chosen]
    roots = scene.get("nodes", []) if isinstance(scene, dict) else None
    if not isinstance(roots, list):
        raise _Refused("has a scene whose nodes aren't a list")
    return roots


def _read(raw: object, where: str) -> GlbMark:
    try:
        return GlbMark.model_validate_json(json.dumps(raw), strict=True)
    except ValidationError as refused:
        first = refused.errors()[0]
        at = ".".join(str(each) for each in first["loc"])
        raise _Refused(
            f"marks {where} with a mark viewer/glb-extras refuses ({at}: {first['msg']})"
        ) from None


def _mark_of(node: Mapping[str, object]) -> object:
    extras = node.get("extras")
    return extras.get(_MARK) if isinstance(extras, dict) else None


def _node(nodes: list[object], index: object, seen: set[int]) -> tuple[int, Mapping[str, object]]:
    """Node ``index`` of ``nodes``, once: refused when the GLB doesn't hold it or reaches it again."""
    if not isinstance(index, int) or isinstance(index, bool) or not 0 <= index < len(nodes):
        raise _Refused(f"names the node {str(index)[:_NAME_MAX]}, which it doesn't hold")
    node = nodes[index]
    if not isinstance(node, dict):
        raise _Refused(f"names the node {index}, which isn't an object")
    if index in seen:
        raise _Refused(f"reaches node {index} twice, so its geometry would show in two places")
    seen.add(index)
    return index, node


def _check_mesh(meshes: list[object], node: Mapping[str, object], where: str) -> None:
    """Refused when the mesh ``node`` names isn't one the GLB holds, with primitives to draw."""
    index = node["mesh"]
    if not isinstance(index, int) or isinstance(index, bool) or not 0 <= index < len(meshes):
        raise _Refused(f"has {where} name the mesh {str(index)[:_NAME_MAX]}, which it doesn't hold")
    mesh = meshes[index]
    primitives = mesh.get("primitives") if isinstance(mesh, dict) else None
    if not isinstance(primitives, list) or not primitives:
        raise _Refused(f"has {where} name the mesh {index}, which has no primitives to draw")


def _owner(
    held_node: tuple[int, Mapping[str, object]], owner: str | None, world: Matrix, found: list[_Found]
) -> tuple[str | None, GlbMark | None]:
    """The occurrence that owns ``node`` and what is below it: ``owner``, or the node's own when it is an
    occurrence, whose mark joins ``found``, as a joint frame's does, and the node's mark. Refused when its mark or its
    geometry is. ``world`` is the node's world matrix."""
    index, node = held_node
    where, raw = _named(index, node), _mark_of(node)
    if raw is not None and owner is not None:
        raise _Refused(
            f"marks {where} inside the occurrence {owner}, and only the assembly's own nodes carry a mark"
        )
    held = None if raw is None else _read(raw, where)
    if held is not None and isinstance(held.root, GlbOccurrenceMark):
        mark = held.root
        owner = mark.occurrence
        found.append(_Found(_Shown(mark.occurrence, mark.pn, mark.role.value, mark.hidden), world))
    if "mesh" in node and owner is None:
        raise _Refused(f"has geometry at {where} that no occurrence owns")
    return owner, held


class _Found(NamedTuple):
    """A mark the GLB's scene reaches, an occurrence's or a joint frame's, and its node's world matrix."""

    mark: _Shown | GlbJointMark
    world: Matrix


class _Step(NamedTuple):
    """A node the walk has yet to read: its index, the occurrence above it, its parent's world matrix, and whether its
    parent is the hidden group of joint frames."""

    at: object
    owner: str | None
    above: Matrix
    in_joints: bool


def _world(step: _Step, node: Mapping[str, object], where: str) -> Matrix:
    own = local(node)
    if isinstance(own, str):
        raise _Refused(f"gives {where} a {own} that isn't the numbers glTF gives it")
    if not rigid(node, own):
        raise _Refused(f"gives {where} a transform that isn't a rigid placement: a scale or a shear")
    return product(step.above, own)


def _frame(step: _Step, node: Mapping[str, object], where: str, mark: GlbJointMark) -> None:
    """Refused unless the joint frame ``node`` is a leaf of the hidden group of joint frames."""
    if not step.in_joints:
        raise _Refused(f"has the joint frame of {mark.joint} at {where}, outside the hidden [Joints] group")
    if "mesh" in node or node.get("children", []) != []:
        raise _Refused(
            f"gives the joint frame of {mark.joint} at {where} a mesh or children, and it is a leaf"
        )


def _joints_group(held: GlbMark | None) -> bool:
    return (
        held is not None
        and isinstance(held.root, GlbGroupMark)
        and held.root.key == _JOINTS
        and held.root.hidden
    )


def _visit(
    document: tuple[list[object], list[object]], step: _Step, seen: set[int], found: list[_Found]
) -> tuple[list[_Step], str | None]:
    """The nodes below ``step``'s node, to read next, and the occurrence that draws a mesh at it, if any."""
    nodes, meshes = document
    index, node = _node(nodes, step.at, seen)
    where = _named(index, node)
    world = _world(step, node, where)
    owner, held = _owner((index, node), step.owner, world, found)
    if held is not None and isinstance(held.root, GlbJointMark):
        _frame(step, node, where, held.root)
        found.append(_Found(held.root, world))
    if "mesh" in node:
        _check_mesh(meshes, node, where)
    children = node.get("children", [])
    if not isinstance(children, list):
        raise _Refused(f"gives {where} children that aren't a list")
    below = [_Step(child, owner, world, _joints_group(held)) for child in children]
    return below, owner if "mesh" in node else None


def _walk(document: Mapping[str, object]) -> list[_Found]:
    """The occurrence and joint marks the GLB's scene reaches, in order, each with its node's world matrix; refused
    when its nodes can't be shown as the scene."""
    nodes, meshes, roots = document.get("nodes", []), document.get("meshes", []), _roots(document)
    if not isinstance(nodes, list) or not isinstance(meshes, list):
        raise _Refused("has nodes or meshes that aren't a list")
    found: list[_Found] = []
    seen: set[int] = set()
    drawn: set[str] = set()
    stack = [_Step(each, None, IDENTITY, False) for each in reversed(roots)]
    while stack:
        below, drawing = _visit((nodes, meshes), stack.pop(), seen, found)
        if drawing is not None:
            drawn.add(drawing)
        stack.extend(reversed(below))
    bare = next(
        (each.mark for each in found if isinstance(each.mark, _Shown) and each.mark.occurrence not in drawn),
        None,
    )
    if bare is not None:
        raise _Refused(f"marks the occurrence {_shown(bare)}, which holds no mesh to draw")
    return found


def _shown(mark: _Shown) -> str:
    return f"{mark.occurrence} ({mark.pn}, {mark.role}{', hidden' if mark.hidden else ''})"


def scene_joints(tree: ExportTree) -> list[GlbJointMark]:
    """The joint mark of each joint of ``tree``, in its order, hidden, as the kernel writes it in the scene GLB."""
    return [
        GlbJointMark.model_validate({"kind": "joint", **each.model_dump(mode="json"), "hidden": True})
        for each in tree.joints or ()
    ]


def _joint_problem(found: Sequence[GlbJointMark], expected: Sequence[GlbJointMark]) -> str | None:
    """Why the joint marks ``found`` aren't the scene's joints ``expected``, one each, or None when they are."""
    keyed = Counter(each.model_dump_json() for each in found)
    wanted = {each.joint: each.model_dump_json() for each in expected}
    for each in found:
        if keyed[each.model_dump_json()] > 1:
            return f"marks the joint {each.joint} twice"
        if each.joint not in wanted:
            return f"marks the joint {each.joint}, which the scene doesn't hold"
        if wanted[each.joint] != each.model_dump_json():
            return f"marks the joint {each.joint} otherwise than the scene has it"
    named = {each.joint for each in found}
    missing = next((each.joint for each in expected if each.joint not in named), None)
    return None if missing is None else f"has no joint frame of {missing}, which the scene holds"


def _occurrence_problem(found: Sequence[_Shown], expected: Sequence[_Shown]) -> str | None:
    """Why the occurrence marks ``found`` aren't the scene's ``expected``, as many of each, or None when they are."""
    extra, missing = Counter(found) - Counter(expected), Counter(expected) - Counter(found)
    for each in found:
        if extra[each]:
            told = next((want for want in expected if want.occurrence == each.occurrence), None)
            if told is not None and told != each:
                return f"marks the occurrence {_shown(each)}, where the scene has {_shown(told)}"
            return f"marks the occurrence {_shown(each)}, which the scene doesn't hold"
    for each in expected:
        if missing[each]:
            return f"has no occurrence {_shown(each)}, which the scene holds"
    return None


def _placement_problem(found: Sequence[_Found], expected: Sequence[SceneMark]) -> str | None:
    """Why a node of ``found``, whose marks are the scene's, isn't where the scene puts it, or None when each is: an
    occurrence where its placement puts it, and a joint frame at its ``origin`` in its parent's placement, turned as
    the parent is."""
    placed = {each.occurrence: each.placement for each in expected}
    for mark, world in found:
        if isinstance(mark, _Shown) and not near(world, pinned(placed[mark.occurrence])):
            return f"places the occurrence {_shown(mark)} elsewhere than the scene does"
        if isinstance(mark, GlbJointMark) and mark.parent not in placed:
            return f"has the joint frame of {mark.joint} on {mark.parent[:_NAME_MAX]}, which the scene doesn't place"
        if isinstance(mark, GlbJointMark) and not near(world, pinned(placed[mark.parent], mark.origin)):
            return f"places the joint frame of {mark.joint} elsewhere than the scene does"
    return None


def mark_problem(
    document: Mapping[str, object], expected: Sequence[SceneMark], joints: Sequence[GlbJointMark] = ()
) -> str | None:
    """Why the GLB's JSON ``document`` doesn't show the scene whose occurrences are ``expected`` and whose joints are
    ``joints``, or None when it does: the clause after "the scene GLB"."""
    try:
        found = _walk(document)
    except _Refused as refused:
        return str(refused)
    shown = [each.mark for each in found if isinstance(each.mark, _Shown)]
    framed = [each.mark for each in found if isinstance(each.mark, GlbJointMark)]
    return (
        _occurrence_problem(shown, [each.shown() for each in expected])
        or _joint_problem(framed, joints)
        or _placement_problem(found, expected)
    )
