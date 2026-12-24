# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Part reuse in a build job, and its binding (design-v8.7 §9 Part cache, Reuse, Store, Binding; M3.9, bead
bhn-ni4ib.10).

A build asks spec 010's preflight accessor once per kernel provider for its runtime (:func:`keys.runtime`). A
provider whose runtime has no key reuses nothing, and the build reports ``kernel.reuse_unkeyed`` once for it. Each
part of a keyed provider gets its key document (:func:`~benchhand_core.kernel.part_key.key_document`) over the job's
staged source and the request the build would send, and :func:`~benchhand_core.kernel.part_cache.lookup` checks the
entry of its key:

- a hit is *reused*: :func:`place` publishes exactly the bytes the lookup hashed at the destinations the part's
  request names in the stage's folder, its build record from the entry's ``measurements.json``, and no kernel sees
  the part. Each output a reused part gives names the entry as its producer, ``part-cache/<key>``;
- a miss is built, and :func:`stored` stores what its kernel gave once the host verified it: every role of its key
  document and its build record, whose read-back must be valid with the declared solids. A store that fails is
  ``cache.store_failed`` (warning), and the build goes on.

No process plugin runs in a build job yet, so the key holds no plugin and no plugin role, and an entry holds the
kernel's results alone; a part with a ``[[load_case]]`` or of the ``sheet`` process has no key, as no solver or sheet
provider runs either.

**Binding.** :func:`bound_key` recomputes a receipt row's key from the version's staged source and the row's key
document, with the environment keys the row holds, so it needs no entry and no provider: a row whose key the source
no longer gives is no evidence of the part."""

from __future__ import annotations

import hashlib
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from importlib import metadata
from pathlib import Path
from typing import Any, Final

from benchhand_contracts import Finding
from benchhand_contracts.models.provider.protocol_schema import KernelName, KernelPartRequest
from benchhand_contracts.models.record.part_build_schema import PartBuildRecord
from benchhand_contracts.models.store.part_key_schema import PartKeyDocument
from pydantic import ValidationError

from benchhand_core.kernel.build_stage import provider_of
from benchhand_core.kernel.keys import EnvironmentKeys, Runtime, reuse_unkeyed, runtime
from benchhand_core.kernel.part_cache import (
    CachedOutput,
    Hit,
    KernelResult,
    PartCache,
    store,
)
from benchhand_core.kernel.part_key import KeyInputs, key_document, part_key
from benchhand_core.kernel.part_plan import StagedFile, part_stages
from benchhand_core.project.job import Job, publish_in_job
from benchhand_core.project.store import Store
from benchhand_core.providers.artifacts import VerifiedArtifact
from benchhand_core.record.finding import error, warning
from benchhand_core.storage.lock import StorageBusyError

__all__ = [
    "CODE_DISTRIBUTION",
    "RECORD_ROLE",
    "STORE_FAILED",
    "PartReuse",
    "Reused",
    "bound_key",
    "part_reuse",
    "place",
    "producer_of",
    "stored",
]

CODE_DISTRIBUTION: Final = "benchhand-kernel"
"""The distribution both kernel providers' code ships as: a runtime key covers it only with its wheel's sha256."""
CORE_DISTRIBUTION: Final = "benchhand-core"
"""The distribution of the core, which writes the request and converts the results: its version is keyed."""
STORE_FAILED: Final = "cache.store_failed"
RECORD_ROLE: Final = "part-build"
"""The role the kernel lists a part's build record under: the entry's ``measurements.json``."""
_DESTINATIONS: Final = {
    "step": "step",
    "glb": "glb",
    "manufacture-step": "manufacture_step",
    "features": "features",
    RECORD_ROLE: "record",
}
"""The field of a request's ``outputs`` that names where each role's file goes."""
_MEDIA: Final = "application/octet-stream"


@dataclass(frozen=True)
class PartReuse:
    """What a build reuses and stores parts with: its project's part cache, each kernel's runtime and the core's
    version."""

    cache: PartCache
    runtimes: Mapping[KernelName, Runtime]
    benchhand_version: str

    def document(self, source: Path, request: KernelPartRequest) -> PartKeyDocument | None:
        """The key document of the part ``request`` builds, or None when it has no key."""
        found = self.runtimes.get(request.kernel)
        if found is None:
            return None
        return key_document(source, request, _inputs(found, self.benchhand_version))


@dataclass(frozen=True)
class Reused:
    """A reused part: its key and each file published from its entry, by role, its build record included."""

    key: str
    files: Mapping[str, VerifiedArtifact]


def _inputs(found: Runtime, benchhand_version: str) -> KeyInputs:
    return KeyInputs(
        runtime=found, benchhand_version=benchhand_version, plugin=None, planned=(), solver=None, sheet=None
    )


def part_reuse(
    store: Store | None, job: Job, keys: EnvironmentKeys | None, kernels: Collection[KernelName]
) -> tuple[PartReuse | None, list[Finding]]:
    """The build's reuse over the kernels it sends stages to, and ``kernel.reuse_unkeyed`` for each provider whose
    runtime has no key; None when the build reuses nothing at all: no repository store, no accessor or no core
    version."""
    runtimes: dict[KernelName, Runtime] = {}
    findings: list[Finding] = []
    for kernel in sorted(kernels, key=lambda each: each.value):
        name = provider_of(kernel)
        found = Runtime(name, None) if keys is None else runtime(name, CODE_DISTRIBUTION, keys)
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
    return PartReuse(cache, runtimes, version), findings


def _core_version() -> str | None:
    try:
        return metadata.version(CORE_DISTRIBUTION)
    except metadata.PackageNotFoundError:
        return None


def producer_of(key: str) -> str:
    """The producer a reused part's output names: its part-cache entry."""
    return f"part-cache/{key}"


