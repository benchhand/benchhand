# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A provider request as the work of a job (spec 010 FR-047 to FR-050, research R15; spec 004 FR-056).

A tool whose provider call can run past about 30 s starts a job whose work is one request on a connection the host
keeps open. `provider_request_spec` builds the `WorkSpec` the tool starts through the chain (spec 011) with its own
descriptor and key. The job's service calls its launcher once the row is committed and confirmed, outside its own
lock, and only then does the launcher take a lease on the provider, starting it when it isn't up, and send the
request; a provider whose `initialize` hangs holds up no other job's cancel (SC-010). From then on the work owns
that lease and releases it once, after the request ended and its answer was kept. A start that never launches, a replay, a refused kind, a start whose
confirmation was dropped or a service that closed first, takes no lease, so nothing is left to give back.

- `identity` is the provider supervisor's, shared by every job on one resident provider; `provider_id` is the
  provider's manifest name, which the job kind's registration approves.
- `settled()` is true once the request has its answer or has failed. The answer is then written to the job's
  output file, where the job's `ResultFinaliser` reads it, on a thread of the work's own, never on the
  connection's reader, so a slow disk can't hold up the replies of the provider's other requests. The lease is
  released after that write, and only then is `exited()` true: until then the job, and its lease, stay the work's,
  so a service that can't wait longer for the write keeps the job tracked and reaps it once the write ends.
- Each `$/progress` of the request goes to `JobService.report_progress`. A dropped call or a gone client doesn't
  touch the request: only the server's answer, a failure or `terminate` ends it.
- `terminate` on a request that is still open is `$/cancelRequest`, the protocol's fixed cancel grace and then the
  group kill (FR-049). The job service's own grace doesn't change it. A kill that ends a resident provider fails
  its other requests with `provider-exited`. On a request that has its answer it sends nothing, and the job keeps
  that answer: the service records `cancelled` only for work that hadn't settled when it accepted the cancel.

