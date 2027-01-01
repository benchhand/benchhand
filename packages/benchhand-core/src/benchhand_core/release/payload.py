# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The release payload: every handover zip entry but ``manifest.json``, with its sha256 and size, planned at
``release.prepare`` (design-v8.7 §10, §5 Release, step 1; §2 Required outputs; O28; bead bhn-hdcaj.5, M4.5).

Each entry from the build is a row of the kept build's receipt, at the zip path §10 gives its role:

- ``report/index.html``, ``report/report.pdf``, ``report/bom.csv`` and ``report/assembly.html`` become
  ``index.html``, ``report.pdf``, ``bom.csv`` and ``assembly.html``; ``viewer/index.html`` becomes ``viewer.html``;
- ``step/product.step`` and ``step/<PN>.step`` of each made part in the product tree, ``print/…``, ``cut/…``,
  ``drawings/…``, ``cad/…`` and ``env/lock.txt`` keep their paths.

Any other role, such as ``report/report.json``, the product GLB the viewer inlines, or a part's own records, ships no
entry. The entries the version's record makes a handover need are known before any build: the report, BOM, viewer,
product STEP and lock, a STEP for each made part in the product tree, ``print/hints.json`` with an FDM part,
``assembly.html`` when the project has operations, and every output a made part's process plugin declares for it,
such as an FDM part's ``print/<PN>.3mf`` and its other print files (§2 Required outputs). That plan comes from the
version's record and the process plugins a build runs, independently of the build's receipt and its
``outputs_present``, so a build whose receipt and checks both leave out a declared output can't stand for it. One
with no row in the receipt is a §10 entry with no planned role: ``release.prepare`` refuses with
``release.unplanned_entry`` naming it.

The version's source is ``source/<path>`` for each path its manifest lists, with the manifest's sha256 and the size of
the version tree's blob. A path that ``[source] no_redistribute`` matches ships no entry and is listed in
``missing``. ``mates_with`` lists each interface between an existing part and a part that isn't existing."""

from __future__ import annotations

import tomllib
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import pygit2
from benchhand_contracts.models.project.assembly_schema import AssemblyFile, ProjectRole
from benchhand_contracts.models.project.interfaces_schema import InterfacesFile
from benchhand_contracts.models.project.part_schema import PartFile, PartSupply
from benchhand_contracts.models.release.view_schema import MatesWith, PayloadEntry
from benchhand_contracts.models.store.manifest_schema import VersionManifest

from benchhand_core.checks.expected import made_parts
from benchhand_core.kernel.reuse import BOUND_PLUGINS
from benchhand_core.process.registry import ProcessRegistry
from benchhand_core.process.run import plugin_outputs
from benchhand_core.project.capture import glob_matches
from benchhand_core.project.checks.links import part_of, placed_parts
from benchhand_core.project.version_tree import SOURCE_ENTRY_PREFIX

__all__ = [
    "SOURCE_PREFIX",
    "UNPLANNED_ENTRY",
    "Payload",
    "Unplanned",
    "entry_role",
    "mates_with",
    "plan_payload",
]

UNPLANNED_ENTRY = "release.unplanned_entry"
SOURCE_PREFIX = SOURCE_ENTRY_PREFIX
_RENAMED = {
    "report/index.html": "index.html",
    "report/report.pdf": "report.pdf",
    "report/bom.csv": "bom.csv",
    "report/assembly.html": "assembly.html",
    "viewer/index.html": "viewer.html",
}
_KEPT_FOLDERS = ("print/", "cut/", "drawings/", "cad/")
_KEPT = frozenset({"step/product.step", "env/lock.txt"})
_ALWAYS = (
    "report/index.html",
    "report/report.pdf",
    "report/bom.csv",
    "viewer/index.html",
    "step/product.step",
    "env/lock.txt",
)
_SHIPS = frozenset({ProjectRole.product, ProjectRole.kit})


@dataclass(frozen=True)
class Payload:
    """The planned entries, sorted by path, and the source paths left out."""

    entries: list[PayloadEntry]
    missing: list[str]


class Unplanned(Exception):
    """A §10 entry the version needs has no planned role in its build: ``entry`` and ``role``."""

    def __init__(self, entry: str, role: str) -> None:
        super().__init__(f"the zip needs {entry}, and the build planned no output at {role}")
        self.entry = entry
        self.role = role


def _role_of(occurrence: Any, assembly: AssemblyFile, parts: Mapping[str, PartFile]) -> ProjectRole:
    """An occurrence's role: its own, else its subassembly's, else ``context`` for an existing part and ``product``
    for any other (design-v8.7 §2 Sourcing and role)."""
    if occurrence.role is not None:
        return occurrence.role
    subs = assembly.subassembly or {}
    parent = subs.get(occurrence.parent) if occurrence.parent is not None else None
    if parent is not None and parent.role is not None:
        return parent.role
    part = parts.get(getattr(occurrence, "pn", "") or "")
    return (
        ProjectRole.context
        if part is not None and part.supply is PartSupply.existing
        else ProjectRole.product
    )


def _shipped_parts(parts: Mapping[str, PartFile], assembly: AssemblyFile | None) -> list[str]:
    """The made parts whose STEP the zip holds: each one with no occurrence, or with one that ships."""
    made = [pn for pn, _ in made_parts(parts)]
    if assembly is None:
        return made
    roles: dict[str, set[ProjectRole]] = {}
    for occurrence in (assembly.occurrence or {}).values():
        pn = getattr(occurrence, "pn", None)
        if pn is not None:
            roles.setdefault(pn, set()).add(_role_of(occurrence, assembly, parts))
    return [pn for pn in made if pn not in roles or roles[pn] & _SHIPS]


