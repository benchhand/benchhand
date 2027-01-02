# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A hook call as its caller sees it: a `PendingCall` that ends in a `HookOutcome`, never in an exception (FR-065).

`call_hook` sends the request to the first connection whose provider declared the hook. A failure on the way, such
as a hook no provider declares, a refused request, a provider that exits or an artifact that fails the host's
checks, is a `ProviderFailure` held as a value in the outcome, and the outcome's coverage is UNKNOWN with its
reason: nothing that isn't a verified pass counts as a pass (FR-016, SC-008). Which of these is a start or
transport failure, which a tool reports as `error` with an `infra.` finding first, is `failure.infrastructure`
(FR-054, FR-065); the coverage stays a separate field.

The artifacts of a result are copied and verified on the reader's thread as the reply arrives (`artifacts.py`), so
a provider that rewrites a file afterwards changes nothing that is handed over (FR-015).
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Iterable, Mapping, Sequence
from concurrent.futures import CancelledError, Future
from concurrent.futures import TimeoutError as FutureTimeout
from contextlib import suppress
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from benchhand_contracts.provider_manifest import ProviderManifest

from benchhand_core.jobs.identity import Unsupported, require_posix
from benchhand_core.providers import (
    density,
    kernel_parameters,
    kernel_reply,
    render_input,
    sinks,
    solver_reply,
    unfold,
)
from benchhand_core.providers.artifacts import VerifiedArtifact, verify_artifacts
from benchhand_core.providers.connection import (
    Connection,
    HookRequest,
    McpLogSink,
    ProgressCallback,
    SlotWatch,
    snapshot_params,
)
from benchhand_core.providers.deadlines import Deadlines
from benchhand_core.providers.delivery import run_callback
from benchhand_core.providers.diagnostics import (
    CONTAINER_FIX,
    FREECAD_UNLISTED,
    HOOK_MISSING,
    INTERNAL_ERROR,
    PLATFORM_UNSUPPORTED,
    PROVIDER_ENVIRONMENT_FAILED,
    PROVIDER_OUTPUT_INVALID,
    PROVIDER_SPAWN_FAILED,
    REQUEST_CANCELLED,
    ProviderFailure,
    host_failure,
    provider_failure,
)
from benchhand_core.providers.environments.freecad import FreeCADInterpreter, is_listed
from benchhand_core.providers.environments.key import LaunchedEnvironment
from benchhand_core.providers.process import Cancellation, ProviderProcess

if TYPE_CHECKING:
    from benchhand_core.providers.discovery import DiscoveredProvider

log = logging.getLogger("benchhand.providers")

PASS, FAIL, UNKNOWN = "pass", "fail", "unknown"


@dataclass(frozen=True)
class HookOutcome:
    """What a hook call came to. `coverage` is `pass`, `fail` or `unknown`, with a `reason` for an UNKNOWN. `result`
    is the provider's validated result without its `artifacts` entry, whose paths are the provider's own, and
    `artifacts` the host's verified copies of the files it lists. A call
    that failed has the `failure`, no result and UNKNOWN coverage. A pass has neither a failure nor an unverified
    artifact."""

    coverage: str
    reason: str | None = None
    result: dict[str, Any] | None = None
    artifacts: tuple[VerifiedArtifact, ...] = ()
    failure: ProviderFailure | None = None
    findings: tuple[ProviderFailure, ...] = ()


def failed(failure: ProviderFailure) -> HookOutcome:
    """The outcome of a call that failed: UNKNOWN with the failure's message as its reason."""
    return HookOutcome(UNKNOWN, failure.message, failure=failure)


def missing_hook(kind: str, hook_id: str) -> HookOutcome:
    """The host's own UNKNOWN for a hook that no available provider declares (FR-016, SC-008)."""
    return failed(provider_failure(HOOK_MISSING, f"no available provider declares the hook {kind}/{hook_id}"))


