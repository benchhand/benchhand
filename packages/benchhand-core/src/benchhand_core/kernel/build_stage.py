# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""One kernel's ``parts`` stage of a build job: the request to its provider and the check of the reply (design-v8.7
§5 Build; M3.7, bead bhn-ni4ib.8).

:class:`HostPartsKernel` sends the stage to the kernel's provider through spec 010's provider host (``request``, which
:class:`~benchhand_core.kernel.assemble_stage.HostKernel` also sends the ``assemble`` stage through) and gives back
its validated output and the verified artifacts the host copied (:func:`parts_of`). :func:`stage_outcome` then
accounts for each part asked, by the reply alone:

- a part with an integer parameter isn't sent to a kernel provider whose negotiated features lack
  ``integer-parameters``, which would read it as a float: it is failed with ``kernel.provider_outdated``, whose fix
  is to upgrade the provider, and the stage goes out with the stage's other parts, or not at all when none is left
  (``providers.kernel_parameters``); so is a part imported as STEP to a provider whose features lack
  ``step-import``, which would drop its ``modelFormat`` and take its STEP file for a model;
- a part the reply lists more than once, or not at all, is ``kernel.reply_invalid``, whatever its rows say;
- a part whose one row fails is failed with the row's error;
- the parts whose one row passes have their outputs matched to the verified artifacts by
  :func:`~benchhand_core.kernel.staging.match_outputs`, the rule the kernel tools' staging uses: each output the
  request named, the STEP included, has exactly one artifact at exactly its destination under its role, and the
  reply lists no other. A reply that breaks that rule fails every part that passed with
  ``kernel.artifact_unmatched``, since no artifact of it can be told apart;
- a passed part's STEP must hold bytes: the artifact contract allows an empty file, so an empty STEP is
  ``kernel.reply_invalid``.

So a part is built only from a STEP that is the provider's verified output at the destination this job planned for
it; its verified GLB is kept beside it, the geometry of the ``assemble`` stage, and its verified features document,
which the build's receipt lists. Nothing here writes into the job directory."""

from __future__ import annotations

import logging
import os
import shutil
import stat
import threading
from collections import Counter
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Protocol

from benchhand_contracts import Finding, violations
from benchhand_contracts.models.provider.protocol_schema import (
    KernelBuildPartsInput,
    KernelBuildPartsOutput,
    KernelName,
    KernelPartRequest,
    KernelPartResult,
    KernelPartStatus,
)
from benchhand_contracts.schema_ids import contract_id

from benchhand_core.jobs.process import KILL_SECONDS
from benchhand_core.kernel.overlap import halt_flag, halted
from benchhand_core.kernel.stage_times import StageClock
from benchhand_core.kernel.staging import ExpectedOutput, KernelStagingError, match_outputs
from benchhand_core.middleware.step import ToolReport
from benchhand_core.providers import ProviderFailure, ProviderHost, ProviderLease, ProviderUse
from benchhand_core.providers.artifacts import VerifiedArtifact
from benchhand_core.providers.calls import HookOutcome
from benchhand_core.providers.connection_waiters import STDERR_SETTLE_SECONDS
from benchhand_core.providers.deadlines import CANCEL_GRACE_SECONDS
from benchhand_core.providers.diagnostics import displaced
from benchhand_core.providers.environments.key import LaunchedEnvironment
from benchhand_core.providers.findings import failure_finding
from benchhand_core.providers.kernel_parameters import (
    outdated_part_failure,
    outdated_parts,
    step_outdated_failure,
    step_outdated_parts,
)
from benchhand_core.record.finding import error
from benchhand_core.storage.inside import open_folder_below

__all__ = [
    "GLB_ROLE",
    "FEATURES_ROLE",
    "REPLY_INVALID",
    "STEP_ROLE",
    "STOP_ALLOWANCE_S",
    "HostPartsKernel",
    "KernelParts",
    "PartsKernel",
    "StageOutcome",
    "parts_of",
    "provider_of",
    "stage_outcome",
]

log = logging.getLogger("benchhand.kernel")

