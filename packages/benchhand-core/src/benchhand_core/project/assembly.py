# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The assembly: ``assembly.toml`` and the ``assembly/<sub>.toml`` files split out of it, loaded as one
(design-v8.4 §2, assembly files; bead bhn-yxm1r.4).

Every table of an assembly file is keyed by its entity's id (``[occurrence.<id>]``), so the files of a split
assembly hold disjoint keys and the loader unions them: a split assembly loads to the same document and model as
the same tables in one file.

Three things can't be one document per key and are refused with ``save.invalid``, a finding at each place involved:

- an id defined in two files of the same table (a repeat within one file is already a TOML parse error);
- a top-level name that two files define when it isn't a table of entries in each: a table in one and a value in
  the other, or an unknown table in both (one file would say the same name twice, which is a TOML parse error);
- a cycle through ``parent`` or ``sub``: a subassembly nested in itself, whether by its own ``parent`` chain or by
  an occurrence that places it below itself;
- an operation id that two ``[[operation]]`` tables give, in one file or in two.

``[[operation]]`` is an array of tables, not a keyed table, because its order is the assembly sequence (design-v8.7
§2, Assembly operations; M4.8). A subassembly file holds its own steps, and a unit is built before it is installed,
so the sequence (:func:`in_sequence`) takes the operations of each ``assembly/<sub>.toml`` in name order, then those of
``assembly.toml``: a sub-build in its own file comes before the top's step that installs its unit. The merged
document's ``operation`` holds them in that order.

A reference to an id that no file defines is representable but wrong, so it is the references check's finding
(M2.7), not this loader's. A file that is only schema-wrong keeps everything it parsed in the merged document, as a
single file does: its unknown tables and a known table that isn't a mapping stay too. ``documents`` keeps what
each file parsed to whole, merged or not, so a collision drops no parsed value.

The folder is read under limits of its own, since the cap on one file doesn't bound a folder: at most
``MAX_SPLIT_ENTRIES`` entries are listed, and the files of the assembly together are read up to ``TOML_CAP_BYTES``,
the cap of the single file they replace, counted in the bytes read, before any of them is decoded, so a file that
isn't UTF-8 counts too. Past either, the finding is ``record.too_large`` naming ``assembly/``."""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from itertools import islice
from pathlib import Path
from typing import Any

from benchhand_contracts import Finding
from benchhand_contracts.models.project.assembly_schema import AssemblyFile

from benchhand_core.config.lines import MAX_DEPTH, KeyPath, Position, depth_over, key_positions
from benchhand_core.project.load import ASSEMBLY, RECORD_SCHEMA, Loaded, judge
from benchhand_core.project.read import (
    TOML_CAP_BYTES,
    Refused,
    decode,
    missing_finding,
    read_bytes,
    too_large_finding,
)
from benchhand_core.project.toml import SAVE_INVALID
from benchhand_core.record.finding import error
from benchhand_core.storage.inside import PathOutsideRootError, inside

ASSEMBLY_FILE = "assembly.toml"
ASSEMBLY_DIR = "assembly"
OPERATIONS = "operation"
"""The array of tables of an assembly file whose order is the assembly sequence."""
TABLES = {"subassembly": "subassembly", "occurrence": "occurrence", "joint": "joint", "kit": "kit line"}
"""The keyed tables of an assembly file, each with how a finding names one of its entries."""
MAX_SPLIT_ENTRIES = 1024
"""The most entries of ``assembly/`` the loader lists, whatever their names, before it refuses the folder."""
_SPLIT_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*\.toml\Z")


def in_sequence(paths: Iterable[str]) -> list[str]:
    """The assembly files ``paths`` in the order of the assembly sequence: each ``assembly/<sub>.toml`` in name
    order, then ``assembly.toml``. The loader, the ``assembly_operations`` check and the entity ``order`` read the
    steps in this order."""
    return sorted(paths, key=lambda path: (path == ASSEMBLY_FILE, path))


