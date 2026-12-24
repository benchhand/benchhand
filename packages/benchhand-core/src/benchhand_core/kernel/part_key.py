# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A made part's key document and key in the part cache (design-v8.7 §9 Part cache; M3.9a, bead bhn-ni4ib.39).

:func:`key_document` reads a job's staged source, never the working tree, and gives the part's ``store/part-key``
document: every input a kernel result of the part consumes.

- ``request``: the kernel request :func:`~benchhand_core.kernel.part_plan.part_stages` gives the part, without its
  paths (``model``, ``outputs`` and the paths of ``inputs``): the parameters, the kernel, the manufacturing state
  and every field the request gains later;
- ``files``: the sha256 of each staged file under ``parts/<PN>/`` and ``lib/``, by its path below the source, except
  ``parts/<PN>/part.toml``. A staged entry that isn't a regular file or a folder gives the part no key;
- ``part``: the ``part.toml`` fields a kernel, a plugin or the solver reads: ``material``, ``process``, ``kernel``,
  ``model``, ``step``, ``manufacture``, ``parameters``, ``inputs``, the part's own process hints (``[hints.fdm]``
  for an FDM part) and ``load_case``. ``title``, ``finish``, ``mass_target_g``, ``[drawing]`` and ``sourcing`` stay
  out: no kernel result reads them, and every check runs again in each build;
- ``inputs``: each bound ``[build.inputs]`` copy, the font included, by its model parameter: the file name of the
  copy the kernel's worker hands the model (the staged file's name) and the sha256 of the staged bytes, hashed now.
  A staged copy that isn't a regular file below the source, or whose bytes aren't the ones its ref records, gives
  the part no key, as dispatch would refuse it;
- ``outputs``: the roles the part's entry holds: ``step`` and ``glb``, ``manufacture-step`` for a part with a
  different manufacturing state, and the process plugin's planned roles, which the caller gives;
- ``material``: the part's ``materials.toml`` entry, every sub-table of it, or the process plugin's built-in
  material when the file has no entry of that id;
- ``machine``: the field values of the version's machine snapshot for the part's process,
  ``.benchhand/version/machines/<process>.json``, without provenance;
- ``runtime``: the kernel provider's environment key, when it covers the provider's code (:func:`keys.runtime`);
  ``solver`` and ``sheet``, the environment keys of ``solver-calculix`` and ``sheet-flatmat`` when the caller gives
  them;
- ``processes``: the part's process plugin's ``{id: version}``; and ``benchhand_version``.

The key never reads the version name, a commit, the tag message, the job directory, a time, another part's files,
the assembly, ``flow.toml`` or ``spec.md``. A part whose runtime has no key, whose ``part.toml``, ``materials.toml`` or
machine snapshot doesn't validate, or whose staged folder holds a link, has no key document: it is never reused
(fail closed). :func:`part_key` is the sha256 of the RFC 8785 bytes of the document's typed form (:func:`typed`),
so every distinction a model sees between two numbers, ``-0.0`` against ``0.0`` and ``3`` against ``3.0``, changes
the key; a number that isn't finite gives the part no key."""

from __future__ import annotations

import math
import os
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from benchhand_contracts.models.project.part_schema import PartFile
from benchhand_contracts.models.provider.protocol_schema import KernelPartRequest
from benchhand_contracts.models.store.machine_snapshot_schema import MachineSnapshot
from benchhand_contracts.models.store.part_key_schema import PartKeyDocument
from pydantic import ValidationError

from benchhand_core.kernel.keys import Runtime, eligible
from benchhand_core.machines.snapshot import SNAPSHOT_DIR
from benchhand_core.middleware.digest import canonical_sha256, file_sha256
from benchhand_core.process.plugin import ProcessPlugin
from benchhand_core.project.load import load_materials, load_part, part_file
from benchhand_core.storage.inside import sha256_regular

__all__ = ["KEY_SCHEMA", "KERNEL_ROLES", "KeyInputs", "key_document", "part_key", "staged_files", "typed"]