def platform_refusal() -> ProviderFailure | None:
    """The host's refusal when this platform can't run a provider, or None. Providers run under the job service's
    process groups, which native Windows lacks, so nothing is started there; the fix is the container (FR-069,
    research R18)."""
    try:
        require_posix()
    except Unsupported as exc:
        return host_failure(
            PLATFORM_UNSUPPORTED,
            f"providers don't run natively on this platform: {exc}",
            detail={"fix": CONTAINER_FIX},
        )
    return None


def outcome_of(result: dict[str, Any], request: HookRequest) -> HookOutcome:
    """The outcome of a validated result: its coverage, and its artifacts verified. An artifact that fails the
    host's checks fails the whole call (FR-014); a `pass` that isn't verified isn't one. A hook whose bodies the
    host checks (`unfold.py`, `density.py`) has its output checked too, and a `kernel` or
    `cad-app/document-export` reply whose advertised sizes pass FR-069's caps is refused before any of it is copied
    (`kernel_reply.py`), and so is a `solver/mesh` or `solver/density` reply past its roles' caps
    (`solver_reply.py`). `request` is the one sent:
    its params are the snapshot `send_hook` took, so a change the caller makes after the call changes nothing that
    is verified."""
    out_dir = request.params.get("outDir")
    try:
        if not isinstance(out_dir, str):
            raise host_failure(PROVIDER_OUTPUT_INVALID, "the request has no outDir to verify artifacts under")
        if (refusal := kernel_reply.size_refusal(request, result["artifacts"])) is not None:
            raise refusal  # FR-069: before a byte is copied
        if (refusal := solver_reply.size_refusal(request, result["artifacts"])) is not None:
            raise refusal  # the topology handoff's role caps, before a byte is copied
        artifacts = verify_artifacts(out_dir, result["artifacts"])
        result = unfold.checked_result(request, result, artifacts)
        result = density.checked_result(request, result, artifacts)
    except ProviderFailure as failure:
        return failed(failure)
    coverage = result["coverage"]
    public = {
        key: value for key, value in result.items() if key != "artifacts"
    }  # the provider's paths stay out
    reason = coverage.get("reason")
    if isinstance(reason, str):
        reason = sinks.cap(reason, sinks.ERROR_MESSAGE_BYTES)
    return HookOutcome(coverage["status"], reason, public, artifacts)


UNLISTED_REASON = (
    "the FreeCAD in use isn't known to be supported or deprecated, so none of its verdicts counts"
)
PROBE_HOOK = ("cli", "run")  # the hook a provider's subcommands, the FreeCAD probe among them, run through


def unlisted(kind: str, selection: FreeCADInterpreter | None) -> bool:
    """Whether a provider process of environment `kind`, started under `selection`, gives UNKNOWN for every
    verdict (FR-077). The manifest's kind says whether it is a FreeCAD one, never the selection: a `freecad`
    process without a selection, or whose selection's status is missing or isn't one the host knows, is unlisted,
    and the rule fails closed. A process of another kind has no verdict to downgrade, whatever it was given."""
    return kind == "freecad" and (selection is None or not is_listed(selection.status))


def under_selection(
    outcome: HookOutcome, request: HookRequest, kind: str, selection: FreeCADInterpreter | None
) -> HookOutcome:
    """`outcome` as the host reports it for a provider of environment `kind` started under `selection`. For an
    unlisted one a pass or a fail is UNKNOWN with the reason, in the outcome and in the result it hands over, and
    a probe report's `verdict` in a `cli/run` output is `unknown`. An outcome that is UNKNOWN already keeps its own
    reason. What the host changed carries the finding `provider.freecad_unlisted`, which isn't a failure: the call
    succeeded (FR-065)."""
    if outcome.failure is not None or not unlisted(kind, selection):
        return outcome
    result, verdict_changed = _probe_verdict_unknown(outcome.result, request)
    coverage_changed = outcome.coverage != UNKNOWN
    if not (coverage_changed or verdict_changed):
        return outcome
    if coverage_changed and result is not None:
        result = {**result, "coverage": {"status": UNKNOWN, "reason": UNLISTED_REASON}}
    finding = provider_failure(FREECAD_UNLISTED, UNLISTED_REASON)
    downgraded = replace(outcome, result=result, findings=(*outcome.findings, finding))
    if coverage_changed:
        downgraded = replace(downgraded, coverage=UNKNOWN, reason=UNLISTED_REASON)
    return downgraded