REPLY_INVALID = "kernel.reply_invalid"
STEP_ROLE = "step"
GLB_ROLE = "glb"
FEATURES_ROLE = "features"
RECORD_ROLE = "part-build"
_PARTS_OUTPUT = contract_id("provider/protocol.schema.json#/$defs/KernelBuildPartsOutput")
_POLL_S = 0.25
STOP_ALLOWANCE_S = _POLL_S + CANCEL_GRACE_SECONDS + KILL_SECONDS + STDERR_SETTLE_SECONDS
"""The longest a stage's request takes to end once its build job is cancelled: one poll of the cancel, the
protocol's cancel grace for a provider that doesn't stop, the bound of its group's kill, and the settle of its
standard error (spec 010, FR-020). A build job's stop waits this long beyond the job service's grace
(``tools.model_build``), and the server's exit deadline allows for it (``benchhand.server.lifecycle``)."""
_ROLES = {
    "step": STEP_ROLE,
    "glb": GLB_ROLE,
    "manufactureStep": "manufacture-step",
    "record": RECORD_ROLE,
    "features": FEATURES_ROLE,
}
"""The role of each output a ``parts`` request names, by its key in the request's ``outputs``: the roles the kernel
provider lists its artifacts under (``benchhand_kernel.build``)."""


@dataclass(frozen=True)
class KernelParts:
    """What one kernel's ``parts`` stage came to: the ``provider`` that answered, the validated ``output``, every
    verified artifact of the reply, the ``finding`` of a call that gave no usable output, and the finding of each
    part ``refused`` before the stage was sent, by its part number, which the request left out."""

    provider: str
    output: KernelBuildPartsOutput | None = None
    artifacts: tuple[VerifiedArtifact, ...] = ()
    finding: Finding | None = None
    refused: Mapping[str, Finding] = field(default_factory=dict)


class PartsKernel(Protocol):
    """The way a build job reaches a kernel provider's ``kernel/build`` hook."""

    def build_parts(self, kernel: KernelName, out_dir: Path, stage: KernelBuildPartsInput) -> KernelParts:
        """One ``kernel/build`` request of ``stage`` on the provider of ``kernel``, writing below ``out_dir``."""
        ...


def provider_of(kernel: KernelName) -> str:
    """The kernel provider that builds on ``kernel``: ``kernel-build123d`` or ``kernel-cadquery``."""
    return f"kernel-{kernel.value}"


