# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The providers each call used, kept for the provenance step (spec 010, FR-066; spec 011, FR-051).

A tool body that called a provider gives the host the ``ProviderUse`` of each provider the call used. The provenance
step then asks, once per call and by the call's id, for the name and version of the registered manifest and the code
digest and runtime report of the process that served the call. The host keeps the uses of the last
``CALLS_KEPT`` calls and drops the oldest, so a long session holds a bounded few."""

from __future__ import annotations

import threading
from collections import OrderedDict
from collections.abc import Iterable, Sequence
from typing import TYPE_CHECKING, Protocol

from benchhand_core.middleware.provenance import RegisteredProvider
from benchhand_core.providers.residency import LeasedCall, ProviderLease, ProviderUse

if TYPE_CHECKING:
    from benchhand_core.middleware.step import ToolReport

CALLS_KEPT = 256
"""How many calls' uses the host keeps: the provenance step reads a call's uses as the call ends."""


class UseLedger:
    """The ``ProviderUse`` of each provider the recent calls used, by call id, behind one lock."""

    def __init__(self, kept: int = CALLS_KEPT) -> None:
        self._kept = kept
        self._lock = threading.Lock()
        self._calls: OrderedDict[str, tuple[ProviderUse, ...]] = OrderedDict()

    def record(self, call_id: str, uses: Iterable[ProviderUse]) -> None:
        """Keep ``uses`` as the providers the call ``call_id`` used, replacing any kept for it."""
        with self._lock:
            self._calls[call_id] = tuple(uses)
            self._calls.move_to_end(call_id)
            while len(self._calls) > self._kept:
                self._calls.popitem(last=False)

    def provider_use(self, call_id: str, name: str) -> RegisteredProvider | None:
        """The provider ``name`` as the call ``call_id`` used it, or None when the call reported no such use. A
        provider that reported no code digest has none here: the stamp carries no placeholder (FR-029)."""
        with self._lock:
            uses = self._calls.get(call_id, ())
        use = next((each for each in uses if each.name == name), None)
        if use is None:
            return None
        return RegisteredProvider(use.name, use.version, use.code_digest, use.runtime)


class UseRecorder(Protocol):
    """Where a call's provider uses are kept for the provenance step: ``ProviderHost.record_uses``."""

    def record_uses(self, call_id: str, uses: Sequence[ProviderUse]) -> None: ...


def report_cold_start(report: ToolReport, lease: ProviderLease) -> None:
    """Report to the call's ``report``, before the request on ``lease`` goes out, that the leased provider started
    cold for it: a body that raises after that, as when the lease's release can't stop the provider, still gives a
    cold result, and the provenance doesn't list a provider until a request went out to it (bead bhn-78259)."""
    use = lease.cold_start()
    if use is not None:
        report.started_cold(use)


def report_sent(host: UseRecorder, report: ToolReport, pending: LeasedCall) -> None:
    """Report the uses of the request ``pending`` as soon as it went out, before its wait: the host keeps them for
    the stamp and ``report`` lists them, a cold start reported already counted once. A request never sent credits
    no provider (bead bhn-78259)."""
    if not pending.dispatched:
        return
    host.record_uses(report.context.call_id, pending.uses)
    for use in pending.uses:
        report.used(use)
