# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The build coordinator: every ``model.build`` as one parent job, one child job per kernel provider, then the
assembly child, then the staged build (spec 016, FR-010, FR-016, FR-057, FR-058, FR-061, FR-062, FR-064, FR-067,
FR-071; research R16, R17; plan.md X14, X17, X19).

``BuildCoordinator.start`` takes the ``model.build`` call's arguments, the ``BuildOrder`` the body made of the
record after the checks before dispatch and the reuse keys, the call's context, its chain finaliser and the
``Preflight``: the ``Plan`` that ``build.prepare`` gave for the validated record snapshot, which carries the input
hashes of the same read. A call without ``parts`` requests every made part of that plan, and a call with ``parts``
only made parts of it. Before it
starts the parent it chooses between waiting and ``pending`` from ``estimate_seconds``, the parts left to build and
whether an assembly request is needed, with no kernel call: over ``SYNC_WINDOW_SECONDS`` it returns the parent's
handle at once (``Pending``), otherwise it waits for the parent's end and returns its finalised result, the bytes
that ``jobs.result`` serves (``Waited``). Both run the one parent-job path. The coordinator trusts no order: it
checks each with ``order_refusal`` first, and an order that fails it starts a parent that fails with
``kernel.build_failed`` before any child starts, staging nothing.

The parent's work, ``_Build``, runs on a thread of this process (004 FR-056): it reports 0 for a build that
published and 1 for any other end. It makes the build's staging folder when it is launched, through spec 003's
``BuildWriter``, so the record is snapshot as the build began and a restart leaves a folder with no ``build.json``
that spec 004's next start removes (FR-061). Then:

1. **Parts.** For each kernel provider with parts to build, in provider order, it takes a worker grant from the
   server's ``WorkerBound`` (FR-067), makes the destinations under a fresh request root, and starts one
   ``kernel/build_parts`` child through the coordinator's own chain, which loads only the internal descriptors
   (FR-060). The child's body checks the start (``kernel.jobs.child_start``) and starts it through spec 004 with
   the chain's finaliser, so ``jobs.result`` on a child returns a chain-finalised envelope whose payload is
   ``BuildJobResult``. The child's work is spec 010's ``ProviderRequestWork``, one request on one connection (010
   FR-047). Its output is the projection of the reply without any path; a reply that can't be projected onto
   ``BuildJobResult`` leaves no output, so the chain gives ``chain.job.output_invalid``. The children run at once.
2. **Assembly.** Once every part passed or was reused, one ``kernel/build_assemble`` child to the assembling
   provider (``assembling_provider``, a fixed function of the kernels the record uses) carries the trees and the
   verified geometry of every part a leaf names, built or reused, written to the build's scratch folder with its
   sha256 (FR-058). A record with no exported model sends none.
3. **Staging.** ``staging.stage_build`` writes the verified copies and records, then ``build.json`` under the
   project lock. Just before it, under that lock, the build checks for an accepted stop (FR-071). Once
   ``build.json`` is written the work is settled: a later cancel leaves it ``succeeded``.

The parent's progress is the parts finished over the parts requested, reused parts finished from the start, each
child's fraction counting for its parts and the assembly for one more unit; it never decreases. A child refused a
slot (``jobs.too_many_running``), a part that fails, a child that fails or whose result isn't ``ok``, or a failed
staging write ends the parent ``failed``: every active child is cancelled, the staging folder is removed and the
output is a failure report, ``{"findings", "payload"}``, whose payload is ``BuildPayload`` with a row per requested
part, ``built``, ``reused``, ``failed``, ``cancelled`` or ``not_run``, and whose first finding is the first
actionable one: the slot refusal, or the failed part's error with its file and line (FR-064). A build waits for no
job slot (FR-062): it holds one for the parent and one for each kernel with parts to build at once, and the
assembly child takes a slot its parts children released.

A cancel goes through spec 004: the service asks ``settled`` and then calls ``terminate`` under its lock. A
``settled`` that answers False accepts the stop: the build won't publish. ``terminate`` cancels each active child
through the same service, removes the staging folder, waits for a build that is staging to reach its publication
check, and writes the cancelled output. Process-identity ownership and ``interrupted`` recovery are spec 004's: the
children's recovery action is the parent's ``model.build`` call (``kernel.jobs``).

Not here: making the ``BuildOrder`` and the ``Preflight`` from the record and the reuse keys, and the envelope the
body returns, which are the ``model.build`` body's (T024). The coordinator reads no record: an order of another
snapshot than its preflight is refused, and so is a build whose launch snapshot of ``design/`` isn't the plan's
inputs. The build reads nothing of the live ``design/`` to build: it claims the plan's private snapshot, the copy
``build.prepare`` read, sends each part's ``model.py`` there and that copy as the request's ``projectRoot``, so a
model and every helper beside it are the bytes the plan hashed, and releases it once every child's request is
over (FR-020). The copy is read-only to the workers, and a build whose copy, hashed again once its children are
over, no longer holds the plan's inputs publishes nothing. A preflight with no snapshot, or one another build
claimed, builds nothing. Each part to build sends
its header's ``model.py`` to its header's kernel, and a reused record names its header's kernel and was built from
the model source the plan hashed, in a build whose full input map was the plan's (``keys.inputs_digest``). A fresh part earns credit only when its record names the kernel its
request asks for and measures the solids it expects, and its raw reply meets the provider's output contract and
names the request's destinations. An assembly is
never reused: no store of assemblies is on
``main``, and
with spec 010's accessor behind ``STUB(bhn-cy83)`` no key covers a provider's code (``keys.py``).
"""

from __future__ import annotations

import json
import logging
import math
import os
import shutil
import threading
import time
from collections import Counter, deque
from collections.abc import Collection, Iterator, Mapping
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field, replace
from enum import Enum
from importlib.resources import files
from pathlib import Path
from typing import Any, Final

from benchhand_contracts import Finding, violations
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.jobs.job_schema import JobHandle, JobStatus, ProcessIdentity
from benchhand_contracts.models.kernel.build_jobs_schema import BuildJobResult
from benchhand_contracts.models.kernel.settings_schema import KernelSettings
from benchhand_contracts.models.provider.protocol_schema import ExportTree
from benchhand_contracts.models.record.part_build_schema import PartBuildRecord
from pydantic import JsonValue, ValidationError

from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.jobs import (
    JobError,
    JobService,
    Refused,
    StartOutcome,
    WorkLaunch,
    WorkSpec,
    start_job,
)
from benchhand_core.jobs.finalise import FINISHED_STATUSES, ResultFinaliser
from benchhand_core.jobs.identity import process_identity
from benchhand_core.jobs.work import WaitTimedOut, WorkLauncher
from benchhand_core.kernel import keys, staging
from benchhand_core.kernel.build import Plan, Snapshot
from benchhand_core.kernel.header import PartHeader
from benchhand_core.kernel.jobs import (
    ASSEMBLE_KIND,
    BUILD_JOB_MISMATCH,
    PARTS_KIND,
    child_start,
    parent_start,
)
from benchhand_core.kernel.staging import BuiltModel, BuiltPart, ExpectedOutput, KernelStagingError
from benchhand_core.kernel.trees import KERNEL_TREE_REFUSED
from benchhand_core.middleware import CallContext, CallState, ChainSlots, Envelope, ToolBody
from benchhand_core.middleware.digest import canonical_json
from benchhand_core.middleware.registry import ToolRegistry
from benchhand_core.providers import ManagedProvider
from benchhand_core.providers.artifacts import VerifiedArtifact
from benchhand_core.providers.calls import HookOutcome
from benchhand_core.providers.findings import failure_finding
from benchhand_core.providers.jobs import ProviderRequestLauncher, ProviderRequestWork
from benchhand_core.record import documents
from benchhand_core.record.finding import error
from benchhand_core.storage.atomic import write_atomic
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.lock import ProjectLock
from benchhand_core.storage.record_changes import RecordChangedError, compare_record
from benchhand_core.storage.staging import BuildWriter, StagingError

__all__ = [
    "BUILD_CANCELLED",
    "BUILD_FAILED",
    "REPLY_MISMATCH",
    "SERVER_WORKER_BOUND",
    "STAGING_FAILED",
    "SYNC_WINDOW_SECONDS",
    "WORKERS_UNAVAILABLE",
    "BuildCoordinator",
    "BuildOrder",
    "ChildChain",
    "PartOrder",
    "Pending",
    "Preflight",
    "Waited",
    "WorkerBound",
    "assembling_provider",
    "estimate_seconds",
    "order_refusal",
    "resolved_request",
]

log = logging.getLogger("benchhand.kernel")

SYNC_WINDOW_SECONDS: Final = 30.0
"""Over this estimate the call returns the parent's handle at once (spec 011 FR-011)."""
PART_SECONDS: Final = 5.0
"""The estimate of one part's build in a worker, an estimate (plan.md, Performance Goals)."""
ASSEMBLY_SECONDS: Final = 5.0
"""The estimate of the assembly request, an estimate."""
WAIT_BOUND_SECONDS: Final = 600.0
"""How long a waiting call waits for its parent at most; past it, the call returns the pending handle."""
SERVER_WORKER_BOUND: Final = min(os.cpu_count() or 1, 16)
"""The most kernel workers one server runs at once, across every request of every job: the CPU count, at most 16
(FR-067; ADR-0026)."""
WORKER_WAIT_SECONDS: Final = 600.0
"""How long a request waits for a worker grant, in arrival order, before the build fails."""
STOP_WAIT_SECONDS: Final = 60.0
"""How long a stop waits for a build that is staging to reach its publication check, or that published to end."""
POLL_SECONDS: Final = 0.05
DEFAULT_WORKERS: Final = KernelSettings().build_workers
KERNEL_BUILD = "kernel/build"
PARTS_TOOL, ASSEMBLE_TOOL = "kernel.build_parts", "kernel.build_assemble"
INTERNAL_TOOLS = files("benchhand_contracts") / "internal_tools"
KERNEL_BUILD_OUTPUT: Final = (
    "https://benchhand.github.io/benchhand/contracts/provider/protocol.schema.json#/$defs/KernelBuildOutput"
)
"""The provider's ``kernel/build`` output contract, which a raw reply must meet before its paths are stripped."""

