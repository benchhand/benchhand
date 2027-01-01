# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Part reuse in a build job, and its binding (design-v8.7 §9 Part cache, Reuse, Store, Binding; M3.9, bead
bhn-ni4ib.10).

A build asks spec 010's preflight accessor once per kernel provider for its runtime (:func:`keys.runtime_of`). A
provider whose runtime has no key reuses nothing, and the build reports ``kernel.reuse_unkeyed`` once for it. Each
part of a keyed provider gets its key document (:func:`~benchhand_core.kernel.part_key.key_document`) over the job's
staged source and the request the build sends, which it pinned from the record it read first. A part whose staged
``part.toml`` no longer selects the model that request sends, as an edit of the staged source since leaves it, has
no key and reports ``kernel.reuse_unkeyed`` with its part number (:func:`model_unselected`): it is built, as
pinned, and stored under no key. Its ``model.py``'s inline header, when it has one, is checked
against the environment the accessor gave (:func:`header_refusal`, FR-020, FR-072): a header that environment
doesn't satisfy, or can't be shown to, refuses the part, hit or miss. Then
:func:`~benchhand_core.kernel.part_cache.lookup` checks the entry of its key:

- a hit is *reused*: :func:`place` publishes exactly the bytes the lookup hashed at the destinations the part's
  request names in the stage's folder, its build record from the entry's ``measurements.json``, and no kernel sees
  the part. Each of those files names the entry as its producer, ``part-cache/<key>``, and the build measures and
  lists every one of them in the receipt (:func:`reused_paths` names where);
- a miss is built, and :func:`stored` stores what its kernel gave once the host verified it: every role of its key
  document and its build record, which must validate against ``record/part-build`` as its raw JSON, name the part,
  list exactly the STEP, GLB and manufacturing STEP the host verified, and read back valid with the solids the
  request declared. A store that fails is ``cache.store_failed`` (warning), and the build goes on. A store that finds
  the key's entry holding other outputs or measurements is ``cache.store_conflict`` (warning): the entry is kept,
  marked not reusable, and this build uses its own results [C-41]. A part whose
  staged inputs changed while its kernel built it (:func:`source_changed`) is ``cache.source_changed`` (warning) and
  is stored under no key; the build fails it with ``build.source_changed``, as its kernel may have built other source
  than the version's. A part whose provider the host didn't launch in the one environment of its key document's
  runtime key (:func:`launch_mismatch`) is bound and stored under no key, with ``cache.store_failed``: that key
  would name an environment its outputs didn't come from. Once every stage ran, :func:`evicted` evicts the entries
  of each part number the build stored past the newest five (design-v8.7 §9 Eviction).

The key holds the part's process plugin, its version and the roles the build's plan gives that plugin for the part,
such as ``print/<PN>.3mf`` and ``print/<PN>.stl``, when the build runs one for it (``PartReuse.plugins``), and the
entry then holds those files too: the build stores a part its plugin serves once the plugin's run published every
file it planned for it (:func:`plugin_roles`), and a hit publishes them at their roles in the build tree, each
naming the entry as its producer. The entry also holds the measurements the plugin's run made of the part
(``process.json``, ``StoredWith.process``), and a hit gives them back (``Reused.process``), so the build runs the
plugin's checks again over a reused part with no kernel (:func:`~benchhand_core.kernel.process_stage.rerun_stage`). A part of the ``sheet`` process has no key, as the build keys no
``sheet-flatmat`` environment, so its unfolds run in every build. A part with a
``[[load_case]]`` has a key only when the build has the solver's key (``PartReuse.solver``, M3.17), and its entry
then holds its solves too: the build stores it once every case has run, with its reports (:func:`stored`), and a hit
gives them back, so no solver runs for it. Its solves are made from the record the build pinned, so a key whose load
cases or material aren't that record's gives the part no key (:func:`analysis_unpinned`). So does a key whose part
fields, hints among them, material entry or, with a plugin, machine aren't the ones the build pinned and passes to
its kernel and plugin (:func:`process_unpinned`): its entry would hold print files of one orientation under the key
of another.

The key of an FDM part with print roles also holds the provider that exports its print files, whatever kernel built
the part (``kernel-build123d``, :data:`~benchhand_core.kernel.process_stage.PRINT_KERNEL`), and its environment key
(:func:`print_exporter`): the runtime the accessor gives that provider, from the same answer as its kernel runtime
when the build also builds on it. An answer that still holds a placeholder pin, which the host replaces before it
builds the environment it launches, gives no key. A build whose exporter has no key reports ``kernel.reuse_unkeyed``
once with its name, and no FDM part with print roles is keyed, reused or stored; its staged source and inline header
are still checked (:class:`~benchhand_core.kernel.part_key.ProviderUnkeyed`). A part's print files are stored under
its key only once the host reports it launched their export in the environment that key names
(``ProviderUse.environment_key``); else the part is neither stored nor keyed in the receipt.