def is_assembly_file(relative: str) -> bool:
    """Whether the project path ``relative`` is a file :func:`load_assembly` reads: ``assembly.toml``, or an
    ``assembly/<sub>.toml`` whose name is a plain id followed by ``.toml``."""
    folder, _, name = relative.rpartition("/")
    return relative == ASSEMBLY_FILE or (folder == ASSEMBLY_DIR and _SPLIT_NAME.match(name) is not None)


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

    def place(self, *keys: str | int) -> Place:
        if self._positions is None:
            # A document nested past the cap isn't indexed: the index of a deep header is quadratic in its depth.
            deep = depth_over(self.document, MAX_DEPTH) > MAX_DEPTH
            self._positions = {} if deep else key_positions(self.text)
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
    return assembly_of(names, lambda relative, cap: read_bytes(root, relative, cap=cap))


def assembly_of(names: list[str], read: Callable[[str, int], bytes | Refused]) -> Loaded[AssemblyFile]:
    """The assembly of ``assembly.toml`` and the split files ``names``, each ``assembly/<sub>.toml``, whose bytes
    ``read`` gives by path within the most bytes it is handed: :func:`load_assembly` of a folder, or a saved version's
    files from its commit's tree (:mod:`~benchhand_core.project.committed`), judged and merged the same way."""
    sources: list[_Source] = []
    findings: list[Finding] = []
    if _read_files(read, names, sources, findings):
        return _unrepresentable(sources, (_too_large_folder(),))
    merged, repeats = _merge(sources)
    findings.extend(repeats)
    findings.extend(_repeated_operations(sources))
    findings.extend(_cycles(sources, merged))
    documents = {source.path: source.document for source in sources}
    if any(finding.code != RECORD_SCHEMA for finding in findings):
        return Loaded(ASSEMBLY_FILE, None, None, tuple(findings), documents=documents)
    if findings:
        return Loaded(ASSEMBLY_FILE, merged, None, tuple(findings), documents=documents)
    return Loaded(ASSEMBLY_FILE, merged, AssemblyFile.model_validate(merged), (), documents=documents)


def assembly_of_files(files: Mapping[str, bytes]) -> Loaded[AssemblyFile]:
    """The assembly of the bytes ``files`` holds, by path, as :func:`assembly_sources` read them, judged and merged
    as :func:`load_assembly` judges a folder's: a caller that checked those very bytes parses no other copy of them
    (bead bhn-zr467). A path ``files`` lacks is missing."""

    def read(relative: str, cap: int) -> bytes | Refused:
        data = files.get(relative)
        if data is None:
            return Refused(missing_finding(relative))
        return data if len(data) <= cap else Refused(too_large_finding(relative, cap), len(data))

    return assembly_of(sorted(path for path in files if path != ASSEMBLY_FILE), read)


def assembly_sources(root: Path, *, skip: str | None = None) -> dict[str, bytes] | Finding:
    """The bytes of ``assembly.toml`` and of each ``assembly/*.toml`` below ``root``, but ``skip``, by path, read as
    :func:`load_assembly` reads them, within the same byte budget, so a caller can judge the assembly with one of its
    files replaced. A file that is missing is left out; the first one that can't be read is its refusal, and a
    folder past the budget ``record.too_large``."""
    names = _split_names(root)
    if isinstance(names, Finding):
        return names
    found: dict[str, bytes] = {}
    left = TOML_CAP_BYTES
    for relative in [ASSEMBLY_FILE, *names]:
        if relative == skip:
            continue
        data = read_bytes(root, relative, cap=min(TOML_CAP_BYTES, left))
        if isinstance(data, Refused):
            if _past_the_budget(data, left):
                return _too_large_folder()
            if data.finding.code == "record.missing":
                continue
            return data.finding
        left -= len(data)
        found[relative] = data
    return found