BUILD_CANCELLED = "kernel.build_cancelled"
BUILD_FAILED = "kernel.build_failed"
REPLY_MISMATCH = "kernel.reply_mismatch"
STAGING_FAILED = "kernel.staging_failed"
WORKERS_UNAVAILABLE = "kernel.workers_unavailable"

_PART_FIELDS: Final = {
    staging.STEP: "step",
    staging.GLB: "glb",
    staging.PART_BUILD: "record",
    staging.MANUFACTURE_STEP: "manufactureStep",
}
_MODEL_FIELDS: Final = {
    staging.PRODUCT_STEP: "productStep",
    staging.SCENE_STEP: "sceneStep",
    staging.PRODUCT_GLB: "productGlb",
    staging.SCENE_GLB: "sceneGlb",
}


# --- what the body gives the coordinator ------------------------------------------------------------------------


@dataclass(frozen=True)
class PartOrder:
    """One part to build: its kernel provider, its ``KernelPartRequest`` without ``outputs``, which the coordinator
    makes under the request root, the project-relative path of its ``model.py``, the sha256 the body read of that
    source, its revision and its part key, None when no key covers the provider's code. The request's ``model``
    names the project's ``model.py``; the coordinator sends the path of its copy in the plan's snapshot, so the
    part is built from the bytes the plan hashed and never from the live tree (FR-020). The staged row's
    ``source_sha256`` is never this one: it is the digest the provider reports of the source it executed, once
    that is the plan's (``_source_mismatch``)."""

    pn: str
    provider: str
    request: Mapping[str, JsonValue]
    path: str
    source_sha256: str
    rev: str
    part_key: str | None = None


@dataclass(frozen=True)
class BuildOrder:
    """What one build does: the call's parts in request order, the parts to build, the parts a stored build stands
    in for, the trees of each exported model, the provider that assembles, the sha256 of each record file read, and
    ``kernel.build_workers``."""

    requested: tuple[str, ...]
    parts: tuple[PartOrder, ...] = ()
    reused: tuple[BuiltPart, ...] = ()
    trees: tuple[ExportTree, ...] = ()
    assembler: str = "kernel-build123d"
    inputs: Mapping[str, str] = field(default_factory=dict)
    workers: int = DEFAULT_WORKERS

    def by_provider(self) -> dict[str, tuple[PartOrder, ...]]:
        """The parts to build, grouped by provider in provider order, each group in request order."""
        groups: dict[str, list[PartOrder]] = {}
        for part in self.parts:
            groups.setdefault(part.provider, []).append(part)
        return {provider: tuple(groups[provider]) for provider in sorted(groups)}


@dataclass(frozen=True)
class Preflight:
    """The preflight a build runs on: the ``Plan`` that ``build.prepare`` returned for the validated record
    snapshot, whose made parts a call without ``parts`` requests, whose headers name each part's model and kernel,
    and whose ``inputs``, hashed by the same call, the order's ``inputs`` and the build's launch snapshot must
    equal. Its plan's ``snapshot`` is the private copy those checks read: the build claims it, runs every part
    from it and releases it once every worker it started has exited."""

    plan: Plan


def assembling_provider(kernels: Collection[str]) -> str:
    """The provider that assembles a record using ``kernels``: build123d unless the record uses CadQuery alone, a
    fixed function of the set so the same inputs give the same bytes (FR-058)."""
    return "kernel-cadquery" if set(kernels) == {"cadquery"} else "kernel-build123d"


def wanted_workers(preference: int, parts: int) -> int:
    """A request's worker preference: ``kernel.build_workers``, capped by the CPU count and the parts (FR-018)."""
    return max(1, min(preference, parts, os.cpu_count() or 1))


def estimate_seconds(order: BuildOrder) -> float:
    """The build's estimate, from the parts left to build and whether an assembly request is needed, with no kernel
    call: the slowest provider's rounds of parts, the providers in parallel, then the assembly."""
    rounds = [
        math.ceil(len(parts) / wanted_workers(order.workers, len(parts)))
        for parts in order.by_provider().values()
    ]
    return max(rounds, default=0) * PART_SECONDS + (ASSEMBLY_SECONDS if order.trees else 0.0)


# --- the rule for an order, checked before any dispatch -----------------------------------------------------------


def _named(pn: str) -> str:
    """A part number as a diagnostic names it, cut short so an odd one keeps the report small."""
    return str(pn)[:64]


def _selection_refusal(
    arguments: Mapping[str, JsonValue], order: BuildOrder, preflight: Preflight
) -> str | None:
    """Why the order's requested parts aren't the call's resolved request (``resolved_request``): none, a part
    twice, a preflight of another snapshot than the order's, a part the record doesn't make, or other parts than the
    request, in its order."""
    requested = order.requested
    if not requested:
        return "the build's order requests no part"
    if len(set(requested)) != len(requested):
        return "the build's order requests a part twice"
    if dict(preflight.plan.inputs) != dict(order.inputs):
        return "the build's order was made of another snapshot of the record than its preflight"
    wanted = resolved_request(arguments, preflight)
    made = {part.pn for part in preflight.plan.parts}
    unmade = next((pn for pn in wanted or () if pn not in made), None)
    if unmade is not None:
        return f"the call requests {_named(unmade)}, which isn't a made part of the record's preflight"
    if wanted != requested:
        return "the build's order doesn't request the parts the call selects, in the call's order"
    return None


def resolved_request(arguments: Mapping[str, JsonValue], preflight: Preflight) -> tuple[str, ...] | None:
    """The parts the ``model.build`` call ``arguments`` requests, in its order: its ``parts``, or, when it names
    none, every made part of the preflight's ``Plan``, in the record's part order. None when ``parts`` isn't a
    list."""
    explicit = arguments.get("parts")
    if explicit is None:
        return tuple(part.pn for part in preflight.plan.parts)
    return tuple(str(pn) for pn in explicit) if isinstance(explicit, list) else None


def _partition_refusal(order: BuildOrder) -> str | None:
    """Why the parts to build and the reused parts don't split the requested parts exactly: each requested part
    in exactly one ``PartOrder`` or one reuse, nothing else, and each ``PartOrder`` asking for its own part."""
    placed = Counter([part.pn for part in order.parts] + [part.pn for part in order.reused])
    twice = next((pn for pn, count in placed.items() if count > 1), None)
    if twice is not None:
        return f"the build's order builds or reuses {_named(twice)} more than once"
    missing = next((pn for pn in order.requested if pn not in placed), None)
    if missing is not None:
        return f"the build's order neither builds nor reuses {_named(missing)}, which it requests"
    if len(placed) != len(order.requested):
        return "the build's order builds or reuses a part it doesn't request"
    asked = next((part.pn for part in order.parts if part.request.get("pn") != part.pn), None)
    if asked is not None:
        return f"the build's order sends a request for another part under {_named(asked)}"
    return None