**Binding.** :func:`bound_key` recomputes a receipt row's key document from the version's staged source and the
row's key document, with the environment keys the row holds and the process plugin it names, which must be one the
core ships at the version the row records (:data:`BOUND_PLUGINS`), so it needs no entry and no provider: a row
whose key the source no longer gives is no evidence of the part. Its caller checks the staged files that document
reads against the version commit."""

from __future__ import annotations

import hashlib
import json
import os
import stat
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from importlib import metadata
from pathlib import Path
from typing import Any, Final

from benchhand_contracts import Finding, violations
from benchhand_contracts.models.project.materials_schema import ProjectMaterial
from benchhand_contracts.models.project.part_schema import PartFile
from benchhand_contracts.models.provider.protocol_schema import KernelName, KernelPartRequest
from benchhand_contracts.models.record.part_build_schema import PartBuildRecord
from benchhand_contracts.models.solver.analysis_schema import AnalysisReport
from benchhand_contracts.models.store.part_cache_process_schema import PartCacheProcess
from benchhand_contracts.models.store.part_key_schema import PartKeyDocument
from benchhand_contracts.schema_ids import contract_id
from pydantic import BaseModel

from benchhand_core.checks.outputs import PlannedOutput
from benchhand_core.kernel import header
from benchhand_core.kernel.build_stage import provider_of
from benchhand_core.kernel.field_image import is_image_role
from benchhand_core.kernel.keys import (
    REUSE_UNKEYED,
    EnvironmentKeys,
    InputCheck,
    LockCheck,
    ProviderLaunches,
    Runtime,
    eligible,
    lock_unkeyed,
    reuse_unkeyed,
    runtime_of,
)
from benchhand_core.kernel.part_cache import (
    CachedOutput,
    Hit,
    KernelResult,
    PartCache,
    evict,
    store,
)
from benchhand_core.kernel.part_key import (
    MANUFACTURE_ROLE,
    KeyInputs,
    ModelUnselected,
    ProviderUnkeyed,
    consumed_part,
    key_document,
    material_entry,
    part_key,
    selected_key_document,
)
from benchhand_core.kernel.part_plan import STEP_FORMAT, StagedFile, part_stages
from benchhand_core.kernel.process_stage import PRINT_KERNEL
from benchhand_core.process.fdm.plugin import FdmPlugin
from benchhand_core.process.plugin import ProcessPlugin
from benchhand_core.process.registry import ProcessRegistry
from benchhand_core.project.job import Job, publish_in_job
from benchhand_core.project.store import Store
from benchhand_core.providers.artifacts import VerifiedArtifact
from benchhand_core.providers.diagnostics import ProviderFailure
from benchhand_core.providers.environments.key import LaunchedEnvironment
from benchhand_core.providers.findings import failure_finding
from benchhand_core.providers.host import Preflight
from benchhand_core.providers.reload import relaunched
from benchhand_core.record.finding import error, info, warning
from benchhand_core.storage.lock import StorageBusyError

__all__ = [
    "BOUND_PLUGINS",
    "CODE_DISTRIBUTION",
    "EVICT_FAILED",
    "RECORD_ROLE",
    "SOURCE_CHANGED",
    "STORE_CONFLICT",
    "STORE_FAILED",
    "Placement",
    "PartReuse",
    "Reused",
    "StoredWith",
    "analysis_unpinned",
    "bound_key",
    "evicted",
    "header_refusal",
    "image_roles",
    "launch_mismatch",
    "model_unselected",
    "part_reuse",
    "placement",
    "plugin_roles",
    "print_exporter",
    "process_unpinned",
    "producer_of",
    "publish",
    "reused_paths",
    "source_changed",
    "stored",
]

CODE_DISTRIBUTION: Final = "benchhand-kernel"
"""The distribution both kernel providers' code ships as: a runtime key covers it only with its wheel's sha256."""
CORE_DISTRIBUTION: Final = "benchhand-core"
"""The distribution of the core, which writes the request and converts the results: its version is keyed."""
STORE_FAILED: Final = "cache.store_failed"
STORE_CONFLICT: Final = "cache.store_conflict"
EVICT_FAILED: Final = "cache.evict_failed"
SOURCE_CHANGED: Final = "cache.source_changed"
RECORD_ROLE: Final = "part-build"
"""The role the kernel lists a part's build record under: the entry's ``measurements.json``."""
_DESTINATIONS: Final = {
    "step": "step",
    "glb": "glb",
    MANUFACTURE_ROLE: "manufactureStep",
    "features": "features",
    RECORD_ROLE: "record",
}
"""The field of a request's ``outputs``, by its JSON name, that names where each role's file goes. Any other role of
a key document is one the build's plan gives the part's process plugin: a path in the build tree."""
BOUND_PLUGINS: Final = ProcessRegistry.of(FdmPlugin())
"""The process plugins a build runs, whose key a binding recomputes a part row's with: a row naming another plugin,
or another version of one, is bound to nothing."""
_RECORD_PATHS: Final = {"step": "{pn}.step", "glb": "{pn}.glb", MANUFACTURE_ROLE: "{pn}.manufacture.step"}
"""The path below ``parts/`` a build record lists each geometry role at, as the kernel writes it."""
_PART_BUILD: Final = contract_id("record/part-build.schema.json")
_MEDIA: Final = "application/octet-stream"
_FILE: Final = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC


@dataclass(frozen=True)
class PartReuse:
    """What a build reuses and stores parts with: its project's part cache, each kernel's runtime, the core's
    version, and the accessor's answer for each kernel, whose environment a part's inline header is checked
    against."""

    cache: PartCache
    runtimes: Mapping[KernelName, Runtime]
    benchhand_version: str
    environments: Mapping[KernelName, Preflight] = field(default_factory=dict)
    solver: str | None = None
    """The environment key of the solver provider and its tools, for a part with load cases, or None."""
    images: bool = False
    """Whether the build draws a picture of each load case (M6.8b), so the key of a part with load cases holds their
    roles and its entry holds the pictures."""
    plugins: Mapping[str, ProcessPlugin] = field(default_factory=dict)
    """The process plugin the build runs for each made part it serves, by part number, from the record it pinned."""
    planned: Sequence[PlannedOutput] = ()
    """The outputs the build planned before dispatch, which give each served part its plugin's roles."""
    exporter: Runtime | None = None
    """The runtime of the provider that exports the build's FDM parts' print files (:func:`print_exporter`), or None
    when the build serves none: an FDM part with print roles then has no key."""
    exporter_answer: Preflight | None = None
    """The accessor's answer ``exporter`` was computed from, the environment a reused part's print files are bound
    to; None when the build serves no FDM part or the accessor refused."""
    inputs: InputCheck | None = None
    """The host's input check, asked before each stage's reuse (:meth:`inputs_changed`); None for an accessor that
    serves none."""
    locks: LockCheck | None = None
    """The host's lock check, asked before a keyed part is looked up (:meth:`stale_lock`); None for an accessor that
    serves none."""
    launches: ProviderLaunches | None = None
    """The host's launch digests, asked again before each lookup, publication and store (:meth:`relaunched`); None
    for an accessor that serves none."""
    started: Mapping[str, str] = field(default_factory=dict)
    """The launch digest of each runnable provider at the build's start, before any preflight
    (:func:`launches_at_start`): every key the build gives is of these launches."""

    def inputs_changed(self, kernel: KernelName) -> Finding | None:
        """The error of the refusal ``infra.provider.manifest_changed`` when a settings or manifest file the host
        read changed since the build began and the host can't take it, or the host took a change to how ``kernel``'s
        provider starts, as a sent stage of ``kernel`` gets it from the host, else None. Preflight checks the inputs
        once, at the build's start, so without this an edit made while an earlier stage ran would let a later one
        reuse under the key given before it (bead bhn-fy5lh)."""
        return self.relaunched((provider_of(kernel),))

    def relaunched(self, providers: Collection[str]) -> Finding | None:
        """The error ``infra.provider.manifest_changed`` when the host's input check refuses now, or when the
        launch of one of ``providers`` (the ones a part's key names: its kernel's, its exporter's and its solver's)
        is no longer the one the build began with, read now; else None. The host takes a valid change at the check
        (bead bhn-krsec), so a key the build gave at its start stands only while every provider it names runs as it
        did then: a reuse is looked up and published, and a result stored, only while this is None."""
        names = sorted(providers)
        if not names:
            return None
        changed = None if self.inputs is None else self.inputs.check_inputs()
        if changed is not None:
            return failure_finding(changed, names[0], "kernel", "build")
        moved = self._moved(names)
        return None if moved is None else failure_finding(relaunched(moved), moved, "kernel", "build")

    def _moved(self, names: Sequence[str]) -> str | None:
        """The first of ``names`` whose launch digest differs from the build's start, read once the host took any
        change (its input check, whose refusal keeps the launches it holds), or None."""
        if self.launches is None:
            return None
        if self.inputs is not None:
            self.inputs.check_inputs()
        now = self.launches.launch_digests()
        return next((name for name in names if now.get(name) != self.started.get(name)), None)

    def stale_lock(self, provider: str) -> Finding | None:
        """The ``kernel.reuse_unkeyed`` of ``provider`` when its lock no longer holds the bytes the key the build
        holds for it was resolved from, read now (``LockCheck``), else None. Preflight keys from the lock bytes a
        warm-up opened, and a hit is credited before any stage is sent, so without this a part would be reused under
        the key of a lock its build would now refuse (bead bhn-qmn20). A provider whose launch changed since the
        build began is unkeyed the same way (:meth:`relaunched`, bead bhn-krsec)."""
        if self._moved((provider,)) is not None:
            return lock_unkeyed(provider, relaunched(provider))
        refused = None if self.locks is None else self.locks.check_locks((provider,))
        return None if refused is None else lock_unkeyed(provider, refused)

    def document(
        self, source: Path, request: KernelPartRequest
    ) -> PartKeyDocument | ProviderUnkeyed | Finding | None:
        """The key document of the part ``request`` builds; :class:`ProviderUnkeyed` when a provider that serves it
        besides its kernel has no key, so it keys nothing but still names its staged source;
        ``kernel.reuse_unkeyed`` when its staged ``part.toml``
        selects another model than ``request`` sends, and None when it has no key otherwise, such as one whose
        staged ``part.toml`` names another process than the record the build pinned."""
        found = self.runtimes.get(request.kernel)
        if found is None:
            return None
        given = _inputs(
            found,
            self.benchhand_version,
            (self.solver, self.exporter),
            (self.plugins.get(request.pn), self.planned),
            self.images,
        )
        try:
            keyed = selected_key_document(source, request, given)
        except ValueError:  # the staged part.toml no longer names the pinned process, or its plugin's roles
            return None
        return model_unselected(keyed) if isinstance(keyed, ModelUnselected) else keyed