def place(job: Job, out_dir: Path, request: KernelPartRequest, hit: Hit) -> Reused | Finding | None:
    """Publish the entry ``hit`` of ``request``'s part at the destinations its request names below ``out_dir``:
    exactly the bytes the lookup hashed, each create-only. None when the request names no destination for a role
    of the entry, so the part is built instead; the finding of a write the job's folder refused."""
    named = request.outputs.model_dump()
    rows: list[tuple[str, bytes]] = [(row.role, data) for row, data in hit.outputs]
    rows.append((RECORD_ROLE, hit.measurements))
    planned: list[tuple[str, Path, bytes]] = []
    for role, data in rows:
        field = _DESTINATIONS.get(role)
        destination = None if field is None else named.get(field)
        if destination is None:
            return None
        planned.append((role, Path(destination), data))
    files: dict[str, VerifiedArtifact] = {}
    for role, destination, data in planned:
        relative = destination.relative_to(job.folder).as_posix()
        try:
            published = publish_in_job(job, relative, data)
        except FileExistsError:
            message = (
                f"{relative} already holds a file, so {request.pn}'s reused output isn't written over it"
            )
            return error("build.path_refused", relative, message, subject=request.pn)
        if isinstance(published, Finding):
            return published
        name = destination.relative_to(out_dir).as_posix()
        files[role] = VerifiedArtifact(name, _MEDIA, role, len(data), hashlib.sha256(data).hexdigest(), data)
    return Reused(hit.entry.key, files)


def stored(
    cache: PartCache,
    document: PartKeyDocument,
    files: Mapping[str, VerifiedArtifact],
    made_by: tuple[str, str],
) -> Finding | None:
    """Store a built part's verified kernel outputs ``files``, by role, as the entry of ``document``'s key, made by
    the version commit and job ``made_by``. Nothing is stored for a part whose files lack a role of its key
    document or its build record, or whose record doesn't read back valid with the declared solids, as no lookup
    would credit it. ``cache.store_failed`` when the store fails."""
    record = files.get(RECORD_ROLE)
    if record is None or any(role not in files for role in document.outputs):
        return None
    readback = _readback(record.data, document.pn)
    if readback is None:
        return None
    outputs = [CachedOutput(role, Path(files[role].name).name, files[role].data) for role in document.outputs]
    result = KernelResult(document, outputs, record.data, *readback, *made_by)
    try:
        store(cache, result)
    except (OSError, StorageBusyError, ValueError) as failure:
        message = (
            f"{document.pn} built, but its part-cache entry couldn't be stored ({type(failure).__name__}), "
            "so a later build builds it again"
        )
        return warning(STORE_FAILED, "part-cache", message, subject=document.pn)
    return None


def _readback(data: bytes, pn: str) -> tuple[bool, bool] | None:
    """The read-back of the part's build record, when it is the record of ``pn`` and reads back valid with the
    declared solids; else None."""
    try:
        record = PartBuildRecord.model_validate_json(data)
    except ValidationError:
        return None
    if record.pn != pn or not (record.readback.valid and record.readback.solids_match):
        return None
    return record.readback.valid, record.readback.solids_match


def bound_key(source: Path, row: Mapping[str, Any], inputs: Mapping[str, StagedFile]) -> bool:
    """Whether the receipt part ``row`` is bound to the version's staged ``source``: its key is its key document's,
    and the key document :func:`key_document` gives the part over ``source``, with the bound ``inputs`` and the
    environment keys the row's document holds, has that key too. No entry, no accessor and no provider is read."""
    try:
        recorded = PartKeyDocument.model_validate(row["key_document"])
        if part_key(recorded) != row["key"]:
            return False
    except (KeyError, TypeError, ValueError):
        return False
    pn = recorded.pn
    if pn != row.get("pn"):
        return False
    planned = part_stages(source, inputs, source.parent / "binding", parts=[pn], make_folders=False)
    requests = [each for stage in planned.stages.values() for each in stage.parts if each.pn == pn]
    if len(requests) != 1:
        return False
    (request,) = requests
    found = Runtime(provider_of(request.kernel), recorded.runtime_key)
    given = KeyInputs(
        runtime=found,
        benchhand_version=recorded.benchhand_version,
        plugin=None,
        planned=(),
        solver=recorded.solver,
        sheet=recorded.sheet,
    )
    try:
        document = key_document(source, request, given)
    except ValueError:
        return False
    return document is not None and part_key(document) == row["key"]
