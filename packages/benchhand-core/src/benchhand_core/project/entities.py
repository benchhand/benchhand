# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Entity derivation: the project files of a capture as one canonical JSON document per entity kind, keyed by entity
id (design-v8.7 §§2, 3; contract ``store/entities``; bead bhn-gp6tx.5).

The loaders of M1.4 read and judge each file. A file the loader can't give a document for is unrepresentable, and so
is a value that RFC 8785 can't hold exactly: an integer beyond ±(2^53 - 1), a NaN or an infinity, or a TOML date or
time, which JSON has no form for [C-58]. Two entities that share a kind and an id are unrepresentable too. Each is a
``save.invalid`` finding at the file, and nothing is derived. A file that parses but breaks its contract is
representable: its entities are kept as the file holds them, and its findings are returned for the save to record.

The value check runs over every parsed document before any entity is derived, so nothing is hashed for a project
that holds such a value."""

from __future__ import annotations

import math
from collections.abc import Callable, Collection, Iterator
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from benchhand_contracts import Finding

from benchhand_core.config.lines import KeyPath, key_positions, locate
from benchhand_core.project.assembly import ASSEMBLY_DIR, ASSEMBLY_FILE, load_assembly
from benchhand_core.project.load import (
    DECISIONS_DIR,
    FLOW_FILE,
    FRONT_MATTER,
    INTERFACES_FILE,
    MACHINES_FILE,
    MATERIALS_FILE,
    REQUIREMENTS_FILE,
    Loaded,
    load_decision,
    load_flow,
    load_interfaces,
    load_machines,
    load_materials,
    load_part,
    load_requirements,
)
from benchhand_core.project.read import read_text
from benchhand_core.project.settings import load_project_settings
from benchhand_core.project.toml import SAVE_INVALID
from benchhand_core.record.finding import error

MAX_EXACT_INTEGER = 2**53 - 1
"""The largest integer magnitude RFC 8785 holds exactly: its numbers are IEEE 754 doubles (I-JSON)."""

KINDS = (
    "requirements",
    "decisions",
    "parts",
    "parameters",
    "inputs",
    "hints",
    "drawings",
    "load_cases",
    "subassemblies",
    "occurrences",
    "joints",
    "kit_lines",
    "materials",
    "machines",
    "interfaces",
    "stages",
    "transitions",
    "flow",
)
"""Every entity kind, one document each; a kind with no entity is an empty document."""

_KEYED_FILES = {
    REQUIREMENTS_FILE: ("requirements", load_requirements),
    MATERIALS_FILE: ("materials", load_materials),
    INTERFACES_FILE: ("interfaces", load_interfaces),
    MACHINES_FILE: ("machines", load_machines),
}
_PART_TABLES = {"parameters": "parameters", "inputs": "inputs", "hints": "hints"}
_ASSEMBLY_TABLES = {
    "subassembly": "subassemblies",
    "occurrence": "occurrences",
    "joint": "joints",
    "kit": "kit_lines",
}


@dataclass(frozen=True)
class Entities:
    """A capture's entities: ``kinds`` maps each of ``KINDS`` to its entities by id. ``settings`` is what
    ``benchhand.toml`` parsed to, ``parts`` every part's PN, and ``findings`` the contract failures of files that
    parsed, which the save records."""

    kinds: dict[str, dict[str, Any]]
    settings: dict[str, Any]
    findings: tuple[Finding, ...]

    @property
    def parts(self) -> list[str]:
        return sorted(self.kinds["parts"])


@dataclass(frozen=True)
class Unrepresentable:
    """A capture that can't be one document per key: each finding says where, and nothing was derived or hashed."""

    findings: tuple[Finding, ...]


@dataclass(frozen=True)
class _Parsed:
    """One project file as it parsed: its path and document."""

    path: str
    document: dict[str, Any]


@dataclass
class _Loads:
    """What the loaders gave for a capture: the documents by file, and every finding of a file that parsed."""

    parsed: list[_Parsed] = field(default_factory=list)
    refusals: list[Finding] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    bodies: dict[str, str] = field(default_factory=dict)

    def take(self, loaded: Loaded[Any]) -> dict[str, Any] | None:
        if loaded.document is None:
            self.refusals.extend(loaded.findings)
            return None
        self.findings.extend(loaded.findings)
        if loaded.body is not None:
            self.bodies[loaded.path] = loaded.body
        documents = loaded.documents or {loaded.path: loaded.document}
        self.parsed.extend(_Parsed(path, document) for path, document in documents.items())
        return loaded.document


