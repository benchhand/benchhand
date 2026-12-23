# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The resolved role, groups, filter category, stowed flag, tree paths and identity of each occurrence (spec 006
FR-002, FR-010, FR-013, FR-036 to FR-042, FR-051, FR-052), the one resolution validate, the evidence generator,
the BOM rule and the Build kernel all read.

An occurrence's role is its own `role`, then the nearest subassembly that states one, walking up the first
definitions' parent links, then its part's default: `existing` gives `context`, anything else `product`
(research R4). A context occurrence's group resolves the same way, its defaults `existing` for an existing part
and `reference` for any other. Each value is the contract's union, never a second spelling of it.

The tree paths are research R11's: tuples of nodes, each keyed by a subassembly's id or a reserved bracketed
group name and labelled with a title or that name, so a key never depends on a title (FR-036). A subassembly id
never starts with `[`, so the two kinds of key never collide. The product tree holds the built subassemblies, those
with a product occurrence among their own or a descendant's members, nested as the record nests them, each
holding `[Made]` then `[Purchased]`; then the kit under `[Kit]`. The scene tree holds the product under
`[Product]`, then `[Context]` and `[Tooling]`.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum

from benchhand_contracts.models.record.assembly_schema import ContextGroup, Role
from benchhand_contracts.models.record.part_schema import MakeBuy, PurchasedClass

from benchhand_core.record.model import Assembly, Part
from benchhand_core.record.rules.assembly import Inventory, Occurrence, first_definitions
from benchhand_core.record.rules.nesting import Nesting, nesting


class FilterCategory(StrEnum):
    """The viewer filter category of an occurrence: the rows of research R5's table, settled by lead decision
    006-Q2. An in-process value, not a wire shape; the viewer spec owns any contract for it."""

    made_parts = "made_parts"
    bought_components = "bought_components"
    existing_and_external = "existing_and_external"
    mounting = "mounting"
    neighbours = "neighbours"
    kit_items = "kit_items"
    tooling = "tooling"


@dataclass(frozen=True)
class TreeNode:
    """One node of a product-tree or scene-tree path."""

    # A subassembly's id, or a reserved bracketed group name.
    key: str
    # A subassembly's title, `[Final assembly]` for the marked one (FR-013), or the group's bracketed name.
    label: str


TreePath = tuple[TreeNode, ...]


def _group(name: str) -> TreeNode:
    """A group node: no part number and no BOM line, keyed and labelled by its bracketed name (FR-038)."""
    return TreeNode(name, name)


def _union_group(value: PurchasedClass | ContextGroup) -> TreeNode:
    """The group node of a contract union value: `bearings_and_shafts` is `[Bearings and shafts]`."""
    return _group(f"[{str(value.value).replace('_', ' ').capitalize()}]")


FINAL_ASSEMBLY_LABEL = "[Final assembly]"
MADE_GROUP = _group("[Made]")
PURCHASED_GROUP = _group("[Purchased]")
# The spec names the kit's node and the scene's product node but gives neither a bracketed name; these follow
# FR-038's convention (lead decision on bhn-trjk).
KIT_GROUP = _group("[Kit]")
PRODUCT_GROUP = _group("[Product]")
CONTEXT_GROUP = _group("[Context]")
TOOLING_GROUP = _group("[Tooling]")


@dataclass(frozen=True)
class ResolvedOccurrence:
    id: str
    pn: str
    role: Role
    # None unless the role resolves to context.
    context_group: ContextGroup | None
    # The part's make_buy, which puts it under [Made], [Purchased] or existing; None when the PN has no part
    # record yet.
    sourcing: MakeBuy | None
    # A bought part's class, `other` when it states none; None for any other part.
    purchased_class: PurchasedClass | None
    # None for a resolved product whose part is existing (R5 has no row for it, and `assembly.category_ambiguous`
    # reports it), and for any occurrence whose part record is missing or unread: its sourcing is unknown, so it
    # gets no category whatever its role (FR-051).
    category: FilterCategory | None
    # A kit occurrence that no joint names as its parent or child end: kept, not mounted (FR-010, research R18).
    stowed: bool
    # Its group path in the product tree: its subassembly's path then `[Made]`, or `[Purchased]` and its class's
    # subgroup, or the same under `[Kit]` for a kit occurrence. None for context and tooling, for an occurrence
    # with no category, and for one whose subassembly is on or below a cycle of parent links.
    product_path: TreePath | None
    # Its group path in the scene tree: `[Product]` then its product path for a product or kit occurrence,
    # `[Context]` then its group, or `[Tooling]` (FR-041).
    scene_path: TreePath
    # `PN@occurrence`, or the PN for an implicit occurrence (FR-052).
    identity: str