def _header_refusal(order: BuildOrder, preflight: Preflight, root: Path) -> str | None:
    """Why a part to build doesn't build what its preflight header names: its ``model.py`` is the header's path,
    sent as that path under the project ``root``, and its kernel and provider are the header's (FR-008)."""
    headers = {each.pn: each for each in preflight.plan.parts}
    for part in order.parts:
        made = headers.get(part.pn)
        if made is None:
            return f"the build's order builds {_named(part.pn)}, which isn't a made part of the record's preflight"
        kernel = made.header.kernel.value
        if part.path != made.path or part.request.get("model") != str(root / made.path):
            return (
                f"the build's order builds {_named(part.pn)} from another model than its header's {made.path}"
            )
        if part.request.get("kernel") != kernel or part.provider != f"kernel-{kernel}":
            return (
                f"the build's order builds {_named(part.pn)} with another kernel than its header's {kernel}"
            )
    return None


def _reuse_refusal(part: BuiltPart, kernel: JsonValue, made: PartHeader | None, plan: Plan) -> str | None:
    """Why the stored build ``part`` doesn't earn reuse: it isn't a made part of the plan, its ``source_sha256`` isn't
    the sha256 the plan holds for the part's ``model.py`` (a row of another model, FR-020), its record isn't one of
    this part, names another kernel than its header's or the call's, has no part key equal to the current one
    (an absent key never matches, FR-059), or was built from another full input map than the plan's: a model can
    read any file of the snapshot, and no part's dependencies are tracked yet, so the key alone isn't enough
    (``keys.inputs_digest``, FR-020)."""
    if made is None:
        return (
            f"the build's order reuses {_named(part.pn)}, which isn't a made part of the record's preflight"
        )
    wanted = plan.inputs.get(made.path.removeprefix(f"{documents.DESIGN}/"))
    if wanted is None or part.source_sha256 != wanted:
        return (
            f"the stored build of {_named(part.pn)} was built from the model source "
            f"{str(part.source_sha256)[:64]}, and its plan's is {wanted or 'nothing'}, so it isn't reused"
        )
    artifact = part.artifacts.get(staging.PART_BUILD)
    try:
        record = PartBuildRecord.model_validate_json(artifact.data) if artifact is not None else None
    except ValidationError:
        record = None
    if record is None or record.pn != part.pn:
        return f"the stored build of {_named(part.pn)} has no record of that part, so it isn't reused"
    built, header_kernel = record.kernel.name.value, made.header.kernel.value
    if built != header_kernel or (kernel is not None and built != kernel):
        named = header_kernel if built != header_kernel else kernel
        return f"the stored build of {_named(part.pn)} was built with {built}, not {named}"
    if not keys.matches(record.part_key, part.part_key):
        return f"the stored build of {_named(part.pn)} has no part key equal to the current one, so it isn't reused"
    if not keys.matches(record.inputs_digest, keys.inputs_digest(plan.inputs)):
        return (
            f"the stored build of {_named(part.pn)} was built from another input map of the record than its "
            "plan's, so it isn't reused"
        )
    return None


def _kernel_refusal(
    arguments: Mapping[str, JsonValue], order: BuildOrder, preflight: Preflight
) -> str | None:
    """Why a part to build or a reused part doesn't answer the call's kernel, its header's or the part's current
    key."""
    kernel = arguments.get("kernel")
    if kernel is not None and any(part.request.get("kernel") != kernel for part in order.parts):
        return f"the build's order builds a part with a kernel other than {kernel}, which the call names"
    made = {each.pn: each for each in preflight.plan.parts}
    reasons = (_reuse_refusal(part, kernel, made.get(part.pn), preflight.plan) for part in order.reused)
    return next((why for why in reasons if why), None)


def _snapshot_refusal(preflight: Preflight) -> str | None:
    """Why the preflight gives no snapshot to build from: it holds none, or the one it holds is released or its
    inputs aren't the plan's. A build reads nothing of the live tree in its place."""
    held = preflight.plan.snapshot
    if held is None or held.released:
        return "the build's preflight holds no private snapshot of the record, so nothing is built from it"
    if dict(held.inputs) != dict(preflight.plan.inputs):
        return "the build's preflight holds a snapshot of another state of the record than its plan"
    return None


def order_refusal(
    arguments: Mapping[str, JsonValue], order: BuildOrder, preflight: Preflight, root: Path
) -> str | None:
    """Why the ``model.build`` call ``arguments`` can't run ``order`` in the project at ``root``, or None: the one
    rule an order passes before any child starts (FR-004, FR-064). The preflight holds the snapshot of its plan;
    the order's inputs are the preflight's; the
    requested parts are the call's resolved request (its ``parts``, each a made part of the preflight, else every
    made part of it), non-empty and each once; the parts to build and the reused parts split them exactly; a part
    to build sends its header's model to its header's kernel; a reused part was built from the model source the
    plan hashed, and its record names its header's kernel and the call's, and carries the current part key and the digest of the plan's full input map. An order that fails it is refused, never re-planned: that is the
    body's (T024)."""
    return (
        _snapshot_refusal(preflight)
        or _selection_refusal(arguments, order, preflight)
        or _partition_refusal(order)
        or _header_refusal(order, preflight, root)
        or _kernel_refusal(arguments, order, preflight)
    )


@dataclass(frozen=True)
class ChildChain:
    """The coordinator's own chain: the flags the run defines and turns on, and its slots."""

    defined_flags: Collection[str]
    enabled_flags: Collection[str]
    slots: ChainSlots | None = None


@dataclass(frozen=True)
class Waited:
    """A build the call waited for: the parent's handle and its finalised result, as ``jobs.result`` serves it."""

    handle: JobHandle
    result: bytes


@dataclass(frozen=True)
class Pending:
    """A build the call didn't wait for, or waited for past its bound: the parent's handle."""

    handle: JobHandle


# --- the server's worker bound -----------------------------------------------------------------------------------


class WorkerBound:
    """The server-wide bound on kernel workers (FR-067). ``grant`` gives a request at least one worker and at most
    the ones it wants, in arrival order, and waits while none is free."""

    def __init__(self, bound: int = SERVER_WORKER_BOUND) -> None:
        if bound < 1:
            raise ValueError("the worker bound must be at least 1")
        self._free = bound
        self._queue: deque[object] = deque()
        self._changed = threading.Condition()

    def grant(self, wanted: int, stopped: Any, timeout: float) -> int | None:
        """The workers granted, or None when ``stopped()`` turned true or ``timeout`` seconds passed first."""
        ticket = object()
        deadline = time.monotonic() + timeout
        with self._changed:
            self._queue.append(ticket)
            try:
                while not (self._queue[0] is ticket and self._free > 0):
                    remaining = deadline - time.monotonic()
                    if stopped() or remaining <= 0:
                        return None
                    self._changed.wait(min(remaining, POLL_SECONDS))
                granted = min(wanted, self._free)
                self._free -= granted
                return granted
            finally:
                self._queue.remove(ticket)
                self._changed.notify_all()

    def release(self, count: int) -> None:
        with self._changed:
            self._free += count
            self._changed.notify_all()


class _Grant:
    """Workers one request holds, given back once: when its request ends, or when its build does."""

    def __init__(self, bound: WorkerBound, count: int) -> None:
        self.count = count
        self._bound = bound
        self._lock = threading.Lock()
        self._held = True

    def release(self) -> None:
        with self._lock:
            held, self._held = self._held, False
        if held:
            self._bound.release(self.count)


# --- a child's work ----------------------------------------------------------------------------------------------


@dataclass
class ChildOutcome:
    """What a child's reply came to, kept in memory for the coordinator: the ``BuildJobResult`` document, the
    verified artifacts by owner and role, and the findings of a child that failed."""

    document: dict[str, Any] | None = None
    matched: dict[str, dict[str, VerifiedArtifact]] = field(default_factory=dict)
    findings: tuple[Finding, ...] = ()


def _dumped(findings: Collection[Finding]) -> list[dict[str, Any]]:
    return [finding.model_dump(mode="json", exclude_none=True) for finding in findings]


def _without_paths(output: Any) -> Any:
    """A provider's ``kernel/build`` output without any path: no part's ``record``, no model's ``files``."""
    if not isinstance(output, dict):
        return output
    projected = dict(output)
    if isinstance(output.get("parts"), list):
        projected["parts"] = [
            {k: v for k, v in part.items() if k != "record"} if isinstance(part, dict) else part
            for part in output["parts"]
        ]
    if isinstance(output.get("models"), list):
        projected["models"] = [
            {"model": model.get("model")} if isinstance(model, dict) else model for model in output["models"]
        ]
    return projected


