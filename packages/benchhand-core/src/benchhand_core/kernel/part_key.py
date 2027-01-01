# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A made part's key document and key in the part cache (design-v8.7 §9 Part cache; M3.9a, bead bhn-ni4ib.39).

:func:`key_document` reads a job's staged source, never the working tree, and gives the part's ``store/part-key``
document: every input a kernel result of the part consumes.

- ``request``: the kernel request :func:`~benchhand_core.kernel.part_plan.part_stages` gives the part, every field
  as it is, a later one too, but its paths: ``pn``, ``name`` (the STEP's product name), ``kernel``, ``modelFrame``,
  ``manufacture``, ``expectedSolids`` and the parameters. ``outputs`` is keyed by each output's file name, so
  whether the request asks for the features document, which decides whether the model's ``drawing_features`` hook
  runs and is checked, and the name the STEP's header records are keyed; their folder is the job's. ``model`` is
  left out: its name is ``part.model`` and its bytes are in ``files``, and its folder is the job's. ``inputs`` is
  keyed below. Of the stage, ``workers`` decides how many parts are built at once, not what one gives, and
  ``font`` is the copy the part binds as ``font_path``, keyed among the inputs; the job's folders, its
  ``project_root`` and ``outDir``, are never keyed, as the key never reads the job directory;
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
  different manufacturing state, ``features`` when the request asks for the features document, and the roles the
  build's plan gives the part's process plugin for it (:class:`~benchhand_core.process.run.DispatchPlan`'s
  ``outputs``), such as ``print/<PN>.3mf``. Those must be the roles the plugin plans for the part, so an omitted or
  wrong plan can't give an entry that lacks a planned file a hit;
- ``material``: the part's ``materials.toml`` entry, every sub-table of it, or the process plugin's built-in
  material when the file has no entry of that id;
- ``machine``: the field values of the version's machine snapshot for the part's process,
  ``.benchhand/version/machines/<process>.json``, without provenance;
- ``runtime_key``: the kernel provider's environment key, when it covers the provider's code (:func:`keys.runtime`);
  ``solver``, the environment key of ``solver-calculix``, for a part with a ``[[load_case]]``, and ``sheet``, that
  of ``sheet-flatmat``, for a part of the ``sheet`` process. A part they serve that the caller gives no key of has
  no key; one they don't serve never keys them;
- ``exporter``: the provider that exports the print files of a part of the ``fdm`` process whose plugin plans print
  roles for it, whatever kernel built the part (``kernel-build123d``, M3.20), and that provider's environment key
  (:func:`keys.runtime`), so a change to the exporter's environment changes the key of every entry that holds its
  files. Such a part whose exporter has no key that covers its code has no key; another part never keys one;
- ``launches``: the launch digest of each of those providers, its kernel, solver, sheet provider and print exporter,
  by provider name, as the host's admitted snapshot gives it (``providers/snapshot.py``, bead bhn-krsec): a change
  to a provider's manifest, where it was found or the environment it is passed changes the key, so an entry is
  reused only under the launch that made it, and an entry stored before launches were keyed is never looked up. A
  provider the caller gives no digest of is left out;
- ``processes``: the part's process plugin's ``{id: version}``; and ``benchhand_version``.

The key's ``part.model`` names the model the staged ``part.toml`` selects when the key is read, and the kernel runs
the request's ``model``, which the build pinned from its record before. A part whose ``part.toml`` no longer selects
the request's model, as an edit of the staged source between the two reads leaves it, has no key
(:class:`ModelUnselected`, from :func:`selected_key_document`): its key would name one script and its entry would
hold another's geometry.

The key never reads the version name, a commit, the tag message, the job directory, a time, another part's files,
the assembly, ``flow.toml`` or ``spec.md``. A part whose ``part.toml``, ``materials.toml`` or machine snapshot doesn't
validate, or whose staged folder holds a link, has no key document: it is never reused (fail closed). A part whose
kernel's runtime has no key, as one from an answer with a placeholder pin, still has its staged source read: its
document, with :data:`UNKEYED_RUNTIME` for that key, keys nothing (:class:`ProviderUnkeyed`), and its build is
checked against it again, since source checks never depend on cache eligibility. The machine snapshot is opened
with no link followed and without blocking, and refused unless it is a
regular file of at most 1 MiB. :func:`part_key` is the sha256 of the RFC 8785 bytes of the document's typed form (:func:`typed`),
so every distinction a model sees between two numbers, ``-0.0`` against ``0.0`` and ``3`` against ``3.0``, changes
the key; a number that isn't finite gives the part no key."""

from __future__ import annotations

import math
import os
import stat
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, Final

from benchhand_contracts.models.project.materials_schema import ProjectMaterial
from benchhand_contracts.models.project.part_schema import PartFile
from benchhand_contracts.models.provider.protocol_schema import KernelPartRequest
from benchhand_contracts.models.store.part_key_schema import PartKeyDocument
from pydantic import ValidationError

from benchhand_core.checks.outputs import PlannedOutput
from benchhand_core.kernel.fea_stage import SOLVER
from benchhand_core.kernel.field_image import image_role
from benchhand_core.kernel.keys import Runtime, eligible
from benchhand_core.kernel.part_plan import STEP_FORMAT, declared_step
from benchhand_core.machines.snapshot import read_snapshot
from benchhand_core.middleware.digest import canonical_sha256, file_sha256
from benchhand_core.process.plugin import ProcessPlugin
from benchhand_core.process.registry import ProcessRegistry
from benchhand_core.process.run import plugin_outputs
from benchhand_core.process.sheet.unfold import PROVIDER as SHEET_PROVIDER
from benchhand_core.project.load import load_materials, load_part, part_file
from benchhand_core.storage.inside import sha256_regular

__all__ = [
    "FEATURES_ROLE",
    "KERNEL_ROLES",
    "KEY_SCHEMA",
    "MANUFACTURE_ROLE",
    "PRINT_PROCESS",
    "SHEET_PROCESS",
    "UNKEYED_RUNTIME",
    "KeyInputs",
    "ModelUnselected",
    "ProviderUnkeyed",
    "consumed_part",
    "key_document",
    "material_entry",
    "part_key",
    "selected_key_document",
    "staged_files",
    "staged_paths",
    "staged_paths_or_none",
    "typed",
]

KEY_SCHEMA: Final = "benchhand.part-key/1"
UNKEYED_RUNTIME: Final = "0" * 64
"""The ``runtime_key`` of the key document of a part whose kernel has no key: a document that holds it keys nothing
(:class:`ProviderUnkeyed`), is never looked up, stored or written to a receipt, and only names the staged source."""
PARTS_DIR: Final = "parts"
LIB_DIR: Final = "lib"
MATERIALS_FILE: Final = "materials.toml"
LEFT_OUT_REQUEST_FIELDS: Final = frozenset({"model", "inputs", "sources"})
"""The request's fields of paths that are left out: the model, whose name and bytes the key holds elsewhere, the
bound inputs, keyed by their file name and sha256, and the model's sources, whose bytes are the key's ``files``. ``outputs`` is keyed by each output's file name; every other
field is keyed as it is, a later one too."""
KERNEL_ROLES: Final = ("glb", "step")
"""The roles of the kernel's outputs every made part's entry holds, the STEP and its mesh (FR-058)."""
MANUFACTURE_ROLE: Final = "manufacture-step"
"""The role of the STEP of a part's different manufacturing state, as the kernel lists it."""
FEATURES_ROLE: Final = "features"
"""The role of the part's features document, which the kernel writes, and lists, only when the request names it."""
SHEET_PROCESS: Final = "sheet"
"""The process whose parts ``sheet-flatmat`` measures, so their key holds its environment key."""
PRINT_PROCESS: Final = "fdm"
"""The process whose print files the print kernel's provider exports, whatever kernel built the part, so the key
of a part of it with print roles holds that provider's environment key."""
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


class _NoKey(Exception):
    """An input the key can't read as the version holds it: the part has no key."""


@dataclass(frozen=True, kw_only=True)
class KeyInputs:
    """What the key reads besides the staged source, each given, none by default: the kernel provider's
    ``runtime``, the ``benchhand_version``, the part's process ``plugin``, or None when none runs for it, the
    ``planned`` outputs of the build's plan (:class:`~benchhand_core.process.run.DispatchPlan`'s ``outputs``), and
    the environment keys of the ``solver`` and the ``sheet`` provider, or None when the build has none, and the
    runtime of the provider that exports a part's print files, the ``exporter``, or None when it isn't known. The key
    holds a provider's key only for a part it serves."""

    runtime: Runtime
    benchhand_version: str
    plugin: ProcessPlugin | None
    planned: Sequence[PlannedOutput]
    solver: str | None
    sheet: str | None
    exporter: Runtime | None
    images: bool = False
    """Whether the build draws a picture of each load case of a part the solver serves (M6.8b): the part's entry then
    holds each one, at its role ``analysis/<PN>/<case>.png``."""
    launches: Mapping[str, str] = field(default_factory=dict)
    """The launch digest of each provider the build's admitted snapshot holds, by name: the key holds those of the
    providers it names."""


@dataclass(frozen=True)
class ModelUnselected:
    """The staged ``part.toml`` of the part ``pn`` selects the model ``selected``, or none, and its request sends
    ``sent``: the part has no key."""

    pn: str
    selected: str | None
    sent: str


@dataclass(frozen=True)
class ProviderUnkeyed:
    """The part has no key because a provider that serves it, its kernel, its solver, its sheet provider or its
    print exporter, has none. ``document`` is its key document without that provider's key, :data:`UNKEYED_RUNTIME`
    for a kernel's: it keys nothing,
    is never looked up or stored, and names the staged source the part's build is checked against again."""

    document: PartKeyDocument


def key_document(
    source: Path, request: KernelPartRequest, given: KeyInputs, *, digests: dict[Path, str] | None = None
) -> PartKeyDocument | None:
    """The key document of the part ``request`` builds, read from the job's staged ``source``, or None when the part
    has no key (:func:`selected_key_document`)."""
    found = selected_key_document(source, request, given, digests=digests)
    return found if isinstance(found, PartKeyDocument) else None


def selected_key_document(
    source: Path, request: KernelPartRequest, given: KeyInputs, *, digests: dict[Path, str] | None = None
) -> PartKeyDocument | ModelUnselected | ProviderUnkeyed | None:
    """The key document of the part ``request`` builds, read from the job's staged ``source``; :class:`ModelUnselected`
    when the staged ``part.toml`` it reads selects another model than the request's, :class:`ProviderUnkeyed` when a
    provider that serves it, its kernel or another, has no key, and None when the part has no key otherwise. A kernel
    with no key gives :data:`UNKEYED_RUNTIME` as the document's ``runtime_key``: the document keys nothing, but
    names the staged source the part's build is checked against. ``digests``, when given, keeps the sha256 of each
    staged file hashed, by its path, so one pass
    over several parts of one source hashes a shared ``lib/`` file once. ``ValueError`` when ``given.plugin`` isn't
    the part's process, or when the roles ``given.planned`` gives the part's plugin aren't the ones that plugin
    plans for the part: the caller's bug."""
    runtime_key = given.runtime.key if eligible(given.runtime) else None
    loaded = load_part(source, request.pn)
    if loaded.model is None:
        return None
    part = loaded.model
    unselected = _unselected(source, request, part)
    if unselected is not None:
        return unselected
    plugin = given.plugin
    if plugin is not None and plugin.id != part.process:
        raise ValueError(f"{request.pn} is made by {part.process}, not by the plugin {plugin.id}")
    planned = _planned_roles(request.pn, part, plugin, given.planned)
    served, complete = _served(part, given, planned)
    try:
        value: dict[str, Any] = {
            "schema": KEY_SCHEMA,
            "pn": request.pn,
            "request": _request(request),
            "files": key_files(source, request, digests),
            "part": consumed_part(part),
            "inputs": _bound_inputs(source, request),
            "outputs": _roles(request, (*planned, *_image_roles(request.pn, part, given))),
            "runtime_key": UNKEYED_RUNTIME if runtime_key is None else runtime_key,
            "processes": {} if plugin is None else {plugin.id: plugin.version},
            "benchhand_version": given.benchhand_version,
            **_present("material", _material(source, part, plugin)),
            **_present("machine", _machine(source, part.process)),
            **served,
            **_present("launches", _launches(given, served)),
        }
        document = PartKeyDocument.model_validate(value)
        part_key(document)
    except (_NoKey, ValidationError, OSError, ValueError):
        return None
    return document if complete and runtime_key is not None else ProviderUnkeyed(document)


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


def _unselected(source: Path, request: KernelPartRequest, part: PartFile) -> ModelUnselected | None:
    """None when the model ``part`` selects, resolved in the part's staged folder as the build's plan resolves it, or
    for a part imported as STEP the STEP file it declares, by the path it names and with no link followed
    (:func:`~benchhand_core.kernel.part_plan.declared_step`), is the file ``request`` sends to the kernel, as the
    format it names: the key names that file, by the same ``part`` it keys."""
    sent = Path(request.model)
    as_step = request.model_format is not None and request.model_format.value == STEP_FORMAT
    selected = part.model or part.step
    try:
        if part.model is not None and not as_step:
            folder = (source / PARTS_DIR / request.pn).resolve()
            if (folder / part.model).resolve() == sent:
                return None
        elif part.model is None and part.step is not None and as_step:
            if declared_step(source, request.pn, part.step) == sent:
                return None
    except OSError:  # a staged folder that can't be resolved selects nothing the key can name
        pass
    return ModelUnselected(request.pn, selected, sent.name)


def _present(name: str, value: object) -> dict[str, object]:
    return {} if value is None else {name: value}


def _served(part: PartFile, given: KeyInputs, planned: tuple[str, ...]) -> tuple[dict[str, object], bool]:
    """The environment keys of the providers besides the kernel that serve ``part``: the solver's for a part with
    load cases, the sheet provider's for a sheet part and, for an FDM part with the print roles ``planned``, its print
    exporter's name and key; and whether each that serves it has a key. One that has none is left out, and the part
    has no key (fail closed), though its document still names its staged source."""
    solver = given.solver if part.load_case else None
    sheet = given.sheet if part.process == SHEET_PROCESS else None
    exported = part.process == PRINT_PROCESS and bool(planned)
    exporter = given.exporter if exported else None
    if exporter is not None and (not eligible(exporter) or exporter.key is None):
        exporter = None
    complete = not (
        (part.load_case and solver is None)
        or (part.process == SHEET_PROCESS and sheet is None)
        or (exported and exporter is None)
    )
    printed = None if exporter is None else {"provider": exporter.provider, "key": exporter.key}
    served = {**_present("solver", solver), **_present("sheet", sheet), **_present("exporter", printed)}
    return served, complete


def _launches(given: KeyInputs, served: Mapping[str, object]) -> dict[str, str] | None:
    """The launch digest of each provider the key names, by name, of those ``given`` holds; None when it holds none."""
    names = {given.runtime.provider}
    if "solver" in served:
        names.add(SOLVER)
    if "sheet" in served:
        names.add(SHEET_PROVIDER)
    exporter = served.get("exporter")
    if isinstance(exporter, dict):
        names.add(str(exporter["provider"]))
    found = {name: given.launches[name] for name in sorted(names) if name in given.launches}
    return found or None


def _request(request: KernelPartRequest) -> dict[str, Any]:
    """The request without its paths: each output by its file name, and no model or inputs."""
    dumped = request.model_dump(mode="json", by_alias=True, exclude_none=True)
    kept = {name: value for name, value in dumped.items() if name not in LEFT_OUT_REQUEST_FIELDS}
    kept["outputs"] = {name: PurePosixPath(path).name for name, path in sorted(dumped["outputs"].items())}
    return kept


def _planned_roles(
    pn: str, part: PartFile, plugin: ProcessPlugin | None, planned: Sequence[PlannedOutput]
) -> tuple[str, ...]:
    """The roles the build's plan gives a process plugin for the part ``pn``. ``ValueError`` when they aren't the
    roles ``plugin`` plans for it (none when it is None), each once: a plan of another build, or one that left the
    part's process out, would otherwise let an entry that lacks a planned file stand in for the part."""
    found = [output.role for output in planned if output.subject == pn and output.process is not None]
    owners = {output.process for output in planned if output.subject == pn and output.process is not None}
    wanted = (
        []
        if plugin is None
        else [output.role for output in plugin_outputs(ProcessRegistry.of(plugin), {pn: part})]
    )
    if sorted(found) != sorted(wanted) or owners - ({plugin.id} if plugin is not None else set()):
        raise ValueError(
            f"the plan gives {pn} the plugin roles {sorted(found)}, not the {sorted(wanted)} "
            f"{'no plugin' if plugin is None else plugin.id} plans for it"
        )
    return tuple(found)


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


def _image_roles(pn: str, part: PartFile, given: KeyInputs) -> tuple[str, ...]:
    """The role of the picture of each load case of ``part``, when the build draws them and a solver serves it."""
    if not given.images or given.solver is None:
        return ()
    return tuple(image_role(pn, case.id) for case in part.load_case or [])


def _roles(request: KernelPartRequest, planned: tuple[str, ...]) -> list[str]:
    """The output roles the part's entry holds, in order: the kernel's, its features document when the request
    names it, and the plan's for the process plugin. ``_NoKey`` when the plugin plans a kernel role."""
    roles: list[str] = list(KERNEL_ROLES)
    if request.manufacture is not None and request.outputs.manufacture_step is not None:
        roles.append(MANUFACTURE_ROLE)
    if request.outputs.features is not None:
        roles.append(FEATURES_ROLE)
    if set(roles) & set(planned):
        raise _NoKey("a planned role is a kernel role")
    return sorted([*roles, *planned])


def consumed_part(part: PartFile) -> dict[str, Any]:
    """The ``part`` of a key document: the fields of ``part`` a kernel, a plugin or the solver reads."""
    dumped = part.model_dump(mode="json", by_alias=True, exclude_none=True)
    consumed = {name: dumped[name] for name in CONSUMED_PART_FIELDS if name in dumped}
    hints = (dumped.get("hints") or {}).get(part.process or "")
    if hints is not None:
        consumed["hints"] = hints
    return consumed


def key_files(
    source: Path, request: KernelPartRequest, digests: dict[Path, str] | None = None
) -> dict[str, str]:
    """The key's ``files``: the source map ``request`` sends, the saved version's manifest, when it names its
    ``sources``, so a file the staged tree holds and the version doesn't, which the kernel never copies or reads,
    never enters the key (bead bhn-zr467); else :func:`staged_files` of ``source``."""
    if request.sources is not None:
        return dict(sorted(request.sources.files.items()))
    return staged_files(source, request.pn, digests)


def staged_paths(source: Path, pn: str) -> dict[str, Path]:
    """Each staged file under ``parts/<pn>/`` and ``lib/``, except ``parts/<pn>/part.toml``, by its path below
    ``source``, with nothing read: only the names are listed. ``_NoKey`` for an entry that is neither a regular
    file nor a folder, such as a link: the kernel could read other bytes through it than the ones hashed."""
    left_out = part_file(pn)
    found = {
        relative: path
        for top in (f"{PARTS_DIR}/{pn}", LIB_DIR)
        for relative, path in _walk(source, top)
        if relative != left_out
    }
    return dict(sorted(found.items()))


def staged_files(source: Path, pn: str, digests: dict[Path, str] | None = None) -> dict[str, str]:
    """The sha256 of each file :func:`staged_paths` lists, by its path below ``source``, each taken from
    ``digests`` when it holds the path and kept there once hashed. ``_NoKey`` as :func:`staged_paths`."""
    found: dict[str, str] = {}
    for relative, path in staged_paths(source, pn).items():
        if digests is None:
            found[relative] = file_sha256(path)
        else:
            found[relative] = digests.get(path) or digests.setdefault(path, file_sha256(path))
    return found


def staged_paths_or_none(source: Path, pn: str) -> dict[str, Path] | None:
    """:func:`staged_paths`, or None for an entry the key can't read, such as a link: the staged files of an
    unkeyed part, which a build credits all the same."""
    try:
        return staged_paths(source, pn)
    except (_NoKey, OSError):
        return None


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
    entries: Mapping[str, ProjectMaterial] = {}
    if (source / MATERIALS_FILE).is_file():
        loaded = load_materials(source)
        if loaded.model is None:
            raise _NoKey(MATERIALS_FILE)
        entries = loaded.model.root
    return material_entry(part, entries, plugin)


def material_entry(
    part: PartFile, materials: Mapping[str, ProjectMaterial], plugin: ProcessPlugin | None
) -> dict[str, Any] | None:
    """The ``material`` of a key document: the part's entry of ``materials``, ``materials.toml``'s, every
    sub-table of it, or ``plugin``'s built-in material when it has no entry of that id, or None."""
    if part.material is None:
        return None
    entry = materials.get(part.material)
    if entry is not None:
        return entry.model_dump(mode="json", by_alias=True, exclude_none=True)
    builtin = None if plugin is None else plugin.builtin_materials.get(part.material)
    return None if builtin is None else builtin.model_dump(mode="json", by_alias=True, exclude_none=True)


def _machine(source: Path, process: str | None) -> dict[str, Any] | None:
    """The field values of the version's machine snapshot for ``process``, or None when it has none. ``ValueError``
    for a snapshot :func:`~benchhand_core.machines.snapshot.read_snapshot` refuses."""
    snapshot = None if process is None else read_snapshot(source, process)
    return (
        None
        if snapshot is None
        else snapshot.model_dump(mode="json", by_alias=True, exclude_none=True)["machine"]
    )
