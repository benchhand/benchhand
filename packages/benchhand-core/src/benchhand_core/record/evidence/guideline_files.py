# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Discover guideline sets on disk and hash their bytes: the observation half of the prototype's guideline
discovery (guidelines.py:251-341 `_read`, `_scan`, `_refuse_key_collisions`, `discover`, at release.toml
reference_commit 412b5d9). Only the reader calls this.

A set is valid when its file parses, meets the manufacturing-guideline contract and passes the quantity rules
the contract cannot state (guidelines.guideline_problems, the prototype's guidelines.py:186 `validate`). A
refused file never enters resolution: the id it declares resolves to nothing, and the catalog lists it.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path, PurePosixPath

from benchhand_contracts import ContractViolation
from benchhand_contracts.validation import I_JSON_RULE

from benchhand_core.record import contracts
from benchhand_core.record.evidence.fingerprints import artifacts_named
from benchhand_core.record.evidence.guidelines import (
    SHIPPED_COPY,
    GuidelineCatalog,
    GuidelineSet,
    Refusal,
    guideline_problems,
)
from benchhand_core.record.evidence.source import FileSource
from benchhand_core.record.formats import MAX_TEXT_BYTES, FormatError, parse_yaml
from benchhand_core.record.ignore import is_junk
from benchhand_core.storage.inside import PathOutsideRootError, read_regular
from benchhand_core.storage.legacy import LegacyPathRefusedError

LINKED = "is a symbolic link"


@dataclass(frozen=True)
class Layer:
    """One directory of guideline files, shown in refusals as `shown`/<file name>; `copies` when it is a
    version's snapshot, which alone may hold the shipped--* copies a build writes; `shipped` when it is the
    shipped catalog."""

    directory: Path
    shown: str = ""
    copies: bool = False
    shipped: bool = False
    tree: FileSource | None = None  # reads `directory`, its project path, from this source, not from the disk


@dataclass(frozen=True)
class _File:
    """One *.yaml entry of a layer: its name, why it is refused before it is read, and how to read it."""

    name: str
    refused: str | None
    read: Callable[[], bytes]


def _contract_problem(violation: ContractViolation) -> str:
    """A contract violation as a refusal that quotes no value or key of the file, since it reaches a finding:
    the redacted pointer and the rule that failed, as the record files' findings give them (flow/records.py)."""
    if violation.schema_path:
        rule = contracts.shown_location(violation.schema_path)
    else:  # a boundary rule no schema keyword judges: text or a container outside I-JSON, or a NaN or Infinity
        rule = I_JSON_RULE if violation.message == I_JSON_RULE else "finite number"
    lacks = f": it lacks {violation.missing}" if violation.missing else ""
    return f"{violation.pointer or '/'}: this value breaks {rule}{lacks}"


def _read(file: _File) -> tuple[GuidelineSet | None, str | None, tuple[str, ...]]:
    """The set in one file, or None, the id it declares (when it declares one) and why it is refused
    (guidelines.py:251)."""
    try:
        raw = file.read()
    except (
        OSError,
        PathOutsideRootError,
    ):  # past the byte cap, no regular file, a refused path, or unreadable
        return None, None, ("cannot read the file: it is not a regular file within the size cap",)
    try:
        data = parse_yaml(raw.decode("utf-8"))
    except (UnicodeDecodeError, FormatError) as error:
        return None, None, (f"cannot read the file: {error}",)
    ident = data.get("id") if isinstance(data, dict) and isinstance(data.get("id"), str) else None
    found = contracts.violations("manufacturing-guideline", data)
    if found:
        return None, ident, tuple(_contract_problem(v) for v in found)
    problems = guideline_problems(data)
    if problems:
        return None, ident, tuple(problems)
    guideline = GuidelineSet(
        id=data["id"],
        revision=data["revision"],
        extends=tuple(data.get("extends", ())),
        abstract=bool(data.get("abstract", False)),
        scope=data["scope"],
        sha256=hashlib.sha256(raw).hexdigest(),
        file=file.name,
        artifacts=tuple(sorted(artifacts_named(data))),
    )
    return guideline, ident, ()


@dataclass
class _Scan:
    found: dict[str, GuidelineSet] = field(default_factory=dict)
    shown: dict[str, str] = field(default_factory=dict)  # where each found set is shown
    blocked: set[str] = field(default_factory=set)
    refused: list[Refusal] = field(default_factory=list)
    repeated: list[GuidelineSet] = field(default_factory=list)  # valid sets whose id an earlier file declared
    shipped: bool = False
    unlisted: str = ""  # the folder, when it exists and does not list


@dataclass(frozen=True)
class ShippedGuidelines:
    """The shipped guideline sets, read once from their directory by `load_shipped`: the last layer of a catalog,
    which the project's own sets override. A fixed source's assessment takes them, so no directory is read."""

    scan: _Scan


def load_shipped(directory: Path) -> ShippedGuidelines:
    """The shipped guideline sets of `directory`, read from disk now, each refused as a project's set is."""
    return ShippedGuidelines(_scan(Layer(directory, "shipped", shipped=True)))


def is_guideline_name(name: str) -> bool:
    """Whether a file named `name` in a guideline folder is a guideline file discovery reads: a *.yaml name but
    OS or tool junk (`is_junk`)."""
    return name.endswith(".yaml") and not is_junk(PurePosixPath(name))


def _path_files(directory: Path) -> list[_File]:
    """The *.yaml files of `directory` but OS or tool junk (`is_junk`), which is never entered through a link; a
    link among them is refused. OSError when `directory` exists and does not list."""
    # iterdir raises when the folder does not list; glob would read it as holding no set
    names = directory.iterdir() if directory.is_dir() and not directory.is_symlink() else ()
    paths = sorted(path for path in names if path.match("*.yaml") and not is_junk(PurePosixPath(path.name)))
    return [
        _File(path.name, LINKED if path.is_symlink() else None, partial(read_regular, path, MAX_TEXT_BYTES))
        for path in paths
    ]


def _source_names(tree: FileSource, folder: str) -> list[str]:
    """The *.yaml names in the folder `folder` of `tree` but OS or tool junk (`is_junk`, which a sealed version's check
    skips too); none when it is absent, no folder, a link, or refused (a link on its path under hw/).
    OSError (or PathOutsideRootError) when it exists and does not list."""
    if tree.is_link(folder):
        return []
    try:
        if tree.kind(folder) != "folder":
            return []
        names = tree.names(folder)
    except (FileNotFoundError, LegacyPathRefusedError):
        return []
    return [name for name in names if is_guideline_name(name)]


def _source_files(tree: FileSource, folder: str) -> list[_File]:
    """The *.yaml files of the folder `folder` of `tree`, each read through it; a link among them is refused, and
    anything but a regular file does not read, as a file of the project folder does (`_path_files`)."""
    return [
        _File(
            name,
            LINKED if tree.is_link(f"{folder}/{name}") else None,
            partial(tree.read, f"{folder}/{name}", MAX_TEXT_BYTES),
        )
        for name in _source_names(tree, folder)
    ]


def _files(layer: Layer) -> list[_File]:
    if layer.tree is None:
        return _path_files(layer.directory)
    return _source_files(layer.tree, layer.directory.as_posix())


def _scan(layer: Layer) -> _Scan:
    """The valid sets of one directory by id, the ids its refused files declare, the refusals, and whether it
    holds a shipped set or a copy of one (guidelines.py:278)."""
    try:
        files = _files(layer)
    except (OSError, PathOutsideRootError):  # a folder that exists and does not list holds no set read
        return _Scan(unlisted=layer.shown or layer.directory.as_posix())
    scan = _Scan()
    for file in files:
        _scan_file(layer, file, scan)
    return scan


def _scan_file(layer: Layer, file: _File, scan: _Scan) -> None:
    """Sort one file of ``layer`` into ``scan``: a set found, or a refusal with the id it declares, if any."""
    shown = f"{layer.shown}/{file.name}" if layer.shown else file.name
    copy = file.name.startswith(SHIPPED_COPY)
    if file.refused is not None or (copy and not layer.copies):
        reason = file.refused or f"{SHIPPED_COPY}* names are reserved for build copies"
        scan.refused.append(Refusal(shown, (reason,)))
        return
    guideline, ident, problems = _read(file)
    if guideline is not None and guideline.id in scan.found:
        scan.repeated.append(guideline)
        problems = (f"{guideline.id} is already defined in this directory",)
    if guideline is None or problems:
        scan.blocked.update({ident} if ident else set())
        scan.refused.append(Refusal(shown, problems))
        return
    scan.found[guideline.id] = guideline
    scan.shown[guideline.id] = shown
    scan.shipped = scan.shipped or layer.shipped or copy


def _refuse_key_collisions(winners: dict[str, GuidelineSet]) -> set[str]:
    """Remove each set whose packet key (fdm.a.b and fdm.a_b) an earlier id already has
    (guidelines.py:298)."""
    seen: set[str] = set()
    refused: set[str] = set()
    for ident in sorted(winners):
        stem = ident.replace(".", "_")
        if stem in seen:
            winners.pop(ident)
            refused.add(ident)
        seen.add(stem)
    return refused


def _layer_scan(layer: Layer | ShippedGuidelines) -> tuple[bool, _Scan]:
    """Whether the layer is the shipped catalog, and what it holds."""
    if isinstance(layer, ShippedGuidelines):
        return True, layer.scan
    return layer.shipped, _scan(layer)


def discover(layers: Iterable[Layer | ShippedGuidelines]) -> GuidelineCatalog:
    """The catalog of the layers, the first holding an id winning (guidelines.py:312). A shipped layer that
    holds a valid set counts as read even when other layers win all its ids; a version's copy counts only
    when it wins. A winner whose packet key an earlier id already has is refused at the file it was read from.
    `valid` keeps every valid set of every layer, the ones that lost an id (to a layer or to a file of the same
    directory) or a packet key too, for what a caller
    reads of the files rather than of the resolution."""
    winners: dict[str, GuidelineSet] = {}
    shown: dict[str, str] = {}
    blocked: set[str] = set()
    refused: list[Refusal] = []
    unlisted: list[str] = []
    valid: list[GuidelineSet] = []
    has_shipped = False
    for layer in layers:
        shipped, scan = _layer_scan(layer)
        unlisted += [scan.unlisted] if scan.unlisted else []
        blocked |= scan.blocked
        refused += scan.refused
        valid += [*scan.found.values(), *scan.repeated]
        has_shipped = has_shipped or (shipped and scan.shipped)
        for ident, guideline in scan.found.items():
            if ident not in winners and ident not in blocked:
                winners[ident] = guideline
                shown[ident] = scan.shown[ident]
                has_shipped = has_shipped or scan.shipped
    collisions = _refuse_key_collisions(winners)
    refused += [
        Refusal(shown[ident], (f"{ident} has the packet key of another set",)) for ident in sorted(collisions)
    ]
    return GuidelineCatalog(
        winners, frozenset(blocked | collisions), has_shipped, tuple(refused), tuple(unlisted), tuple(valid)
    )


def holds_shipped_copies(directory: Path, tree: FileSource | None = None) -> bool:
    """Whether a version's snapshot copied shipped sets; with `tree`, `directory` is its project path in it."""
    if tree is not None:
        try:
            names = _source_names(tree, directory.as_posix())
        except (OSError, PathOutsideRootError):  # the snapshot's discovery reports it
            return False
        return any(name.startswith(SHIPPED_COPY) for name in names)
    return directory.is_dir() and any(directory.glob(f"{SHIPPED_COPY}*.yaml"))