def _failed_parts(output: Any) -> set[str]:
    """The part numbers a ``parts`` output says failed: a failed part writes no file, so none is expected of it."""
    parts = output.get("parts") if isinstance(output, dict) else None
    if not isinstance(parts, list):
        return set()
    return {str(part.get("pn")) for part in parts if isinstance(part, dict) and part.get("status") == "fail"}


def _reply_mismatch(kind: str, names: tuple[str, ...], output: Any) -> str | None:
    """Why a reply doesn't answer its request, or None when it does or its shape is for ``BuildJobResult`` to
    judge: its stage is the request's and it has one row per requested part or model, in request order. A reply
    that doesn't answer its request earns no build credit (FR-004). The diagnostic names the first row that
    differs and the row counts, never every name, so a large mismatch keeps the failure report small."""
    if not isinstance(output, dict):
        return None
    stage = "parts" if kind == PARTS_KIND else "assemble"
    if output.get("stage") not in ("parts", "assemble"):
        return None
    if output.get("stage") != stage:
        return f"the reply is for the {output.get('stage')} stage, and the request is for the {stage} stage"
    rows = output.get("parts" if stage == "parts" else "models")
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        return None
    answered = tuple(row.get("pn" if stage == "parts" else "model") for row in rows)
    if answered == names:
        return None
    at = next((i for i, pair in enumerate(zip(answered, names, strict=False)) if pair[0] != pair[1]), None)
    at = min(len(answered), len(names)) if at is None else at
    given = answered[at] if at < len(answered) else "nothing"
    wanted = names[at] if at < len(names) else "nothing"
    return (
        f"the reply has {len(answered)} rows for a request of {len(names)}, and its row {at + 1} answers "
        f"{str(given)[:200]} where the request asked for {wanted}"
    )


def _record_reference_mismatch(
    rows: list[dict[str, Any]], matched: Mapping[str, Mapping[str, VerifiedArtifact]]
) -> str | None:
    """Why a passing row's ``record`` isn't its request's ``outputs.record`` relative to ``outDir``, which is the
    name of its verified record artifact, or None."""
    for row in rows:
        if row.get("status") != "pass":
            continue
        wanted = matched.get(row["pn"], {}).get(staging.PART_BUILD)
        if wanted is None or row.get("record") != wanted.name:
            return (
                f"the row of {_named(row['pn'])} names the record {str(row.get('record'))[:200]}, and its "
                f"request's is {wanted.name if wanted is not None else 'nothing'}"
            )
    return None


def _file_reference_mismatch(
    models: list[dict[str, Any]],
    expected: Collection[ExpectedOutput],
    matched: Mapping[str, Mapping[str, VerifiedArtifact]],
) -> str | None:
    """Why a model's file isn't one of its request's destinations, at most once, with the sha256 of the artifact
    verified there, or None."""
    roles: dict[tuple[str, Any], str] = {(each.owner, each.path): each.role for each in expected}
    for model in models:
        name, seen = model["model"], set()
        for ref in model.get("files") or ():
            path = ref.get("path") if isinstance(ref, dict) else None
            role = roles.get((name, path))
            artifact = matched.get(name, {}).get(role) if role is not None else None
            if artifact is None or path in seen or ref.get("sha256") != artifact.sha256:
                return f"the model {_named(name)} names the file {str(path)[:200]}, which its request didn't ask for"
            seen.add(path)
    return None


def _plan_source(order: BuildOrder, pn: str) -> str | None:
    """The sha256 the order's inputs, its preflight's, hold for the ``model.py`` of the part to build ``pn``, or
    None when it builds no such part or its inputs hold no such file."""
    path = _model_path(order, pn)
    if path is None:
        return None
    return order.inputs.get(path.removeprefix(f"{documents.DESIGN}/"))


def _source_mismatch(order: BuildOrder, output: Any) -> str | None:
    """Why a passing row doesn't report, as ``sourceSha256``, the sha256 its plan holds for the part's ``model.py``,
    or None: the digest is of the bytes the provider executed, so a model edited since the preflight, or one the
    provider read elsewhere, earns no build credit (FR-020). A row whose shape is the contract's to judge is
    skipped here."""
    rows = output.get("parts") if isinstance(output, dict) else None
    for row in rows if isinstance(rows, list) else ():
        if not isinstance(row, dict) or row.get("status") != "pass":
            continue
        pn = str(row.get("pn"))
        wanted = _plan_source(order, pn)
        if wanted is None or row.get("sourceSha256") != wanted:
            return (
                f"the row of {_named(pn)} reports the model source {str(row.get('sourceSha256'))[:64]}, and its "
                f"plan's is {wanted or 'nothing'}"
            )
    return None


def _model_path(order: BuildOrder, pn: str) -> str | None:
    """The project-relative ``model.py`` of the part to build ``pn``, or None."""
    return next((each.path for each in order.parts if each.pn == pn), None)


def _located(order: BuildOrder, pn: str, failure: dict[str, Any]) -> dict[str, Any]:
    """A part row's error with the finding's file: a line with no file names the part's ``model.py``, as its
    finding does, since a row's line needs a file (``BuildPartError``); with no model to name, the line goes."""
    if "line" not in failure or failure.get("file"):
        return failure
    path = _model_path(order, pn)
    if path is None:
        return {k: v for k, v in failure.items() if k != "line"}
    return {**failure, "file": path}


def _part_finding(order: BuildOrder, pn: str, failure: Mapping[str, Any]) -> Finding:
    """The finding of the part ``pn`` that failed with ``failure``: its error, file and line (FR-003)."""
    return error(
        failure["code"],
        failure.get("file") or _model_path(order, pn) or ".",
        f"{pn}: {failure['message']}",
        subject=pn,
        line=failure.get("line"),
    )