@dataclass(frozen=True)
class _Stated:
    """The role and context group a subassembly gives its members: its own, else its nearest ancestor's."""

    role: Role | None = None
    context_group: ContextGroup | None = None


@dataclass(frozen=True)
class CategoryRow:
    """One row of research R5's table: the resolution it applies to and the category it gives. A group or sourcing
    left None matches any."""

    role: Role
    category: FilterCategory
    group: ContextGroup | None = None
    sourcing: MakeBuy | None = None

    def matches(self, role: Role, group: ContextGroup | None, sourcing: MakeBuy | None) -> bool:
        return role is self.role and self.group in (None, group) and self.sourcing in (None, sourcing)


# The roles whose occurrences place a part number on the BOM (FR-048).
BOM_ROLES = frozenset({Role.product, Role.kit})
# Research R5's table, one row each. The rows are disjoint, so a resolution maps to at most one category.
CATEGORY_ROWS = (
    CategoryRow(Role.product, FilterCategory.made_parts, sourcing=MakeBuy.make),
    CategoryRow(Role.product, FilterCategory.bought_components, sourcing=MakeBuy.buy),
    CategoryRow(Role.kit, FilterCategory.kit_items),
    CategoryRow(Role.tooling, FilterCategory.tooling),
    CategoryRow(Role.context, FilterCategory.existing_and_external, group=ContextGroup.existing),
    CategoryRow(Role.context, FilterCategory.existing_and_external, group=ContextGroup.reference),
    CategoryRow(Role.context, FilterCategory.mounting, group=ContextGroup.mounting),
    CategoryRow(Role.context, FilterCategory.neighbours, group=ContextGroup.neighbours),
)


def _inherited(assembly: Assembly, nested: Nesting) -> dict[str, _Stated]:
    """What each subassembly gives its members. The nesting's order takes each id after its parent, so a
    parent's values are settled before its children's. A subassembly on or below a cycle of parent links isn't in
    that order and gives only what it states itself; the nesting check refuses the cycle."""
    definitions = first_definitions(assembly)
    stated: dict[str, _Stated] = {}
    for ident in nested.order:
        item = definitions[ident]
        above = stated[nested.parent[ident]] if ident in nested.parent else _Stated()
        stated[ident] = _Stated(item.role or above.role, item.context_group or above.context_group)
    for ident, item in definitions.items():
        stated.setdefault(ident, _Stated(item.role, item.context_group))
    return stated


def _joint_ends(assembly: Assembly, placed: Inventory) -> set[str]:
    """The ids of the occurrences some joint names as its parent or child end, as `Inventory.resolve` reads a
    ref: `@id` names an explicit occurrence, and a bare PN names its occurrence only when it has exactly one. A
    ref that names none is `assembly.joint_reference`'s to report. The PNs are indexed once, so each end is one
    lookup."""
    by_pn: dict[str, list[str]] = {}
    for occurrence in placed.occurrences.values():
        by_pn.setdefault(occurrence.pn, []).append(occurrence.id)
    named: set[str] = set()
    for joint in assembly.joints:
        for ref in (joint.parent, joint.child):
            ids = _named_by(ref, placed, by_pn)
            if len(ids) == 1:
                named.add(ids[0])
    return named


def _named_by(ref: str, placed: Inventory, by_pn: dict[str, list[str]]) -> list[str]:
    """The ids of the occurrences the joint end ``ref`` names: the one explicit occurrence of ``@id``, or those of
    a bare PN."""
    if not ref.startswith("@"):
        return by_pn.get(ref, [])
    found = placed.occurrences.get(ref[1:])
    return [found.id] if found is not None and found.explicit else []