def _probe_verdict_unknown(
    result: dict[str, Any] | None, request: HookRequest
) -> tuple[dict[str, Any] | None, bool]:
    """`result` with the probe report's `verdict` set to `unknown` (spec 015 data model, probe report), and
    whether it changed. Only a `cli/run` output that holds a verdict is a report."""
    if result is None or (request.kind, request.hook_id) != PROBE_HOOK:
        return result, False
    output = result.get("output")
    if not isinstance(output, dict) or "verdict" not in output or output["verdict"] == UNKNOWN:
        return result, False
    return {**result, "output": {**output, "verdict": UNKNOWN}}, True


class PendingCall:
    """One hook call in flight. `result()` gives its `HookOutcome` and never raises a `ProviderFailure`."""

    def __init__(
        self,
        future: Future[Any] | None = None,
        outcome: HookOutcome | None = None,
        canceller: Callable[[Future[Any]], bool] | None = None,
    ) -> None:
        """`canceller`, when given, is what `cancel()` does with the future: a connection's `cancel`, which also
        stops a request the provider already has."""
        if (future is None) == (outcome is None):
            raise ValueError("a pending call has a future or an outcome, not both and not neither")
        self._future = future
        self._canceller = canceller
        self._outcome = outcome
        self._lock = threading.Lock()

    def result(self, timeout: float | None = None) -> HookOutcome:
        """The outcome, waiting up to `timeout` seconds for it. Raises TimeoutError when it isn't there by then:
        that is the caller's own wait, not a failure of the call."""
        with self._lock:
            if self._outcome is None:
                assert self._future is not None
                self._outcome = self._settled(self._future, timeout)
            return self._outcome

    @staticmethod
    def _settled(future: Future[Any], timeout: float | None) -> HookOutcome:
        try:
            value = future.result(timeout)
        except ProviderFailure as failure:
            return failed(failure)
        except CancelledError:
            return failed(
                provider_failure(REQUEST_CANCELLED, "the caller cancelled the request before it was sent")
            )
        except FutureTimeout:
            raise
        except Exception as exc:
            log.exception("a hook call ended in an error the host didn't expect")
            return failed(
                provider_failure(INTERNAL_ERROR, f"the host failed on the provider's result: {exc!r}")
            )
        return value

    def cancel(self) -> bool:
        """Cancel the request. Through a connection's `cancel` (the `canceller`), one that still waits for a slot
        leaves the queue with nothing sent, and one the provider has gets `$/cancelRequest` and the cancel grace,
        then the kill, and ends with `request-cancelled` (FR-020, FR-021). Returns at once: whether the request was
        still live, False for a call that is over or never had a request. Read the end from `result()`."""
        if self._future is None:
            return False
        return self._canceller(self._future) if self._canceller else self._future.cancel()

    def add_done_callback(self, callback: Callable[[], None]) -> None:
        """Run `callback` once the call is over, at once when it is: on the thread that ends it, which may be the
        provider connection's reader."""
        if self._future is None:
            callback()
        else:
            self._future.add_done_callback(lambda _: run_callback(callback))

    def done(self) -> bool:
        return self._outcome is not None or (self._future is not None and self._future.done())

    @property
    def dispatched(self) -> bool:
        """Whether the request was handed to a connection to send: False for a call that was complete before
        that, with nothing sent, as when no provider declares the hook, the lease holds none or was released, or
        the host refused the body. A dispatched call may still end before its first byte goes out, as a cancel
        that takes it out of the queue does."""
        return self._future is not None