@dataclass
class _Prepared:
    """A child the build prepared and its chain body starts: its stage, provider, request root, expected outputs,
    the stage's params, the workers it was granted, and its work once launched."""

    build: _Build
    kind: str
    provider: str
    out_dir: str
    expected: tuple[ExpectedOutput, ...]
    params: dict[str, Any]
    grant: _Grant
    units: int
    names: tuple[str, ...]
    work: _ChildWork | None = None
    abandoned: bool = False
    job_id: str | None = None

    @property
    def arguments(self) -> dict[str, Any]:
        return {"parent_job_id": self.build.job_id, "provider": self.provider, "params": self.params}

    def _failed_reply(self, code: str, message: str) -> tuple[bytes | None, bool, ChildOutcome]:
        found = (error(code, self.build.path, message, subject=self.provider),)
        return json.dumps({"findings": _dumped(found)}).encode(), True, ChildOutcome(findings=found)

    def _not_passing(
        self, document: dict[str, Any], matched: dict[str, dict[str, VerifiedArtifact]], coverage: str
    ) -> tuple[bytes | None, bool, ChildOutcome]:
        """A reply whose coverage isn't ``pass`` fails the child. When parts failed, its findings are those parts'
        errors (FR-003), and the reply stays for the parent's rows; otherwise it is a reply mismatch."""
        rows = document["output"].get("parts", []) if self.kind == PARTS_KIND else []
        found = tuple(
            _part_finding(self.build.order, row["pn"], row["error"])
            for row in rows
            if row["status"] == "fail"
        )
        if not found:
            return self._failed_reply(
                REPLY_MISMATCH, f"the reply's coverage is {coverage}, so it builds nothing"
            )
        return json.dumps({"findings": _dumped(found)}).encode(), True, ChildOutcome(document, matched, found)

    def _record_mismatch(self, matched: Mapping[str, Mapping[str, VerifiedArtifact]]) -> str | None:
        """Why a part's record doesn't answer its request, or None: it names another kernel than the request's, or
        measures another number of solids than the request expects (FR-008, FR-025). A record that doesn't read is
        staging's to refuse. A record that doesn't answer its request earns no build credit."""
        for request in self.params.get("parts", []):
            artifact = matched.get(request["pn"], {}).get(staging.PART_BUILD)
            try:
                record = PartBuildRecord.model_validate_json(artifact.data) if artifact is not None else None
            except ValidationError:
                record = None
            if record is None:
                continue
            if record.kernel.name.value != request.get("kernel"):
                return (
                    f"the record of {_named(request['pn'])} was built with {record.kernel.name.value}, and its "
                    f"request asks for {request.get('kernel')}"
                )
            if record.metrics.solids != request.get("expectedSolids"):
                return (
                    f"the record of {_named(request['pn'])} measures {record.metrics.solids} solids, and its "
                    f"request expects {request.get('expectedSolids')}"
                )
        return None

    def _reference_mismatch(
        self, output: Any, matched: Mapping[str, Mapping[str, VerifiedArtifact]]
    ) -> str | None:
        """Why the reply, which ``BuildJobResult`` accepts without its paths, names other files than its request's
        destinations (protocol.tsp, ``KernelPartResult.record`` and the assembled models' ``files``), or None."""
        if not isinstance(output, dict):
            return None
        if self.kind == PARTS_KIND:
            return _record_reference_mismatch(output["parts"], matched)
        return _file_reference_mismatch(output["models"], self.expected, matched)

    def project(self, outcome: HookOutcome | None) -> tuple[bytes | None, bool, ChildOutcome]:
        """The child's output, whether it failed, and what the coordinator keeps."""
        if outcome is None:
            return None, True, ChildOutcome()
        if outcome.failure is not None:
            found = (failure_finding(outcome.failure, self.provider, "kernel", "build"),)
            return json.dumps({"findings": _dumped(found)}).encode(), True, ChildOutcome(findings=found)
        output = (outcome.result or {}).get("output")
        failed = _failed_parts(output)
        expected = [each for each in self.expected if each.owner not in failed]
        try:
            matched = staging.match_outputs(self.out_dir, expected, outcome.artifacts)
        except KernelStagingError as refusal:
            return self._failed_reply(refusal.code, refusal.message)
        mismatch = (
            _reply_mismatch(self.kind, self.names, output)
            or self._record_mismatch(matched)
            or _source_mismatch(self.build.order, output)
        )
        if mismatch is not None:
            return self._failed_reply(REPLY_MISMATCH, mismatch)
        key = "pn" if self.kind == PARTS_KIND else "model"
        if violations(KERNEL_BUILD_OUTPUT, output):
            return (
                None,
                True,
                ChildOutcome(),
            )  # the reply breaks its own contract before its paths are stripped
        artifacts = [
            {key: owner, "role": role, "sha256": artifact.sha256, "bytes": artifact.size}
            for owner, roles in matched.items()
            for role, artifact in roles.items()
        ]
        document = {"provider": self.provider, "output": _without_paths(output), "artifacts": artifacts}
        try:
            BuildJobResult.model_validate(document)
        except ValidationError:
            return None, True, ChildOutcome()  # no output: the chain finalises it chain.job.output_invalid
        unreferenced = self._reference_mismatch(output, matched)
        if unreferenced is not None:  # a reply naming other files than its request's earns no credit
            return self._failed_reply(REPLY_MISMATCH, unreferenced)
        if outcome.coverage != "pass":
            return self._not_passing(document, matched, outcome.coverage)
        return json.dumps(document).encode(), False, ChildOutcome(document, matched)


class _ChildWork:
    """A child's ``JobWork``: spec 010's provider request, whose answer goes to a side file, and the projection of
    that answer written to the job's output once the request is over."""

    def __init__(self, inner: ProviderRequestWork, output: Path, prepared: _Prepared) -> None:
        self._inner = inner
        self._output = output
        self._prepared = prepared
        self._lock = threading.Lock()
        self._failed = False
        self.outcome: ChildOutcome | None = None
        threading.Thread(target=self._give_back, name="build-child-grant", daemon=True).start()

    def _give_back(self) -> None:
        """Give the request's workers back once it is over, whether or not anything reaps the job yet: a build
        that waits for a grant doesn't poll its children."""
        while not self._inner.exited():
            time.sleep(POLL_SECONDS)
        self._prepared.grant.release()

    @property
    def identity(self) -> ProcessIdentity:
        return self._inner.identity

    @property
    def provider_id(self) -> str:
        return self._inner.provider_id

    def _project(self) -> None:
        """Project the request's answer once, never raising: the service asks ``exited`` and ``terminate`` outside
        its own error handling, so a projection or a write that fails is the child's failure, not the reap's."""
        with self._lock:
            if self.outcome is not None:
                return
            try:
                data, failed, outcome = self._prepared.project(self._inner.outcome)
                if data is not None:
                    write_atomic(self._output, data)
            except Exception as failure:  # noqa: BLE001 - the child fails, whatever went wrong
                log.exception(
                    "the result of a child of the build %s couldn't be kept", self._prepared.build.job_id
                )
                message = f"the child's result couldn't be kept: {type(failure).__name__}"
                found = (
                    error(BUILD_FAILED, self._prepared.build.path, message, subject=self._prepared.provider),
                )
                failed, outcome = True, ChildOutcome(findings=found)
            self._failed = failed
            self.outcome = outcome

    def exited(self) -> bool:
        if not self._inner.exited():
            return False
        self._project()
        return True

    def over(self) -> bool:
        """Whether the provider request is over, so none of its workers reads the build's snapshot any more."""
        return self._inner.exited()

    def settled(self) -> bool:
        return self._inner.settled()

    def terminate(self, grace_seconds: float) -> int:
        status = self._inner.terminate(grace_seconds)
        self._project()
        return 1 if self._failed else status


# --- the parent build ---------------------------------------------------------------------------------------------


class _Stopped(Exception):
    """The service accepted a stop of the build: it won't publish."""


class _Phase(Enum):
    children = "children"
    staging = "staging"


@dataclass
class _Child:
    job_id: str
    prepared: _Prepared
    ended: bool = False
    cancelled: bool = False
    fraction: float = 0.0


@dataclass(frozen=True)
class _Admission:
    """What the start found of an order: why it is refused, or None; the parts the call requests, or None when its
    ``parts`` isn't a list; and the snapshot the build claimed, which it runs from and releases."""

    refusal: str | None = None
    requested: tuple[str, ...] | None = None
    snapshot: Snapshot | None = None


