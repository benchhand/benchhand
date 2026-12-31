# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The product and scene trees of a v8 project, with the instance paths, roles, transforms and the BOM they
share (design-v8.7 §2, instance paths and frames, two trees and BOM; §14, M3.3a).

``build_scene`` reads the assembly (``assembly.toml`` and ``assembly/<sub>.toml``, loaded as one) and the part
records, and gives one ``ExportTree`` for the kernel's ``assemble`` stage plus the expanded occurrences and the BOM:

- **Expansion.** A subassembly that an occurrence places (``sub = "arm"``) is expanded once for each such
  occurrence, so ``arm-l`` and ``arm-r`` each hold their own ``ring``: the instance paths are ``arm-l/ring`` and
  ``arm-r/ring``. A subassembly that no occurrence places is expanded once, where its ``parent`` puts it, and adds
  no segment to a path. An occurrence's world transform is its container's, composed with its own ``at`` and
  ``rot``. Units are millimetres (``benchhand.toml`` takes no other in v1).
- **Roles.** An occurrence takes its own ``role``, else the role of the nearest subassembly that states one: the
  subassembly it sits in, then the one that holds that instance, and so on to the top (design-v8.7 §2; spec 006
  FR-002, R4). Else it is ``context`` for an ``existing`` part and ``product`` for any other. The occurrence that
  places a subassembly gives its instance no role. A leaf also carries what it is to a viewer, its ``role``: the
  part's supply (``make``, ``buy`` or ``existing``) for an occurrence that ships or an existing part, else
  ``context`` or ``tooling``. A part that is ``existing`` can't be ``product`` or ``kit``:
  it would ship, so it is refused.
- **Two trees.** The product tree holds the ``product`` and ``kit`` occurrences, and the scene tree holds every
  occurrence. A group is a subassembly instance: its key is the subassembly id, or for a placed instance the id of
  the occurrence that placed it, and its label is that key, so a label stays short however deep its path. The product tree leaves out groups that hold
  no leaf. A leaf's ``occurrence`` is its instance path (``KernelInstancePath``).
- **Joints.** The tree's ``joints`` are the record's joints whose parent and child are both occurrences of the
  scene, a fixed one too, in joint id order, each as the record has it; the ``assemble`` stage writes them into the
  scene GLB as joint frames, which the viewer poses the scene from (design-v8.8 M6.3b). A joint that names a
  subassembly path or nothing has no frame, as the kernel's sweep poses no such joint either.
- **BOM.** Each part number with a placed ``product`` or ``kit`` occurrence or a kit line gets one row: ``placed``
  is the number of placed occurrences (the leaves of the product tree) and ``spare`` the sum of its kit lines'
  ``qty``. For every part number the product tree's leaf count equals ``placed``, since both come from the same
  expanded occurrences.
- **Size.** Before any instance, node or matrix is made, the subassembly graph gives the instance nesting, every
  expanded occurrence path (``pn`` and ``sub`` alike) and the scene tree's nodes, unplaced groups included. The
  nesting is held to ``assembly.max_depth`` and the paths to the one fixed bound of spec 006 FR-055 (5,000);
  the nodes to the contract's 20,000. Past any, or past the authored bounds, nothing is built and the refusal is
  ``assembly.too_large``. At the nesting ceiling of 256 a path has at most 257 ids, which ``KernelInstancePath``
  holds.

