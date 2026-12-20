# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The product and scene tree message of the assemble stage (spec 016 FR-021, FR-058's host half; research R14
and R17; spec 006 plan M6).

``assembly_tree`` and ``part_tree`` build one ``ExportTree`` for an exported model, an assembly or a single part,
from spec 006's resolver (``record.rules.roles``): its roles, context groups, purchased classes and tree paths.
They invent no grouping of their own, and refer to ``Records.Assembly`` and ``Records.Part`` fields as they are.
The product tree leaves out the check scene's context parts, kit tools and reference geometry; the scene tree
holds them (FR-035, FR-048).

How the resolver's values become the contract's:

- A node's ``key`` is a subassembly's id. A reserved group has a bracketed name, which the contract's slug
  pattern refuses, so its key is ``group-`` and the name in lower case, joined by hyphens (``[Bearings and
  shafts]`` is ``group-bearings-and-shafts``), and its ``label`` is the bracketed name. A subassembly whose id
  would give a sibling the same key is refused, so a key stays unique among its siblings.
- A leaf's ``occurrence`` is the occurrence's id. An implicit occurrence's id is its part number, which the slug
  pattern refuses, so its leaf carries the part number in lower case. The provider reads the identity of FR-052
  from the leaf: a leaf whose ``occurrence`` is its ``pn`` in lower case is an implicit occurrence with the
  identity ``PN``, and any other leaf has ``PN@occurrence``. An explicit occurrence whose id is its own part number
  in lower case would read as the implicit one, and one whose id equals the lower case part number of an implicit
  occurrence would share its leaf's ``occurrence``, so both are refused and the two readings never meet.
- A leaf's ``placement`` is the composed placement of FR-012 as a 4×4 row-major matrix in mm.
- The kit, ``[Tooling]``, ``[Reference]`` and ``[Neighbours]`` are hidden (spec 006 FR-045), and every other node
  is visible. ``[Joints]``, ``[Poses]``, ``[Envelopes]``, ``[Findings]`` and ``[Construction]`` come from later
  specs and are not in this message.
- The product tree's root has the key ``product`` and the scene tree's root ``scene``, each labelled with the
  model name. The scene's ``[Product]`` group holds the product tree's groups, then come ``[Context]``, split as
  FR-041 orders it and left out when empty, and ``[Tooling]``.