class HostPartsKernel:
    """:class:`PartsKernel` over spec 010's provider host: the provider of the stage's kernel, its files opened
    through the job's ``report``, one lease for each request, kept after it until the next request of that provider
    or :meth:`release_kept`, so the build's requests of one provider run on one process rather than each starting
    its own (bead bhn-32rvi), and a wait that ends only with the reply or with
    ``cancelled``, which cancels the request. The job's call records every provider its requests used, each by its
    latest use: the host keeps one set of uses per call, so each request records them all.

    It keeps the launch record a build's ``env/lock.txt`` is made from (:meth:`launched`): each provider a request
    was dispatched to, whatever its reply, with the environment the host launched its process in, as the use of
    that request names it. A request that wasn't dispatched, as a lease that started nothing, adds nothing."""

    def __init__(self, host: ProviderHost, report: ToolReport, cancelled: Callable[[], bool]) -> None:
        self._host = host
        self._report = report
        self._cancelled = cancelled
        self._uses: dict[str, ProviderUse] = {}
        self._launched: dict[str, list[LaunchedEnvironment | None]] = {}
        self._launch_keys: dict[tuple[int, str], str | None] = {}
        self._launches = threading.Lock()
        self._using = threading.Lock()
        self._kept: dict[str, ProviderLease] = {}
        self._released = False
        self.stages: StageClock | None = None
        """Where each request's time, and each provider start's, go (bead bhn-u5t3d); None times nothing."""

    def launched(self) -> Mapping[str, tuple[LaunchedEnvironment | None, ...]]:
        """Each provider a request of this kernel was dispatched to, by name, with each distinct environment the
        host launched a process of it in, in the order first seen; None for a process it built none for."""
        with self._launches:
            return {name: tuple(found) for name, found in self._launched.items()}

    def launch_key(self, name: str) -> str | None:
        """The digest of the environment key the host launched the process of ``name`` in that ran the latest request
        of the calling thread, as the lease's use of it reports it: None before one ran, for one that wasn't
        dispatched, or when the host launched it in no environment it built. Kept by thread, as the process stage
        sends its parts' requests side by side (bead bhn-qtk93)."""
        with self._launches:
            return self._launch_keys.get((threading.get_ident(), name))

    def build_parts(self, kernel: KernelName, out_dir: Path, stage: KernelBuildPartsInput) -> KernelParts:
        name = provider_of(kernel)
        refused: dict[str, Finding] = {}

        def sendable(features: frozenset[str]) -> Mapping[str, Any] | None:
            asked = stage.model_dump(mode="json", by_alias=True, exclude_none=True)
            refused.update(_outdated(name, asked, features))
            return asked if asked["parts"] else None

        outcome = self._send(name, out_dir, sendable)
        if outcome is None:
            return KernelParts(name, refused=refused)
        if isinstance(outcome, ProviderFailure):  # the parts already refused keep their findings
            return replace(_failed(name, outcome), refused=refused)
        return replace(parts_of(name, outcome), refused=refused)

    def request(
        self, name: str, out_dir: Path, stage: Mapping[str, Any], hook: str = "kernel/build"
    ) -> HookOutcome | ProviderFailure:
        """One ``hook`` request, ``kernel/build`` unless named, of the input ``stage``, as JSON, on the provider
        ``name``, writing below ``out_dir``: the hook's outcome, or the failure that kept the request from being sent."""
        outcome = self._send(name, out_dir, lambda _features: stage, hook)
        assert outcome is not None  # a stage given whole is always sent
        return outcome

    def _send(
        self,
        name: str,
        out_dir: Path,
        sendable: Callable[[frozenset[str]], Mapping[str, Any] | None],
        hook: str = "kernel/build",
    ) -> HookOutcome | ProviderFailure | None:
        """:meth:`request` of the stage ``sendable`` gives for the provider's negotiated features, once the lease
        has them; None, with nothing sent, when it gives none. A call the lease completed without dispatching it,
        as for a provider that doesn't declare ``method``, gives its failure, so a caller tells a request that
        wasn't sent from a reply (``PendingCall.dispatched``).

        A request that failed only because the host killed its shared provider for another job's cancel or
        timeout (``displaced``, FR-023) is sent once more, on a fresh process, into its emptied ``out_dir``, unless
        this job was cancelled meanwhile: one job's cancel never fails another's work (bead bhn-y8hlu)."""
        outcome = self._send_once(name, out_dir, sendable, hook)
        failure = outcome.failure if isinstance(outcome, HookOutcome) else outcome
        if failure is None or not displaced(failure) or self._stopped():
            return outcome
        if not _emptied(self._host.project_root, out_dir):
            return outcome
        log.warning(
            "a %s request of %s was displaced by another request's stop; it is sent again", hook, name
        )
        return self._send_once(name, out_dir, sendable, hook)

    def _send_once(
        self,
        name: str,
        out_dir: Path,
        sendable: Callable[[frozenset[str]], Mapping[str, Any] | None],
        hook: str,
    ) -> HookOutcome | ProviderFailure | None:
        with self._launches:
            self._launch_keys.pop((threading.get_ident(), name), None)
        try:
            opened = self._host.open_inputs(self._report, [name])
        except ProviderFailure as failure:
            return failure
        clock = self.stages
        leased = None if clock is None else clock.since_start()
        lease = self._host.lease(name, report=self._report, inputs=opened)
        if lease.failure is not None:
            return lease.failure
        with self._kept_after(name, lease):
            stage = sendable(lease.features)
            if stage is None:  # nothing sent, though the provider may have started cold for it
                self._unsent(lease)
                return None
            params = {
                "projectRoot": str(self._host.project_root),
                "outDir": str(out_dir),
                "input": dict(stage),
            }
            sent = None if clock is None else clock.since_start()
            watch = None if clock is None else _SlotWait(clock)
            halts = halt_flag()  # read on the connection's sender thread too, outside this thread's context
            pending = lease.call(hook, params, watch=watch, stopped=lambda: self._cancelled() or halts())
            outcome = self._wait(pending)
            if not pending.dispatched:
                self._unsent(lease)
        if clock is not None and leased is not None and sent is not None:
            _timed(clock, (name, _asked(hook, stage)), (leased, sent, watch), pending.uses)
        self._used(name, pending.uses, dispatched=pending.dispatched)
        if not pending.dispatched and outcome.failure is not None:
            return outcome.failure
        return outcome

    @contextmanager
    def _kept_after(self, name: str, lease: ProviderLease) -> Iterator[None]:
        """Hold ``lease`` past its request, as the one kept lease of ``name``, once the block ends however it returns;
        release it at once when the block raises."""
        try:
            yield
        except BaseException:
            lease.release()
            raise
        self._keep(name, lease)

    def _keep(self, name: str, lease: ProviderLease) -> None:
        """Keep ``lease`` as the one that holds the process of ``name`` up between this build's requests, and
        release the one it replaces: a process the host replaced meanwhile, as after a displaced request, is then
        let go, and the latest one kept. After :meth:`release_kept` nothing is kept."""
        with self._launches:
            if self._released:
                previous = lease
            else:
                previous, self._kept[name] = self._kept.get(name), lease
        if previous is not None and previous is not lease:
            previous.release()

    def release_kept(self) -> None:
        """Release every lease the build kept (:meth:`_keep`), so each provider this build held up is shut down
        once no other lease holds it, as a provider that isn't resident is (FR-026). Safe to call again."""
        with self._launches:
            self._released = True
            kept, self._kept = list(self._kept.values()), {}
        for lease in kept:
            lease.release()

    def _unsent(self, lease: Any) -> None:
        """Report the leased provider as started cold for the job when its process started for ``lease``, whose
        request wasn't sent: the job's ``warm`` counts it, its provenance doesn't (bead bhn-qbxte)."""
        for use in lease.held_uses():
            if use.started:
                self._report.started_cold(use)

    def _used(self, name: str, uses: Sequence[ProviderUse], *, dispatched: bool) -> None:
        """Record the provider ``uses`` of one request of ``name`` with the host and the job's report; a sent one's
        launch too."""
        with self._using:  # the joint sweep's request ends on a thread of its own (bead bhn-07scr)
            self._uses.update((use.name, use) for use in uses)
            self._host.record_uses(self._report.context.call_id, tuple(self._uses.values()))
            for use in uses:
                self._report.used(use)
        if dispatched:
            self._record_launch(name, uses)

    def _record_launch(self, name: str, uses: Sequence[ProviderUse]) -> None:
        ran = [use.environment_key for use in uses if use.name == name]
        with self._launches:
            self._launch_keys[(threading.get_ident(), name)] = ran[0] if len(ran) == 1 else None
            for use in uses:
                found = self._launched.setdefault(use.name, [])
                if use.environment not in found:
                    found.append(use.environment)

    def _stopped(self) -> bool:
        """Whether the job was cancelled, or a failure beside this request's work halted it (:mod:`overlap`)."""
        return self._cancelled() or halted()

    def _wait(self, pending: Any) -> HookOutcome:
        while True:
            try:
                return pending.result(_POLL_S)
            except TimeoutError:
                if self._stopped():
                    pending.cancel()
                    return pending.result(None)