def _read_files(
    read: Callable[[str, int], bytes | Refused],
    names: list[str],
    sources: list[_Source],
    findings: list[Finding],
) -> bool:
    """Read and judge ``assembly.toml`` and each of ``names``, appending the documents read to ``sources`` and the
    findings to ``findings``. True when the folder's byte budget ran out, with nothing more read."""
    left = TOML_CAP_BYTES
    for relative in [ASSEMBLY_FILE, *names]:
        data = read(relative, min(TOML_CAP_BYTES, left))
        if isinstance(data, Refused):
            if _past_the_budget(data, left):
                return True
            if not (relative == ASSEMBLY_FILE and data.finding.code == "record.missing" and names):
                findings.append(data.finding)
            continue
        left -= len(data)
        _judge_file(relative, data, sources, findings)
    return False


def _judge_file(relative: str, data: bytes, sources: list[_Source], findings: list[Finding]) -> None:
    text = decode(relative, data)
    if isinstance(text, Finding):
        findings.append(text)
        return
    loaded = judge(relative, text, ASSEMBLY)
    findings.extend(loaded.findings)
    if loaded.document is not None:
        sources.append(_Source(relative, text, loaded.document))


def _unrepresentable(sources: list[_Source], findings: tuple[Finding, ...]) -> Loaded[AssemblyFile]:
    return Loaded(
        ASSEMBLY_FILE, None, None, findings, documents={source.path: source.document for source in sources}
    )


def _past_the_budget(refused: Refused, left: int) -> bool:
    """Whether the refusal is the folder's budget running out, not one file past the cap of one file. The size is
    the one the first read found, so the file isn't read again."""
    if refused.finding.code != "record.too_large" or left >= TOML_CAP_BYTES:
        return False
    return refused.size is None or refused.size <= TOML_CAP_BYTES


def _too_large_folder() -> Finding:
    return error(
        "record.too_large",
        ASSEMBLY_DIR,
        f"{ASSEMBLY_DIR}/ holds more than {MAX_SPLIT_ENTRIES} entries or {TOML_CAP_BYTES:,} bytes of assembly "
        "files: the assembly is past its limits",
    )


def _listed(folder: Path, limit: int) -> list[str]:
    """At most ``limit`` names of the entries of ``folder``, read one at a time, so a folder of millions is never
    held whole."""
    with os.scandir(folder) as entries:
        return [entry.name for entry in islice(entries, limit)]


def _split_names(root: Path) -> list[str] | Finding:
    """The ``assembly/<sub>.toml`` files below ``root``, by name; none when the folder is absent. A file whose name
    isn't a plain id followed by ``.toml`` isn't one."""
    try:
        folder = inside(root, ASSEMBLY_DIR)
        if not folder.exists():
            return []
        if not folder.is_dir():
            return assembly_dir_refused()
        return split_files(_listed(folder, MAX_SPLIT_ENTRIES + 1))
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


def split_files(entries: Iterable[str]) -> list[str] | Finding:
    """The ``assembly/<sub>.toml`` files of the folder whose entries are ``entries``, by path, at most
    ``MAX_SPLIT_ENTRIES`` of them taken, else ``record.too_large``. An entry whose name isn't a plain id followed by
    ``.toml`` isn't one."""
    listed = list(islice(entries, MAX_SPLIT_ENTRIES + 1))
    if len(listed) > MAX_SPLIT_ENTRIES:
        return _too_large_folder()
    return [
        f"{ASSEMBLY_DIR}/{name}" for name in sorted(entry for entry in listed if _SPLIT_NAME.match(entry))
    ]


def assembly_dir_refused() -> Finding:
    """``record.path_refused`` for ``assembly``: a file, not a folder, has its name."""
    return error(
        "record.path_refused",
        ASSEMBLY_DIR,
        f"{ASSEMBLY_DIR} isn't a folder: another file has its name",
    )


