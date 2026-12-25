# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What the ``cad-app/document-export`` hook checks of a scene before any FreeCAD job starts (design-v8.7 §22).

The schema checks each field of ``CadAppDocumentExportInput``. That every reference names an entity of the input is
a host rule, which this module doesn't take on trust: a scene it can't build as a document, such as an occurrence of
a part that the scene doesn't list, a subassembly that holds itself, a scene whose expansion is past M3.3a's bounds
(nesting, occurrence paths, scene nodes), a rotation about no axis, a joint whose axis has no length, whose
instance path the scene doesn't hold or that FreeCAD can't hold (``document_joints``), or joints whose references
alone would read back past the bound of a job's result, is described, and the hook answers ``unknown`` with the description and starts no job. It imports nothing of FreeCAD, so the hook, in
the provider's process, calls it.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from typing import Any, Final

from benchhand_contracts import kernel_tree_limits

from benchhand_cad_app_freecad.hooks.document_joints import joints_problem, reference_bytes
from benchhand_cad_app_freecad.runner import RESULT_MAX_BYTES

MAX_NESTING: Final = 256
"""The ceiling of ``assembly.max_depth``: subassembly instances on one chain. The host's M3.3a expansion holds a
project to the run's own, lower, limit; the hook holds any scene to the ceiling."""
MAX_PATHS: Final = 5000
"""FR-055's one bound on the expanded occurrence paths, ``pn`` and ``sub`` alike (``MAX_OCCURRENCES`` of the core)."""
_TOP = None
_OPEN, _DONE = 1, 2


def scene_problem(scene: dict[str, Any]) -> str | None:
    """Why ``scene`` can't be built as a document, or None: the first of the checks below that it fails."""
    for check in (_duplicates, _dangling, _axes, _expansion, joints_problem, _references):
        if (problem := check(scene)) is not None:
            return problem
    return None


def _references(scene: dict[str, Any]) -> str | None:
    """Whether the Labels that the joints' references name would alone take the readback past
    ``RESULT_MAX_BYTES``, the most of a job's result the runner reads, so the hook refuses the scene before the
    jobs rather than after FreeCAD wrote the whole document."""
    size = reference_bytes(scene)
    if size > RESULT_MAX_BYTES:
        return (
            f"the joints' references would read back as at least {size:,} bytes, past the {RESULT_MAX_BYTES:,} "
            "bytes of a job's result"
        )
    return None


def _first_repeat(values: Iterable[str]) -> str | None:
    seen: set[str] = set()
    for value in values:
        if value in seen:
            return value
        seen.add(value)
    return None


def _duplicates(scene: dict[str, Any]) -> str | None:
    """Two parts of one part number, two subassemblies of one id or two occurrences of one id would share a Label."""
    for kind, found in (
        ("part number", _first_repeat(each["pn"] for each in scene["parts"])),
        ("subassembly", _first_repeat(each["id"] for each in scene["subassemblies"])),
        ("occurrence", _first_repeat(each["id"] for each in scene["occurrences"])),
    ):
        if found is not None:
            return f"the scene names the {kind} {found} twice, so its objects would share a Label"
    return None


def _dangling(scene: dict[str, Any]) -> str | None:
    """A reference to a part or a subassembly that the scene doesn't list."""
    parts = {each["pn"] for each in scene["parts"]}
    subs = {each["id"] for each in scene["subassemblies"]}
    for sub in scene["subassemblies"]:
        if sub.get("parent") is not None and sub["parent"] not in subs:
            return f"the subassembly {sub['id']} sits in {sub['parent']}, which the scene doesn't list"
    for each in scene["occurrences"]:
        if (problem := _dangling_occurrence(each, parts, subs)) is not None:
            return problem
    return None


def _dangling_occurrence(each: dict[str, Any], parts: set[str], subs: set[str]) -> str | None:
    if each.get("parent") is not None and each["parent"] not in subs:
        return f"the occurrence {each['id']} sits in {each['parent']}, which the scene doesn't list"
    if "pn" in each and each["pn"] not in parts:
        return f"the occurrence {each['id']} is of the part {each['pn']}, which the scene doesn't list"
    if "sub" in each and each["sub"] not in subs:
        return (
            f"the occurrence {each['id']} is of the subassembly {each['sub']}, which the scene doesn't list"
        )
    return None


def _axes(scene: dict[str, Any]) -> str | None:
    """A rotation needs an axis to turn about, even by 0 degrees."""
    for each in scene["occurrences"]:
        if not math.hypot(*each["rot"]["axis"]) > 0:
            return f"the rotation of the occurrence {each['id']} has no axis"
    return None


