# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Entity derivation: a capture's project files as one entity document each (design-v8.7 §§2, 3; design-v4 §3;
contract ``store/entities``; bead bhn-gp6tx.5). The documents' shape is
:mod:`benchhand_core.project.entity_documents`.

A capture maps each captured project-relative path to its bytes, the blobs the save took. Derivation reads only
those bytes: the loaders of M1.4 run on a private folder that holds just the captured project files, so a file on
disk that the capture left out, a split assembly file included, is never read. Each file is created there anew
(``O_EXCL``), so no blob can replace another. Two captured paths that differ only in case or Unicode normalisation
would be one file on a case- or normalisation-insensitive volume, and the loaders would read one of them while the
manifest hashed both, so they are ``save.path_alias``, found before a byte is written.

The loaders read and judge each file. A file the loader can't give a document for is unrepresentable, and so is a
value RFC 8785 can't hold exactly: an integer beyond ±(2^53 - 1), a NaN or an infinity, or a TOML date or time,
which JSON has no form for [C-58]. So are two entities with one path and a key that can't be a path. Each is a
``save.invalid`` finding at the file, and nothing is derived. A file that parses but breaks its contract is
representable: its entities are kept as the file holds them, and its findings are returned for the save to record.

A preflight parses every captured project file, ``benchhand.toml`` included, and checks every value before any
loader runs. A file past ``TOML_CAP_BYTES`` is ``record.too_large`` there, so it is never copied to the private
folder. The settings loader fingerprints ``benchhand.toml`` with a sha256 as it reads it, so nothing is hashed
for a capture that fails the preflight."""

from __future__ import annotations

import contextlib
import errno
import hashlib
import math
import os
import tempfile
import unicodedata
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from benchhand_contracts import Finding

from benchhand_core.config.lines import MAX_DEPTH, KeyPath, depth_over, key_positions, locate
from benchhand_core.project.assembly import OPERATIONS, in_sequence, is_assembly_file, load_assembly
from benchhand_core.project.decisions import read_status
from benchhand_core.project.entity_documents import (
    KINDS,
    Collector,
    Entity,
    envelope,
    hints,
    input_binding,
    is_process_id,
    material,
    parameter,
)
from benchhand_core.project.explorations import (
    EXPLORATION,
    ROUND,
    exploration_path,
    folder_key,
    is_exploration_file,
    round_key,
    sketch_digests,
)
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
    load_toml,
    too_deep_finding,
)
from benchhand_core.project.read import TOML_CAP_BYTES, decode, read_text, too_large_finding
from benchhand_core.project.settings import CONFIG_FILE, load_project_settings
from benchhand_core.project.toml import SAVE_INVALID, parse_toml
from benchhand_core.record.finding import error

MAX_EXACT_INTEGER = 2**53 - 1
"""The largest integer magnitude RFC 8785 holds exactly: its numbers are IEEE 754 doubles (I-JSON)."""
PATH_ALIAS = "save.path_alias"
_NOWHERE = "benchhand-captured-link"
"""The target of each link of a project view: a name in the link's own folder that the view never holds."""

_KEYED_FILES = {
    REQUIREMENTS_FILE: ("requirement", load_requirements),
    MATERIALS_FILE: ("material", load_materials),
    INTERFACES_FILE: ("interface", load_interfaces),
    MACHINES_FILE: ("machine", load_machines),
}
_PART_TABLES = {"parameters": ("parameter", parameter), "inputs": ("input", input_binding)}
_ASSEMBLY_TABLES = {
    "subassembly": "subassembly",
    "occurrence": "occurrence",
    "joint": "joint",
    "kit": "kit_line",
}


@dataclass(frozen=True)
class Entities:
    """A capture's entities, by their path below ``entities/``. ``settings`` is what ``benchhand.toml`` parsed to,
    every value as the file holds it, and ``findings`` the contract failures of files that parsed, which the save records."""

    entities: dict[str, Entity]
    settings: dict[str, Any]
    findings: tuple[Finding, ...]

    def of_kind(self, kind: str) -> dict[str, dict[str, Any]]:
        """The documents of ``kind``, by key."""
        return {entity.key: entity.document for entity in self.entities.values() if entity.kind == kind}

    @property
    def parts(self) -> list[str]:
        return sorted(self.of_kind("part"))


@dataclass(frozen=True)
class Unrepresentable:
    """A capture that can't be a version: each finding says where, and nothing was derived. When the preflight
    refused it, a parse error or a value RFC 8785 can't hold, nothing was hashed either."""

    findings: tuple[Finding, ...]