def _context_group(own: ContextGroup | None, sourcing: MakeBuy | None) -> ContextGroup:
    if own is not None:
        return own
    return ContextGroup.existing if sourcing is MakeBuy.existing else ContextGroup.reference


def categories(
    role: Role,
    group: ContextGroup | None,
    sourcing: MakeBuy | None,
    rows: Iterable[CategoryRow] = CATEGORY_ROWS,
) -> tuple[FilterCategory, ...]:
    """Every category of `rows` that the resolution maps to: none for a resolution with no row, two or more when
    rows overlap. FR-051 wants exactly one."""
    return tuple(row.category for row in rows if row.matches(role, group, sourcing))


def _category(role: Role, group: ContextGroup | None, sourcing: MakeBuy | None) -> FilterCategory | None:
    found = categories(role, group, sourcing)
    return found[0] if len(found) == 1 else None


def _role(stated: _Stated, part: Part | None) -> Role:
    existing = part is not None and part.make_buy is MakeBuy.existing
    return stated.role or (Role.context if existing else Role.product)


def _sourcing_path(sourcing: MakeBuy | None, purchased: PurchasedClass | None) -> TreePath | None:
    if sourcing is MakeBuy.make:
        return (MADE_GROUP,)
    if sourcing is MakeBuy.buy and purchased is not None:
        return (PURCHASED_GROUP, _union_group(purchased))
    return None


def _product_path(
    role: Role, sourcing: MakeBuy | None, purchased: PurchasedClass | None, container: TreePath | None
) -> TreePath | None:
    """`container` is the path of the occurrence's subassembly; `()` when that subassembly is reached from the
    roots but has no product-tree node, and None when it is on or below a cycle of parent links. A kit occurrence
    goes under `[Kit]` only when its subassembly is reached, so a cycle never gives a kit node."""
    if container is None:
        return None
    if role is Role.kit:
        container = (KIT_GROUP,)
    elif role is not Role.product or not container:
        return None
    grouped = _sourcing_path(sourcing, purchased)
    if grouped is None:
        return None
    return (*container, *grouped)


def _scene_path(role: Role, group: ContextGroup | None, product_path: TreePath | None) -> TreePath:
    if role is Role.context and group is not None:
        return (CONTEXT_GROUP, _union_group(group))
    if role is Role.tooling:
        return (TOOLING_GROUP,)
    return (PRODUCT_GROUP, *(product_path or ()))


def sourcing_of(part: Part | None) -> tuple[MakeBuy | None, PurchasedClass | None]:
    """The sourcing of `part`: its make_buy and, for a bought part, its class, `other` when it states none (FR-037);
    no sourcing for a PN with no part record."""
    if part is None:
        return None, None
    if part.make_buy is MakeBuy.buy:
        return part.make_buy, part.purchased_class or PurchasedClass.other
    return part.make_buy, None


def _resolve(
    occurrence: Occurrence, stated: _Stated, part: Part | None, named: set[str], container: TreePath | None
) -> ResolvedOccurrence:
    sourcing, purchased = sourcing_of(part)
    role = _role(stated, part)
    group = _context_group(stated.context_group, sourcing) if role is Role.context else None
    product_path = _product_path(role, sourcing, purchased, container)
    return ResolvedOccurrence(
        id=occurrence.id,
        pn=occurrence.pn,
        role=role,
        context_group=group,
        sourcing=sourcing,
        purchased_class=purchased,
        category=_category(role, group, sourcing) if part is not None else None,
        stowed=role is Role.kit and occurrence.id not in named,
        product_path=product_path,
        scene_path=_scene_path(role, group, product_path),
        identity=f"{occurrence.pn}@{occurrence.id}" if occurrence.explicit else occurrence.pn,
    )


def _built(nested: Nesting, placed: Inventory, product: Iterable[str]) -> set[str]:
    """The built subassemblies: each with one of the `product` occurrence ids among its own or a descendant's
    members. The nesting's order, reversed, takes each child before its parent, so one pass carries a child's
    mark up to every ancestor."""
    built = {placed.subassembly_of[ident] for ident in product}
    for ident in reversed(nested.order):
        if ident in built and ident in nested.parent:
            built.add(nested.parent[ident])
    return built


