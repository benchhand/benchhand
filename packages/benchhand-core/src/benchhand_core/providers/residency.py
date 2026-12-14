# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Residency: leases, idle shutdown, the restart rule and the report of the providers a call used (FR-026 to FR-028,
FR-064, FR-066; research R7, R8).

A `ManagedProvider` holds one registered provider. A caller takes a `ProviderLease` for the work that needs the
provider, makes its calls through it and releases it. The provider process starts with the first lease.

- A provider that isn't resident is shut down, through `shutdown` and `exit` (`Connection.close`), once no lease is
  held and no request is in flight. The next lease starts it again (A-6). It is closed on a thread of its own, never
  on the reader's, because the handshake needs the reader.
- A resident provider stays up until `ManagedProvider.close()`, the host's end.
- Restart rule: an exit of a resident provider's process that the host didn't ask for is a crash, and so is the kill
  for a deadline or a cancel that the provider didn't honour (`Connection.crashed`). The requests pending on a crashed
  process failed with `provider-exited` already; the next lease starts it again. The second crash marks it
  unavailable for the session: every call of a later lease is UNKNOWN with `provider.unavailable`, and starts
  nothing. A child that the provider started doesn't count: it is inside the provider's group, the group kill of a
  close or a timeout reaches it, and only the provider's own process ends the connection (FR-028).
- A start that fails (a spawn failure, a refused `initialize`) isn't a crash: the lease's calls are UNKNOWN with that
  failure, and the next lease tries again. Smallest fail-closed reading of FR-027, which counts crashes only.

Each call returns a `LeasedCall`, a `PendingCall` whose `uses` holds the `ProviderUse` of the provider it used: its name
and version from the manifest that was registered, never from the `initialize` reply, its code digest when the
provider reported one, and `started`, true on the first call of the lease that started the process (FR-066). A call
that reached no running provider, because it failed to start or is unavailable, reports no use.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from concurrent.futures import Future
from dataclasses import dataclass, field
from typing import Any

from benchhand_contracts.provider_manifest import ProviderManifest

from benchhand_core.providers.calls import HookOutcome, PendingCall, failed, missing_hook, outcome_of
from benchhand_core.providers.connection import Connection, HookRequest, ProgressCallback
from benchhand_core.providers.diagnostics import (
    PROVIDER_EXITED,
    PROVIDER_UNAVAILABLE,
    ProviderFailure,
    host_failure,
    provider_failure,
)

CLOSE_JOIN_SECONDS = 30.0  # for the shutdowns that run in the background when the host closes

Starter = Callable[[], Connection | ProviderFailure]
"""Starts the provider's process and negotiates: the ready connection, or the start failure as a value
(`start_provider` is one, with the command and the project root bound)."""


@dataclass(frozen=True)
class ProviderUse:
    """A provider that a call used (FR-066). `name` and `version` are the registered manifest's; `code_digest` is the
    provider's own report, or None; `started` is whether the provider process started for this call."""

    name: str
    version: str
    code_digest: str | None
    started: bool


class LeasedCall(PendingCall):
    """A `PendingCall` that also says which providers it used."""

    def __init__(
        self,
        uses: tuple[ProviderUse, ...],
        *,
        future: Future[Any] | None = None,
        outcome: HookOutcome | None = None,
        canceller: Callable[[Future[Any]], bool] | None = None,
    ) -> None:
        super().__init__(future, outcome, canceller)
        self.uses = uses


@dataclass(eq=False)
class _Process:
    """One provider process, and what holds it up."""

    connection: Connection
    leases: int = 0
    in_flight: int = 0
    current: bool = True  # still the provider's process, not retired or closing


@dataclass(eq=False)
class ProviderLease:
    """One provider for one piece of work. `call` makes a request, `release` ends the lease; idempotent."""

    _owner: ManagedProvider | None
    _process: _Process | None
    _failure: ProviderFailure | None
    _started: bool = False
    _released: bool = False
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def call(
        self, method: str, params: dict[str, Any], *, progress: ProgressCallback | None = None
    ) -> LeasedCall:
        """Send the hook `method` (`<kind>/<id>`) with `params`. The call is complete already, UNKNOWN with its
        failure, when the lease holds none, the hook isn't declared or the request is refused before it is sent;
        its `cancel()` also stops a request the provider has, and kills the group when it doesn't stop."""
        kind, _, hook_id = method.partition("/")
        request = HookRequest(kind, hook_id, params)
        if self._process is None or self._owner is None:
            assert self._failure is not None
            return LeasedCall((), outcome=failed(self._failure))
        connection = self._process.connection
        try:
            declared = (kind, hook_id) in connection.negotiated.hooks
        except RuntimeError:
            declared = False
        if not declared:
            return LeasedCall((), outcome=missing_hook(kind, hook_id))
        return self._send(connection, request, progress)

    def _send(
        self, connection: Connection, request: HookRequest, progress: ProgressCallback | None
    ) -> LeasedCall:
        owner, process = self._owner, self._process
        assert owner is not None and process is not None
        use = owner.use_of(connection, started=self._take_started())
        out_dir = request.params.get("outDir")
        owner.request_begins(process)
        try:
            future = connection.call(
                request, progress=progress, on_result=lambda result: outcome_of(result, out_dir)
            )
        except ProviderFailure as failure:
            owner.request_ends(process)
            return LeasedCall((use,), outcome=failed(failure))
        call = LeasedCall((use,), future=future, canceller=connection.cancel)
        call.add_done_callback(lambda: owner.request_ends(process))
        return call

    def _take_started(self) -> bool:
        """Whether this call is the first of a lease that started the process: only that one reports it."""
        with self._lock:
            started, self._started = self._started, False
            return started

    def release(self) -> None:
        with self._lock:
            if self._released:
                return
            self._released = True
        if self._owner is not None and self._process is not None:
            self._owner.lease_ends(self._process)

    def __enter__(self) -> ProviderLease:
        return self

    def __exit__(self, *_: object) -> None:
        self.release()