@dataclass
class _Loads:
    """What the loaders gave: the documents by file, the refusals, and every finding of a file that parsed."""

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
        return loaded.document


def derive_entities(
    capture: Mapping[str, bytes], sketches: Mapping[str, str] | None = None
) -> Entities | Unrepresentable:
    """The entities of the capture: each captured project-relative path with its bytes. A path the capture doesn't
    hold is absent, so its entities are none. A path that isn't a normalised relative one is a caller's error.
    ``sketches`` is the sha256 of each captured sketch by its path, for a caller that keeps no sketch's bytes;
    without it, each sketch a round names is hashed from the capture, one at a time."""
    project_files = {path: capture[path] for path in sorted(capture) if is_project_file(path)}
    aliases = _aliases(project_files)
    checked = {path: _preflight(path, data) for path, data in project_files.items()}
    refusals = [*aliases, *(finding for found, _ in checked.values() for finding in found)]
    if refusals:
        return Unrepresentable(tuple(refusals))
    settings = checked[CONFIG_FILE][1] if CONFIG_FILE in checked else None
    with _view(project_files) as root:
        if isinstance(root, Unrepresentable):
            return root
        return _derive(root, list(project_files), settings or {}, _sketch_digest(capture, sketches))


def _sketch_digest(
    capture: Mapping[str, bytes], sketches: Mapping[str, str] | None
) -> Callable[[str], str | None]:
    if sketches is not None:
        return sketches.get

    def digest(path: str) -> str | None:
        return hashlib.sha256(capture[path]).hexdigest() if path in capture else None

    return digest


def is_project_file(relative: str) -> bool:
    """Whether a loader reads the project file ``relative``."""
    return relative == CONFIG_FILE or is_assembly_file(relative) or _loader(relative) is not None


def _aliases(paths: Iterable[str]) -> list[Finding]:
    """A ``save.path_alias`` finding for each path that names, folder by folder, the same file or folder as an
    earlier one once case and Unicode normalisation are set aside, as a case- or normalisation-insensitive volume
    does. Such a pair holds two blobs where the private folder would hold one."""
    seen: dict[tuple[str, ...], tuple[str, ...]] = {}
    findings: list[Finding] = []
    for relative in paths:
        parts = _segments(relative)
        for depth in range(1, len(parts) + 1):
            named = parts[:depth]
            first = seen.setdefault(tuple(_fold(part) for part in named), named)
            if first != named:
                findings.append(_alias_finding(relative, "/".join(named), "/".join(first)))
                break
    return findings


def _fold(name: str) -> str:
    """``name`` for a canonical caseless match (the Unicode Standard, §3.13, D145): NFD(casefold(NFD(name)))."""
    return unicodedata.normalize("NFD", unicodedata.normalize("NFD", name).casefold())


def _alias_finding(relative: str, named: str, first: str) -> Finding:
    return error(
        PATH_ALIAS,
        relative,
        f"{named} and {first} differ only in case or Unicode normalisation, so a case-insensitive volume "
        "would hold one of them, and no version can be saved",
    )


def project_view(
    files: Mapping[str, bytes], links: frozenset[str] = frozenset()
) -> contextlib.AbstractContextManager[Path | Unrepresentable]:
    """A private folder that holds exactly ``files``, the captured project files by project-relative path, for a
    loader that reads a folder, such as the save checks and the machine view; removed afterwards. Each path of
    ``links`` is a link there that leads nowhere, so a reader that follows no link, such as the sketch checks', sees
    the link the capture holds, never its target."""
    return _view(files, links)


@contextmanager
def _view(
    files: Mapping[str, bytes], links: frozenset[str] = frozenset()
) -> Iterator[Path | Unrepresentable]:
    """A private folder that holds exactly ``files``, for the loaders to read, removed afterwards. Each file is
    created anew, so one the volume takes for another already written is ``save.path_alias``, not a replacement."""
    with tempfile.TemporaryDirectory(prefix="benchhand-entities-") as folder:
        root = Path(folder)
        for relative, data in files.items():
            refusal = _create(
                root.joinpath(*_segments(relative)), relative, None if relative in links else data
            )
            if refusal is not None:
                yield Unrepresentable((refusal,))
                return
        yield root