class _Build:
    """The parent build's work and the thread that runs it."""

    def __init__(
        self, coordinator: BuildCoordinator, order: BuildOrder, context: CallContext, admission: _Admission
    ) -> None:
        self._coordinator = coordinator
        self._snapshot = admission.snapshot
        self._service = coordinator.service
        self._order = order
        self._refusal = refusal = admission.refusal
        requested = admission.requested
        self._required = requested if requested is not None else order.requested
        self._rows = self._required if refusal is not None else order.requested
        self._context = context
        self._state = threading.RLock()
        self._done = threading.Event()
        self._stopping = False
        self._published = False
        self._phase = _Phase.children
        self._children: list[_Child] = []
        self._built: dict[str, BuiltPart] = {}
        self._failed: dict[str, dict[str, Any]] = {}
        self._models: list[BuiltModel] = []
        self._assembled = False
        self._written = False
        self._status = 1
        self._progress = -1.0
        self._grants: list[_Grant] = []
        self.job_id = ""
        self.path = ""
        self.launched = False
        pid = os.getpid()
        self._identity = ProcessIdentity(pid=pid, identity=process_identity(pid) or "")

    def launch(self, launch: WorkLaunch) -> _Build:
        """Make the staging folder and the scratch folder, then start the build's thread."""
        self.job_id = launch.job_id
        self.path = f".benchhand/staging/{launch.job_id}"
        self._output = launch.output
        self._writer = BuildWriter.start(self._coordinator.layout, launch.job_id)
        try:
            self._scratch = self._coordinator.scratch / launch.job_id
            self._scratch.mkdir(mode=0o700, parents=True)
            threading.Thread(target=self._run, name=f"build-{launch.job_id}", daemon=True).start()
        except BaseException:
            staging.discard(self._writer)
            self._release()
            raise
        self.launched = True
        return self

    # JobWork

    @property
    def order(self) -> BuildOrder:
        return self._order

    @property
    def identity(self) -> ProcessIdentity:
        return self._identity

    @property
    def provider_id(self) -> None:
        return None

    def exited(self) -> bool:
        return self._done.is_set()

    def settled(self) -> bool:
        """Whether the build's outcome is decided. The service asks just before it stops the work, so a False
        answer accepts the stop: from then on the build won't publish (FR-071)."""
        with self._state:
            if self._published or self._done.is_set():
                return True
            self._stopping = True
            return False

    def terminate(self, grace_seconds: float) -> int:
        """Stop the build unless it published: cancel each active child, remove the staging folder, and write the
        cancelled output. A build that published, or is staging, is waited for. Returns 0 for a build that
        published and 1 otherwise."""
        del grace_seconds
        with self._state:
            if self._done.is_set():
                return self._status
            published = self._published
            self._stopping = self._stopping or not published
            active = [child for child in self._children if not child.ended]
            phase = self._phase
        if published or phase is _Phase.staging:
            if not self._done.wait(STOP_WAIT_SECONDS):
                raise WaitTimedOut("the build did not reach its publication check")
            if self._published:
                return self._status
        for child in active:
            self._cancel(child)
        staging.discard(self._writer)
        cancelled = error(
            BUILD_CANCELLED, self.path, f"the build {self.job_id} was cancelled, so nothing is staged"
        )
        self._write(self._failure_report([cancelled]), 1)
        return 1

    # the thread

    def _run(self) -> None:
        try:
            if self._running() and self._admitted() and self._parts() and self._assemble():
                self._report_progress()  # before publication: a cancel then holds the service's lock
                self._stage()
        except _Stopped:
            pass
        except Exception:  # noqa: BLE001 - the build fails, whatever went wrong
            log.exception("the build %s failed", self.job_id)
            self._fail([error(BUILD_FAILED, self.path, f"the build {self.job_id} failed in the host")])
        finally:
            for grant in self._grants:
                grant.release()
            self._settle_children()
            self._release()
            shutil.rmtree(self._scratch, ignore_errors=True)
            self._done.set()

    def _settle_children(self) -> None:
        """Wait, at most ``STOP_WAIT_SECONDS`` in all, until the request of every child the build started is over,
        so the snapshot stays until no worker reads it. A worker that outlives the wait reads a released copy and
        fails: nothing is read from the live tree in its place."""
        deadline = time.monotonic() + STOP_WAIT_SECONDS
        with self._state:
            works = [child.prepared.work for child in self._children]
        for work in works:
            while work is not None and not work.over() and time.monotonic() < deadline:
                time.sleep(POLL_SECONDS)

    def _release(self) -> None:
        if self._snapshot is not None:
            self._snapshot.release()

    def snapshot_root(self) -> Path:
        """The folder that holds the build's private copy of ``design/``, which every part is built from."""
        assert self._snapshot is not None  # order_refusal refused a preflight without one
        return self._snapshot.root

    def _running(self) -> bool:
        """Wait until the service has written the parent ``running``, which a child's start checks (FR-061)."""
        while True:
            self._check_stop()
            status = self._service.status(self.job_id).status
            if status is JobStatus.running:
                return True
            if status is not JobStatus.queued:
                return False
            time.sleep(POLL_SECONDS / 5)

    def _admitted(self) -> bool:
        """Whether the order passed ``order_refusal`` at the start and the record is still the snapshot its
        preflight read: the writer's launch snapshot must equal the order's inputs, which are the preflight's. An
        order that didn't, or a record edited since its preflight, fails the build before any child starts."""
        if self._refusal is not None:
            self._fail([error(BUILD_FAILED, self.path, self._refusal)])
            return False
        if self._snapshot is None or self._snapshot.released:
            message = "the build's snapshot of the record is gone, so nothing is built from it"
            self._fail([error(BUILD_FAILED, self.path, message)])
            return False
        changes = compare_record(self._order.inputs, self._writer.record)
        if changes:
            self._fail([RecordChangedError(changes).finding()])
            return False
        return True

    def _check_stop(self) -> None:
        with self._state:
            if self._stopping:
                raise _Stopped

    def _grant(self, wanted: int) -> _Grant | None:
        granted = self._coordinator.workers.grant(wanted, lambda: self._stopping, WORKER_WAIT_SECONDS)
        if granted is None:
            self._check_stop()
            message = f"no kernel worker was free within {WORKER_WAIT_SECONDS:.0f} s"
            self._fail([error(WORKERS_UNAVAILABLE, self.path, message)])
            return None
        grant = _Grant(self._coordinator.workers, granted)
        self._grants.append(grant)
        return grant

    def _parts(self) -> bool:
        for provider, parts in self._order.by_provider().items():
            self._check_stop()
            grant = self._grant(wanted_workers(self._order.workers, len(parts)))
            if grant is None or not self._start(self._parts_request(provider, parts, grant)):
                return False
        return self._await()

    def _parts_request(self, provider: str, parts: tuple[PartOrder, ...], grant: _Grant) -> _Prepared:
        out_dir = staging.new_request_root(self._scratch)
        expected: list[ExpectedOutput] = []
        requests = []
        held = self.snapshot_root()
        for part in parts:
            outputs = staging.part_outputs(out_dir, part.pn, manufacture="manufacture" in part.request)
            expected.extend(outputs)
            copied = str(held / part.path)  # the plan's copy of the header's model.py, never the live file
            fields = {_PART_FIELDS[each.role]: each.path for each in outputs}
            requests.append({**part.request, "model": copied, "outputs": fields})
        staging.prepare_destinations(out_dir, expected)
        params = {"stage": "parts", "parts": requests, "workers": grant.count}
        names = tuple(part.pn for part in parts)
        return _Prepared(
            self, PARTS_KIND, provider, out_dir, tuple(expected), params, grant, len(parts), names
        )

    def _assemble(self) -> bool:
        if not self._order.trees:
            return True
        self._check_stop()
        grant = self._grant(1)
        if grant is None:
            return False
        try:
            prepared = self._assembly_request(grant)
        except KernelStagingError as refusal:
            grant.release()
            self._fail([error(refusal.code, self.path, refusal.message)])
            return False
        return self._start(prepared) and self._await()

    def _geometry(self, pn: str, reused: Collection[str]) -> dict[str, Any]:
        """The verified geometry of ``pn``, written to the scratch folder: a part a leaf names that is neither built
        nor reused is refused."""
        part = self._built.get(pn) or next((each for each in self._order.reused if each.pn == pn), None)
        if part is None:
            raise KernelStagingError(
                KERNEL_TREE_REFUSED, f"a tree's leaf names {pn}, which has no built or stored geometry"
            )
        folder = self._scratch / "geometry"
        folder.mkdir(mode=0o700, exist_ok=True)
        entry: dict[str, Any] = {"pn": pn, "source": "reused" if pn in reused else "built"}
        for role in (staging.STEP, staging.GLB):
            artifact = part.artifacts[role]
            path = folder / f"{pn}.{role}"
            write_atomic(path, artifact.data)
            entry[role] = {"path": str(path), "sha256": artifact.sha256}
        return entry

    def _assembly_request(self, grant: _Grant) -> _Prepared:
        out_dir = staging.new_request_root(self._scratch)
        trees = [tree.model_dump(mode="json", by_alias=True, exclude_none=True) for tree in self._order.trees]
        reused = {part.pn for part in self._order.reused}
        geometry = [self._geometry(pn, reused) for pn in sorted(_leaf_parts(trees))]
        expected: list[ExpectedOutput] = []
        outputs = []
        for tree in trees:
            files_of = staging.model_outputs(out_dir, tree["model"])
            expected.extend(files_of)
            outputs.append(
                {"model": tree["model"], **{_MODEL_FIELDS[each.role]: each.path for each in files_of}}
            )
        staging.prepare_destinations(out_dir, expected)
        params = {"stage": "assemble", "trees": trees, "geometry": geometry, "outputs": outputs}
        names = tuple(tree["model"] for tree in trees)
        return _Prepared(
            self, ASSEMBLE_KIND, self._order.assembler, out_dir, tuple(expected), params, grant, 1, names
        )

    def _start(self, prepared: _Prepared) -> bool:
        """Start the child ``prepared`` through the coordinator's chain. A refused start fails the build at once
        with the refusal first (FR-062)."""
        envelope = self._coordinator.call_child(prepared, self._context)
        if envelope.status is not EnvelopeStatus.pending or envelope.job is None:
            late = self._abandon(prepared)
            listed = [
                Finding.model_validate(each.model_dump(mode="json", exclude_none=True))
                for each in envelope.findings
            ]
            refusal = listed or [error(BUILD_FAILED, self.path, "a child job didn't start")]
            self._fail(refusal)
            if late is not None and not late.cancelled:
                self._cancel(late)
            prepared.grant.release()
            return False
        child = _Child(envelope.job.job_id, prepared)
        with self._state:
            self._children.append(child)
            stopping = self._stopping
        if stopping:
            self._cancel(child)
            raise _Stopped
        return True

    def admit(self, prepared: _Prepared, job_id: str) -> bool:
        """Whether the child ``prepared`` may still send its request, asked by its launcher just before it does: not
        once its start was abandoned, nor once the build is stopping or has ended. A start the service confirms only
        after its answer said it didn't start is launched late, and then this refuses it. An admitted child is
        known by its job id, so a start abandoned after its launch is cancelled (``_abandon``)."""
        with self._state:
            if prepared.abandoned or self._stopping or self._written or self._done.is_set():
                return False
            prepared.job_id = job_id
            return True

    def _abandon(self, prepared: _Prepared) -> _Child | None:
        """Abandon the start of ``prepared``, whose answer said it didn't start: its launcher refuses from now on.
        Returns the child when it was launched all the same, now tracked so that the build cancels it."""
        with self._state:
            prepared.abandoned = True
            if prepared.job_id is None:
                return None
            child = _Child(prepared.job_id, prepared)
            self._children.append(child)
            return child

    def _await(self) -> bool:
        """Wait for every child to end, with the parent's progress; False once one failed."""
        while True:
            self._check_stop()
            active = [child for child in self._children if not child.ended]
            if not active:
                return True
            for child in active:
                if not self._poll(child):
                    return False
            self._report_progress()
            time.sleep(POLL_SECONDS)

    def _poll(self, child: _Child) -> bool:
        handle = self._service.status(child.job_id)
        child.fraction = handle.progress.fraction or 0.0
        if handle.status not in FINISHED_STATUSES and handle.status is not JobStatus.interrupted:
            return True
        child.ended = True
        child.prepared.grant.release()
        return self._ended(child, handle.status)

    def _envelope_findings(self, child: _Child) -> tuple[bool, list[Finding]]:
        """Whether the child's finalised result, as ``jobs.result`` serves it, is ``ok``, and its findings."""
        try:
            envelope = self._service.kept_result(child.job_id).result
        except JobError:
            return False, []
        if not isinstance(envelope, dict):
            return False, []
        listed = envelope.get("findings")
        found = [Finding.model_validate(each) for each in listed] if isinstance(listed, list) else []
        return envelope.get("status") == EnvelopeStatus.ok.value, found

    def _ended(self, child: _Child, status: JobStatus) -> bool:
        work = child.prepared.work
        outcome = work.outcome if work is not None else None
        findings: list[Finding] = list(outcome.findings) if outcome is not None else []
        if status is JobStatus.succeeded:
            ok, findings = self._envelope_findings(child)
            if ok and outcome is not None and outcome.document is not None:
                self._take(child, outcome)
                return self._parts_passed(child)
        elif status is JobStatus.failed and outcome is not None and outcome.document is not None:
            self._take(child, outcome)  # its parts failed: each row keeps its part's own error (FR-003)
            if not self._parts_passed(child):
                return False
        if not findings:
            findings = self._envelope_findings(child)[1] or [
                error(BUILD_FAILED, self.path, f"the child job {child.job_id} ended {status.value}")
            ]
        self._mark_failed(child, status, findings[0])
        self._fail(findings)
        return False

    def _mark_failed(self, child: _Child, status: JobStatus, first: Finding) -> None:
        """Mark the parts of ``child``, which ended without credit, failed with ``first``, or cancelled."""
        with self._state:
            if status is JobStatus.cancelled:
                child.cancelled = True  # its parts are cancelled, and the finding says why the build failed
            for pn in (
                child.prepared.names if child.prepared.kind == PARTS_KIND and not child.cancelled else ()
            ):
                self._failed[pn] = {"code": first.code, "message": first.message[:4000]}

    def _take(self, child: _Child, outcome: ChildOutcome) -> None:
        assert outcome.document is not None
        output = outcome.document["output"]
        with self._state:
            if child.prepared.kind == ASSEMBLE_KIND:
                self._models = [BuiltModel(model, roles) for model, roles in outcome.matched.items()]
                self._assembled = True
                return
            orders = {part.pn: part for part in self._order.parts}
            for row in output["parts"]:
                pn = row["pn"]
                if row["status"] == "fail":
                    self._failed[pn] = row["error"]
                    continue
                part = orders[pn]
                artifacts = outcome.matched.get(pn, {})
                source = row["sourceSha256"]  # the plan's digest of the model.py executed (_source_mismatch)
                self._built[pn] = BuiltPart(pn, source, artifacts, part.part_key, part.rev)

    def _parts_passed(self, child: _Child) -> bool:
        failed = [pn for pn in self._order.requested if pn in child.prepared.names and pn in self._failed]
        if not failed:
            return True
        self._fail([_part_finding(self._order, pn, self._failed[pn]) for pn in failed])
        return False

    def _cancel(self, child: _Child) -> None:
        child.cancelled = True
        with suppress(Exception):
            self._service.cancel(child.job_id)

    def _fail(self, findings: list[Finding]) -> None:
        """End the build failed: cancel each active child, remove the staging folder, and write the failure report
        with ``findings`` first. A stopped build is the stop's to end."""
        with self._state:
            if self._stopping or self._published:
                return
            active = [child for child in self._children if not child.ended]
        for child in active:
            self._cancel(child)
        staging.discard(self._writer)
        self._write(self._failure_report(findings), 1)

    def _row(self, pn: str, reused: Collection[str], cancelled: Collection[str]) -> dict[str, Any]:
        if pn in reused:
            return {"pn": pn, "state": "reused"}
        if pn in self._built:
            return {"pn": pn, "state": "built"}
        if pn in self._failed:
            failure = {k: v for k, v in self._failed[pn].items() if k in ("code", "message", "file", "line")}
            return {"pn": pn, "state": "failed", "error": _located(self._order, pn, failure)}
        return {"pn": pn, "state": "cancelled" if pn in cancelled else "not_run"}

    def _payload(self) -> dict[str, Any]:
        with self._state:
            reused = {part.pn for part in self._order.reused} if self._refusal is None else set()
            cancelled = {pn for child in self._children if child.cancelled for pn in child.prepared.names}
            rows = [self._row(pn, reused, cancelled) for pn in self._rows]
            assembly = "built" if self._assembled else "not_run"
        return {"job_id": self.job_id, "parts": rows, "assembly": assembly}

    def _failure_report(self, findings: list[Finding]) -> bytes:
        return json.dumps({"findings": _dumped(findings), "payload": self._payload()}).encode()

    def _write(self, data: bytes, status: int) -> None:
        """Write the build's output once, whichever end comes first."""
        with self._state:
            if self._written:
                return
            write_atomic(self._output, data)
            self._written = True
            self._status = status

    def _report_progress(self) -> None:
        units = len(self._order.requested) + (1 if self._order.trees else 0)
        done = len(self._order.reused) + sum(
            child.prepared.units * (1.0 if child.ended else child.fraction) for child in self._children
        )
        fraction = min(1.0, done / max(units, 1))
        if fraction <= self._progress:
            return
        self._progress = fraction
        message = f"{len(self._built) + len(self._order.reused)} of {len(self._order.requested)} parts done"
        with suppress(Exception):
            self._service.report_progress(self.job_id, fraction=fraction, message=message)

    @contextmanager
    def _publication(self) -> Iterator[ProjectLock]:
        """The publication point: the project lock, and under it the check for an accepted stop (FR-071)."""
        with ProjectLock.hold(self._coordinator.layout.root) as lock, self._state:
            if self._stopping:
                raise _Stopped
            yield lock
            self._published = True
            self._status = 0  # publication settles success, whatever becomes of the report (FR-071)

    def _unaccounted(self) -> str | None:
        """Why the build can't publish what it holds, or None: the built and the reused parts must be exactly the
        parts the call requests of its preflight, each once, not the parts the order says it requests.
        ``order_refusal`` checked the order at the start; this is the second line."""
        requested = self._required
        held = [part.pn for part in self._order.reused] + list(self._built)
        if sorted(held) == sorted(requested):
            return None
        missing = next((pn for pn in requested if pn not in held), None)
        named = (
            f"{missing} has no built or reused geometry" if missing else "a part is held twice or unrequested"
        )
        return f"{len(held)} parts are built or reused for {len(requested)} requested: {named}"

    def _snapshot_changed(self) -> str | None:
        """Why the build can't publish from its snapshot, or None: hashed again once every child is over, the copy
        its workers read must still hold exactly the plan's inputs, the bytes the staged build credits. The copy is
        read-only, so a write fails; this catches a change that lasted all the same."""
        assert self._snapshot is not None  # _admitted refused a build without one
        changes = self._snapshot.changes(self._order.inputs)
        if changes is None:
            return None
        paths = [*changes.changed, *changes.added, *changes.removed]
        named = ", ".join(f"{documents.DESIGN}/{path}" for path in paths[:5])
        more = f" and {len(paths) - 5} more" if len(paths) > 5 else ""
        return (
            f"the build's private snapshot of the record changed while its workers ran ({named}{more}), so nothing "
            "it built is credited"
        )

    def _stage(self) -> None:
        with self._state:
            if self._stopping:
                raise _Stopped
            unaccounted = self._unaccounted()
        if unaccounted is not None:  # no part is published that the build doesn't hold, nor left out (FR-064)
            self._fail([error(BUILD_FAILED, self.path, unaccounted)])
            return
        changed = self._snapshot_changed()
        if changed is not None:  # a worker changed an input it was built from: what it built has no credit
            self._fail([error(BUILD_FAILED, self.path, changed)])
            return
        with self._state:
            if self._stopping:
                raise _Stopped
            self._phase = _Phase.staging
            built = tuple(self._built[pn] for pn in self._required if pn in self._built)
            contents = staging.BuildContents(
                (*self._order.reused, *built), tuple(self._models), self._order.inputs
            )
        publishing = staging.Publishing(self._writer, self._publication)
        try:
            staging.stage_build(self._coordinator.layout, self.job_id, contents, publishing=publishing)
        except KernelStagingError as refusal:
            self._fail([error(refusal.code, self.path, refusal.message)])
        except StagingError as failure:
            self._fail([Finding.model_validate(failure.finding().model_dump(mode="json", exclude_none=True))])
        except OSError as failure:
            message = f"the staged build couldn't be written: {failure.strerror or type(failure).__name__}"
            self._fail([error(STAGING_FAILED, self.path, message)])
        else:
            try:
                self._write(json.dumps(self._payload()).encode(), 0)
            except OSError:  # the build stands published; its report is unavailable, not a failure
                log.exception("the build %s published, but its report couldn't be written", self.job_id)