@dataclass(frozen=True)
class StoredWith:
    """What a part's entry holds besides its kernel outputs: the solver report of each of its load cases, for a part
    whose key holds the solver's key, and the measurements its process plugin's run made of it, for a part a plugin
    served."""

    analyses: Sequence[AnalysisReport] = ()
    process: PartCacheProcess | None = None


@dataclass(frozen=True)
class Reused:
    """A reused part: its key, each file published from its entry, by role, its build record included, the
    path of each below the job directory, and its process plugin's measurements from the entry, which the lookup
    verified with its files; None when the entry holds none."""

    key: str
    files: Mapping[str, VerifiedArtifact]
    paths: Mapping[str, str]
    process: PartCacheProcess | None = None
    process_sha256: str | None = None
    """The sha256 of the entry's ``process.json`` the lookup verified, which ``process`` was read from."""


def _inputs(
    found: Runtime,
    benchhand_version: str,
    providers: tuple[str | None, Runtime | None],
    process: tuple[ProcessPlugin | None, Sequence[PlannedOutput]] = (None, ()),
    images: bool = False,
) -> KeyInputs:
    solver, exporter = providers
    plugin, planned = process
    return KeyInputs(
        runtime=found,
        benchhand_version=benchhand_version,
        plugin=plugin,
        planned=planned if plugin is not None else (),
        solver=solver,
        sheet=None,
        exporter=exporter,
        images=images,
    )