def derive_entities(root: Path, sources: Collection[str]) -> Entities | Unrepresentable:
    """The entities of the project at ``root``, read from the files of ``sources``, the capture's project-relative
    paths. A file the capture doesn't hold is absent, so its entities are none."""
    loads = _Loads()
    settings = loads.take(load_project_settings(root))
    documents = _documents(root, sources, loads)
    if loads.refusals:
        return Unrepresentable(tuple(loads.refusals))
    out_of_domain = [finding for parsed in loads.parsed for finding in _domain_findings(root, parsed)]
    if out_of_domain:
        return Unrepresentable(tuple(out_of_domain))
    collector = _Collector(root, loads.bodies)
    for path, document in documents:
        _derive(collector, path, document)
    if collector.repeats:
        return Unrepresentable(tuple(collector.repeats))
    return Entities(collector.kinds, settings or {}, tuple(loads.findings))


def _documents(root: Path, sources: Collection[str], loads: _Loads) -> list[tuple[str, dict[str, Any]]]:
    """Each captured project file's document, by the path the derivation keys its kind by: the assembly's files load
    as one, under ``assembly.toml``."""
    documents: list[tuple[str, dict[str, Any] | None]] = []
    for relative in sorted(sources):
        loader = _loader(relative)
        if loader is not None:
            documents.append((relative, loads.take(loader(root))))
    if any(_is_assembly(relative) for relative in sources):
        documents.append((ASSEMBLY_FILE, loads.take(load_assembly(root))))
    return [(path, document) for path, document in documents if document is not None]


def _loader(relative: str) -> Callable[[Path], Loaded[Any]] | None:
    """The loader of the project file ``relative``, or ``None`` for a file that holds no entity."""
    if relative in _KEYED_FILES:
        return _KEYED_FILES[relative][1]
    if relative == FLOW_FILE:
        return load_flow
    pn = _part_number(relative)
    if pn is not None:
        return lambda root: load_part(root, pn)
    parts = PurePosixPath(relative).parts
    if len(parts) == 2 and parts[0] == DECISIONS_DIR and parts[1].endswith(".md"):
        return lambda root: load_decision(root, relative)
    return None


def _part_number(relative: str) -> str | None:
    parts = PurePosixPath(relative).parts
    if len(parts) == 3 and parts[0] == "parts" and parts[2] == "part.toml":
        return parts[1]
    return None


def _is_assembly(relative: str) -> bool:
    parts = PurePosixPath(relative).parts
    return relative == ASSEMBLY_FILE or (
        len(parts) == 2 and parts[0] == ASSEMBLY_DIR and relative.endswith(".toml")
    )


def _derive(collector: _Collector, path: str, document: dict[str, Any]) -> None:
    if path in _KEYED_FILES:
        kind = _KEYED_FILES[path][0]
        for key, value in document.items():
            collector.add(kind, key, value, path, (key,))
        return
    pn = _part_number(path)
    if pn is not None:
        _derive_part(collector, path, pn, document)
    elif path == FLOW_FILE:
        _derive_flow(collector, document)
    elif path == ASSEMBLY_FILE:
        _derive_assembly(collector, document)
    else:
        _derive_decision(collector, path, document)


def _derive_part(collector: _Collector, path: str, pn: str, document: dict[str, Any]) -> None:
    """A part's own keys as its ``parts`` entity, less the tables that are entities of their own, ``PN/<key>``."""
    part: dict[str, Any] = {}
    for key, value in document.items():
        if key in _PART_TABLES and isinstance(value, dict):
            for name, entry in value.items():
                collector.add(_PART_TABLES[key], f"{pn}/{name}", entry, path, (key, name))
        elif key == "drawing" and isinstance(value, dict):
            collector.add("drawings", f"{pn}/drawing", value, path, (key,))
        elif key == "load_case" and _with_ids(value, "id"):
            for index, entry in enumerate(value):
                collector.add("load_cases", f"{pn}/{entry['id']}", entry, path, (key, index))
        else:
            part[key] = value
    collector.add("parts", pn, part, path, ())


def _derive_flow(collector: _Collector, document: dict[str, Any]) -> None:
    """``[[stages]]`` by id with ``order``, its 1-based place; ``[[transitions]]`` by ``from→to``; the other tables
    of ``flow.toml`` by name."""
    for key, value in document.items():
        if key == "stages" and _with_ids(value, "id"):
            for index, stage in enumerate(value):
                collector.add("stages", stage["id"], stage | {"order": index + 1}, FLOW_FILE, (key, index))
        elif key == "transitions" and _with_ids(value, "from", "to"):
            for index, move in enumerate(value):
                collector.add("transitions", f"{move['from']}→{move['to']}", move, FLOW_FILE, (key, index))
        else:
            collector.add("flow", key, value, FLOW_FILE, (key,))