def call_hook(
    connections: Iterable[Connection], request: HookRequest, *, progress: ProgressCallback | None = None
) -> PendingCall:
    """Send `request` to the first connection whose provider declared the hook. With none, or with a request the
    connection refuses before sending, the call is complete already, with UNKNOWN coverage and the failure. On a
    platform that can't run providers every call is, with `infra.provider.platform_unsupported` (FR-069)."""
    if (refusal := platform_refusal()) is not None:
        return PendingCall(outcome=failed(refusal))
    for connection in connections:
        try:
            declared = (request.kind, request.hook_id) in connection.negotiated.hooks
        except RuntimeError:  # not started, or not negotiated: not available
            continue
        if declared:
            return _send(connection, request, progress)
    return PendingCall(outcome=missing_hook(request.kind, request.hook_id))


def send_hook(  # noqa: PLR0913 - the request and its keyword-only options, each read by name
    connection: Connection,
    request: HookRequest,
    progress: ProgressCallback | None,
    *,
    reply_headroom: float | None = None,
    budget_cap: float | None = None,
    watch: SlotWatch | None = None,
    heard: Callable[[dict[str, Any]], None] | None = None,
) -> Future[HookOutcome]:
    """`connection.call` with the host's outcome as the future's value, `watch` hearing its wait for a slot and
    `heard` the validated result, on the reader's thread before the future completes (`HookReply.heard`). Raises
    a `ProviderFailure`, with nothing sent, for a request the connection refuses or whose body the host's check refuses (`unfold.py`,
    `kernel_parameters.py`, `density.py`, `render_input.py`). One snapshot of the params is what is checked, what is sent and what the result's artifacts are
    verified against; with `reply_headroom`, the host adds the send budget as it sends (`Connection.call`), which
    names no artifact."""
    sent = replace(request, params=snapshot_params(request.params))
    refusal = (
        unfold.input_refusal(sent)
        or unfold.outdated_refusal(sent, connection.negotiated.features)
        or kernel_parameters.outdated_build_refusal(sent, connection.negotiated.features)
        or kernel_parameters.outdated_reach_refusal(sent, connection.negotiated.features)
        or density.input_refusal(sent)
        or render_input.input_refusal(sent)
    )
    if refusal is not None:
        raise refusal
    return connection.call(
        sent,
        progress=progress,
        on_result=lambda result: _heard_outcome(result, sent, connection, heard),
        reply_headroom=reply_headroom,
        budget_cap=budget_cap,
        watch=watch,
    )


def _heard_outcome(
    result: dict[str, Any],
    sent: HookRequest,
    connection: Connection,
    heard: Callable[[dict[str, Any]], None] | None,
) -> HookOutcome:
    """The host's outcome of the validated `result`; `heard` gets the result only once the outcome stands, so a
    result the host refuses reports no warm run."""
    outcome = under_selection(
        outcome_of(result, sent), sent, connection.environment_kind, connection.selection
    )
    if heard is not None:
        heard(result)
    return outcome


def _send(connection: Connection, request: HookRequest, progress: ProgressCallback | None) -> PendingCall:
    try:
        future = send_hook(connection, request, progress)
    except ProviderFailure as failure:
        return PendingCall(outcome=failed(failure))
    return PendingCall(future, canceller=connection.cancel)


