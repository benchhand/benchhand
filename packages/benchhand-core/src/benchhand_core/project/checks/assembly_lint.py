# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``assembly_lint`` save check: the size of the assembly's structure, as warnings, and the one id the build
refuses (design-v8.7 §2, Assembly files; design-v4 §2, rules 4 and 5; M2.7). ``split_suggested`` and ``depth`` ship in
M2, each a ``warn``. The groups and the proposed moves are M6's.

- **Size (rule 4).** An assembly file, ``assembly.toml`` or one ``assembly/<sub>.toml``, that holds more than
  ``SPLIT_OCCURRENCES`` occurrences should be split. The count is per file, whatever the parents.
- **Depth (rule 5).** At most ``MAX_DEPTH`` levels below the top assembly (product, module, unit, sub-unit). A
  subassembly nests in another by its own ``parent`` and by an occurrence that places it (``sub``) in a ``parent``;
  its level is one more than the deepest of those.
- **Occurrence id.** A part number in lower case is the id of that part's implicit occurrence, so an occurrence that
  places a part under its own part number in lower case (``[occurrence.wb-0001]`` with ``pn = "WB-0001"``) would read
  as the implicit one, and the build refuses it with ``kernel.tree_refused``. The build compares the occurrence's
  expanded instance path (``kernel/scene.py``), so only an occurrence with no placing prefix counts: one in the top
  or in an unplaced subassembly that nests, by ``parent``, only in unprefixed ones. ``arm-1/lmp-0001`` is fine. It is
  ``assembly.occurrence_id_implicit``, a ``fail`` on save, naming the occurrence, its part number and the rule.

An assembly that the loader couldn't read, or that breaks its contract, is ``unknown`` with
``assembly.input_invalid``: the ``schema`` check carries the failure, and the lint never passes over it."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from benchhand_contracts.models.project.assembly_schema import AssemblyFile

from benchhand_core.project.checks.status import FAIL, UNKNOWN, WARN, Issue, issue
from benchhand_core.project.load import Loaded

SPLIT_OCCURRENCES = 40
MAX_DEPTH = 3


def assembly_lint_issues(assembly: Loaded[AssemblyFile]) -> list[Issue]:
    """The ``split_suggested`` and ``depth`` warnings of ``assembly``, or ``unknown`` when it wasn't read."""
    model = assembly.model
    if model is None:
        message = f"{assembly.path} isn't readable or breaks its contract, so its structure isn't linted"
        return [issue(UNKNOWN, "assembly.input_invalid", assembly.path, message, subject=assembly.path)]
    found: list[Issue] = []
    documents = assembly.documents or {assembly.path: assembly.document or {}}
    for path in sorted(documents):
        count = len(_table(documents[path], "occurrence"))
        if count > SPLIT_OCCURRENCES:
            message = (
                f"{path} holds {count} occurrences, more than {SPLIT_OCCURRENCES}: split groups out of it"
            )
            found.append(issue(WARN, "assembly.split_suggested", path, message, subject=path))
    found.extend(_implicit_ids(model, documents, assembly.path))
    levels = _levels(model)
    for sub_id in sorted(levels):
        if levels[sub_id] > MAX_DEPTH:
            path = _holder(documents, sub_id) or assembly.path
            message = f"subassembly {sub_id} is {levels[sub_id]} levels below the top, more than {MAX_DEPTH}"
            found.append(issue(WARN, "assembly.depth", path, message, subject=sub_id))
    return found


def _implicit_ids(
    assembly: AssemblyFile, documents: Mapping[str, Mapping[str, Any]], top: str
) -> list[Issue]:
    """A ``fail`` for each occurrence whose id is its own part number in lower case, which is the id of the part's
    implicit occurrence."""
    found: list[Issue] = []
    placed = {each.sub for each in (assembly.occurrence or {}).values() if each.sub is not None}
    for ident, each in sorted((assembly.occurrence or {}).items()):
        if each.pn is not None and ident == each.pn.lower() and _unprefixed(assembly, placed, each.parent):
            path = next(
                (name for name, doc in sorted(documents.items()) if ident in _table(doc, "occurrence")), top
            )
            message = (
                f"the occurrence {ident} places {each.pn} under its own part number in lower case, which is the id of "
                f"the implicit occurrence of {each.pn}, so the build refuses it: choose an unused occurrence id"
            )
            found.append(issue(FAIL, "assembly.occurrence_id_implicit", path, message, subject=ident))
    return found


def _unprefixed(assembly: AssemblyFile, placed: set[str], container: str | None) -> bool:
    """Whether the instance path of an occurrence in ``container`` has no placing prefix: the container is the top, or
    a subassembly no occurrence places whose own ``parent`` chain is as unprefixed. A placed subassembly adds the id of
    the occurrence that places it."""
    subs = assembly.subassembly or {}
    seen: set[str] = set()
    while container is not None:
        if container in placed or container in seen or container not in subs:
            return False
        seen.add(container)
        container = subs[container].parent
    return True


def _table(document: Mapping[str, Any], name: str) -> Mapping[str, Any]:
    table = document.get(name)
    return table if isinstance(table, Mapping) else {}


def _holder(documents: Mapping[str, Mapping[str, Any]], sub_id: str) -> str | None:
    """The file that defines the subassembly ``sub_id``."""
    return next((path for path, each in documents.items() if sub_id in _table(each, "subassembly")), None)


def _outers(assembly: AssemblyFile) -> dict[str, set[str]]:
    """The subassemblies each subassembly nests in, by either edge: its ``parent``, and the ``parent`` of each
    occurrence that places it. A parent that is no subassembly is the top."""
    subs = assembly.subassembly or {}
    outers: dict[str, set[str]] = {name: set() for name in subs}
    for name, each in subs.items():
        if each.parent in subs:
            outers[name].add(each.parent)
    for each in (assembly.occurrence or {}).values():
        inner, outer = each.sub, each.parent
        if inner in outers and outer in subs:
            outers[inner].add(outer)
    return outers


def _levels(assembly: AssemblyFile) -> dict[str, int]:
    """Each subassembly's level below the top: 1 for one that nests in none, else one more than the deepest it nests
    in. The loader refuses a cycle; the walk is iterative, so a long chain needs no deep recursion, and a cycle that
    reached it would end the walk rather than loop."""
    outers = _outers(assembly)
    levels: dict[str, int] = {}
    for start in outers:
        stack, open_ = [start], {start}
        while stack:
            name = stack[-1]
            pending = next((each for each in outers[name] if each not in levels and each not in open_), None)
            if pending is not None:
                stack.append(pending)
                open_.add(pending)
                continue
            levels[name] = 1 + max((levels.get(each, 0) for each in outers[name]), default=0)
            stack.pop()
            open_.discard(name)
    return levels