def part_reuse(  # noqa: PLR0913 - the store, job and accessor, the kernels, the solver key and the start
    store: Store | None,
    job: Job,
    keys: EnvironmentKeys | None,
    kernels: Collection[KernelName],
    solver: str | None = None,
    started: Mapping[str, str] | None = None,
) -> tuple[PartReuse | None, list[Finding]]:
    """The build's reuse over the kernels it sends stages to, and ``kernel.reuse_unkeyed`` for each provider whose
    runtime has no key; None when the build reuses nothing at all: no repository store, no accessor or no core
    version. The accessor is asked once per provider. ``started`` are the launch digests the build read at its
    start (:func:`launches_at_start`), read now when not given."""
    runtimes: dict[KernelName, Runtime] = {}
    environments: dict[KernelName, Preflight] = {}
    findings: list[Finding] = []
    began = launches_at_start(keys) if started is None else started
    for kernel in sorted(kernels, key=lambda each: each.value):
        name = provider_of(kernel)
        answer = _preflight(keys, name)
        if answer is not None:
            environments[kernel] = answer
        found = runtime_of(name, CODE_DISTRIBUTION, answer)
        unkeyed = reuse_unkeyed(found)
        if unkeyed is not None:
            findings.append(unkeyed)
        runtimes[kernel] = found
    version = _core_version()
    if store is None or version is None:
        return None, findings
    try:
        cache = PartCache.of(store, job.project_id)
    except ValueError:  # a project id no store folder can be named by
        return None, findings
    inputs = keys if isinstance(keys, InputCheck) else None
    locks = keys if isinstance(keys, LockCheck) else None
    reuse = PartReuse(
        cache,
        runtimes,
        version,
        environments,
        solver,
        inputs=inputs,
        locks=locks,
        launches=keys if isinstance(keys, ProviderLaunches) else None,
        started=began,
    )
    return reuse, findings


def launches_at_start(keys: EnvironmentKeys | None) -> Mapping[str, str]:
    """The launch digest of each runnable provider as a build begins, before any preflight: the host takes a change
    made before the build first (its input check), so that change isn't counted as one made while the build runs.
    None of them for an accessor that serves no digests."""
    if isinstance(keys, InputCheck):
        keys.check_inputs()
    return dict(keys.launch_digests()) if isinstance(keys, ProviderLaunches) else {}


def _preflight(keys: EnvironmentKeys | None, name: str) -> Preflight | None:
    if keys is None:
        return None
    try:
        return keys.preflight(name)
    except ProviderFailure:
        return None