A record that can't be placed (a reference to nothing, a cycle, a rotation about no axis), a leaf the contract
refuses or a tree past its bounds is refused with ``kernel.tree_refused``. Nothing is guessed."""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

from benchhand_contracts import Finding, kernel_tree_bounds, kernel_tree_limits
from benchhand_contracts.models.project.assembly_schema import (
    AssemblyFile,
    ProjectOccurrence1,
    ProjectOccurrence2,
    ProjectRole,
)
from benchhand_contracts.models.project.part_schema import PartFile, PartSupply
from benchhand_contracts.models.provider.protocol_schema import ExportTree, ExportTreeLeaf
from pydantic import ValidationError

from benchhand_core.project.assembly import ASSEMBLY_FILE, load_assembly
from benchhand_core.project.load import Loaded, load_part
from benchhand_core.record.finding import error
from benchhand_core.record.rules import run_limits
from benchhand_core.record.rules.assembly import MAX_OCCURRENCES, MAX_SUBASSEMBLIES, SizeLimits

TOO_LARGE: Final = "assembly.too_large"
TREE_REFUSED: Final = "kernel.tree_refused"
PRODUCT_ROOT: Final = "product"
SCENE_ROOT: Final = "scene"
SHIPPED: Final = frozenset({ProjectRole.product, ProjectRole.kit})
"""The roles that ship: the product tree and the BOM hold these occurrences and no other."""

Matrix = tuple[float, ...]
Node = dict[str, Any]
_IDENTITY: Final[Matrix] = (1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0)
_TOP: Final = None
"""The container of what sits at the top, in place of a subassembly id."""


class SceneRefusedError(Exception):
    """An assembly with no trees to give: ``finding`` is the ``assembly.too_large`` or ``kernel.tree_refused`` that
    says why. Nothing was built, so no reader holds a partial result."""

    def __init__(self, finding: Finding) -> None:
        super().__init__(finding.message)
        self.finding = finding


def _refuse(message: str) -> SceneRefusedError:
    """``kernel.tree_refused`` for the assembly file."""
    return SceneRefusedError(error(TREE_REFUSED, ASSEMBLY_FILE, message))


def _too_large(message: str) -> SceneRefusedError:
    """``assembly.too_large`` for the assembly file."""
    return SceneRefusedError(error(TOO_LARGE, ASSEMBLY_FILE, message))


@dataclass(frozen=True)
class Instance:
    """One expanded occurrence of a part: its instance path, the role it has, and its 4×4 row-major world
    placement in mm."""

    path: str
    pn: str
    role: ProjectRole
    placement: Matrix


@dataclass(frozen=True)
class BomLine:
    """One part number of the BOM: ``placed`` occurrences of it in the product, and ``spare`` units of its kit
    lines."""

    pn: str
    title: str
    supply: str
    placed: int
    spare: int

    @property
    def qty(self) -> int:
        return self.placed + self.spare


@dataclass(frozen=True)
class Built:
    """The trees of one model, every expanded occurrence in tree order, and the BOM by part number."""

    tree: ExportTree
    instances: tuple[Instance, ...]
    bom: tuple[BomLine, ...]


@dataclass(frozen=True)
class Refused:
    """A project with no trees: the findings of the loaders and of the refusal, an error first."""

    findings: tuple[Finding, ...]


type Occurrence = ProjectOccurrence1 | ProjectOccurrence2


@dataclass
class _Layout:
    """The assembly by container: a subassembly id, or ``_TOP``."""

    assembly: AssemblyFile
    placed: frozenset[str]
    members: dict[str | None, list[str]]
    nested: dict[str | None, list[str]]

    @property
    def subs(self) -> Mapping[str, Any]:
        return self.assembly.subassembly or {}

    @property
    def occurrences(self) -> Mapping[str, Occurrence]:
        return self.assembly.occurrence or {}

    def children(self, container: str | None) -> Iterator[tuple[str | None, str | None]]:
        """Each frame below ``container`` as ``(subassembly, placing occurrence)``: one for each occurrence that
        places a subassembly, then one for each unplaced subassembly that nests in it."""
        for ident in self.members.get(container, ()):
            if (sub := self.occurrences[ident].sub) is not None:
                yield sub, ident
        for sub in self.nested.get(container, ()):
            yield sub, None


def _layout(assembly: AssemblyFile, parts: Mapping[str, PartFile]) -> _Layout:
    """The containers of ``assembly``. A reference to a subassembly or a part that isn't there is refused."""
    subs = assembly.subassembly or {}
    occurrences = assembly.occurrence or {}
    placed = frozenset(each.sub for each in occurrences.values() if each.sub is not None)
    members: dict[str | None, list[str]] = {}
    nested: dict[str | None, list[str]] = {}
    for ident, each in occurrences.items():
        _check_occurrence(ident, each, subs, parts)
        members.setdefault(each.parent, []).append(ident)
    for ident, sub in subs.items():
        _check_container(ident, sub.parent, subs, "subassembly")
        if ident not in placed:
            nested.setdefault(sub.parent, []).append(ident)
    for ident, line in (assembly.kit or {}).items():
        if line.pn not in parts:
            raise _refuse(f"kit line {ident} names the part {line.pn}, which has no readable part record")
    return _Layout(assembly, placed, members, nested)