def _create(target: Path, relative: str, data: bytes | None) -> Finding | None:
    """Write ``data`` to the new file ``target``, the captured path ``relative``, or make it a link that leads
    nowhere for ``None``, or the refusal: ``save.path_alias`` when a file or folder already has its name, and
    ``save.invalid`` for a name too long for the volume."""
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        if data is None:
            _link(target)
            return None
        descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
    except (FileExistsError, NotADirectoryError):
        message = (
            f"{relative} names a file or folder this volume already holds for another captured path, so it would "
            "hold one of them, and no version can be saved"
        )
        return error(PATH_ALIAS, relative, message)
    except OSError as failed:
        if failed.errno != errno.ENAMETOOLONG:
            raise
        message = f"{relative} has a name longer than a file system holds, so no version can be saved"
        return error(SAVE_INVALID, relative, message)
    with os.fdopen(descriptor, "wb") as out:
        out.write(data)
    return None


def _link(target: Path) -> None:
    """Make ``target`` a link that leads nowhere. A volume or host that can't make one leaves the path absent, so a
    reader still finds no file there, and a sketch reads as missing: a failure either way, never a pass."""
    try:
        target.symlink_to(_NOWHERE)
    except (NotImplementedError, PermissionError):
        return


def _segments(relative: str) -> tuple[str, ...]:
    """The folder names and file name of ``relative``. A capture holds only paths of files below the project
    folder, so one that can't be is the caller's error."""
    parts = tuple(relative.split("/"))
    if any(part in ("", ".", "..") or "\0" in part for part in parts):
        raise ValueError(f"{relative!r} isn't a normalised project-relative path")
    return parts


def _derive(
    root: Path, sources: list[str], settings: dict[str, Any], digest: Callable[[str], str | None]
) -> Entities | Unrepresentable:
    loads = _Loads()
    documents = _documents(root, sources, loads)
    if loads.refusals:
        return Unrepresentable(tuple(loads.refusals))
    loads.take(load_project_settings(root))
    if loads.refusals:
        return Unrepresentable(tuple(loads.refusals))
    collector = Collector(lambda path, keys: _line(root, path, keys))
    starts = _operation_starts(documents)
    for path, document in documents:
        if is_exploration_file(path):
            _derive_exploration(collector, path, document, digest)
        else:
            _derive_file(collector, loads, path, document, starts.get(path, 1))
    collector.check_folders()
    if collector.refusals:
        return Unrepresentable(tuple(collector.refusals))
    return Entities(dict(sorted(collector.entities.items())), settings, tuple(loads.findings))


def _documents(root: Path, sources: list[str], loads: _Loads) -> list[tuple[str, dict[str, Any]]]:
    """Each project file's document, by its path. The assembly's files load as one, so the loader refuses an id
    two of them define, and each file's own document gives its entities."""
    documents: list[tuple[str, dict[str, Any] | None]] = []
    for relative in sources:
        loader = _loader(relative)
        if loader is not None:
            documents.append((relative, loads.take(loader(root))))
    if any(is_assembly_file(relative) for relative in sources):
        assembly = load_assembly(root)
        if loads.take(assembly) is not None:
            documents.extend(sorted(assembly.documents.items()))
    return [(path, document) for path, document in documents if document is not None]


def _loader(relative: str) -> Callable[[Path], Loaded[Any]] | None:
    """The loader of the project file ``relative``, or ``None`` for a file that holds no entity. The assembly's
    files load together."""
    if relative in _KEYED_FILES:
        return _KEYED_FILES[relative][1]
    if relative == FLOW_FILE:
        return load_flow
    found = exploration_path(relative)
    if found is not None:
        kind = EXPLORATION if found[1] is None else ROUND
        return lambda root: load_toml(root, relative, kind)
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


def _operation_starts(documents: list[tuple[str, dict[str, Any]]]) -> dict[str, int]:
    """The place in the assembly sequence of each assembly file's first operation, by its path: the files in the
    order of the sequence (``in_sequence``), each counting every element of its ``[[operation]]`` array, as the
    ``assembly_operations`` check does, whether or not its steps become entities of their own."""
    steps = {path: document.get(OPERATIONS) for path, document in documents if is_assembly_file(path)}
    starts: dict[str, int] = {}
    place = 1
    for path in in_sequence(steps):
        starts[path] = place
        tables = steps[path]
        place += len(tables) if isinstance(tables, list) else 0
    return starts