def print_exporter(
    reuse: PartReuse, keys: EnvironmentKeys | None
) -> tuple[Runtime, Preflight | None, Finding | None]:
    """The runtime of the provider that exports every FDM part's print files, :data:`PRINT_KERNEL`'s, the answer it
    was computed from, and the ``kernel.reuse_unkeyed`` of it when it has no key and the build hasn't reported that
    already. Its key is the preflight's: the answer the build already holds for that provider as a kernel, else one
    asked now; the build stores a part's print files under it only once the host reports the export ran in that
    environment. An answer with a placeholder pin gives no key: the host launches the provider in another
    environment, with the pin replaced, than the one that answer resolved."""
    name = provider_of(PRINT_KERNEL)
    answer = reuse.environments.get(PRINT_KERNEL)
    if answer is None:
        answer = _preflight(keys, name)
    found = runtime_of(name, CODE_DISTRIBUTION, answer)  # a placeholder pin gives no key (keys.runtime_of)
    known = reuse.runtimes.get(PRINT_KERNEL)
    reported = known is not None and not eligible(known)
    return found, answer, None if reported else reuse_unkeyed(found)


def _core_version() -> str | None:
    try:
        return metadata.version(CORE_DISTRIBUTION)
    except metadata.PackageNotFoundError:
        return None


def model_unselected(found: ModelUnselected) -> Finding:
    """The ``kernel.reuse_unkeyed`` of a part whose staged ``part.toml`` selects another model than its request
    sends: the build runs the request's, and nothing is reused or stored for the part."""
    selected = "no model" if found.selected is None else f"the model {found.selected}"
    message = (
        f"{found.pn}: its staged part.toml selects {selected}, not {found.sent}, which the build sends, so it has "
        "no part-cache key: it is built again and its result isn't stored"
    )
    return info(REUSE_UNKEYED, f"parts/{found.pn}", message, subject=found.pn)


def analysis_unpinned(
    document: PartKeyDocument, part: PartFile | None, material: ProjectMaterial | None
) -> Finding | None:
    """The ``kernel.reuse_unkeyed`` of a part with load cases whose key, read from the staged source, holds other
    load cases or another material than the record the build pinned, ``part`` and its ``materials.toml`` entry
    ``material``, which its solves are made from: its entry would hold one load's solve under another's key, so
    nothing is reused or stored for it. None when they agree, or for a part the solver doesn't serve."""
    if document.solver is None:
        return None
    pinned = None if part is None else part.model_dump(mode="json", by_alias=True, exclude_none=True)
    entry = None if material is None else material.model_dump(mode="json", by_alias=True, exclude_none=True)
    keyed = document.model_dump(mode="json", by_alias=True, exclude_none=True)
    if (
        pinned is not None
        and all(keyed["part"].get(name) == pinned.get(name) for name in ("load_case", "material"))
        and keyed.get("material") == entry
    ):
        return None
    message = (
        f"{document.pn}: its staged part.toml or materials.toml no longer holds the load cases and the material the "
        "build pinned and solves, so it has no part-cache key: it is built again and its result isn't stored"
    )
    return info(REUSE_UNKEYED, f"parts/{document.pn}", message, subject=document.pn)


def process_unpinned(
    document: PartKeyDocument,
    part: PartFile | None,
    materials: Mapping[str, ProjectMaterial],
    process: tuple[ProcessPlugin | None, BaseModel | None],
) -> Finding | None:
    """The ``kernel.reuse_unkeyed`` of a part whose key, read from the staged source, doesn't hold the inputs the
    build pinned and passes to its kernel and its process plugin: the record's ``part``, its orientation and other
    hints among its fields, the part's entry of the record's ``materials``, or the plugin's built-in material, and,
    for a key that holds a plugin, the machine the build read for it, ``process`` being that plugin and machine.
    The plugin exports from the pinned record, so an entry stored under such a key would hold one orientation's
    print files under another's key, and a later build of the other would reuse them: nothing is reused or stored
    for it. None when they agree. A key whose plugin isn't the pinned record's is never made
    (:meth:`PartReuse.document`)."""
    plugin, machine = process
    keyed = document.model_dump(mode="json", by_alias=True, exclude_none=True)
    pinned = (
        None
        if part is None
        else (
            consumed_part(part),
            material_entry(part, materials, plugin),
            machine.model_dump(mode="json", by_alias=True, exclude_none=True)
            if machine is not None and document.processes
            else None,
        )
    )
    held = (keyed.get("part"), keyed.get("material"), keyed.get("machine") if document.processes else None)
    if pinned == held:
        return None
    message = (
        f"{document.pn}: its staged part.toml, materials.toml or machine snapshot no longer holds the inputs the "
        "build pinned and gives its kernel and process plugin, so it has no part-cache key: it is built again and "
        "its result isn't stored"
    )
    return info(REUSE_UNKEYED, f"parts/{document.pn}", message, subject=document.pn)


def producer_of(key: str) -> str:
    """The producer a reused part's output names: its part-cache entry."""
    return f"part-cache/{key}"