def _leaf_parts(trees: list[dict[str, Any]]) -> set[str]:
    """The part numbers the leaves of ``trees`` name, in both the product and the scene trees."""
    found: set[str] = set()
    stack: list[Any] = [tree[side] for tree in trees for side in ("product", "scene")]
    while stack:
        node = stack.pop()
        if "pn" in node:
            found.add(node["pn"])
        else:
            stack.extend(node.get("children", []))
    return found


# --- the coordinator ----------------------------------------------------------------------------------------------


def _start_envelope(outcome: StartOutcome) -> Envelope:
    if isinstance(outcome, Refused):
        reason = outcome.finding.message if outcome.status is EnvelopeStatus.refused else None
        parts = ResultParts(
            status=outcome.status,
            findings=[outcome.finding],
            next_actions=outcome.next_actions,
            reason=reason,
        )
        return build(parts)
    return build(ResultParts(status=EnvelopeStatus.pending, job=outcome.handle))


class BuildCoordinator:
    """The server's build coordinator: one per job service, over the kernel providers by name, with a scratch
    folder outside the project for request roots, the server-wide worker bound and its own chain."""

    def __init__(
        self,
        service: JobService,
        providers: Mapping[str, ManagedProvider],
        scratch: Path,
        chain: ChildChain,
        workers: WorkerBound | None = None,
    ) -> None:
        self.service = service
        self.layout = ProjectLayout(service.project_root)
        self.scratch = scratch
        self.workers = workers or WorkerBound()
        self._providers = dict(providers)
        self._lock = threading.Lock()
        self._prepared: dict[tuple[str, str, str], _Prepared] = {}
        bodies = {PARTS_TOOL: self._body(PARTS_KIND), ASSEMBLE_TOOL: self._body(ASSEMBLE_KIND)}
        registry = ToolRegistry.load(
            bodies,
            defined_flags=chain.defined_flags,
            enabled_flags=chain.enabled_flags,
            folder=INTERNAL_TOOLS,
        )
        self._chain = registry.chain(chain.slots)

    def start(
        self,
        arguments: Mapping[str, JsonValue],
        order: BuildOrder,
        context: CallContext,
        finaliser: ResultFinaliser,
        *,
        preflight: Preflight,
    ) -> Waited | Pending | Refused:
        """Start the parent build of the ``model.build`` call ``arguments``, choosing to wait or not before the
        start (FR-016). ``preflight`` is the ``Plan`` of the validated record snapshot the order was made of, with
        that read's input hashes: the order must request exactly the call's ``parts``, each a made part of the
        plan, or, for a call without ``parts``, every made part of it. A refused start, such as
        ``jobs.too_many_running``, is returned as it is. An order that fails ``order_refusal`` starts a parent that
        fails before any child starts, with a row for each part the call requests, and the call waits for it."""
        refusal = order_refusal(arguments, order, preflight, self.layout.root)
        snapshot = preflight.plan.snapshot
        held = snapshot if snapshot is not None and snapshot.claim() else None
        if refusal is None and held is None:
            refusal = "the build's preflight snapshot is another build's, so this build doesn't run from it"
        wait = refusal is not None or estimate_seconds(order) <= SYNC_WINDOW_SECONDS
        requested = resolved_request(arguments, preflight)
        parent = _Build(self, order, context, _Admission(refusal, requested, held))
        try:
            outcome = start_job(self.service, parent_start(arguments, parent.launch, finaliser=finaliser))
        finally:
            if held is not None and not parent.launched:
                held.release()  # no build of this call runs from it: a refused start, or a replay
        if isinstance(outcome, Refused):
            return outcome
        if not wait:
            return Pending(outcome.handle)
        return self._waited(outcome.handle)

    def _waited(self, handle: JobHandle) -> Waited | Pending:
        deadline = time.monotonic() + WAIT_BOUND_SECONDS
        while time.monotonic() < deadline:
            handle = self.service.status(handle.job_id)
            if handle.status in FINISHED_STATUSES:
                try:
                    return Waited(handle, canonical_json(self.service.kept_result(handle.job_id).result))
                except JobError:
                    return Pending(handle)
            if handle.status is JobStatus.interrupted:
                return Pending(handle)
            time.sleep(POLL_SECONDS)
        return Pending(handle)

    def call_child(self, prepared: _Prepared, context: CallContext) -> Envelope:
        """Run the child ``prepared`` through the coordinator's chain, with its private descriptor."""
        key = (prepared.build.job_id, prepared.kind, prepared.provider)
        tool = prepared.kind.replace("/", ".")
        child_context = replace(context, call_id=f"{prepared.build.job_id}-{prepared.kind.split('_')[-1]}")
        with self._lock:
            self._prepared[key] = prepared
        try:
            return self._chain.call(tool, json.dumps(prepared.arguments).encode(), child_context)
        finally:
            with self._lock:
                self._prepared.pop(key, None)

    def _launcher(self, prepared: _Prepared) -> WorkLauncher:
        def launch(launch: WorkLaunch) -> _ChildWork:
            if not prepared.build.admit(prepared, launch.job_id):
                raise LookupError(
                    f"the build {prepared.build.job_id} no longer runs, so its child isn't sent"
                )
            provider = self._providers.get(prepared.provider)
            if provider is None:
                raise LookupError(f"no kernel provider {prepared.provider} is installed")
            params = {
                "projectRoot": str(prepared.build.snapshot_root()),
                "outDir": prepared.out_dir,
                "input": prepared.params,
            }
            inner = ProviderRequestLauncher(self.service, provider, KERNEL_BUILD, params)
            side = Path(f"{prepared.out_dir}.reply.json")
            work = _ChildWork(inner(replace(launch, output=side)), launch.output, prepared)
            prepared.work = work
            return work

        return launch

    def _body(self, kind: str) -> ToolBody:
        """The body of a child's private descriptor: it starts the child its build prepared."""

        def body(call: CallState) -> Envelope:
            arguments = call.arguments or {}
            key = (str(arguments.get("parent_job_id")), kind, str(arguments.get("provider")))
            with self._lock:
                prepared = self._prepared.get(key)
            if prepared is None:
                message = "no running build of this server prepared this child"
                return build(
                    ResultParts(
                        status=EnvelopeStatus.error, findings=[error(BUILD_JOB_MISMATCH, ".", message)]
                    )
                )
            work = WorkSpec(kind=kind, launcher=self._launcher(prepared), provider_id=prepared.provider)
            try:
                start = child_start(
                    self.service,
                    arguments,
                    work,
                    parent_job_id=prepared.build.job_id,
                    finaliser=call.job_finaliser(),
                )
            except JobError as refusal:
                finding = error(
                    getattr(refusal, "code", BUILD_JOB_MISMATCH), prepared.build.path, str(refusal)
                )
                return build(ResultParts(status=EnvelopeStatus.error, findings=[finding]))
            return _start_envelope(start_job(self.service, start))

        return body