def _check_occurrence(
    ident: str, each: Occurrence, subs: Mapping[str, Any], parts: Mapping[str, PartFile]
) -> None:
    """Refuse an occurrence that places a subassembly or a part that isn't there, or sits in one that isn't."""
    if each.sub is not None and each.sub not in subs:
        raise _refuse(f"occurrence {ident} places the subassembly {each.sub}, which isn't defined")
    if each.pn is not None and each.pn not in parts:
        raise _refuse(f"occurrence {ident} places the part {each.pn}, which has no readable part record")
    _check_container(ident, each.parent, subs, "occurrence")


def _check_container(ident: str, parent: str | None, subs: Mapping[str, Any], what: str) -> None:
    if parent is not None and parent not in subs:
        raise _refuse(f"{what} {ident} sits in the subassembly {parent}, which isn't defined")


def _authored(assembly: AssemblyFile) -> None:
    """``assembly.too_large`` for more occurrences or subassemblies than FR-055 allows, before any is read."""
    for what, count, bound in (
        ("occurrences", len(assembly.occurrence or {}), MAX_OCCURRENCES),
        ("subassemblies", len(assembly.subassembly or {}), MAX_SUBASSEMBLIES),
    ):
        if count > bound:
            raise _too_large(f"{ASSEMBLY_FILE} has {count:,} {what}, past the fixed bound of {bound:,}")


_OPEN, _DONE = 1, 2


@dataclass(frozen=True)
class _Size:
    """What one instance of a container expands to: its part occurrence paths, the paths of the occurrences that
    place a subassembly, its groups (one per subassembly instance below it, placed or not, at any depth) and the
    number of subassembly instances on its longest chain."""

    parts: int = 0
    placings: int = 0
    groups: int = 0
    depth: int = 0

    @property
    def paths(self) -> int:
        """Every occurrence path, ``pn`` and ``sub`` alike: FR-055 bounds them together."""
        return self.parts + self.placings

    def holding(self, below: _Size, placed: bool) -> _Size:
        """This size with one more subassembly instance below it, whose own size is ``below``."""
        return _Size(
            self.parts + below.parts,
            self.placings + placed + below.placings,
            self.groups + 1 + below.groups,
            max(self.depth, 1 + below.depth),
        )


def _expanded(layout: _Layout) -> _Size:
    """What the assembly expands to, counted over the subassembly graph alone, one pass over each container and no
    recursion: a container's size is its own parts plus the size of each instance below it. A cycle, or a
    subassembly that no walk from the top reaches, is refused."""
    sizes: dict[str | None, _Size] = {}
    state: dict[str | None, int] = {}
    stack: list[str | None] = [_TOP]
    while stack:
        node = stack[-1]
        if state.get(node) == _DONE:
            stack.pop()
            continue
        state[node] = _OPEN
        waiting = [sub for sub, _ in layout.children(node) if state.get(sub) != _DONE]
        if any(state.get(sub) == _OPEN for sub in waiting):
            raise _refuse("subassemblies nest in a cycle")
        if waiting:
            stack.extend(waiting)
            continue
        own = sum(1 for ident in layout.members.get(node, ()) if layout.occurrences[ident].pn is not None)
        size = _Size(parts=own)
        for sub, placer in layout.children(node):
            size = size.holding(sizes[sub], placer is not None)
        sizes[node] = size
        state[node] = _DONE
        stack.pop()
    if unreached := sorted(set(layout.subs) - state.keys()):
        raise _refuse(f"the subassemblies {', '.join(unreached)} nest in a cycle, so nothing places them")
    return sizes[_TOP]


def _bound(layout: _Layout) -> None:
    """``assembly.too_large`` unless the expanded assembly keeps FR-055's nesting limit and its one bound on
    occurrence paths, and its scene tree keeps the contract's node bound; nothing is built before. The nesting is
    checked first, so the counts it bounds stay small enough to print."""
    size = _expanded(layout)
    limit = run_limits.max_depth(SizeLimits.max_depth)
    _, max_nodes = kernel_tree_limits()
    nodes = 1 + size.groups + size.parts
    for broken, message in (
        (
            size.depth > limit,
            f"nests subassembly instances {size.depth:,} levels deep, past the limit of {limit:,} "
            "(assembly.max_depth)",
        ),
        (
            size.paths > MAX_OCCURRENCES,
            f"expands to {size.paths:,} occurrence instance paths ({size.parts:,} of parts, "
            f"{size.placings:,} of subassemblies), past the fixed bound of {MAX_OCCURRENCES:,}",
        ),
        (
            nodes > max_nodes,
            f"expands to a scene tree of {nodes:,} nodes and leaves, past the fixed bound of {max_nodes:,}",
        ),
    ):
        if broken:
            raise _too_large(f"{ASSEMBLY_FILE} {message}")