KEY_SCHEMA: Final = "benchhand.part-key/1"
PARTS_DIR: Final = "parts"
LIB_DIR: Final = "lib"
MATERIALS_FILE: Final = "materials.toml"
LEFT_OUT_REQUEST_FIELDS: Final = frozenset({"model", "outputs", "inputs"})
"""The request's paths. Every other field is keyed, a later one too; the bound inputs are keyed by their file name
and sha256, and the outputs by their roles."""
KERNEL_ROLES: Final = ("glb", "step")
"""The roles of the kernel's outputs every made part's entry holds, the STEP and its mesh (FR-058)."""
MANUFACTURE_ROLE: Final = "manufacture-step"
"""The role of the STEP of a part's different manufacturing state, as the kernel lists it."""
CONSUMED_PART_FIELDS: Final = (
    "material",
    "process",
    "kernel",
    "model",
    "step",
    "manufacture",
    "parameters",
    "inputs",
    "load_case",
)
"""The ``part.toml`` fields a kernel result reads, besides the part's own process hints."""
SNAPSHOT_CAP: Final = 1 << 20
"""The most bytes of a machine snapshot read: 1 MiB; a larger one gives the part no key."""


class _NoKey(Exception):
    """An input the key can't read as the version holds it: the part has no key."""


@dataclass(frozen=True)
class KeyInputs:
    """What the key reads besides the staged source: the kernel provider's runtime, the benchhand version, the part's
    process plugin, or None when none runs for it, the environment keys of the solver and the sheet provider, given
    only for a part they serve, and ``roles``, the output roles the process plugin plans for the part
    (its ``required_outputs``), which the part's entry holds besides the kernel's."""

    runtime: Runtime
    benchhand_version: str
    plugin: ProcessPlugin | None = None
    solver: str | None = None
    sheet: str | None = None
    roles: tuple[str, ...] = ()


def key_document(source: Path, request: KernelPartRequest, given: KeyInputs) -> PartKeyDocument | None:
    """The key document of the part ``request`` builds, read from the job's staged ``source``, or None when the part
    has no key. ``ValueError`` when ``given.plugin`` isn't the part's process: the caller's bug."""
    if not eligible(given.runtime) or given.runtime.key is None:
        return None
    loaded = load_part(source, request.pn)
    if loaded.model is None:
        return None
    part = loaded.model
    plugin = given.plugin
    if plugin is not None and plugin.id != part.process:
        raise ValueError(f"{request.pn} is made by {part.process}, not by the plugin {plugin.id}")
    try:
        value: dict[str, Any] = {
            "schema": KEY_SCHEMA,
            "pn": request.pn,
            "request": _request(request),
            "files": staged_files(source, request.pn),
            "part": _consumed(part),
            "inputs": _bound_inputs(source, request),
            "outputs": _roles(request, given.roles),
            "runtime": given.runtime.key,
            "processes": {} if plugin is None else {plugin.id: plugin.version},
            "benchhand_version": given.benchhand_version,
            **_present("material", _material(source, part, plugin)),
            **_present("machine", _machine(source, part.process)),
            **_present("solver", given.solver),
            **_present("sheet", given.sheet),
        }
        document = PartKeyDocument.model_validate(value)
        part_key(document)
    except (_NoKey, ValidationError, OSError, ValueError):
        return None
    return document


def part_key(document: PartKeyDocument) -> str:
    """The part's key: the sha256 of the RFC 8785 bytes of the typed form of its key document. ``ValueError`` for a
    document that holds a number that isn't finite, which no key document of :func:`key_document` does. The
    document is read as Python holds it: its JSON form writes every NaN and infinity of an open map as null, so
    they would share one key."""
    return canonical_sha256(typed(document.model_dump(mode="python", by_alias=True, exclude_none=True)))


def typed(value: Any) -> Any:
    """``value`` with each array written as ``["l", items]``, each integer as ``["i", its decimal digits]`` and each
    other number as ``["f", its float.hex]``, every object and string as it is. RFC 8785 writes ``-0.0`` as ``0``
    and ``3.0`` as ``3``; a model tells them apart, so the typed form keeps them apart, and no array of the value
    can be read as a number. ``ValueError`` for a number that isn't finite."""
    if isinstance(value, bool) or value is None or isinstance(value, str):
        return value
    if isinstance(value, int):
        return ["i", str(value)]
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("a key document holds a number that isn't finite")
        return ["f", value.hex()]
    if isinstance(value, dict):
        return {name: typed(each) for name, each in value.items()}
    if isinstance(value, list):
        return ["l", [typed(each) for each in value]]
    raise ValueError(f"a key document holds a {type(value).__name__}, which JSON doesn't write")


def _present(name: str, value: object) -> dict[str, object]:
    return {} if value is None else {name: value}


def _request(request: KernelPartRequest) -> dict[str, Any]:
    dumped = request.model_dump(mode="json", by_alias=True, exclude_none=True)
    return {name: value for name, value in dumped.items() if name not in LEFT_OUT_REQUEST_FIELDS}