A record the resolver can't place, a tree past the bounds of ``kernel_tree_bounds`` or a value the contract
refuses is refused with ``kernel.tree_refused`` before anything is dispatched. Nothing is guessed."""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Iterator, Mapping
from typing import Any, Final

from benchhand_contracts import kernel_tree_bounds
from benchhand_contracts.models.provider.protocol_schema import ExportTree, ExportTreeLeaf
from benchhand_contracts.models.record.assembly_schema import ContextGroup, Role
from pydantic import ValidationError

from benchhand_core.record.model import Assembly, Part
from benchhand_core.record.rules.assembly import Inventory, inventory
from benchhand_core.record.rules.pose import NetPose, net_pose
from benchhand_core.record.rules.roles import (
    CONTEXT_GROUP,
    KIT_GROUP,
    PRODUCT_GROUP,
    TOOLING_GROUP,
    ResolvedOccurrence,
    TreeNode,
    TreePath,
    product_tree_groups,
    resolve_occurrences,
)

KERNEL_TREE_REFUSED = "kernel.tree_refused"

PRODUCT_ROOT: Final = "product"
SCENE_ROOT: Final = "scene"
CONTEXT_ORDER: Final = (
    ContextGroup.mounting,
    ContextGroup.existing,
    ContextGroup.neighbours,
    ContextGroup.reference,
)
"""The context groups in the order of spec 006 FR-041."""
HIDDEN_GROUPS: Final = frozenset({KIT_GROUP.key, TOOLING_GROUP.key, "[Reference]", "[Neighbours]"})
"""The groups that the files mark hidden by default (spec 006 FR-045), by their bracketed name."""

_SINGLE_PART_SUBASSEMBLY = "part"

Node = dict[str, Any]


class TreeRefusedError(Exception):
    """A model that has no tree to send: a record the resolver can't place, an occurrence with no part record, a
    key or label the contract refuses, or a tree past a bound. Nothing has been dispatched."""

    code = KERNEL_TREE_REFUSED


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def _key(node: TreeNode) -> str:
    """A subassembly's id, or ``group-`` and the slug of a group's bracketed name."""
    return f"group-{_slug(node.key)}" if node.key.startswith("[") else node.key


def _make_node(key: str, label: str, hidden: bool = False) -> Node:
    return {"key": key, "label": label, "hidden": hidden, "children": []}


def _group_node(node: TreeNode) -> Node:
    return _make_node(_key(node), node.label, hidden=node.key in HIDDEN_GROUPS)


def _matrix(pose: NetPose) -> list[float]:
    """The pose as a 4×4 row-major matrix: the rotation of the unit quaternion (w, x, y, z), then the translation."""
    w, x, y, z = pose.rotation or (1.0, 0.0, 0.0, 0.0)
    tx, ty, tz = (float(value) for value in pose.translation)
    return [
        1 - 2 * (y * y + z * z), 2 * (x * y - w * z), 2 * (x * z + w * y), tx,
        2 * (x * y + w * z), 1 - 2 * (x * x + z * z), 2 * (y * z - w * x), ty,
        2 * (x * z - w * y), 2 * (y * z + w * x), 1 - 2 * (x * x + y * y), tz,
        0.0, 0.0, 0.0, 1.0,
    ]  # fmt: skip


def _placement(placed: Inventory, ident: str) -> list[float]:
    chain = placed.placements.get(ident)
    pose = net_pose(chain) if chain is not None else None
    matrix = _matrix(pose) if pose is not None else None
    if matrix is None or not all(math.isfinite(value) for value in matrix):
        raise TreeRefusedError(f"occurrence {ident} has no composed placement in the assembly frame")
    return matrix


def _leaf(placed: Inventory, found: ResolvedOccurrence) -> Node:
    explicit = placed.occurrences[found.id].explicit
    if explicit and found.id == found.pn.lower():
        raise TreeRefusedError(
            f"the explicit occurrence {found.id} reads as the implicit occurrence of {found.pn}, so its identity "
            f"{found.pn}@{found.id} would be lost"
        )
    return {
        "occurrence": found.id if explicit else found.pn.lower(),
        "pn": found.pn,
        "placement": _placement(placed, found.id),
    }


def _attach(index: dict[TreePath, Node], root: Node, path: TreePath, node: Node) -> None:
    """``node`` under the group of ``path``'s parent, which an earlier path of the list made, or the root."""
    parent = index.get(path[:-1]) if len(path) > 1 else root
    if parent is None:
        raise TreeRefusedError(f"the group {node['label']} has no parent group in the tree")
    if any(child["key"] == node["key"] for child in parent["children"] if "children" in child):
        raise TreeRefusedError(f"two siblings share the key {node['key']}")
    parent["children"].append(node)
    index[path] = node


def _grow(root: Node, groups: Iterable[TreePath], leaves: Iterable[tuple[TreePath, Node]]) -> Node:
    """Each group under its parent, in order, then each leaf under its group."""
    index: dict[TreePath, Node] = {}
    for path in groups:
        _attach(index, root, path, _group_node(path[-1]))
    for path, leaf in leaves:
        holder = index.get(path)
        if holder is None:
            raise TreeRefusedError(f"no group holds the leaf {leaf['occurrence']}")
        holder["children"].append(leaf)
    return root


def _leaves(root: Node) -> Iterator[Node]:
    stack = [root]
    while stack:
        for child in stack.pop()["children"]:
            if "children" in child:
                stack.append(child)
            else:
                yield child


def _check_leaves(roots: Iterable[Node]) -> None:
    """A leaf's ``occurrence`` is unique within a tree, so an implicit and an explicit occurrence never read alike."""
    for root in roots:
        seen: set[str] = set()
        for leaf in _leaves(root):
            if leaf["occurrence"] in seen:
                raise TreeRefusedError(f"two leaves name the occurrence {leaf['occurrence']}")
            seen.add(leaf["occurrence"])


def _context_groups(resolved: Mapping[str, ResolvedOccurrence]) -> list[TreePath]:
    """``[Context]`` and each of its groups that holds an occurrence, in FR-041's order, then ``[Tooling]``."""
    held = {found.context_group: found.scene_path[:2] for found in resolved.values() if found.context_group}
    groups: list[TreePath] = []
    if held:
        groups.append((CONTEXT_GROUP,))
        groups += [held[group] for group in CONTEXT_ORDER if group in held]
    if any(found.scene_path[0] == TOOLING_GROUP for found in resolved.values()):
        groups.append((TOOLING_GROUP,))
    return groups