def header_refusal(request: KernelPartRequest, environment: Preflight | None) -> Finding | None:
    """The refusal of the part ``request`` builds by its ``model.py``'s inline header (FR-020, FR-072): None for a
    model with no ``# /// script`` block, which pins nothing, or one whose header names the request's kernel and
    which the provider's ``environment`` satisfies. A header that can't be read, names another kernel, or that the
    environment doesn't satisfy or can't be shown to, one with no interpreter or resolved set known, refuses it. A
    part imported as STEP has no header: it runs no model."""
    if request.model_format is not None and request.model_format.value == STEP_FORMAT:
        return None
    path = f"parts/{request.pn}/{Path(request.model).name}"
    try:
        data = _model_bytes(Path(request.model))
        text = data.decode("utf-8")
    except (OSError, UnicodeDecodeError):
        message = f"{path} can't be read as UTF-8 text within {header.MAX_MODEL_BYTES} bytes for its header"
        return error(header.HEADER_INVALID, path, message, subject=request.pn)
    if not header.has_script_block(text):
        return None
    try:
        parsed = header.PartHeader(request.pn, path, header.parse_header(text, path))
    except header.HeaderRefused as refused:
        return refused.finding.model_copy(update={"subject": request.pn})
    found = list(header.kernel_mismatches(request.kernel, [parsed]))
    if environment is None or environment.target is None or not environment.resolved:
        message = (
            f"{path}: the environment of {provider_of(request.kernel)} isn't known, so its header can't be shown "
            "to fit it"
        )
        found.append(error(header.HEADER_INCOMPATIBLE, path, message, subject=request.pn))
    else:
        target = header.TargetEnvironment(*environment.target)
        found.extend(header.incompatibilities(parsed, target, environment.resolved))
    return found[0] if found else None


def _model_bytes(path: Path) -> bytes:
    """The bytes of the regular file ``path``, its last component opened with no link followed, within the bound
    of a header read."""
    with os.fdopen(os.open(path, _FILE), "rb") as file:
        if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):
            raise OSError("not a regular file")
        data = file.read(header.MAX_MODEL_BYTES + 1)
    if len(data) > header.MAX_MODEL_BYTES:
        raise OSError("past the bound")
    return data


def plugin_roles(document: PartKeyDocument) -> tuple[str, ...]:
    """The roles of ``document``'s outputs the build's plan gives the part's process plugin, such as
    ``print/<PN>.3mf``: each a path in the build tree, where a reused part's file of it is published."""
    return tuple(role for role in document.outputs if role not in _DESTINATIONS and not is_image_role(role))


def image_roles(document: PartKeyDocument) -> tuple[str, ...]:
    """The roles of ``document``'s outputs that are pictures of the part's load cases, ``analysis/<PN>/<case>.png``:
    paths in the build tree too, where a reused part's pictures are published."""
    return tuple(role for role in document.outputs if is_image_role(role))


def reused_paths(document: PartKeyDocument) -> dict[str, str] | None:
    """Where a build publishes each file of the reused part of ``document`` below its job directory, by role: each
    kernel role of the document and its build record, in the part's folder of its kernel's stage,
    ``kernel/<kernel>/parts/<pn>/``, at the file name its request keys, and each of its plugin's roles at that
    role. None when the document names no such file for a kernel role."""
    outputs = document.request.get("outputs")
    kernel = document.request.get("kernel")
    if not isinstance(outputs, Mapping) or not isinstance(kernel, str):
        return None
    found: dict[str, str] = {role: role for role in (*plugin_roles(document), *image_roles(document))}
    for role in (*document.outputs, RECORD_ROLE):
        if role in found:
            continue
        name = outputs.get(_DESTINATIONS.get(role, ""))
        if not isinstance(name, str):
            return None
        found[role] = f"kernel/{kernel}/parts/{document.pn}/{name}"
    return found


def _destination(job: Job, named: Mapping[str, Any], role: str) -> str | None:
    """Where below the job directory a reused file of ``role`` goes: the destination ``named``, the request's
    outputs, gives a kernel role, or a plugin's role itself. None for a kernel role the request names none for."""
    field_name = _DESTINATIONS.get(role)
    if field_name is None:
        return role
    destination = named.get(field_name)
    return None if destination is None else Path(destination).relative_to(job.folder).as_posix()


@dataclass(frozen=True)
class Placement:
    """Where each file of a part-cache hit goes below the job directory, by role, with the bytes its lookup hashed:
    planned before the part's kernel stage is sent and published once it has run (:func:`publish`), since the host
    refuses a stage whose outDir holds a file its result doesn't list (M3.R, bead bhn-ni4ib.27)."""

    pn: str
    key: str
    rows: tuple[tuple[str, str, bytes], ...]
    process: PartCacheProcess | None = None
    """The process plugin's measurements from the entry, which the lookup verified with its files."""
    process_sha256: str | None = None
    """The sha256 of the entry's ``process.json`` ``process`` was read from."""


def placement(job: Job, request: KernelPartRequest, hit: Hit) -> Placement | None:
    """Where the entry ``hit`` of ``request``'s part goes: each kernel role at the destination its request names,
    and each file of its plugin's roles at that role in the job directory. None when the request names no
    destination for a kernel role of the entry, so the part is built instead."""
    named = request.outputs.model_dump(by_alias=True)
    rows: list[tuple[str, bytes]] = [(row.role, data) for row, data in hit.outputs]
    rows.append((RECORD_ROLE, hit.measurements))
    planned: list[tuple[str, str, bytes]] = []
    for role, data in rows:
        relative = _destination(job, named, role)
        if relative is None:
            return None
        planned.append((role, relative, data))
    process_sha256 = hit.entry.process_sha256 if hit.process else None
    return Placement(request.pn, hit.entry.key, tuple(planned), hit.process, process_sha256)