def _rotation(axis: list[float], degrees: float, who: str) -> Matrix:
    """The 3×3 row-major rotation of ``degrees`` about ``axis``, by Rodrigues' formula."""
    length = math.sqrt(sum(value * value for value in axis))
    if not math.isfinite(length) or length == 0 or not math.isfinite(degrees):
        raise _refuse(f"the rotation of {who} has no axis or isn't finite")
    x, y, z = (value / length for value in axis)
    c, s = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    k = 1 - c
    return (
        c + x * x * k, x * y * k - z * s, x * z * k + y * s,
        x * y * k + z * s, c + y * y * k, y * z * k - x * s,
        x * z * k - y * s, y * z * k + x * s, c + z * z * k,
    )  # fmt: skip


def _local(ident: str, occurrence: Occurrence) -> Matrix:
    """The occurrence's own placement in its container's frame, as a 4×4 row-major matrix."""
    at = occurrence.at or [0.0, 0.0, 0.0]
    rot = occurrence.rot
    r = _rotation(rot.axis, rot.deg, f"occurrence {ident}") if rot else (1, 0, 0, 0, 1, 0, 0, 0, 1)
    if not all(math.isfinite(value) for value in at):
        raise _refuse(f"the position of occurrence {ident} isn't finite")
    return (
        r[0], r[1], r[2], float(at[0]),
        r[3], r[4], r[5], float(at[1]),
        r[6], r[7], r[8], float(at[2]),
        0.0, 0.0, 0.0, 1.0,
    )  # fmt: skip


def _compose(outer: Matrix, inner: Matrix) -> Matrix:
    return tuple(
        sum(outer[4 * row + k] * inner[4 * k + col] for k in range(4)) for row in range(4) for col in range(4)
    )


def _sub_role(layout: _Layout, sub: str | None) -> ProjectRole | None:
    """The role a subassembly gives, its own or, while it is unplaced, its ``parent``'s, nearest first."""
    seen: set[str] = set()
    while sub is not None and sub not in seen:
        seen.add(sub)
        found = layout.subs[sub]
        if found.role is not None:
            return found.role
        sub = found.parent if sub not in layout.placed else None
    return None


@dataclass
class _Frame:
    """A subassembly instance still to fill: its container, the path to it, its world matrix, the role it gives
    down, and its group in each tree."""

    container: str | None
    prefix: str
    world: Matrix
    inherited: ProjectRole | None
    scene: Node = field(default_factory=dict)
    product: Node = field(default_factory=dict)


def _group(key: str, label: str) -> Node:
    return {"key": key, "label": label, "hidden": False, "children": []}


def _default_role(part: PartFile) -> ProjectRole:
    return ProjectRole.context if part.supply is PartSupply.existing else ProjectRole.product


def _leaf_role(layout: _Layout, frame: _Frame, own: ProjectRole | None, part: PartFile) -> ProjectRole:
    return own or _sub_role(layout, frame.container) or frame.inherited or _default_role(part)


def _viewer_role(role: ProjectRole, part: PartFile) -> str:
    """What the occurrence is to a viewer (``viewer/glb-extras``): the part's supply when it ships or is existing,
    else its role, ``context`` or ``tooling``."""
    return part.supply.value if role in SHIPPED or part.supply is PartSupply.existing else role.value


def _walk(layout: _Layout, parts: Mapping[str, PartFile], roots: tuple[Node, Node]) -> list[Instance]:
    """Every part occurrence below the top, with the leaf of each in the scene tree and, when it ships, in the
    product tree, and a group for each subassembly instance."""
    found: list[Instance] = []
    stack = [_Frame(_TOP, "", _IDENTITY, None, roots[1], roots[0])]
    while stack:
        frame = stack.pop()
        below: list[_Frame] = []
        for ident in layout.members.get(frame.container, ()):
            each = layout.occurrences[ident]
            if each.pn is not None:
                found.append(_leaf(layout, frame, (ident, each.pn, each), parts[each.pn]))
            elif each.sub is not None:
                below.append(_placed(layout, frame, (ident, each.sub, each)))
        below.extend(_nested(layout, frame))
        stack.extend(reversed(below))
    return found


