# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A provider request as the work of a job (spec 010 FR-047 to FR-050, research R15; spec 004 FR-056).

A tool whose provider call can run past about 30 s starts a job whose work is one request on a connection the host
keeps open. `provider_request_spec` builds the `WorkSpec` the tool starts through the chain (spec 011) with its own
descriptor and key; the job's service calls its launcher once the row is committed, and the launcher sends the
request on the tool's lease. From then on the work owns that lease and releases it when the request ends.

- `identity` is the provider supervisor's, shared by every job on one resident provider; `provider_id` is the
  provider's manifest name, which the job kind's registration approves.
- `exited()` is true once the request has its answer or has failed. Before that the work has written the answer
  to the job's output file, where the job's `ResultFinaliser` reads it, and has released the lease.
- Each `$/progress` of the request goes to `JobService.report_progress`. A dropped call or a gone client doesn't
  touch the request: only the server's answer, a failure or `terminate` ends it.
- `terminate` is `$/cancelRequest`, the protocol's fixed cancel grace and then the group kill (FR-049). The job
  service's own grace doesn't change it. A kill that ends a resident provider fails its other requests with
  `provider-exited`.

The output file holds `{"coverage", "reason", "result"}` for a request that was answered, whatever its coverage, and
`{"failure": {"diagnostic", "code", "message"}}` for one that failed. The exit status is 0 for the first and 1 for
the second (spec 004 FR-058). A request that a cancel ended is `cancelled` through the service, which knows it
cancelled the job.
"""

from __future__ import annotations

import json
import logging
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from benchhand_contracts.models.jobs.job_schema import ProcessIdentity

from benchhand_core.jobs.service import WorkSpec
from benchhand_core.jobs.work import WorkLaunch
from benchhand_core.providers import deadlines
from benchhand_core.providers.calls import HookOutcome
from benchhand_core.providers.residency import LeasedCall, ProviderLease
from benchhand_core.storage.atomic import write_atomic

if TYPE_CHECKING:
    from benchhand_core.jobs.service import JobService

log = logging.getLogger("benchhand.providers")

STOP_MARGIN_SECONDS = 5.0  # beyond the cancel grace, for the group kill and the end of the request


def _written(outcome: HookOutcome) -> dict[str, Any]:
    if outcome.failure is None:
        return {"coverage": outcome.coverage, "reason": outcome.reason, "result": outcome.result}
    failure = outcome.failure
    return {"failure": {"diagnostic": failure.diagnostic, "code": failure.code, "message": failure.message}}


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
        """What the request came to, once `exited()`: the provider's verified artifacts too, which the output file
        doesn't hold."""

    @property
    def identity(self) -> ProcessIdentity:
        return self._identity

    @property
    def provider_id(self) -> str:
        return self._provider_id

    def follow(self, call: LeasedCall) -> None:
        """Take over the request `call`: the work is over when it is."""
        self._call = call
        call.add_done_callback(self._ended)

    def _ended(self) -> None:
        """The request is over, on the thread that ended it. The answer is written and the lease released before
        `exited()` says so, and a failure of either leaves the job failed, never running."""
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

    def exited(self) -> bool:
        return self._done.is_set()

    def terminate(self, grace_seconds: float) -> int:
        """Cancel the request, and wait for its end: the provider's reply during the cancel grace, or the group
        kill after it. `grace_seconds` is not used: the protocol fixes the cancel grace (FR-020). Returns 0 for a
        request that was answered and 1 for one that failed. Raises TimeoutError when the request is not over
        `STOP_MARGIN_SECONDS` after the grace, which the host's own bounds don't allow. Idempotent."""
        if not self._done.is_set():
            assert self._call is not None
            self._call.cancel()
            if not self._done.wait(deadlines.CANCEL_GRACE_SECONDS + STOP_MARGIN_SECONDS):
                raise TimeoutError("the provider request did not end after its cancel")
        return self._status


@dataclass
class ProviderRequestLauncher:
    """The `WorkLauncher` of one provider request. `lease` is the starting tool's, which the work releases once the
    request ends: a start that never launches (a replay, a refusal) leaves it to the tool. `params` are the hook's,
    with the `outDir` the tool chose."""

    service: JobService
    lease: ProviderLease
    method: str
    params: dict[str, Any]

    def __call__(self, launch: WorkLaunch) -> ProviderRequestWork:
        """Send the request. A lease that holds no provider raises the failure that left it with none, which the
        service raises as the cause of `LaunchFailed`."""
        identity = self.lease.identity
        if identity is None:
            assert self.lease.failure is not None
            raise self.lease.failure
        work = ProviderRequestWork(identity, self.lease.provider_id, self.lease, launch.output)
        job_id = launch.job_id

        def progress(params: dict[str, Any]) -> None:
            try:
                self.service.report_progress(
                    job_id, fraction=params.get("fraction"), message=params.get("message")
                )
            except Exception:  # noqa: BLE001 - progress never ends the request
                log.warning("the progress of job %s is dropped", job_id, exc_info=True)

        work.follow(self.lease.call(self.method, self.params, progress=progress))
        return work


def provider_request_spec(
    kind: str, service: JobService, lease: ProviderLease, method: str, params: dict[str, Any]
) -> WorkSpec:
    """The work of a job of `kind` that sends `method` with `params` on `lease`, whose `provider_id` is the
    provider's manifest name. The job kind's registration must list it (spec 004 FR-054)."""
    return WorkSpec(
        kind=kind,
        launcher=ProviderRequestLauncher(service, lease, method, params),
        provider_id=lease.provider_id,
    )