def _emptied(root: Path, out_dir: Path) -> bool:
    """Whether ``out_dir``, a request's own output folder in the job's directory below the project folder ``root``,
    is now empty: what a displaced request wrote there is removed, a link as a link, so its second send starts where
    its first did. The folder is opened from ``root`` with no link followed, and emptied through that descriptor:
    a link at it or at a folder above it below ``root``, as a move of the job's directory may leave, is refused, so
    nothing it leads to is removed and the request isn't sent again."""
    try:
        parts = out_dir.relative_to(root).parts
    except ValueError:
        try:
            parts = out_dir.relative_to(root.resolve()).parts
        except ValueError:  # not below the project folder: not a folder of this job's to empty
            return False
    if not parts:  # the project folder itself is never a request's to empty
        return False
    try:
        fd = open_folder_below(root, parts)
    except OSError:  # a link, or not a folder, on the way: refused
        return False
    if fd is None:  # never made: nothing to remove
        return True
    try:
        return _empty_at(fd)
    finally:
        os.close(fd)


def _empty_at(fd: int) -> bool:
    """Remove every entry of the open folder ``fd``, a folder's tree with no link followed (``shutil.rmtree`` over
    ``dir_fd``); False when one can't be removed."""
    try:
        for child in os.listdir(fd):
            if stat.S_ISDIR(os.stat(child, dir_fd=fd, follow_symlinks=False).st_mode):
                shutil.rmtree(child, dir_fd=fd)
            else:
                os.unlink(child, dir_fd=fd)
    except OSError:
        return False
    return True