def _derive_assembly(collector: _Collector, document: dict[str, Any]) -> None:
    """The keyed tables of the merged assembly. The loader refuses an id two files define, so each is one entity."""
    for table, kind in _ASSEMBLY_TABLES.items():
        entries = document.get(table)
        if isinstance(entries, dict):
            for key, value in entries.items():
                collector.add(kind, key, value, ASSEMBLY_FILE, (table, key))


def _derive_decision(collector: _Collector, path: str, document: dict[str, Any]) -> None:
    decision_id = document.get("id")
    if not isinstance(decision_id, str):
        collector.refuse(path, ("id",), f"{path} names no decision id, so its decision can't be keyed")
        return
    collector.add(
        "decisions", decision_id, document | {"body": collector.bodies.get(path, "")}, path, ("id",)
    )


def _with_ids(value: Any, *names: str) -> bool:
    """Whether ``value`` is an array of tables that each hold the string keys ``names``."""
    return isinstance(value, list) and all(
        isinstance(item, dict) and all(isinstance(item.get(name), str) for name in names) for item in value
    )


class _Collector:
    """The entities by kind, and a ``save.invalid`` finding at each place that repeats a kind's id."""

    def __init__(self, root: Path, bodies: dict[str, str]) -> None:
        self.root = root
        self.bodies = bodies
        self.kinds: dict[str, dict[str, Any]] = {kind: {} for kind in KINDS}
        self.repeats: list[Finding] = []
        self._origins: dict[tuple[str, str], str] = {}

    def add(self, kind: str, key: str, value: Any, path: str, keys: KeyPath) -> None:
        first = self._origins.setdefault((kind, key), path)
        if key in self.kinds[kind]:
            message = (
                f"{path} defines {kind} entity {key} again (first in {first}), so it can't be one document"
            )
            self.refuse(path, keys, message, subject=key)
            return
        self.kinds[kind][key] = value

    def refuse(self, path: str, keys: KeyPath, message: str, *, subject: str | None = None) -> None:
        line = _line(self.root, path, keys)
        self.repeats.append(error(SAVE_INVALID, path, message, line=line, subject=subject))


def _domain_findings(root: Path, parsed: _Parsed) -> Iterator[Finding]:
    """A ``save.invalid`` finding for each value of ``parsed`` that RFC 8785 can't hold."""
    for keys, reason in _out_of_domain(parsed.document, ()):
        key = _toml_key(keys)
        yield error(
            SAVE_INVALID,
            parsed.path,
            f"{key} in {parsed.path} is {reason}, so no version can be saved",
            line=_line(root, parsed.path, keys),
            subject=_subject(parsed.path, keys),
        )


def _out_of_domain(node: Any, keys: KeyPath) -> Iterator[tuple[KeyPath, str]]:
    if isinstance(node, dict):
        for key, value in node.items():
            yield from _out_of_domain(value, (*keys, key))
    elif isinstance(node, list):
        for index, value in enumerate(node):
            yield from _out_of_domain(value, (*keys, index))
    else:
        reason = _scalar_refusal(node)
        if reason is not None:
            yield keys, reason


def _scalar_refusal(value: Any) -> str | None:
    if value is None or isinstance(value, (bool, str)):
        return None
    if isinstance(value, int):
        return (
            None
            if abs(value) <= MAX_EXACT_INTEGER
            else "an integer beyond ±(2^53 - 1), which RFC 8785 can't hold exactly"
        )
    if isinstance(value, float):
        return None if math.isfinite(value) else "not a finite number, which JSON can't hold"
    return f"a TOML {type(value).__name__}, which JSON has no form for"


def _toml_key(keys: KeyPath) -> str:
    text = ""
    for key in keys:
        text += f"[{key}]" if isinstance(key, int) else (f".{key}" if text else key)
    return text or "the document"


def _subject(path: str, keys: KeyPath) -> str | None:
    """The entity a value belongs to, where its key path names one: ``PN/<name>`` for a part's parameter, input
    binding or hints, the part's PN for its other keys, and the id of a keyed file's entry."""
    pn = _part_number(path)
    if pn is not None:
        if len(keys) >= 2 and keys[0] in _PART_TABLES:
            return f"{pn}/{keys[1]}"
        return pn
    if path in _KEYED_FILES and keys:
        return str(keys[0])
    return None


def _line(root: Path, path: str, keys: KeyPath) -> int | None:
    """The line of the file ``path`` that names ``keys``, read again for a finding, or ``None`` when it can't be."""
    text = read_text(root, path)
    if isinstance(text, Finding):
        return None
    offset = 0
    if path.endswith(".md"):
        match = FRONT_MATTER.match(text)
        if match is None:
            return None
        text, offset = match["front"], 1
    found = locate(key_positions(text), keys)
    return None if found is None else found.line + offset


__all__ = ["KINDS", "Entities", "Unrepresentable", "derive_entities"]
