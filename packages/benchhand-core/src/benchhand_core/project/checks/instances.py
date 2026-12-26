# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The instances ``assembly_order`` walks: one occurrence per expanded part instance, and one build per instance of
a sub-build's unit that a step installs (bead bhn-la0f7).

The order rules (``record/rules/steps``) hold one instance per occurrence and one build per unit. A project may
place a subassembly more than once, so this module gives them that shape:

- **The tree** is the assembly expanded as ``kernel/scene.py`` expands it, read off the parsed model once the scene
  accepts it, so it holds the scene's instances within the scene's own bounds: a frame per subassembly instance (an
  occurrence that places one opens one at its own path; an unplaced one nests in its container's, at the same path),
  and a leaf per part instance, in the frame of its occurrence's ``parent``.
- **The occurrence ids** are the occurrence's own id while it has one instance, else its instance path, so the
  rules see each instance once, and a project that places nothing twice reads as it always has.
- **The builds.** A sub-build's unit has one instance per frame of its subassembly. The frames that a step installs
  (``unit@placement`` resolved by ``placements.py``, the rule ``assembly_operations`` applies, or a bare unit its
  build holds once) each get the sub-build's steps once; while no step installs any, every frame does. A build
  walked in one frame keeps its key and its step ids; walked in more, each frame gets a key of its own and each step
  an id that names the frame (``<id>@<path>``), its ``retained_by`` and ``predecessors`` naming the steps of that
  frame. A frame of a sub-build that no step installs, while another frame of it is installed, is walked in no
  build: its parts belong to none and are in place in none, the main build's starting state included, so each
  is ``assembly.never_installed``.
- **The references** of a step walked in a sub-build's frame are resolved within that frame, as
  ``assembly_operations`` counts a sub-build's reference within one instance of its unit, then over the whole
  assembly; one that names an occurrence there that the whole assembly doesn't is rewritten to ``@`` and its id. A
  unit install that names no one instance gets a part that resolves to no occurrence, so the rules leave it
  undecided and let it move or enclose nothing (``sequence``); the reason it names none is kept for its row.

The copies are counted against ``MAX_WALKED`` before any is made."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace

from benchhand_contracts.models.project.assembly_schema import AssemblyFile

from benchhand_core.project.checks.placements import Placements, unit_reference
from benchhand_core.record.rules.assembly import TOO_LARGE
from benchhand_core.record.rules.steps.model import (
    UNIT_INSTALLING,
    AssemblyOperation,
    Operations,
    OperationsError,
)

MAX_WALKED = 20_000
"""The steps one order walk holds once each sub-build's steps are repeated per instance of its unit: ten times
FR-055's 2,000 authored steps. Past it nothing is copied, and the order isn't judged (``assembly.too_large``)."""
TOP = 0
"""The top's frame."""


@dataclass(frozen=True)
class Frame:
    """One subassembly instance, or the top (``sub`` ``None``): its instance path prefix and its container's frame."""

    sub: str | None
    prefix: str
    parent: int | None


@dataclass(frozen=True)
class Leaf:
    """One part instance: its instance path, its occurrence, part number and frame."""

    path: str
    occurrence: str
    pn: str
    frame: int


@dataclass(frozen=True)
class Tree:
    """The expanded assembly: its frames, the top first, its leaves, and each leaf's occurrence id in the walk."""

    frames: tuple[Frame, ...]
    leaves: tuple[Leaf, ...]
    ids: Mapping[str, str]
    """Each instance path -> its occurrence id in the walk: the occurrence's own while it has one instance."""

    @classmethod
    def expand(cls, model: AssemblyFile) -> Tree:
        """The tree of ``model``, which the scene has accepted: every container is defined and none holds itself, so
        the walk ends within the scene's bounds."""
        occurrences = model.occurrence or {}
        members, nested = _containers(model)
        frames, leaves, stack = [Frame(None, "", None)], list[Leaf](), [TOP]
        while stack:
            at = stack.pop()
            frame = frames[at]
            for ident in members.get(frame.sub, ()):
                each, path = occurrences[ident], f"{frame.prefix}/{ident}" if frame.prefix else ident
                if each.pn is not None:
                    leaves.append(Leaf(path, ident, each.pn, at))
                elif each.sub is not None:
                    stack.append(len(frames))
                    frames.append(Frame(each.sub, path, at))
            for sub in nested.get(frame.sub, ()):
                stack.append(len(frames))
                frames.append(Frame(sub, frame.prefix, at))
        counts = Counter(leaf.occurrence for leaf in leaves)
        ids = {leaf.path: leaf.occurrence if counts[leaf.occurrence] == 1 else leaf.path for leaf in leaves}
        return cls(tuple(frames), tuple(leaves), ids)

    def ancestors(self, frame: int) -> list[int]:
        """``frame`` and each frame that holds it, up to the top."""
        found: list[int] = []
        at: int | None = frame
        while at is not None:
            found.append(at)
            at = self.frames[at].parent
        return found


def _containers(model: AssemblyFile) -> tuple[dict[str | None, list[str]], dict[str | None, list[str]]]:
    """The occurrences in each container, the top ``None``, and the unplaced subassemblies that nest in each, as
    ``kernel/scene.py`` lays them out."""
    occurrences = model.occurrence or {}
    placed = {each.sub for each in occurrences.values() if each.sub is not None}
    members: dict[str | None, list[str]] = {}
    for ident, each in occurrences.items():
        members.setdefault(each.parent, []).append(ident)
    nested: dict[str | None, list[str]] = {}
    for ident, sub in (model.subassembly or {}).items():
        if ident not in placed:
            nested.setdefault(sub.parent, []).append(ident)
    return members, nested


@dataclass(frozen=True)
class Walk:
    """The steps the order rules walk, and how each maps back to the authored step it copies."""

    operations: Operations
    copies: Mapping[str, tuple[str, ...]]
    """Each authored step id -> the ids of its steps in the walk, in order."""
    doubts: Mapping[str, str]
    """Each walk step id whose unit install names no one instance -> why."""
    keys: Mapping[int, str]
    """Each walked frame of a sub-build -> its build key."""
    builds: frozenset[str]
    """The sub-builds the authored steps name."""


@dataclass
class _Index:
    """What the walk reads off the tree: the frames of each subassembly, each frame by its subassembly and path, the
    walk ids of the leaves each key names (a part number, or ``@`` and an occurrence id) over the whole assembly and
    within each frame of a sub-build, and, made once per unit a bare install names, its frames below each frame."""

    tree: Tree
    placements: Placements
    frames_of: Mapping[str, tuple[int, ...]]
    by_path: Mapping[tuple[str | None, str], int]
    everywhere: Mapping[str, tuple[str, ...]]
    inside: Mapping[int, Mapping[str, tuple[str, ...]]]
    below: dict[str, Mapping[int, tuple[int, ...]]] = field(default_factory=dict)

    @classmethod
    def of(cls, tree: Tree, placements: Placements, builds: frozenset[str]) -> _Index:
        frames_of: dict[str, list[int]] = {}
        for at, frame in enumerate(tree.frames):
            if frame.sub is not None:
                frames_of.setdefault(frame.sub, []).append(at)
        wanted = {at for sub in builds for at in frames_of.get(sub, ())}
        everywhere: dict[str, list[str]] = {}
        inside: dict[int, dict[str, list[str]]] = {}
        for leaf in tree.leaves:
            keys = (leaf.pn, f"@{leaf.occurrence}")
            ident = tree.ids[leaf.path]
            for key in keys:
                everywhere.setdefault(key, []).append(ident)
            for at in (each for each in tree.ancestors(leaf.frame) if each in wanted):
                for key in keys:
                    inside.setdefault(at, {}).setdefault(key, []).append(ident)
        return cls(
            tree,
            placements,
            {sub: tuple(found) for sub, found in frames_of.items()},
            {(frame.sub, frame.prefix): at for at, frame in enumerate(tree.frames)},
            {key: tuple(found) for key, found in everywhere.items()},
            {at: {key: tuple(found) for key, found in keyed.items()} for at, keyed in inside.items()},
        )

    def occurrence(self, ref: str, frame: int) -> str | None:
        """The walk id ``ref`` names for a step acting in ``frame``: within it, else over the whole assembly."""
        found = self.inside.get(frame, {}).get(ref) or self.everywhere.get(ref, ())
        return found[0] if len(found) == 1 else None

    def held(self, unit: str, frame: int) -> tuple[int, ...]:
        """The frames of ``unit`` that the build whose frame is ``frame`` holds: those that sit in no other build.
        A frame of ``unit`` in another build is never one, as ``Placements.held`` counts it."""
        if unit not in self.below:
            below: dict[int, list[int]] = {}
            for at in self.frames_of[unit]:
                below.setdefault(self._build(at), []).append(at)
            self.below[unit] = {outer: tuple(found) for outer, found in below.items()}
        return self.below[unit].get(frame, ())

    def _build(self, at: int) -> int:
        """The frame of the build that holds the frame ``at``: the nearest frame above it that is the top or a unit
        an occurrence places or a step builds."""
        stops = self.placements.stops
        return next(
            each
            for each in self.tree.ancestors(at)[1:]
            if (sub := self.tree.frames[each].sub) is None or sub in stops
        )

    def target(self, op: AssemblyOperation, frame: int) -> int | str | None:
        """The frame of the unit that ``op``, acting in ``frame``, installs, or why it names no one; ``None`` for a
        step that installs no subassembly's instance, which the rules judge as it stands."""
        named = unit_reference(op) if op.kind in UNIT_INSTALLING else None
        if named is None or named[0] not in self.frames_of or named[0] == op.sub_build:
            return None
        unit, placement = named
        if placement is None:
            found = self.held(unit, frame)
            if len(found) == 1:
                return found[0]
            if not found:
                return f"{op.id} names the unit {unit}, which its build holds no instance of: it sits in another build"
            return f"{op.id} names the unit {unit}, which its build holds {len(found):,} times: name one placement"
        if not self.placements.names(unit, placement, op.sub_build):
            return f"{op.id} names {op.part}, which names no placement of {unit} in the step's own build"
        prefix = self.tree.frames[frame].prefix
        at = self.by_path.get((unit, f"{prefix}/{placement}" if prefix else placement))
        return (
            at if at is not None else f"{op.id} names {op.part}, whose instance the assembly doesn't expand"
        )


def walk(operations: Operations, tree: Tree, placements: Placements) -> Walk:
    """The walk of the authored ``operations`` over ``tree``. OperationsError ``assembly.too_large`` when it would
    hold more than ``MAX_WALKED`` steps, before any is copied. A copy's id, ``<id>@<path>``, is never an authored
    one: the walk runs only on an assembly whose model the contract accepts, whose step ids hold no ``@``."""
    items = operations.items
    builds = frozenset(op.sub_build for op in items if op.sub_build is not None)
    index = _Index.of(tree, placements, builds)
    most = _most(items, index)
    if most > MAX_WALKED:
        message = (
            f"the sub-builds' steps, once per instance of their units, make {most:,} steps, past the fixed bound of "
            f"{MAX_WALKED:,}"
        )
        raise OperationsError(message, TOO_LARGE)
    chosen = _chosen(items, index, builds)
    copying = _Copying(
        index,
        _keys(chosen, _reserved(items) | frozenset(index.frames_of) | builds),
        chosen,
        {op.id: op for op in items},
    )
    made: list[AssemblyOperation] = []
    doubts: dict[str, str] = {}
    for op in items:
        for at in copying.frames(op):
            copy, doubt = copying.copy(op, copying.ident(op.id, at), (len(made), at))
            made.append(copy)
            if doubt is not None:
                doubts[copy.id] = doubt
    copies = {op.id: tuple(copying.ident(op.id, at) for at in copying.frames(op)) for op in items}
    return Walk(replace(operations, items=tuple(made)), copies, doubts, copying.keys, builds)


def _most(items: Sequence[AssemblyOperation], index: _Index) -> int:
    """How many steps the walk of ``items`` makes before any is copied."""
    return sum(len(index.frames_of.get(op.sub_build, (TOP,))) if op.sub_build else 1 for op in items)


class Scope:
    """Where each authored step acts and which instance of a unit it installs, as ``walk`` resolves them, read for one
    step rather than the walk's copies: a reader of the steps (the report) credits a step with no instance the order
    leaves undecided. ``None`` from :meth:`of` when the walk would be past ``MAX_WALKED``."""

    def __init__(self, items: Sequence[AssemblyOperation], index: _Index) -> None:
        self._index = index
        self._chosen = _chosen(
            items, index, frozenset(op.sub_build for op in items if op.sub_build is not None)
        )

    @classmethod
    def of(cls, operations: Operations, tree: Tree, placements: Placements) -> Scope | None:
        items = operations.items
        builds = frozenset(op.sub_build for op in items if op.sub_build is not None)
        index = _Index.of(tree, placements, builds)
        return None if _most(items, index) > MAX_WALKED else cls(items, index)

    def frames(self, op: AssemblyOperation) -> tuple[int, ...]:
        """The frames ``op`` acts in: the top for a main-build step, else the walked frames of its sub-build; none for
        a sub-build that names no subassembly."""
        return (TOP,) if op.sub_build is None else self._chosen.get(op.sub_build, ())

    def names_unit(self, op: AssemblyOperation) -> bool:
        """Whether ``op``'s part names a subassembly, bare or as ``unit@placement``."""
        named = unit_reference(op)
        return named is not None and named[0] in self._index.frames_of

    def installed(self, op: AssemblyOperation, frame: int) -> int | None:
        """The frame of the instance of its unit that ``op``, acting in ``frame``, installs; ``None`` when the step
        installs no one (``walk`` says why, in ``Walk.doubts``) or is no unit install."""
        found = self._index.target(op, frame)
        return found if isinstance(found, int) else None


def _chosen(
    items: Sequence[AssemblyOperation], index: _Index, builds: frozenset[str]
) -> Mapping[str, tuple[int, ...]]:
    """Each sub-build that is a subassembly -> the frames its steps are walked in: those some step installs, or
    every frame of it while none does. A step is resolved in every frame of its build to find them."""
    hit: dict[str, set[int]] = {}
    for op in items:
        for frame in index.frames_of.get(op.sub_build, ()) if op.sub_build is not None else (TOP,):
            found = index.target(op, frame)
            if isinstance(found, int) and (sub := index.tree.frames[found].sub) is not None:
                hit.setdefault(sub, set()).add(found)
    return {
        sub: tuple(sorted(hit.get(sub) or index.frames_of[sub])) for sub in builds if sub in index.frames_of
    }


def _reserved(items: Sequence[AssemblyOperation]) -> frozenset[str]:
    """Every bare reference an authored step makes, its part, receiver and closed parts: no build key the walk makes
    is one, so a reference to no build never names a walked frame's."""
    named = (ref for op in items for ref in (op.part, op.into, *op.closes) if ref is not None)
    return frozenset(ref for ref in named if "@" not in ref)


def _keys(chosen: Mapping[str, tuple[int, ...]], taken_already: frozenset[str]) -> Mapping[int, str]:
    """Each walked frame -> its build key: the sub-build's own while it is walked in one frame, else one per frame
    that no subassembly, authored sub-build, authored bare reference or other key has (``_reserved``)."""
    keys: dict[int, str] = {}
    taken = set(taken_already)
    for sub, frames in chosen.items():
        if len(frames) == 1:
            keys[frames[0]] = sub
            continue
        number = 0
        for frame in frames:
            while f"{sub}-{number}" in taken:
                number += 1
            keys[frame] = f"{sub}-{number}"
            taken.add(keys[frame])
    return keys


@dataclass(frozen=True)
class _Copying:
    """What each copy reads: the index, the build keys, each sub-build's walked frames and the authored steps."""

    index: _Index
    keys: Mapping[int, str]
    chosen: Mapping[str, tuple[int, ...]]
    steps: Mapping[str, AssemblyOperation]

    def frames(self, op: AssemblyOperation) -> tuple[int | None, ...]:
        """The frames ``op`` is walked in: the top for a main-build step, its sub-build's walked frames, or ``None``
        once for a sub-build that names no subassembly, which the rules judge as it stands."""
        if op.sub_build is None:
            return (TOP,)
        return self.chosen.get(op.sub_build, (None,))

    def ident(self, ident: str, frame: int | None) -> str:
        """The walk id of the authored step ``ident`` in ``frame``: its own, unless its build is walked in more than
        one frame."""
        op = self.steps[ident]
        if frame is None or op.sub_build is None or len(self.chosen.get(op.sub_build, ())) < 2:
            return ident
        return f"{ident}@{self.index.tree.frames[frame].prefix}"

    def copy(
        self, op: AssemblyOperation, ident: str, place: tuple[int, int | None]
    ) -> tuple[AssemblyOperation, str | None]:
        """``op`` as the walk's step ``ident``, at ``place``: its index in the walk and its frame; and why its unit
        install names no one instance, if it doesn't."""
        number, frame = place
        renamed = replace(
            op,
            id=ident,
            index=number,
            predecessors=self._renamed(op.predecessors, op, frame, every=True),
            retained_by=(
                self._renamed(op.retained_by, op, frame, every=False)
                if isinstance(op.retained_by, tuple)
                else op.retained_by
            ),
        )
        if frame is None:
            return renamed, None
        part, doubt = self._part(op, frame)
        if frame == TOP:
            return replace(renamed, part=part or op.part), doubt
        refs = replace(
            renamed,
            sub_build=self.keys.get(frame),
            part=part or self._ref(op.part, frame),
            into=None if op.into is None else self._ref(op.into, frame),
            closes=tuple(self._ref(each, frame) for each in op.closes),
        )
        return refs, doubt

    def _part(self, op: AssemblyOperation, frame: int) -> tuple[str | None, str | None]:
        """The part of a unit install in ``frame``: the key of the build of the frame it installs, the subassembly
        id of one no step builds, or a reference that resolves to no occurrence, with the reason. ``None`` for a step
        that installs no subassembly's instance."""
        found = self.index.target(op, frame)
        if found is None:
            return None, None
        unresolved = op.part if "@" in op.part else f"{op.part}@"
        if isinstance(found, str):
            return unresolved, found
        sub = self.index.tree.frames[found].sub
        if found in self.keys:
            return self.keys[found], None
        if sub not in self.chosen:
            return sub, None
        return unresolved, f"{op.id} names {op.part}, an instance of the unit its steps aren't walked in"

    def _ref(self, ref: str, frame: int) -> str:
        """``ref`` as a step acting in ``frame`` names it: ``@`` and the id it names there, when the whole assembly
        names another or none."""
        found = self.index.occurrence(ref, frame)
        return ref if found is None or found == self.index.occurrence(ref, TOP) else f"@{found}"

    def _renamed(
        self, ids: tuple[str, ...], op: AssemblyOperation, frame: int | None, *, every: bool
    ) -> tuple[str, ...]:
        """``ids`` as the walk names those steps: a step of ``op``'s own build in the same frame, a step of another
        build walked in several frames in each of them (``every``) or its first."""
        named: list[str] = []
        for each in ids:
            other = self.steps.get(each)
            walked = () if other is None else tuple(self.ident(each, at) for at in self.frames(other))
            if len(walked) < 2:
                named.append(each)
            elif other is not None and other.sub_build == op.sub_build:
                named.append(self.ident(each, frame))
            else:
                named.extend(walked if every else walked[:1])
        return tuple(named)