def _bound_inputs(source: Path, request: KernelPartRequest) -> dict[str, dict[str, str]]:
    """Each bound input by its model parameter: the name of the copy the model gets, the staged file's name, and
    the sha256 of the staged bytes, hashed now. ``_NoKey`` for a copy that isn't a regular file below ``source`` or
    whose bytes aren't the ones its ref records: the kernel refuses such a copy, so no entry stands in for it."""
    root = source.resolve()
    found: dict[str, dict[str, str]] = {}
    for name, ref in sorted((request.inputs or {}).items()):
        path = Path(ref.path)
        if not path.resolve().is_relative_to(root) or not stat.S_ISREG(os.lstat(path).st_mode):
            raise _NoKey(name)
        digest = sha256_regular(path)
        if digest != ref.sha256:
            raise _NoKey(name)
        found[name] = {"name": path.name, "sha256": digest}
    return found


def _roles(request: KernelPartRequest, planned: tuple[str, ...]) -> list[str]:
    """The output roles the part's entry holds, each once, in order: the kernel's and the process plugin's."""
    roles = {*KERNEL_ROLES, *planned}
    if request.manufacture is not None and request.outputs.manufacture_step is not None:
        roles.add(MANUFACTURE_ROLE)
    return sorted(roles)


def _consumed(part: PartFile) -> dict[str, Any]:
    dumped = part.model_dump(mode="json", by_alias=True, exclude_none=True)
    consumed = {name: dumped[name] for name in CONSUMED_PART_FIELDS if name in dumped}
    hints = (dumped.get("hints") or {}).get(part.process or "")
    if hints is not None:
        consumed["hints"] = hints
    return consumed


def staged_files(source: Path, pn: str) -> dict[str, str]:
    """The sha256 of each staged file under ``parts/<pn>/`` and ``lib/``, by its path below ``source``, except
    ``parts/<pn>/part.toml``. ``_NoKey`` for an entry that is neither a regular file nor a folder, such as a link:
    the kernel could read other bytes through it than the ones hashed here."""
    found: dict[str, str] = {}
    left_out = part_file(pn)
    for top in (f"{PARTS_DIR}/{pn}", LIB_DIR):
        for relative, path in _walk(source, top):
            if relative != left_out:
                found[relative] = file_sha256(path)
    return dict(sorted(found.items()))


def _walk(source: Path, top: str) -> list[tuple[str, Path]]:
    folder = source / top
    try:
        mode = os.lstat(folder).st_mode
    except FileNotFoundError:
        return []
    if not stat.S_ISDIR(mode):
        raise _NoKey(top)
    files: list[tuple[str, Path]] = []
    for entry in sorted(os.scandir(folder), key=lambda each: each.name):
        relative = f"{top}/{entry.name}"
        if entry.is_dir(follow_symlinks=False):
            files.extend(_walk(source, relative))
        elif entry.is_file(follow_symlinks=False):
            files.append((relative, Path(entry.path)))
        else:
            raise _NoKey(relative)
    return files


def _material(source: Path, part: PartFile, plugin: ProcessPlugin | None) -> dict[str, Any] | None:
    """The part's material entry of the staged ``materials.toml``, or the plugin's built-in one, or None."""
    if part.material is None:
        return None
    if (source / MATERIALS_FILE).is_file():
        loaded = load_materials(source)
        if loaded.model is None:
            raise _NoKey(MATERIALS_FILE)
        entry = loaded.model.root.get(part.material)
        if entry is not None:
            return entry.model_dump(mode="json", by_alias=True, exclude_none=True)
    builtin = None if plugin is None else plugin.builtin_materials.get(part.material)
    return None if builtin is None else builtin.model_dump(mode="json", by_alias=True, exclude_none=True)


def _machine(source: Path, process: str | None) -> dict[str, Any] | None:
    """The field values of the version's machine snapshot for ``process``, or None when it has none."""
    if process is None:
        return None
    path = source / SNAPSHOT_DIR / f"{process}.json"
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0))
    except FileNotFoundError:
        return None
    with os.fdopen(descriptor, "rb") as file:
        if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):
            raise _NoKey(path.name)
        data = file.read(SNAPSHOT_CAP + 1)
    if len(data) > SNAPSHOT_CAP:
        raise _NoKey(path.name)
    snapshot = MachineSnapshot.model_validate_json(data)
    if snapshot.process.value != process:
        raise _NoKey(path.name)
    return snapshot.model_dump(mode="json", by_alias=True, exclude_none=True)["machine"]