def _merge(sources: list[_Source]) -> tuple[dict[str, Any], list[Finding]]:
    """The document the sources hold together, and a finding at each place of an id that more than one source
    defines, and of a top-level name that they define in a way one file couldn't.

    The keyed tables are the union of the sources' entries, the first definition of an id kept. What isn't a keyed
    table of mappings stays as the first source holding it has it: an unknown table, and a known table that
    isn't a mapping, so the merged document keeps all that was parsed and a single file merges to itself. A name
    that two sources define, and that isn't a keyed table of mappings in each, is a collision: the merge keeps the
    first, and the finding refuses the document, whose every source is still whole in ``Loaded.documents``."""
    merged: dict[str, Any] = {}
    seen: dict[tuple[str, str], list[_Source]] = {}
    owners: dict[str, list[_Source]] = {}
    for source in sources:
        for name, value in source.document.items():
            owners.setdefault(name, []).append(source)
            if name in TABLES and isinstance(value, dict):
                _union(merged.setdefault(name, {}), name, value, source, seen)
    steps = {
        source.path: tables
        for source in sources
        if isinstance(tables := source.document.get(OPERATIONS), list)
    }
    if steps:
        merged[OPERATIONS] = [table for path in in_sequence(steps) for table in steps[path]]
    for source in sources:
        for name, value in source.document.items():
            merged.setdefault(name, value)
    found = [
        finding
        for (table, key), holders in seen.items()
        if len(holders) > 1
        for finding in _repeat_findings(table, key, holders)
    ]
    found.extend(
        finding
        for name, holders in owners.items()
        if len(holders) > 1 and not _keyed_in_each(name, holders)
        for finding in _collision_findings(name, holders)
    )
    return merged, found


def _union(
    kept: dict[str, Any],
    table: str,
    entries: dict[str, Any],
    source: _Source,
    seen: dict[tuple[str, str], list[_Source]],
) -> None:
    """Add the ``entries`` of ``source``'s ``table`` to ``kept``, the first definition of an id staying, and note
    each source in ``seen``."""
    for key, entry in entries.items():
        kept.setdefault(key, entry)
        seen.setdefault((table, key), []).append(source)


def _keyed_in_each(name: str, holders: list[_Source]) -> bool:
    """Whether ``name`` is a keyed table of entries in each of ``holders``, which the union merges, or the
    ``[[operation]]`` array in each, which the merge joins in the order of the sequence."""
    if name == OPERATIONS:
        return all(isinstance(holder.document[name], list) for holder in holders)
    return name in TABLES and all(isinstance(holder.document[name], dict) for holder in holders)


def _repeated_operations(sources: list[_Source]) -> list[Finding]:
    """A finding at each ``[[operation]]`` table whose string ``id`` another one gives too, in its file or another:
    an operation is one document per id."""
    places: dict[str, list[Place]] = {}
    for source in sources:
        tables = source.document.get(OPERATIONS)
        for index, table in enumerate(tables if isinstance(tables, list) else ()):
            step = table.get("id") if isinstance(table, dict) else None
            if isinstance(step, str):
                places.setdefault(step, []).append(source.place(OPERATIONS, index, "id"))
    found: list[Finding] = []
    for step, where in places.items():
        if len(where) > 1:
            message = f"operation {step} is defined at {' and at '.join(str(place) for place in where)}"
            found.extend(_at(place, message, step) for place in where)
    return found


def _collision_findings(name: str, holders: list[_Source]) -> list[Finding]:
    places = [holder.place(name) for holder in holders]
    message = (
        f"{name} is defined in {' and in '.join(str(place) for place in places)}, "
        "and the files don't hold it as one table of entries"
    )
    return [_at(place, message, name) for place in places]


def _repeat_findings(table: str, key: str, owners: list[_Source]) -> list[Finding]:
    places = [owner.place(table, key) for owner in owners]
    message = f"{TABLES[table]} {key} is defined in {' and in '.join(str(place) for place in places)}"
    return [_at(place, message, key) for place in places]


def _at(place: Place, message: str, subject: str) -> Finding:
    # A finding takes no empty subject, and an empty quoted key is a legal name.
    return error(
        SAVE_INVALID, place.path, message, line=place.line, column=place.column, subject=subject or None
    )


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