class ManagedProvider:
    """One registered provider in one session: its process, its leases and its crashes."""

    def __init__(self, manifest: ProviderManifest, start: Starter) -> None:
        self._manifest = manifest
        self._start = start
        self._lock = threading.Lock()
        self._start_lock = threading.Lock()  # one start at a time; held across the handshake
        self._process: _Process | None = None
        self._crashes = 0
        self._unavailable = False
        self._closed = False
        self._closers_lock = threading.Lock()
        self._closers: list[threading.Thread] = []

    @property
    def name(self) -> str:
        return str(self._manifest.name)

    @property
    def unavailable(self) -> bool:
        with self._lock:
            return self._unavailable

    # ---- leases

    def lease(self) -> ProviderLease:
        """A lease on the provider, starting its process when none is up. Never raises: a lease that can't have the
        provider, because it is unavailable, failed to start or the host is closed, gives UNKNOWN calls."""
        with self._start_lock:
            with self._lock:
                refused = self._refusal()
                if refused is not None:
                    return ProviderLease(None, None, refused)
                held = self._process
                if held is not None:
                    held.leases += 1
                    return ProviderLease(self, held, None)
            started = self._start()
            return self._adopt(started)

    def _refusal(self) -> ProviderFailure | None:
        """Why no lease can have the provider, after the crash of the process it held is counted. The caller holds
        the lock."""
        if self._closed:
            return host_failure(PROVIDER_EXITED, f"the host closed the provider {self.name}")
        held = self._process
        if held is not None and held.connection.crashed:
            self._retire(held)
        if self._unavailable:
            return provider_failure(
                PROVIDER_UNAVAILABLE,
                f"the provider {self.name} crashed twice in this session and is unavailable",
            )
        return None

    def _retire(self, held: _Process) -> None:
        """The held process ended on its own: count the crash of a resident provider, drop the process and reap it."""
        held.current = False
        self._process = None
        if self._manifest.resident:
            self._crashes += 1
            self._unavailable = self._crashes >= 2  # noqa: PLR2004 - FR-027: the second crash
        self._close_in_background(held.connection)

    def _adopt(self, started: Connection | ProviderFailure) -> ProviderLease:
        if isinstance(started, ProviderFailure):
            return ProviderLease(None, None, started)
        with self._lock:
            if not self._closed:
                self._process = _Process(started, leases=1)
                return ProviderLease(self, self._process, None, _started=True)
        started.close()
        return ProviderLease(
            None, None, host_failure(PROVIDER_EXITED, f"the host closed the provider {self.name}")
        )

    # ---- what a lease and its calls tell back

    def use_of(self, connection: Connection, *, started: bool) -> ProviderUse:
        return ProviderUse(
            str(self._manifest.name),
            str(self._manifest.version),
            connection.negotiated.code_digest,
            started,
        )

    def request_begins(self, process: _Process) -> None:
        with self._lock:
            process.in_flight += 1

    def request_ends(self, process: _Process) -> None:
        with self._lock:
            process.in_flight -= 1
        self._shut_down_if_idle(process)

    def lease_ends(self, process: _Process) -> None:
        with self._lock:
            process.leases -= 1
        self._shut_down_if_idle(process)

    def _shut_down_if_idle(self, process: _Process) -> None:
        """A provider that isn't resident goes once no lease is held and no request is in flight (FR-026). A
        resident one stays up: a crash of it is counted at the next lease."""
        if self._manifest.resident:
            return
        with self._lock:
            if not (process.current and process.leases == 0 and process.in_flight == 0):
                return
            process.current = False
            if self._process is process:
                self._process = None
        self._close_in_background(process.connection)

    # ---- closing

    def _close_in_background(self, connection: Connection) -> None:
        closer = threading.Thread(target=connection.close, name="provider-idle-close", daemon=True)
        with self._closers_lock:
            self._closers = [each for each in self._closers if each.is_alive()]
            self._closers.append(closer)
        closer.start()

    def close(self) -> None:
        """The host closes: the provider is shut down whether resident or not, and every shutdown that runs in the
        background is waited for. Idempotent."""
        with self._lock:
            self._closed = True
            held, self._process = self._process, None
            if held is not None:
                held.current = False
        if held is not None:
            held.connection.close()
        with self._closers_lock:
            closers = list(self._closers)
        for closer in closers:
            closer.join(CLOSE_JOIN_SECONDS)