def _asked(hook: str, stage: Mapping[str, Any] | None) -> str:
    """The hook a request ran, with the ``kernel/inspect`` operation it asked, as its ``request`` stage names it."""
    operation = None if stage is None else stage.get("operation")
    return f"{hook} {operation}" if isinstance(operation, str) else hook


class _SlotWait:
    """When one request of the build waited for a slot of its provider, and when it went out to the provider, on the
    build's ``clock`` (``Connection.call``'s ``watch``; bead bhn-1zdp5). A request that took a slot may still end
    unsent, so only its send starts its run."""

    def __init__(self, clock: StageClock) -> None:
        self._clock = clock
        self.waited = False
        self.sent_at: float | None = None

    def queued(self) -> None:
        self.waited = True

    def admitted(self) -> None:
        self.waited = True  # also when the sender took it before the caller's thread heard it queued

    def sent(self) -> None:
        self.sent_at = self._clock.since_start()


def _timed(
    clock: StageClock,
    asked: tuple[str, str],
    at: tuple[float, float, _SlotWait | None],
    uses: Sequence[ProviderUse],
) -> None:
    """Keep one request's times on ``clock``: ``provider_start``, from the lease to the send, when the request's
    provider process started for it (its import of the kernel included); ``request_wait``, from the send to the
    moment it went out to the provider, or to its end when it never did, when it waited for a slot behind another
    request of its shared provider, another build's too (bead bhn-1zdp5); and ``request``, from the send, or from
    the moment a request that waited went out, to the reply, on ``<provider> <hook>``, with the operation of an
    inspection (``kernel-build123d kernel/inspect joint_sweep``), so the time of each check's request is told apart.
    A request that never went out, as one displaced in the queue, or one whose deadline passed before its first byte
    while it waited for its slot, for the write lock or for room in the pipe, has no ``request``: it never ran."""
    name, hook = asked
    leased, sent, watch = at
    if any(use.name == name and use.started for use in uses):
        clock.add("provider_start", name, leased, sent - leased, provider=name)
    ended = clock.since_start()
    detail = f"{name} {hook}"
    if watch is None or not watch.waited:
        if watch is None or watch.sent_at is not None:  # one that never went out never ran (bead bhn-uoykc)
            clock.add("request", detail, sent, ended - sent, provider=name)
        return
    ran = watch.sent_at
    clock.add("request_wait", detail, sent, (ended if ran is None else ran) - sent, provider=name)
    if ran is not None:
        clock.add("request", detail, ran, ended - ran, provider=name)


def _outdated(name: str, asked: dict[str, Any], features: frozenset[str]) -> dict[str, Finding]:
    """The finding of each part of the wire-form stage ``asked`` the provider's negotiated ``features`` can't take,
    by its part number: one imported as STEP to a provider without ``step-import``, or one that holds an integer
    parameter to one without ``integer-parameters``. Each is taken out of ``asked``, so it isn't sent."""
    failures = {pn: step_outdated_failure(pn) for pn in step_outdated_parts(asked["parts"], features)}
    for pn, names in outdated_parts(asked["parts"], features).items():
        failures.setdefault(pn, outdated_part_failure(pn, names))
    asked["parts"] = [part for part in asked["parts"] if part["pn"] not in failures]
    return {pn: failure_finding(failure, name, "kernel", "build") for pn, failure in failures.items()}


def _failed(name: str, failure: ProviderFailure) -> KernelParts:
    return KernelParts(name, finding=failure_finding(failure, name, "kernel", "build"))


