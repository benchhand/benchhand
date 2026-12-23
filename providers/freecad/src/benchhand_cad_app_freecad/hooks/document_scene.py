# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What the ``cad-app/document-export`` hook checks of a scene before any FreeCAD job starts (design-v8.7 §22).

The schema checks each field of ``CadAppDocumentExportInput``. That every reference names an entity of the input is
a host rule, which this module doesn't take on trust: a scene it can't build as a document, such as an occurrence of
a part that the scene doesn't list, a subassembly that holds itself or a rotation about no axis, is described, and
the hook answers ``unknown`` with the description and starts no job. It imports nothing of FreeCAD, so the hook, in
the provider's process, calls it.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from graphlib import CycleError, TopologicalSorter
from typing import Any


def scene_problem(scene: dict[str, Any]) -> str | None:
    """Why ``scene`` can't be built as a document, or None: the first of the checks below that it fails."""
    for check in (_duplicates, _dangling, _axes, _cycle):
        if (problem := check(scene)) is not None:
            return problem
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
        if each.get("parent") is not None and each["parent"] not in subs:
            return f"the occurrence {each['id']} sits in {each['parent']}, which the scene doesn't list"
        if "pn" in each and each["pn"] not in parts:
            return f"the occurrence {each['id']} is of the part {each['pn']}, which the scene doesn't list"
        if "sub" in each and each["sub"] not in subs:
            return f"the occurrence {each['id']} is of the subassembly {each['sub']}, which the scene doesn't list"
    return None


def _axes(scene: dict[str, Any]) -> str | None:
    """A rotation needs an axis to turn about, even by 0 degrees."""
    for each in scene["occurrences"]:
        if not math.hypot(*each["rot"]["axis"]) > 0:
            return f"the rotation of the occurrence {each['id']} has no axis"
    return None


def _cycle(scene: dict[str, Any]) -> str | None:
    """A subassembly that, through its nesting or the occurrences it holds, contains itself has no finite document.
    A node is a subassembly id, or ``None`` for the root's Assembly; an edge runs from a holder to what it holds."""
    held: dict[str | None, set[str | None]] = {}
    for sub in scene["subassemblies"]:
        held.setdefault(sub.get("parent"), set()).add(sub["id"])
    for each in scene["occurrences"]:
        if "sub" in each:
            held.setdefault(each.get("parent"), set()).add(each["sub"])
    try:
        TopologicalSorter({node: held.get(node, set()) for node in held}).prepare()
    except CycleError as error:
        ids = list(dict.fromkeys(str(node) for node in error.args[1] if node is not None))
        return f"the subassemblies {', '.join(ids)} contain themselves"
    return None