def publish(job: Job, out_dir: Path, placed: Placement) -> Reused | Finding:
    """Publish the files of ``placed`` below the job directory, those of a kernel role below ``out_dir``: exactly the
    bytes the lookup hashed, each create-only. The finding of a write the job's folder refused."""
    files: dict[str, VerifiedArtifact] = {}
    paths: dict[str, str] = {}
    for role, relative, data in placed.rows:
        try:
            published = publish_in_job(job, relative, data)
        except FileExistsError:
            message = f"{relative} already holds a file, so {placed.pn}'s reused output isn't written over it"
            return error("build.path_refused", relative, message, subject=placed.pn)
        if isinstance(published, Finding):
            return published
        name = (job.folder / relative).relative_to(out_dir).as_posix() if role in _DESTINATIONS else relative
        files[role] = VerifiedArtifact(name, _MEDIA, role, len(data), hashlib.sha256(data).hexdigest(), data)
        paths[role] = relative
    return Reused(placed.key, files, paths, placed.process, placed.process_sha256)


def source_changed(
    reuse: PartReuse, source: Path, request: KernelPartRequest, document: PartKeyDocument
) -> Finding | None:
    """``cache.source_changed`` when the staged inputs the key of ``document`` covers, read again now with the same
    function, in the same order, no longer give that key: the kernel may have built from other bytes than the key
    names, so nothing is stored under it. None when they still give it."""
    again = reuse.document(source, request)
    if isinstance(again, ProviderUnkeyed):
        again = again.document
    if isinstance(again, PartKeyDocument) and part_key(again) == part_key(document):
        return None
    message = (
        f"{request.pn} built, but its staged source changed while its kernel built it, so its result isn't stored "
        "in the part cache"
    )
    return warning(SOURCE_CHANGED, f"parts/{request.pn}", message, subject=request.pn)


def stored(
    cache: PartCache,
    document: PartKeyDocument,
    files: Mapping[str, VerifiedArtifact],
    made_by: tuple[str, str],
    also: StoredWith | None = None,
) -> Finding | None:
    """Store a built part's verified kernel outputs ``files``, by role, as the entry of ``document``'s key, made by
    the version commit and job ``made_by``, with what ``also`` holds: the solver report of each of its load cases
    and the measurements its process plugin's run made of it. Nothing is stored for a part whose files lack a role of its key
    document or its build record, or whose record doesn't hold for them (:func:`_record_holds`), as no lookup
    would credit it. ``cache.store_failed`` when the store fails."""
    record = files.get(RECORD_ROLE)
    if record is None or any(role not in files for role in document.outputs):
        return None
    if not _record_holds(record.data, document, files):
        return None
    outputs = [CachedOutput(role, Path(files[role].name).name, files[role].data) for role in document.outputs]
    also = also or StoredWith()
    result = KernelResult(
        document, outputs, record.data, True, True, *made_by, analyses=also.analyses, process=also.process
    )
    try:
        outcome = store(cache, result).outcome
    except (OSError, StorageBusyError, ValueError) as failure:
        message = (
            f"{document.pn} built, but its part-cache entry couldn't be stored ({type(failure).__name__}), "
            "so a later build builds it again"
        )
        return warning(STORE_FAILED, "part-cache", message, subject=document.pn)
    if outcome == "conflict":
        message = (
            f"{document.pn} built, and its key's part-cache entry, stored first by another build, holds other "
            "outputs or measurements: that entry is kept and marked not reusable, so a later build builds the "
            "part, and this build uses its own results"
        )
        return warning(STORE_CONFLICT, f"part-cache/{part_key(document)}", message, subject=document.pn)
    return None


def launch_mismatch(
    pn: str, provider: str, key: str | None, launched: Sequence[LaunchedEnvironment | None] | None
) -> Finding | None:
    """``cache.store_failed`` when ``launched``, the environments this build launched ``provider`` in, isn't the one
    environment of ``key``, the runtime key ``pn``'s key document holds, so the part is bound and stored under no
    key; None when it is, or when the build keeps no launch record (``launched`` None)."""
    if launched is None:
        return None
    keys = sorted(each.key.digest if each is not None else "none the host built" for each in launched)
    if keys == [key]:
        return None
    ran = ", ".join(keys) or "no environment this build recorded"
    message = (
        f"{pn} built, but its key names the environment {key} of {provider}, and the host launched it in {ran}, "
        "so it is bound and stored under no key and a later build builds it again"
    )
    return warning(STORE_FAILED, "part-cache", message[:1000], subject=pn)