def parts_of(name: str, outcome: HookOutcome) -> KernelParts:
    """The stage's result from the hook's ``outcome``: its output, checked against the generated JSON Schema before
    the model reads it, and every verified artifact; or the finding of a failed call or of an output that breaks
    its contract."""
    if outcome.failure is not None:
        return _failed(name, outcome.failure)
    raw: Any = (outcome.result or {}).get("output")
    if raw is None or violations(_PARTS_OUTPUT, raw):
        message = f"the kernel/build reply of {name} has no parts output its contract accepts"
        return KernelParts(name, finding=error(REPLY_INVALID, name, message, subject=name))
    output = KernelBuildPartsOutput.model_validate(raw)
    return KernelParts(name, output, tuple(outcome.artifacts))


@dataclass
class StageOutcome:
    """What the reply of one stage says of each part asked: the verified STEP and GLB of each part built, every
    verified output of it by role (``files``), which the part cache stores and whose features document the build's
    receipt lists, and the error of each part that failed, whose code and message its row takes."""

    steps: dict[str, VerifiedArtifact] = field(default_factory=dict)
    failed: dict[str, Finding] = field(default_factory=dict)
    glbs: dict[str, VerifiedArtifact] = field(default_factory=dict)
    files: dict[str, dict[str, VerifiedArtifact]] = field(default_factory=dict)


def stage_outcome(out_dir: Path, stage: KernelBuildPartsInput, reply: KernelParts) -> StageOutcome:
    """Each part of ``stage`` as ``reply``, whose output is present, accounts for it (the module's rules)."""
    assert reply.output is not None  # the caller handles a reply with no output
    outcome = StageOutcome()
    rows = _rows(reply.output.parts)
    passing: list[KernelPartRequest] = []
    for part in stage.parts:
        found = rows.get(part.pn, ())
        if part.pn in reply.refused:
            outcome.failed[part.pn] = reply.refused[part.pn]
        elif len(found) != 1:
            why = "no row" if not found else f"{len(found)} rows"
            message = f"the reply of {reply.provider} has {why} for {part.pn}"
            outcome.failed[part.pn] = error(REPLY_INVALID, reply.provider, message, subject=part.pn)
        elif found[0].status is not KernelPartStatus.pass_:
            outcome.failed[part.pn] = _row_failure(found[0], reply.provider)
        else:
            passing.append(part)
    _match(out_dir, passing, reply, outcome)
    return outcome


def _rows(results: Sequence[KernelPartResult]) -> dict[str, list[KernelPartResult]]:
    counted = Counter(each.pn for each in results)
    rows: dict[str, list[KernelPartResult]] = {pn: [] for pn in counted}
    for each in results:
        rows[each.pn].append(each)
    return rows


def _row_failure(row: KernelPartResult, provider: str) -> Finding:
    found = row.error
    if found is None:
        return error(
            REPLY_INVALID, provider, f"the reply of {provider} fails {row.pn} with no error", subject=row.pn
        )
    return error(found.code, provider, found.message, subject=row.pn)


def _expected(part: KernelPartRequest) -> list[ExpectedOutput]:
    """Each output the request of ``part`` names, by its role and its destination."""
    named: Mapping[str, Any] = part.outputs.model_dump(by_alias=True, exclude_none=True)
    return [ExpectedOutput(part.pn, _ROLES[key], str(path)) for key, path in named.items() if key in _ROLES]


def _match(
    out_dir: Path, passing: Sequence[KernelPartRequest], reply: KernelParts, outcome: StageOutcome
) -> None:
    """The STEP of each passing part, matched one for one with every artifact of the reply; every passing part
    fails when the reply breaks the rule."""
    expected = [output for part in passing for output in _expected(part)]
    try:
        matched = match_outputs(str(out_dir), expected, reply.artifacts)
    except KernelStagingError as refused:
        message = f"the reply of {reply.provider}: {refused.message}"
        for part in passing:
            outcome.failed[part.pn] = error(refused.code, reply.provider, message, subject=part.pn)
        return
    for part in passing:
        step = matched.get(part.pn, {}).get(STEP_ROLE)
        if step is None or step.size == 0 or not step.data:
            message = f"the reply of {reply.provider} passes {part.pn} with no bytes at its STEP destination"
            outcome.failed[part.pn] = error(REPLY_INVALID, reply.provider, message, subject=part.pn)
        else:
            outcome.steps[part.pn] = step
            outcome.files[part.pn] = dict(matched[part.pn])
            glb = matched[part.pn].get(GLB_ROLE)
            if glb is not None:
                outcome.glbs[part.pn] = glb
