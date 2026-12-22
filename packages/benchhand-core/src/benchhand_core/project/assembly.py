# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The assembly: ``assembly.toml`` and the ``assembly/<sub>.toml`` files split out of it, loaded as one
(design-v8.4 §2, assembly files; bead bhn-yxm1r.4).

Every table of an assembly file is keyed by its entity's id (``[occurrence.<id>]``), so the files of a split
assembly hold disjoint keys and the loader unions them: a split assembly loads to the same document and model as
the same tables in one file.

Two things can't be one document per key and are refused with ``save.invalid``, a finding at each place involved:

- an id defined in two files of the same table (a repeat within one file is already a TOML parse error);
- a cycle through ``parent`` or ``sub``: a subassembly nested in itself, whether by its own ``parent`` chain or by
  an occurrence that places it below itself.

A reference to an id that no file defines is representable but wrong, so it is the references check's finding
(M2.7), not this loader's. A file that is only schema-wrong keeps its tables in the merged document, as a single
file does."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from benchhand_contracts import Finding
from benchhand_contracts.models.project.assembly_schema import AssemblyFile

from benchhand_core.config.lines import KeyPath, Position, key_positions
from benchhand_core.project.load import ASSEMBLY, RECORD_SCHEMA, Loaded, judge
from benchhand_core.project.read import read_text
from benchhand_core.project.toml import SAVE_INVALID
from benchhand_core.record.finding import error
from benchhand_core.storage.inside import PathOutsideRootError, inside

ASSEMBLY_FILE = "assembly.toml"
ASSEMBLY_DIR = "assembly"
TABLES = {"subassembly": "subassembly", "occurrence": "occurrence", "joint": "joint", "kit": "kit line"}
"""The keyed tables of an assembly file, each with how a finding names one of its entries."""
_SPLIT_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*\.toml\Z")


@dataclass(frozen=True)
class Place:
    """Where a source names an entity: the file and the 1-based line and column."""

    path: str
    line: int | None
    column: int | None

    def __str__(self) -> str:
        return self.path if self.line is None else f"{self.path}:{self.line}"


@dataclass
class _Source:
    path: str
    text: str
    document: dict[str, Any]
    _positions: dict[KeyPath, Position] | None = None

    def place(self, *keys: str) -> Place:
        if self._positions is None:
            self._positions = key_positions(self.text)
        found = self._positions.get(keys)
        return Place(
            self.path, None if found is None else found.line, None if found is None else found.column
        )


def load_assembly(root: Path) -> Loaded[AssemblyFile]:
    """``assembly.toml`` and every ``assembly/*.toml`` below ``root`` as one assembly.

    Each file is judged against the assembly contract on its own, and its findings name it. The merged document
    and model are the union of the files' tables; they are ``None`` when a file or the union is unrepresentable,
    and ``model`` is ``None`` while any finding stands."""
    names = _split_names(root)
    if isinstance(names, Finding):
        return Loaded(ASSEMBLY_FILE, None, None, (names,))
    sources: list[_Source] = []
    findings: list[Finding] = []
    for relative in [ASSEMBLY_FILE, *names]:
        text = read_text(root, relative)
        if isinstance(text, Finding):
            if not (relative == ASSEMBLY_FILE and text.code == "record.missing" and names):
                findings.append(text)
            continue
        loaded = judge(relative, text, ASSEMBLY)
        findings.extend(loaded.findings)
        if loaded.document is not None:
            sources.append(_Source(relative, text, loaded.document))
    merged, repeats = _merge(sources)
    findings.extend(repeats)
    findings.extend(_cycles(sources, merged))
    if any(finding.code != RECORD_SCHEMA for finding in findings):
        return Loaded(ASSEMBLY_FILE, None, None, tuple(findings))
    if findings:
        return Loaded(ASSEMBLY_FILE, merged, None, tuple(findings))
    return Loaded(ASSEMBLY_FILE, merged, AssemblyFile.model_validate(merged), ())


def _split_names(root: Path) -> list[str] | Finding:
    """The ``assembly/<sub>.toml`` files below ``root``, by name; none when the folder is absent. A file whose name
    isn't a plain id followed by ``.toml`` isn't one."""
    try:
        folder = inside(root, ASSEMBLY_DIR)
        if not folder.exists():
            return []
        if not folder.is_dir():
            return error(
                "record.path_refused",
                ASSEMBLY_DIR,
                f"{ASSEMBLY_DIR} isn't a folder: another file has its name",
            )
        names = sorted(entry for entry in os.listdir(folder) if _SPLIT_NAME.match(entry))
    except PathOutsideRootError:
        return error(
            "record.path_refused",
            ASSEMBLY_DIR,
            f"{ASSEMBLY_DIR} resolves outside the project folder, so it isn't read",
        )
    except OSError as refusal:
        return error(
            "record.unreadable",
            ASSEMBLY_DIR,
            f"{ASSEMBLY_DIR} can't be listed: {refusal.strerror or 'refused'}",
        )
    return [f"{ASSEMBLY_DIR}/{name}" for name in names]