The output file holds `{"coverage", "reason", "result"}` for a request that was answered, whatever its coverage, with
`findings` when the host added its own (`provider.freecad_unlisted`), and `{"failure": {"diagnostic", "code",
"message"}}` for one that failed. The exit status is 0 for the first, findings or none, and 1 for
the second (spec 004 FR-058). A request that a cancel ended is `cancelled` through the service, which knows it
cancelled the job.
"""

from __future__ import annotations

import json
import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from benchhand_contracts.models.jobs.job_schema import ProcessIdentity

from benchhand_core.jobs.service import WorkSpec
from benchhand_core.jobs.work import WaitTimedOut, WorkLaunch
from benchhand_core.providers import deadlines
from benchhand_core.providers.calls import HookOutcome
from benchhand_core.providers.diagnostics import ProviderFailure
from benchhand_core.providers.residency import LeasedCall, ManagedProvider, ProviderLease
from benchhand_core.storage.atomic import write_atomic

if TYPE_CHECKING:
    from benchhand_core.jobs.service import JobService

log = logging.getLogger("benchhand.providers")

STOP_MARGIN_SECONDS = 5.0  # beyond the cancel grace, for the group kill and the end of the request


def _written(outcome: HookOutcome) -> dict[str, Any]:
    if outcome.failure is None:
        written: dict[str, Any] = {
            "coverage": outcome.coverage,
            "reason": outcome.reason,
            "result": outcome.result,
        }
        if outcome.findings:
            written["findings"] = [_finding(each) for each in outcome.findings]
        return written
    return {"failure": _finding(outcome.failure)}


def _finding(failure: ProviderFailure) -> dict[str, str]:
    return {"diagnostic": failure.diagnostic, "code": failure.code, "message": failure.message}


class ProviderRequestWork:
    """One provider request as a `JobWork`. Built by `ProviderRequestLauncher`, with the request already sent."""

    def __init__(
        self, identity: ProcessIdentity, provider_id: str, lease: ProviderLease, output: Path
    ) -> None:
        self._identity = identity
        self._provider_id = provider_id
        self._lease = lease
        self._output = output
        self._call: LeasedCall | None = None
        self._done = threading.Event()
        self._status = 1
        self.outcome: HookOutcome | None = None
        """What the request came to, once `settled()`: the provider's verified artifacts too, which the output file
        doesn't hold."""

    @property
    def identity(self) -> ProcessIdentity:
        return self._identity

    @property
    def provider_id(self) -> str:
        return self._provider_id

    def follow(self, call: LeasedCall) -> None:
        """Take over the request `call` and the lease: the work is over when the request is."""
        self._call = call
        call.add_done_callback(self._ended)

    def _ended(self) -> None:
        """The request is over, on the thread that ended it, which may be the connection's reader: the answer is
        kept on a thread of its own, so the reader goes on reading the provider's other replies."""
        try:
            threading.Thread(target=self._keep, name="provider-job-output", daemon=True).start()
        except RuntimeError:  # no thread to be had, as the interpreter shuts down: kept here, then
            self._keep()

    def _keep(self) -> None:
        """Write the answer, then release the lease, before `terminate` returns the status. A failure of either
        leaves the job failed, never running."""
        try:
            assert self._call is not None
            outcome = self._call.result(0)
            self.outcome = outcome
            write_atomic(self._output, json.dumps(_written(outcome)).encode())
            self._status = 0 if outcome.failure is None else 1
        except Exception:  # noqa: BLE001 - the job fails, whatever went wrong
            log.exception("the answer of a provider-backed job could not be kept")
            self._status = 1
        finally:
            self._lease.release()
            self._done.set()

    def settled(self) -> bool:
        """Whether the request has its answer or has failed; its output may still be being written."""
        return self._call is not None and self._call.done()

    def accept_cancel(self) -> bool:
        """Accept a cancel while the request has no answer (`settled`)."""
        return not self.settled()

    def exited(self) -> bool:
        """Whether the work is over: the request settled, its answer was kept and its lease released."""
        return self._done.is_set()

    def wait_exited(self, timeout: float) -> bool:
        """Whether the work is over, waiting up to `timeout` seconds for it (`jobs.watch`)."""
        return self._done.wait(timeout)

    def terminate(self, grace_seconds: float) -> int:
        """Cancel the request when it has no answer yet, and wait for its end and for its answer to be kept: the
        provider's reply during the cancel grace, or the group kill after it. A request that has its answer is
        sent nothing. `grace_seconds` is not used: the protocol fixes the cancel grace (FR-020). Returns 0 for a
        request that was answered and 1 for one that failed. Raises `WaitTimedOut` (a TimeoutError) when the request is not over and
        kept `STOP_MARGIN_SECONDS` after the grace, which the host's own bounds don't allow: the work has not
        exited then, so it keeps the job and the lease until the write ends. Idempotent."""
        assert self._call is not None
        if not self._call.done():
            self._call.cancel()
        if not self._done.wait(deadlines.CANCEL_GRACE_SECONDS + STOP_MARGIN_SECONDS):
            raise WaitTimedOut("the provider request did not end after its cancel")
        return self._status


@dataclass
class ProviderRequestLauncher:
    """The `WorkLauncher` of one provider request on `provider`. It takes its lease when the service launches the
    work, which releases it once the request ends. `params` are the hook's, with the `outDir` the tool chose."""

    service: JobService
    provider: ManagedProvider
    method: str
    params: dict[str, Any]

    def __call__(self, launch: WorkLaunch) -> ProviderRequestWork:
        """Take a lease and send the request. A lease that holds no provider raises the failure that left it with
        none, which the service raises as the cause of `LaunchFailed`. Whatever raises before the work holds the
        lease releases it here."""
        lease = self.provider.lease()
        try:
            identity = lease.identity
            if identity is None:
                assert lease.failure is not None
                raise lease.failure
            work = ProviderRequestWork(identity, self.provider.name, lease, launch.output)
            work.follow(lease.call(self.method, self.params, progress=self._progress(launch.job_id)))
        except BaseException:
            lease.release()
            raise
        return work

    def _progress(self, job_id: str) -> Callable[[dict[str, Any]], None]:
        def progress(params: dict[str, Any]) -> None:
            try:
                self.service.report_progress(
                    job_id, fraction=params.get("fraction"), message=params.get("message")
                )
            except Exception:  # noqa: BLE001 - progress never ends the request
                log.warning("the progress of job %s is dropped", job_id, exc_info=True)

        return progress


def provider_request_spec(
    kind: str, service: JobService, provider: ManagedProvider, method: str, params: dict[str, Any]
) -> WorkSpec:
    """The work of a job of `kind` that sends `method` with `params` to `provider`, whose manifest name is the
    work's `provider_id`. The job kind's registration must list it (spec 004 FR-054). Building it takes no
    lease."""
    return WorkSpec(
        kind=kind,
        launcher=ProviderRequestLauncher(service, provider, method, params),
        provider_id=provider.name,
    )