def start_provider(  # noqa: PLR0913 - the host's own inputs to one provider, each keyword-only
    manifest: ProviderManifest,
    command: list[str],
    *,
    project_root: Path,
    initialize_seconds: float | None = None,
    mcp_log: McpLogSink | None = None,
    deadlines: Deadlines | None = None,
    on_spawn: Callable[[Cancellation], None] | None = None,
    discovered: DiscoveredProvider | None = None,
    host_variables: Mapping[str, str] | None = None,
    selection: FreeCADInterpreter | None = None,
    environment: LaunchedEnvironment | None = None,
    stderr_sizes: tuple[int, int] | None = None,
    env_passthrough: Sequence[str] = (),
) -> Connection | ProviderFailure:
    """Start the provider's process and negotiate. The ready connection, or the start failure as a value:
    `provider-spawn-failed` naming the program that can't run, or what the handshake refused (FR-005 to FR-007).
    Without `initialize_seconds` the `initialize` timer is the deadlines policy's (`deadlines.py`). `deadlines` is
    the host's scheduler, which the host closes; without it the connection has one of its own. `on_spawn` is told
    how to kill the group as soon as the supervisor runs, before the provider has started and before the handshake,
    so a host that closes meanwhile can kill it. On a
    platform that can't run providers nothing is started and the failure is `infra.provider.platform_unsupported`.
    A provider found by discovery is passed as `discovered`: its launch check runs next, and a refusal is the
    value returned with nothing built, hashed or spawned (FR-074). `host_variables` are the runtime variables the
    host sets for this provider, which win over an inherited one (FR-002). A `freecad` provider is started with the
    `selection` the locator made: its status is kept with the process, and every verdict of an unlisted one, or
    one with no known status, is UNKNOWN (FR-077). One started without a selection is refused with
    `infra.provider.environment_failed`, with nothing spawned. The manifest's environment kind, not the selection,
    says whether a provider is a FreeCAD one. `environment` is the environment the host built and launches it in,
    which the connection keeps for every use of it to name. `stderr_sizes` are the host's resolved stderr ring and
    tail (`config.provider_limits.stderr_sizes`), the registry's defaults when None. `env_passthrough` is
    `[providers] env_passthrough` of the settings the host validated for this start: the names of the host's own
    variables the provider also gets (FR-002)."""
    if (refusal := platform_refusal()) is not None:
        return refusal
    if manifest.environment.kind == "freecad" and selection is None:
        return host_failure(
            PROVIDER_ENVIRONMENT_FAILED,
            f"the FreeCAD provider {manifest.name} has no FreeCAD selection to run under, so it isn't started",
        )
    if discovered is not None:
        from benchhand_core.providers.discovery import check_launch  # noqa: PLC0415 - discovery imports this module

        if (refusal := check_launch(discovered)) is not None:
            return refusal
    try:
        process = ProviderProcess(
            command,
            project_root=project_root,
            on_spawn=on_spawn,
            host_variables=host_variables,
            env_passthrough=env_passthrough,
            stderr_sizes=stderr_sizes,
        )
    except (OSError, TimeoutError, ValueError) as exc:
        return host_failure(PROVIDER_SPAWN_FAILED, f"can't start the provider {command[0]!r}: {exc}")
    connection: Connection | None = None
    try:  # the process is the host's to close until the handshake succeeds
        connection = Connection(
            process,
            manifest,
            project_root=project_root,
            initialize_seconds=initialize_seconds,
            mcp_log=mcp_log,
            deadlines=deadlines,
            selection=selection,
            environment=environment,
        )
        connection.start()
    except BaseException as error:
        _abandon(process, connection)
        if isinstance(error, (KeyboardInterrupt, SystemExit)):
            raise
        if isinstance(error, ProviderFailure):
            return error
        return host_failure(PROVIDER_SPAWN_FAILED, f"can't start the provider {command[0]!r}: {error}")
    return connection


def _abandon(process: ProviderProcess, connection: Connection | None) -> None:
    """Close what a failed start made: the connection when there is one, and then the process in any case, which
    kills and reaps the group whatever the connection's close raised, a `BaseException` included."""
    try:
        if connection is not None:
            with suppress(Exception):
                connection.close()
    finally:
        with suppress(Exception):
            process.close()