def _derive_file(
    collector: Collector, loads: _Loads, path: str, document: dict[str, Any], start: int
) -> None:
    if path in _KEYED_FILES:
        kind = _KEYED_FILES[path][0]
        for key, value in document.items():
            built = material(key, value) if kind == "material" else envelope(kind, key, value)
            collector.add(Entity(kind, key, built), path, (key,))
        return
    pn = _part_number(path)
    if pn is not None:
        _derive_part(collector, path, pn, document)
    elif path == FLOW_FILE:
        _derive_flow(collector, document)
    elif is_assembly_file(path):
        _derive_assembly(collector, path, document, start)
    else:
        _derive_decision(collector, path, document, loads.bodies.get(path, ""))


# What `_part_value` returns for a key whose entries are entities of their own, so nothing stays in the part.
_OWN = object()


def _derive_part(collector: Collector, path: str, pn: str, document: dict[str, Any]) -> None:
    """A part's own keys as its ``part`` entity, less the tables that are entities of their own, ``PN/<name>``."""
    part: dict[str, Any] = {}
    for key, value in document.items():
        kept = _part_value(collector, path, pn, key, value)
        if kept is not _OWN:
            part[key] = kept
    collector.add(Entity("part", pn, envelope("part", pn, part)), path, ())


def _part_value(collector: Collector, path: str, pn: str, key: str, value: Any) -> Any:
    """The value of part key ``key`` that stays in the ``part`` entity, or ``_OWN`` when none of it does because
    the entries become entities of their own."""
    if key in _PART_TABLES and isinstance(value, dict):
        kind, build = _PART_TABLES[key]
        for name, entry in value.items():
            collector.add(Entity(kind, f"{pn}/{name}", build(f"{pn}/{name}", entry)), path, (key, name))
        return _OWN
    if key == "hints" and isinstance(value, dict):
        return _derive_hints(collector, path, pn, value) or _OWN
    if key == "drawing" and isinstance(value, dict):
        collector.add(
            Entity("drawing", f"{pn}/drawing", envelope("drawing", f"{pn}/drawing", value)), path, (key,)
        )
        return _OWN
    if key == "load_case" and _with_ids(value, "id"):
        for index, entry in enumerate(value):
            case = f"{pn}/{entry['id']}"
            collector.add(Entity("load_case", case, envelope("load_case", case, entry)), path, (key, index))
        return _OWN
    return value


def _derive_hints(collector: Collector, path: str, pn: str, tables: dict[str, Any]) -> dict[str, Any]:
    """Each hints table under a process id as the entity ``PN/<process>``; the others, kept for the part."""
    kept: dict[str, Any] = {}
    for process, value in tables.items():
        if is_process_id(process):
            key = f"{pn}/{process}"
            collector.add(Entity("hints", key, hints(key, process, value)), path, ("hints", process))
        else:
            kept[process] = value
    return kept


def _derive_flow(collector: Collector, document: dict[str, Any]) -> None:
    """``[[stages]]`` by id with ``order``, its 1-based place; ``[[transitions]]`` by ``from→to``; the other
    top-level names of ``flow.toml`` by name."""
    for key, value in document.items():
        if key == "stages" and _with_ids(value, "id"):
            for index, stage in enumerate(value):
                built = envelope("stage", stage["id"], stage, order=index + 1)
                collector.add(Entity("stage", stage["id"], built), FLOW_FILE, (key, index))
        elif key == "transitions" and _with_ids(value, "from", "to"):
            for index, move in enumerate(value):
                name = f"{move['from']}→{move['to']}"
                collector.add(
                    Entity("transition", name, envelope("transition", name, move)), FLOW_FILE, (key, index)
                )
        else:
            collector.add(Entity("flow", key, envelope("flow", key, value)), FLOW_FILE, (key,))


def _derive_assembly(collector: Collector, path: str, document: dict[str, Any], start: int) -> None:
    """The keyed tables of one assembly file, its ``[[operation]]`` tables by id with ``order``, their place in the
    assembly sequence from ``start``, the place of the file's first step, and each other top-level name as an
    ``assembly`` entity."""
    for table, value in document.items():
        kind = _ASSEMBLY_TABLES.get(table)
        if table == OPERATIONS and _with_ids(value, "id"):
            for index, step in enumerate(value):
                built = envelope("operation", step["id"], step, order=start + index)
                collector.add(Entity("operation", step["id"], built), path, (table, index))
        elif kind is not None and isinstance(value, dict):
            for key, entry in value.items():
                collector.add(Entity(kind, key, envelope(kind, key, entry)), path, (table, key))
        else:
            collector.add(Entity("assembly", table, envelope("assembly", table, value)), path, (table,))