def _path(frame: _Frame, ident: str) -> str:
    return f"{frame.prefix}/{ident}" if frame.prefix else ident


def _leaf(layout: _Layout, frame: _Frame, placing: tuple[str, str, Occurrence], part: PartFile) -> Instance:
    ident, pn, each = placing
    path = _path(frame, ident)
    role = _leaf_role(layout, frame, each.role, part)
    if part.supply is PartSupply.existing and role in SHIPPED:
        raise _refuse(f"the existing part {pn} at {path} has the role {role.value}, so it would ship")
    if path == pn.lower():
        raise _refuse(f"the occurrence {path} reads as the implicit occurrence of {pn}")
    placement = _compose(frame.world, _local(ident, each))
    leaf = {"occurrence": path, "pn": pn, "placement": list(placement), "role": _viewer_role(role, part)}
    frame.scene["children"].append(leaf)
    if role in SHIPPED:
        frame.product["children"].append(leaf)
    return Instance(path, pn, role, placement)


def _open(parent: _Frame, child: _Frame, key: str, label: str) -> _Frame:
    """``child`` with a group of its own, keyed ``key``, in each of ``parent``'s groups."""
    child.scene, child.product = _group(key, label), _group(key, label)
    for holder, group in ((parent.scene, child.scene), (parent.product, child.product)):
        if any(each["key"] == key for each in holder["children"] if "children" in each):
            raise _refuse(f"two groups of {parent.prefix or 'the top'} share the key {key}")
        holder["children"].append(group)
    return child


def _placed(layout: _Layout, frame: _Frame, placing: tuple[str, str, Occurrence]) -> _Frame:
    """The frame of the subassembly that occurrence ``ident`` places, at its own path and placement. Its group is
    labelled ``ident``, so a label stays short however deep the path; the path is the frame's prefix. The role it
    gives down is the nearest subassembly's that states one, never the placing occurrence's (spec 006 R4)."""
    ident, sub, each = placing
    role = _sub_role(layout, frame.container) or frame.inherited
    world = _compose(frame.world, _local(ident, each))
    return _open(frame, _Frame(sub, _path(frame, ident), world, role), ident, ident)


def _nested(layout: _Layout, frame: _Frame) -> list[_Frame]:
    """The frames of the unplaced subassemblies that nest in ``frame``: same path, same placement."""
    return [
        _open(frame, _Frame(sub, frame.prefix, frame.world, frame.inherited), sub, sub)
        for sub in layout.nested.get(frame.container, ())
    ]


def _prune(root: Node) -> None:
    """Take the groups that hold no leaf out of ``root``, from the bottom, without recursion."""
    order: list[Node] = []
    stack = [root]
    while stack:
        node = stack.pop()
        order.append(node)
        stack.extend(child for child in node["children"] if "children" in child)
    for node in reversed(order):
        node["children"] = [
            child for child in node["children"] if "children" not in child or child["children"]
        ]


def _leaves(root: Node) -> Iterator[Node]:
    stack = [root]
    while stack:
        for child in stack.pop()["children"]:
            if "children" in child:
                stack.append(child)
            else:
                yield child


def _validated(model: str, product: Node, scene: Node, joints: list[Node]) -> ExportTree:
    """The message, once its bounds are checked and each leaf has been judged alone, as a bad leaf in a union of
    node and leaf reports the node's missing fields first."""
    for root in (product, scene):
        if (reason := kernel_tree_bounds(root)) is not None:
            raise _refuse(reason)
        seen: set[str] = set()
        for leaf in _leaves(root):
            if leaf["occurrence"] in seen:
                raise _refuse(f"two leaves name the occurrence {leaf['occurrence']}")
            seen.add(leaf["occurrence"])
            _judge(ExportTreeLeaf, leaf, f"the leaf {leaf['occurrence'][:64]} of {model}")
    message: Node = {"model": model, "product": product, "scene": scene}
    if joints:
        message["joints"] = joints
    try:
        return ExportTree.model_validate(message)
    except ValidationError as refusal:
        raise _refuse(_why(f"the tree of {model}", refusal)) from refusal