class _Problem(Exception):
    """The reason a scene's expansion can't be built; ``_expansion`` returns it as text."""


@dataclass(frozen=True)
class _Size:
    """What one instance of a container expands to: its part occurrence paths, the paths of the occurrences that
    place a subassembly, its groups (one for each subassembly instance below it, placed or not, at any depth) and
    the number of subassembly instances on its longest chain."""

    parts: int = 0
    placings: int = 0
    groups: int = 0
    depth: int = 0

    @property
    def paths(self) -> int:
        """Every occurrence path, ``pn`` and ``sub`` alike: FR-055 bounds them together."""
        return self.parts + self.placings

    def holding(self, below: _Size, *, placed: bool) -> _Size:
        """This size with one more subassembly instance below it, whose own size is ``below``."""
        return _Size(
            self.parts + below.parts,
            self.placings + placed + below.placings,
            self.groups + 1 + below.groups,
            max(self.depth, 1 + below.depth),
        )


class _Layout:
    """The scene by container: a subassembly id, or ``None`` for the root's Assembly. An occurrence that places a
    subassembly expands it once; a subassembly that none places is expanded once, where its ``parent`` puts it."""

    def __init__(self, scene: dict[str, Any]) -> None:
        self.subs = {each["id"] for each in scene["subassemblies"]}
        placed = {each["sub"] for each in scene["occurrences"] if "sub" in each}
        self.members: dict[str | None, list[dict[str, Any]]] = {}
        for each in scene["occurrences"]:
            self.members.setdefault(each.get("parent"), []).append(each)
        self.nested: dict[str | None, list[str]] = {}
        for sub in scene["subassemblies"]:
            if sub["id"] not in placed:
                self.nested.setdefault(sub.get("parent"), []).append(sub["id"])

    def children(self, container: str | None) -> Iterator[tuple[str, bool]]:
        """Each subassembly instance below ``container`` as ``(subassembly, whether an occurrence places it)``."""
        for each in self.members.get(container, ()):
            if "sub" in each:
                yield each["sub"], True
        for sub in self.nested.get(container, ()):
            yield sub, False

    def size_of(self, container: str | None, below: dict[str | None, _Size]) -> _Size:
        """The size of ``container`` once the size of every subassembly below it is in ``below``."""
        size = _Size(parts=sum(1 for each in self.members.get(container, ()) if "pn" in each))
        for sub, placed in self.children(container):
            size = size.holding(below[sub], placed=placed)
        return size


def _expanded(layout: _Layout) -> _Size:
    """What the scene expands to, counted over the subassembly graph alone, one pass over each container and no
    recursion. A subassembly that, through its nesting or the occurrences it holds, contains itself, or that no walk
    from the top reaches, has no finite document."""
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
        if (again := next((sub for sub in waiting if state.get(sub) == _OPEN), None)) is not None:
            raise _Problem(f"the subassembly {again} contains itself, through its nesting or its occurrences")
        if waiting:
            stack.extend(waiting)
            continue
        sizes[node] = layout.size_of(node, sizes)
        state[node] = _DONE
        stack.pop()
    if unreached := sorted(layout.subs - state.keys()):
        raise _Problem(f"the subassemblies {', '.join(unreached)} contain themselves")
    return sizes[_TOP]


def _expansion(scene: dict[str, Any]) -> str | None:
    """Why the scene can't be built as the instances M3.3a's expansion gives it, or None: a subassembly that
    contains itself, or a nesting, a count of occurrence paths or a scene tree past the bounds, counted before any
    job starts. The nesting is checked first, so the counts it bounds stay small enough to print."""
    try:
        size = _expanded(_Layout(scene))
    except _Problem as problem:
        return str(problem)
    _, max_nodes = kernel_tree_limits()
    nodes = 1 + size.groups + size.parts
    for broken, message in (
        (
            size.depth > MAX_NESTING,
            f"nests subassembly instances {size.depth:,} levels deep, past {MAX_NESTING:,}",
        ),
        (
            size.paths > MAX_PATHS,
            f"expands to {size.paths:,} occurrence instance paths, past the fixed bound of {MAX_PATHS:,}",
        ),
        (
            nodes > max_nodes,
            f"expands to a scene tree of {nodes:,} nodes, past the fixed bound of {max_nodes:,}",
        ),
    ):
        if broken:
            return f"the scene {message}, so no document was written"
    return None