def evicted(cache: PartCache, pns: Collection[str]) -> Finding | None:
    """Evict the entries of each of ``pns``, the part numbers a build stored, past the newest five, and each
    damaged one (:func:`~benchhand_core.kernel.part_cache.evict`). ``cache.evict_failed`` (warning) when the
    eviction fails, or leaves a folder it couldn't remove whole: the cache holds more until a later eviction, and
    the build goes on."""
    if not pns:
        return None
    try:
        failed = evict(cache, pns).failed
    except (OSError, StorageBusyError) as failure:
        message = (
            f"the part cache's entries of {', '.join(sorted(pns))} couldn't be evicted "
            f"({type(failure).__name__}), so it holds more than five of a part number until the next eviction"
        )
        return warning(EVICT_FAILED, "part-cache", message)
    if failed:
        message = (
            f"the part cache's eviction of {', '.join(sorted(pns))} couldn't remove {', '.join(failed)} whole, "
            "so the cache holds those bytes until a later eviction removes them"
        )
        return warning(EVICT_FAILED, "part-cache", message)
    return None


def _record_holds(data: bytes, document: PartKeyDocument, files: Mapping[str, VerifiedArtifact]) -> bool:
    """Whether the build record ``data`` is one ``record/part-build`` accepts as its raw JSON, of the part of
    ``document``, that lists exactly the STEP, GLB and manufacturing STEP of ``files`` with their verified sha256,
    and that reads back valid with the solids the request declared."""
    try:
        raw = json.loads(data)
    except (ValueError, RecursionError):
        return False
    if not isinstance(raw, dict) or violations(_PART_BUILD, raw):
        return False
    record = PartBuildRecord.model_validate(raw)
    pn = document.pn
    if record.pn != pn or not (record.readback.valid and record.readback.solids_match):
        return False
    if record.metrics.solids != document.request.get("expectedSolids"):
        return False
    wanted = {
        f"parts/{path.format(pn=pn)}": files[role].sha256
        for role, path in _RECORD_PATHS.items()
        if role in document.outputs
    }
    listed = {output.path: output.sha256 for output in record.outputs}
    return listed == wanted and len(record.outputs) == len(wanted)


def _bound_plugin(recorded: PartKeyDocument) -> tuple[bool, ProcessPlugin | None]:
    """Whether the process plugin ``recorded`` names is known, and that plugin: none for a document that names
    none, else the one of :data:`BOUND_PLUGINS` with its id and the version it records. Another id or version is
    unknown, so the row binds nothing."""
    if not recorded.processes:
        return True, None
    if len(recorded.processes) != 1:
        return False, None
    ((name, version),) = recorded.processes.items()
    plugin = BOUND_PLUGINS.plugins.get(name)
    if plugin is None or plugin.version != version:
        return False, None
    return True, plugin


def _bound_exporter(recorded: PartKeyDocument) -> tuple[bool, Runtime | None]:
    """Whether the print exporter ``recorded`` holds is known, and its runtime: none for a document that holds
    none. One that names another provider than :data:`PRINT_KERNEL`'s, which no build exports with, is unknown, so
    the row binds nothing."""
    if recorded.exporter is None:
        return True, None
    if recorded.exporter.provider != provider_of(PRINT_KERNEL):
        return False, None
    return True, Runtime(recorded.exporter.provider, recorded.exporter.key)


def bound_key(
    source: Path,
    row: Mapping[str, Any],
    inputs: Mapping[str, StagedFile],
    digests: dict[Path, str] | None = None,
) -> PartKeyDocument | None:
    """The key document the receipt part ``row`` is bound to the version's staged ``source`` by, or None when it
    isn't: its key must be its key document's, and the key document :func:`key_document` gives the part over
    ``source``, with the bound ``inputs`` and the environment keys the row's document holds, must have that key
    too. ``digests`` keeps each staged file's sha256 for the next row of one binding pass. No entry, no accessor
    and no provider is read."""
    try:
        recorded = PartKeyDocument.model_validate(row["key_document"])
        if part_key(recorded) != row["key"]:
            return None
    except (KeyError, TypeError, ValueError):
        return None
    pn = recorded.pn
    if pn != row.get("pn"):
        return None
    planned = part_stages(source, inputs, source.parent / "binding", parts=[pn], make_folders=False)
    requests = [each for stage in planned.stages.values() for each in stage.parts if each.pn == pn]
    if len(requests) != 1:
        return None
    (request,) = requests
    found = Runtime(provider_of(request.kernel), recorded.runtime_key)
    known, plugin = _bound_plugin(recorded)
    exported, exporter = _bound_exporter(recorded)
    if not known or not exported:
        return None
    planned = (
        ()
        if plugin is None
        else tuple(PlannedOutput(role, pn, process=plugin.id) for role in plugin_roles(recorded))
    )
    given = KeyInputs(
        runtime=found,
        benchhand_version=recorded.benchhand_version,
        plugin=plugin,
        planned=planned,
        solver=recorded.solver,
        sheet=recorded.sheet,
        exporter=exporter,
        images=bool(image_roles(recorded)),
    )
    try:
        document = key_document(source, request, given, digests=digests)
    except ValueError:
        return None
    return document if document is not None and part_key(document) == row["key"] else None