def _scene_joints(assembly: AssemblyFile, found: list[Instance]) -> list[Node]:
    """The joints the scene GLB holds as joint frames (design-v8.8 M6.3b), in joint id order, each as the record has
    it: every joint whose parent and child are both occurrences of the scene, a fixed one too, since a fixed joint's
    child rides on its parent. A joint that names a subassembly path or nothing gets no frame, as the kernel's sweep
    poses no such joint either. A joint with a frame whose ``nominal`` lies outside its ``range`` is refused, as the
    kernel's sweep refuses it: a slider over the range can't start where the scene shows it (PR #1464 review r1)."""
    paths = {each.path for each in found}
    framed = [
        (ident, joint)
        for ident, joint in sorted((assembly.joint or {}).items())
        if joint.parent in paths and joint.child in paths
    ]
    for ident, joint in framed:
        low, high = joint.range
        if not low <= joint.nominal <= high:
            raise _refuse(
                f"the nominal of joint {ident}, {joint.nominal:g}, is outside its range [{low:g}, {high:g}]"
            )
    return [
        {
            "joint": ident,
            "type": joint.type.value,
            "parent": joint.parent,
            "child": joint.child,
            "axis": list(joint.axis),
            "origin": list(joint.origin),
            "nominal": joint.nominal,
            "range": list(joint.range),
        }
        for ident, joint in framed
    ]


def _judge(kind: type[ExportTreeLeaf], leaf: Node, subject: str) -> None:
    try:
        kind.model_validate(leaf)
    except ValidationError as refusal:
        raise _refuse(_why(subject, refusal)) from refusal


def _why(subject: str, refusal: ValidationError) -> str:
    first = refusal.errors()[0]
    where = ".".join(str(part) for part in first["loc"] if isinstance(part, int) or part[:1].islower())
    return f"{subject} breaks its contract at {where}: {first['msg']}"


def _bom(assembly: AssemblyFile, parts: Mapping[str, PartFile], found: list[Instance]) -> tuple[BomLine, ...]:
    placed = Counter(each.pn for each in found if each.role in SHIPPED)
    spare: Counter[str] = Counter()
    for ident, line in (assembly.kit or {}).items():
        if parts[line.pn].supply is PartSupply.existing:
            raise _refuse(f"kit line {ident} names the existing part {line.pn}, which is never shipped")
        spare[line.pn] += line.qty
    return tuple(
        BomLine(pn, parts[pn].title, parts[pn].supply.value, placed[pn], spare[pn])
        for pn in sorted(placed.keys() | spare.keys())
    )


def build_scene(model: str, assembly: AssemblyFile, parts: Mapping[str, PartFile]) -> Built:
    """The trees, the expanded occurrences and the BOM of ``assembly``, whose parts are ``parts``.

    Raises ``SceneRefusedError``: ``assembly.too_large`` before anything is built when the assembly, or what it
    expands to, is past FR-055's bounds, else ``kernel.tree_refused``."""
    _authored(assembly)
    layout = _layout(assembly, parts)
    _bound(layout)
    product, scene = _group(PRODUCT_ROOT, model), _group(SCENE_ROOT, model)
    found = _walk(layout, parts, (product, scene))
    bom = _bom(assembly, parts, found)
    _prune(product)
    return Built(_validated(model, product, scene, _scene_joints(assembly, found)), tuple(found), bom)


def load_scene(root: Path, model: str) -> Built | Refused:
    """``build_scene`` for the project at ``root``: its assembly and the part record of every part number the
    assembly names, each read by its loader. A file the loaders refuse or find wrong gives its findings and no
    trees."""
    return scene_of(load_assembly(root), lambda pn: load_part(root, pn), model)


def scene_of(
    loaded: Loaded[AssemblyFile], part_of: Callable[[str], Loaded[PartFile]], model: str
) -> Built | Refused:
    """``build_scene`` over an assembly ``loaded`` already and the part record ``part_of`` gives for each part number
    it names, such as the record a build read once before any part ran. A file the loaders refused or found wrong
    gives its findings and no trees."""
    if loaded.model is None:
        return Refused(loaded.findings)
    named = {each.pn for each in (loaded.model.occurrence or {}).values() if each.pn}
    named |= {line.pn for line in (loaded.model.kit or {}).values()}
    parts: dict[str, PartFile] = {}
    findings: list[Finding] = []
    for pn in sorted(named):
        part = part_of(pn)
        if part.model is None:
            findings.extend(part.findings)
        else:
            parts[pn] = part.model
    if findings:
        return Refused(tuple(findings))
    try:
        return build_scene(model, loaded.model, parts)
    except SceneRefusedError as refusal:
        return Refused((refusal.finding,))