def _refuse_unplaceable(placed: Inventory, resolved: Mapping[str, ResolvedOccurrence]) -> None:
    if placed.refused or placed.size_refusal is not None:
        raise TreeRefusedError("the assembly record has a problem that leaves its occurrences unplaced")
    for found in resolved.values():
        if found.sourcing is None:
            raise TreeRefusedError(
                f"the part {found.pn} of occurrence {found.id} has no readable part record"
            )
        if found.role in (Role.product, Role.kit) and found.product_path is None:
            raise TreeRefusedError(f"occurrence {found.id} of {found.pn} has no place in the product tree")


def _build(
    model: str, groups: list[TreePath], placed: Inventory, resolved: Mapping[str, ResolvedOccurrence]
) -> ExportTree:
    product_leaves = [
        (found.product_path, _leaf(placed, found)) for found in resolved.values() if found.product_path
    ]
    scene_groups = [
        (PRODUCT_GROUP,),
        *((PRODUCT_GROUP, *path) for path in groups),
        *_context_groups(resolved),
    ]
    scene_leaves = [(found.scene_path, _leaf(placed, found)) for found in resolved.values()]
    product = _grow(_make_node(PRODUCT_ROOT, model), groups, product_leaves)
    scene = _grow(_make_node(SCENE_ROOT, model), scene_groups, scene_leaves)
    return _validated(model, product, scene)


def _refusal(model: str, error: ValidationError, subject: str) -> TreeRefusedError:
    """The first problem of ``error`` with its place in the tree, naming no model class of a union branch."""
    first = error.errors()[0]
    where = ".".join(str(part) for part in first["loc"] if isinstance(part, int) or part[:1].islower())
    return TreeRefusedError(f"{subject} of {model} breaks its contract at {where}: {first['msg']}")


def _validated(model: str, product: Node, scene: Node) -> ExportTree:
    """The message, once its leaves and its bounds are checked. A leaf is validated on its own, because a bad leaf
    in a union of node and leaf reports the node's missing fields first."""
    _check_leaves((product, scene))
    for root in (product, scene):
        if (reason := kernel_tree_bounds(root)) is not None:
            raise TreeRefusedError(reason)
        for leaf in _leaves(root):
            try:
                ExportTreeLeaf.model_validate(leaf)
            except ValidationError as error:
                raise _refusal(model, error, f"the leaf {leaf['occurrence'][:8]}") from error
    try:
        return ExportTree.model_validate({"model": model, "product": product, "scene": scene})
    except ValidationError as error:
        raise _refusal(model, error, "the tree") from error


def assembly_tree(model: str, assembly: Assembly, parts: Mapping[str, Part]) -> ExportTree:
    """The product and scene trees of the assembly named ``model``, from the resolver's groups and placements.
    Raises ``TreeRefusedError``, or the resolver's ``AssemblyTooLargeError`` for a record past the size budget."""
    placed, _ = inventory(assembly, parts)
    resolved = resolve_occurrences(assembly, parts, placed)
    _refuse_unplaceable(placed, resolved)
    return _build(model, list(product_tree_groups(assembly, placed, resolved)), placed, resolved)


def part_tree(part: Part) -> ExportTree:
    """The product and scene trees of a single part (spec 006 FR-047), placed at the identity. The part goes
    through the resolver as the one occurrence of a one-subassembly assembly, and that subassembly's node is left
    out, so ``[Made]`` or ``[Purchased]`` sits at the root, with only the groups on the part's own path. An existing part has no model to export and is refused."""
    parts = {part.pn: part}
    assembly = Assembly.model_validate(
        {
            "subassemblies": [{"id": _SINGLE_PART_SUBASSEMBLY, "title": part.pn, "parts": [part.pn]}],
            "joints": [],
        }
    )
    placed, _ = inventory(assembly, parts)
    resolved = resolve_occurrences(assembly, parts, placed)
    _refuse_unplaceable(placed, resolved)
    [found] = resolved.values()
    if found.product_path is None:
        raise TreeRefusedError(f"the part {part.pn} is an existing part, which has no model to export")
    leaf_path = found.product_path[1:]
    groups = [leaf_path[:depth] for depth in range(1, len(leaf_path) + 1)]
    product = _grow(_make_node(PRODUCT_ROOT, part.pn), groups, [(leaf_path, _leaf(placed, found))])
    scene_groups = [(PRODUCT_GROUP,), *((PRODUCT_GROUP, *path) for path in groups)]
    scene = _grow(
        _make_node(SCENE_ROOT, part.pn), scene_groups, [((PRODUCT_GROUP, *leaf_path), _leaf(placed, found))]
    )
    return _validated(part.pn, product, scene)