def _derive_decision(collector: Collector, path: str, document: dict[str, Any], body: str) -> None:
    decision_id = document.get("id")
    if not isinstance(decision_id, str):
        collector.refuse(path, ("id",), f"{path} names no decision id, so its decision can't be keyed")
        return
    status, unbound = read_status(
        document, body
    )  # an approval that doesn't bind the file reads as proposed (O18)
    built = envelope(
        "decision", decision_id, document if unbound is None else document | {"status": status}, body=body
    )
    collector.add(Entity("decision", decision_id, built), path, ("id",))


def _derive_exploration(
    collector: Collector, path: str, document: dict[str, Any], digest: Callable[[str], str | None]
) -> None:
    """An ``exploration.toml`` as the ``exploration`` entity of its folder's key, and a ``round-NN.toml`` as the
    ``round`` entity ``<key>/<NN>`` (a misnamed one's key as :func:`round_key` gives it), its concepts inline and ``sketches`` beside them: the sha256 of each sketch it
    names that the capture holds."""
    found = exploration_path(path)
    if found is None:
        return
    folder, number = found
    key = folder_key(folder)
    if number is None:
        collector.add(Entity("exploration", key, envelope("exploration", key, document)), path, ())
        return
    keyed = round_key(key, number)
    built = envelope("round", keyed, document, sketches=sketch_digests(folder, document, digest))
    collector.add(Entity("round", keyed, built), path, ())


def _with_ids(value: Any, *names: str) -> bool:
    """Whether ``value`` is an array of tables that each hold the string keys ``names``."""
    return isinstance(value, list) and all(
        isinstance(item, dict) and all(isinstance(item.get(name), str) for name in names) for item in value
    )


def _preflight(path: str, data: bytes) -> tuple[list[Finding], dict[str, Any] | None]:
    """The project file ``path`` parsed from its captured bytes, with a ``save.invalid`` finding for a parse error
    or for each value RFC 8785 can't hold, ``record.too_large`` for one past the cap, before a byte of it is
    copied anywhere, and its loader's ``record.schema`` for one nested past ``MAX_DEPTH``, before any walk of it
    copies a key path per level. A file the loader refuses before it parses, empty or a decision with no front matter, is the
    loader's to name."""
    if len(data) > TOML_CAP_BYTES:
        return [too_large_finding(path)], None
    if not data:
        return [], None
    text = decode(path, data)
    if isinstance(text, Finding):
        return [text], None
    offset = 0
    if path.endswith(".md"):
        match = FRONT_MATTER.match(text)
        if match is None:
            return [], None
        text, offset = match["front"], 1
    parsed = parse_toml(path, text, line_offset=offset)
    if isinstance(parsed, Finding):
        return [parsed], None
    if depth_over(parsed, MAX_DEPTH) > MAX_DEPTH:  # before any walk that copies a key path per level
        return [too_deep_finding(path)], None
    return _domain_findings(path, text, offset, parsed), parsed


def _domain_findings(path: str, text: str, offset: int, parsed: dict[str, Any]) -> list[Finding]:
    """A ``save.invalid`` finding for each value of ``parsed`` that RFC 8785 can't hold, at its line."""
    out_of_domain = _out_of_domain(parsed)
    if not out_of_domain:
        return []
    positions = key_positions(text)
    return [
        error(
            SAVE_INVALID,
            path,
            f"{_toml_key(keys)} in {path} is {reason}, so no version can be saved",
            line=None if (found := locate(positions, keys)) is None else found.line + offset,
            subject=_subject(path, keys),
        )
        for keys, reason in out_of_domain
    ]


def _out_of_domain(document: dict[str, Any]) -> list[tuple[KeyPath, str]]:
    """Each value of ``document`` RFC 8785 can't hold, with its key path, in document order, found without
    recursion, so no nesting the parser took can exhaust the stack."""
    found: list[tuple[KeyPath, str]] = []
    work: list[tuple[Any, KeyPath]] = [(document, ())]
    while work:
        node, keys = work.pop()
        if isinstance(node, dict):
            work.extend((value, (*keys, key)) for key, value in reversed(node.items()))
        elif isinstance(node, list):
            work.extend((value, (*keys, index)) for index, value in reversed(list(enumerate(node))))
        elif (reason := _scalar_refusal(node)) is not None:
            found.append((keys, reason))
    return found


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
        if len(keys) >= 2 and keys[0] in (*_PART_TABLES, "hints"):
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


__all__ = [
    "KINDS",
    "Entities",
    "Entity",
    "Unrepresentable",
    "derive_entities",
    "is_project_file",
    "project_view",
]