def _entry_of(role: str, shipped: frozenset[str]) -> str | None:
    if role in _RENAMED:
        return _RENAMED[role]
    if role in _KEPT or role.startswith(_KEPT_FOLDERS):
        return role
    if role.startswith("step/") and role.endswith(".step"):
        return role if role[len("step/") : -len(".step")] in shipped else None
    return None


_ROLES = {entry: role for role, entry in _RENAMED.items()}


def entry_role(path: str) -> str | None:
    """The build-tree role a zip entry ``path`` of the payload is read from, the inverse of the module's mapping, or
    None for a ``source/`` entry, which comes from the version's tree (bead bhn-hdcaj.6, M4.6)."""
    if path.startswith(SOURCE_PREFIX):
        return None
    return _ROLES.get(path, path)


def _needed(
    parts: Mapping[str, PartFile],
    assembly: AssemblyFile | None,
    shipped: Sequence[str],
    registry: ProcessRegistry,
) -> list[str]:
    needed = [*_ALWAYS, *(f"step/{pn}.step" for pn in shipped)]
    if any(part.process == "fdm" for _, part in made_parts(parts)):
        needed.append("print/hints.json")
    if assembly is not None and assembly.operation:
        needed.append("report/assembly.html")
    needed.extend(output.role for output in plugin_outputs(registry, parts))
    return needed


def _no_redistribute(tree: pygit2.Tree) -> tuple[str, ...]:
    try:
        entry = tree["benchhand.toml"]
        document = tomllib.loads(entry.data.decode("utf-8")) if isinstance(entry, pygit2.Blob) else {}
    except (KeyError, UnicodeDecodeError, tomllib.TOMLDecodeError):
        return ()
    source = document.get("source")
    globs = source.get("no_redistribute", []) if isinstance(source, dict) else []
    return tuple(each for each in globs if isinstance(each, str))


def _blob_size(tree: pygit2.Tree, path: str) -> int | None:
    try:
        entry = tree[path]
    except (KeyError, ValueError):
        return None
    return entry.size if isinstance(entry, pygit2.Blob) else None


class SourceUnreadable(Exception):
    """A source path the version's manifest lists isn't a blob of its tree."""


def _source(tree: pygit2.Tree, manifest: VersionManifest) -> tuple[list[PayloadEntry], list[str]]:
    globs = _no_redistribute(tree)
    entries: list[PayloadEntry] = []
    missing: list[str] = []
    for path, sha256 in sorted(manifest.source.items()):
        if any(glob_matches(glob, path) for glob in globs):
            missing.append(path)
            continue
        size = _blob_size(tree, path)
        if size is None:
            raise SourceUnreadable(f"the version's manifest lists {path}, and its tree holds no file there")
        entries.append(PayloadEntry(path=f"{SOURCE_PREFIX}{path}", sha256=sha256, size=size))
    return entries, missing


def plan_payload(
    outputs: Iterable[Mapping[str, Any]],
    record: tuple[Mapping[str, PartFile], AssemblyFile | None],
    version: tuple[pygit2.Tree, VersionManifest],
    *,
    registry: ProcessRegistry = BOUND_PLUGINS,
) -> Payload:
    """The payload of a kept build's receipt ``outputs`` for the version's ``record`` (its parts and assembly) and
    its ``version`` tree and manifest (the module's rules), with the outputs ``registry``'s process plugins declare.
    Raises :class:`Unplanned` for a needed entry with no row, :class:`SourceUnreadable` for a listed source path the
    tree doesn't hold, and ``ValueError`` for a part whose plugin can't plan its outputs."""
    parts, assembly = record
    shipped = _shipped_parts(parts, assembly)
    rows = {row["role"]: row for row in outputs}
    for role in _needed(parts, assembly, shipped, registry):
        if role not in rows:
            raise Unplanned(_entry_of(role, frozenset(shipped)) or role, role)
    entries: list[PayloadEntry] = []
    for role, row in rows.items():
        path = _entry_of(role, frozenset(shipped))
        if path is not None:
            entries.append(PayloadEntry(path=path, sha256=row["sha256"], size=row["size"]))
    source, missing = _source(*version)
    entries.extend(source)
    return Payload(sorted(entries, key=lambda entry: entry.path), missing)


def mates_with(
    parts: Mapping[str, PartFile], interfaces: InterfacesFile | None, assembly: AssemblyFile | None
) -> list[MatesWith]:
    """One entry per interface that joins an existing part to a part that isn't existing, by interface id: what the
    product attaches to (design-v8.7 §2 Assembly operations, O28)."""
    if interfaces is None:
        return []
    placed = placed_parts(assembly) if assembly is not None else {}
    found: list[MatesWith] = []
    for interface_id, each in sorted(interfaces.root.items()):
        ends = [part_of(end.occ, parts, placed) for end in (each.a, each.b)]
        a, b = ends
        if a is None or b is None:
            continue
        existing = [pn for pn in (a, b) if parts[pn].supply is PartSupply.existing]
        if len(existing) != 1:
            continue
        other = b if existing[0] == a else a
        found.append(MatesWith(interface=interface_id, existing=existing[0], part=other, kind=each.kind))
    return found