def _merge(sources: list[_Source]) -> tuple[dict[str, Any], list[Finding]]:
    """The union of the sources' keyed tables, the first definition of an id kept, and a finding at each place of
    an id that more than one source defines."""
    merged: dict[str, Any] = {}
    seen: dict[tuple[str, str], list[_Source]] = {}
    for source in sources:
        for table in TABLES:
            entries = source.document.get(table)
            if not isinstance(entries, dict):
                continue
            kept = merged.setdefault(table, {})
            for key, entry in entries.items():
                kept.setdefault(key, entry)
                seen.setdefault((table, key), []).append(source)
    found: list[Finding] = []
    for (table, key), owners in seen.items():
        if len(owners) > 1:
            found.extend(_repeat_findings(table, key, owners))
    return merged, found


def _repeat_findings(table: str, key: str, owners: list[_Source]) -> list[Finding]:
    places = [owner.place(table, key) for owner in owners]
    message = f"{TABLES[table]} {key} is defined in {' and in '.join(str(place) for place in places)}"
    return [_at(place, message, key) for place in places]


def _at(place: Place, message: str, subject: str) -> Finding:
    return error(SAVE_INVALID, place.path, message, line=place.line, column=place.column, subject=subject)


@dataclass(frozen=True)
class _Nesting:
    """``inner`` sits in ``outer``, as a subassembly's ``parent`` or an occurrence's ``sub`` and ``parent`` say."""

    inner: str
    outer: str
    place: Place


def _nestings(sources: list[_Source], merged: dict[str, Any]) -> list[_Nesting]:
    """Every nesting the first definition of an entity states."""
    found: list[_Nesting] = []
    for source in sources:
        for key, entry in _entries(source, merged, "subassembly"):
            if isinstance(entry.get("parent"), str):
                found.append(_Nesting(key, entry["parent"], source.place("subassembly", key, "parent")))
        for key, entry in _entries(source, merged, "occurrence"):
            if isinstance(entry.get("sub"), str) and isinstance(entry.get("parent"), str):
                found.append(_Nesting(entry["sub"], entry["parent"], source.place("occurrence", key)))
    return found


def _entries(source: _Source, merged: dict[str, Any], table: str) -> list[tuple[str, dict[str, Any]]]:
    """The entries of ``table`` that ``source`` holds and the merge kept, as mappings."""
    own = source.document.get(table)
    kept = merged.get(table, {})
    if not isinstance(own, dict):
        return []
    return [(key, entry) for key, entry in own.items() if isinstance(entry, dict) and kept.get(key) is entry]


def _cycles(sources: list[_Source], merged: dict[str, Any]) -> list[Finding]:
    """A finding at each nesting that lies on a cycle: every one whose two ends are in the same strongly connected
    group of the nesting graph."""
    nestings = _nestings(sources, merged)
    graph: dict[str, list[str]] = {}
    for nesting in nestings:
        graph.setdefault(nesting.inner, []).append(nesting.outer)
        graph.setdefault(nesting.outer, [])
    group = _groups(graph)
    closing: dict[int, list[_Nesting]] = {}
    for nesting in nestings:
        if group[nesting.inner] == group[nesting.outer]:
            closing.setdefault(group[nesting.inner], []).append(nesting)
    found: list[Finding] = []
    for number, edges in closing.items():
        members = sorted(name for name, each in group.items() if each == number)
        places = ", ".join(str(edge.place) for edge in edges)
        message = f"subassemblies {', '.join(members)} nest in a cycle, closed at {places}"
        found.extend(_at(edge.place, message, edge.inner) for edge in edges)
    return found


def _groups(graph: dict[str, list[str]]) -> dict[str, int]:
    """The number of the strongly connected group of each node, by Tarjan's algorithm, without recursion, so a long
    chain can't pass the interpreter's limit."""
    walk = _Walk(graph)
    for start in graph:
        if start not in walk.index:
            walk.run(start)
    return walk.group


class _Walk:
    def __init__(self, graph: dict[str, list[str]]) -> None:
        self.graph = graph
        self.index: dict[str, int] = {}
        self.low: dict[str, int] = {}
        self.stack: list[str] = []
        self.on_stack: set[str] = set()
        self.group: dict[str, int] = {}
        self.groups = 0

    def run(self, start: str) -> None:
        work = [(self._enter(start), iter(self.graph[start]))]
        while work:
            node, children = work[-1]
            child = next(children, None)
            if child is None:
                work.pop()
                self._leave(node, work[-1][0] if work else None)
            elif child not in self.index:
                work.append((self._enter(child), iter(self.graph[child])))
            elif child in self.on_stack:
                self.low[node] = min(self.low[node], self.index[child])

    def _enter(self, node: str) -> str:
        self.index[node] = self.low[node] = len(self.index)
        self.stack.append(node)
        self.on_stack.add(node)
        return node

    def _leave(self, node: str, parent: str | None) -> None:
        if parent is not None:
            self.low[parent] = min(self.low[parent], self.low[node])
        if self.low[node] != self.index[node]:
            return
        while True:
            member = self.stack.pop()
            self.on_stack.discard(member)
            self.group[member] = self.groups
            if member == node:
                break
        self.groups += 1