def _subassembly_paths(assembly: Assembly, nested: Nesting, built: set[str]) -> dict[str, TreePath]:
    """Each built subassembly's product-tree path, in the nesting's order, so a parent's path is settled before
    its children's. A built subassembly's parent is built too. One on or below a cycle of parent links isn't in
    that order and has no path. The marked subassembly keeps its place and is labelled `[Final assembly]`."""
    definitions = first_definitions(assembly)
    paths: dict[str, TreePath] = {}
    for ident in nested.order:
        if ident not in built:
            continue
        label = FINAL_ASSEMBLY_LABEL if ident == nested.final_assembly else definitions[ident].title
        above = paths[nested.parent[ident]] if ident in nested.parent else ()
        paths[ident] = (*above, TreeNode(ident, label))
    return paths


def _stated(assembly: Assembly, placed: Inventory, inherited: Mapping[str, _Stated]) -> dict[str, _Stated]:
    """Each occurrence's role and context group: its own when explicit, else its subassembly's."""
    own: dict[str, _Stated] = {}
    for raw in assembly.occurrences or []:
        own.setdefault(raw.id, _Stated(raw.role, raw.context_group))
    stated: dict[str, _Stated] = {}
    for ident, occurrence in placed.occurrences.items():
        above = inherited[placed.subassembly_of[ident]]
        mine = own.get(ident, _Stated()) if occurrence.explicit else _Stated()
        stated[ident] = _Stated(mine.role or above.role, mine.context_group or above.context_group)
    return stated


def resolve_occurrences(
    assembly: Assembly, parts: Mapping[str, Part], placed: Inventory
) -> dict[str, ResolvedOccurrence]:
    """Each occurrence `placed` inventories, by id, resolved. AssemblyTooLargeError for a record past the size
    budget (FR-055), whose inventory holds nothing to resolve."""
    nested = nesting(assembly, placed)
    stated = _stated(assembly, placed, _inherited(assembly, nested))
    # Only a kit occurrence can be stowed, so a record with none needs no pass over its joints.
    any_kit = any(found.role is Role.kit for found in stated.values())
    named = _joint_ends(assembly, placed) if any_kit else set()
    product = [
        ident
        for ident, occurrence in placed.occurrences.items()
        if _role(stated[ident], parts.get(occurrence.pn)) is Role.product
    ]
    paths = _subassembly_paths(assembly, nested, _built(nested, placed, product))
    reached = set(nested.order)

    def container(ident: str) -> TreePath | None:
        subassembly = placed.subassembly_of[ident]
        return paths.get(subassembly, ()) if subassembly in reached else None

    return {
        ident: _resolve(occurrence, stated[ident], parts.get(occurrence.pn), named, container(ident))
        for ident, occurrence in placed.occurrences.items()
    }


def product_tree_groups(
    assembly: Assembly, placed: Inventory, resolved: Mapping[str, ResolvedOccurrence]
) -> tuple[TreePath, ...]:
    """Every group path of the product tree, each after its parent: each built subassembly in the nesting's
    order, then its `[Made]` and `[Purchased]`, even when empty, then `[Purchased]`'s subgroups that hold a part,
    in the contract's purchased_class order, which is FR-037's (FR-036). The kit follows the same way, left out
    when it holds no part (FR-039). `resolved` is `resolve_occurrences`' result for the same record."""
    nested = nesting(assembly, placed)
    product = [ident for ident, found in resolved.items() if found.role is Role.product]
    containers = list(_subassembly_paths(assembly, nested, _built(nested, placed, product)).values())
    held = {found.product_path for found in resolved.values() if found.product_path is not None}
    if any(path[0] == KIT_GROUP for path in held):
        containers.append((KIT_GROUP,))
    groups: list[TreePath] = []
    for container in containers:
        groups += [container, (*container, MADE_GROUP), (*container, PURCHASED_GROUP)]
        subgroups = ((*container, PURCHASED_GROUP, _union_group(value)) for value in PurchasedClass)
        groups += [path for path in subgroups if path in held]
    return tuple(groups)
