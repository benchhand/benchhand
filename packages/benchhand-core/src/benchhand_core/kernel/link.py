# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""How a kernel tool reaches a kernel provider's hook (spec 016, FR-053, FR-055, FR-065; spec 010).

``KernelLink.send`` makes one ``kernel/<hook>`` request with the ``input`` the tool built and the request root it
made, and answers with the hook's outcome and the providers the call used. It never raises for a provider that
isn't there or a request that fails: the outcome holds the failure as a value, UNKNOWN, and the tool ends in an error
with its finding first, never a result.

``HostLink`` is the link over spec 010's ``ProviderHost``: the provider is the first of ``kernel-build123d`` and
``kernel-cadquery`` that the host lists and can run, the files it opens through the call's step interface first, and
one lease for the one request. Which kernel serves is a fixed order, so the same inputs give the same bytes: both
kernels read a part as STEP through OCCT (research R17), so either serves any version.

A call runs within spec 011's 30 s long-call threshold (FR-011): the tool estimated its work under it before sending.
``HostLink`` waits for the provider until one body deadline, ``CLEANUP_RESERVE_S`` short of the 30 s since the call
began. A provider that hasn't answered by then is cancelled, and the call ends with ``infra.provider.timeout``, never
a result: not even one that settles after the wait expired. The cancel is given at most the reserve to end, so the
call returns by the 30 s whether the provider stops or ignores the cancel (its group is then killed after the cancel
grace, on the host's own timer).

``request_root`` makes the fresh folder a request's destinations lie under, below ``.benchhand/work/``, and removes
it afterwards. The tool prepares each destination before it sends (``kernel.staging.prepare_destinations``)."""

from __future__ import annotations

import contextlib
import shutil
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from benchhand_core.kernel import estimate
from benchhand_core.kernel.staging import new_request_root
from benchhand_core.middleware.step import CallState
from benchhand_core.providers import ProviderFailure, ProviderHost, ProviderUse
from benchhand_core.providers.calls import HookOutcome, PendingCall, failed, missing_hook
from benchhand_core.providers.diagnostics import PROVIDER_TIMEOUT, host_failure
from benchhand_core.storage.atomic import make_dirs
from benchhand_core.storage.layout import ProjectLayout

__all__ = [
    "CLEANUP_RESERVE_S",
    "KERNEL_PROVIDERS",
    "BoundHostLink",
    "HostLink",
    "KernelLink",
    "KernelReply",
    "request_root",
]

KERNEL = "kernel"
KERNEL_PROVIDERS = ("kernel-build123d", "kernel-cadquery")
"""The providers a kernel tool asks, in order: build123d is the default kernel (FR-010)."""
_WORK_UNIT = "kernel"
CLEANUP_RESERVE_S = 1.0
"""What a call's 30 s keep after the body deadline for the cancel of a provider still working to end."""


@dataclass(frozen=True)
class KernelReply:
    """What one request came to: the hook's ``outcome``, the registered name of the ``provider`` asked (empty when
    none is available) and the providers the call ``uses``."""

    outcome: HookOutcome
    provider: str
    uses: tuple[ProviderUse, ...] = ()


class KernelLink(Protocol):
    """The way a tool reaches a kernel provider."""

    def send(self, call: CallState, hook_id: str, out_dir: Path, input_value: dict[str, Any]) -> KernelReply:
        """One ``kernel/<hook_id>`` request with ``input_value`` and ``out_dir`` as its ``outDir``."""
        ...


@contextlib.contextmanager
def request_root(layout: ProjectLayout) -> Iterator[Path]:
    """A fresh, empty request root below ``.benchhand/work/kernel/``, removed on exit with what is in it."""
    parent = layout.work(_WORK_UNIT)
    make_dirs(parent)
    folder = Path(new_request_root(parent))
    try:
        yield folder
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def _within_budget(call: CallState, pending: PendingCall) -> HookOutcome:
    """The outcome of ``pending`` by the body deadline, ``CLEANUP_RESERVE_S`` short of ``LONG_CALL_S`` since the call
    began. A call still running then is cancelled and ends with ``infra.provider.timeout``, whatever it settles to
    later; the wait for the cancel's end takes at most the reserve."""
    end = call.facts.started + estimate.LONG_CALL_S
    try:
        return pending.result(max(end - CLEANUP_RESERVE_S - time.monotonic(), 0.0))
    except TimeoutError:
        pass
    if pending.cancel():
        with contextlib.suppress(
            TimeoutError
        ):  # a provider that ignores the cancel is killed on the host's timer
            pending.result(max(end - time.monotonic(), 0.0))
    message = f"the kernel call ran past the {estimate.LONG_CALL_S:.0f} s a call may run, so it was cancelled"
    return failed(host_failure(PROVIDER_TIMEOUT, message))


class HostLink:
    """The link over ``host``."""

    def __init__(self, host: ProviderHost) -> None:
        self._host = host

    def _chosen(self) -> str | None:
        for name in KERNEL_PROVIDERS:
            if not isinstance(self._host.provider(name), ProviderFailure):
                return name
        return None

    def send(self, call: CallState, hook_id: str, out_dir: Path, input_value: dict[str, Any]) -> KernelReply:
        name = self._chosen()
        if name is None:
            return KernelReply(missing_hook(KERNEL, hook_id), "")
        try:
            opened = self._host.open_inputs(call.report, [name])
        except ProviderFailure as failure:
            return KernelReply(failed(failure), name)
        lease = self._host.lease(name, report=call.report, inputs=opened)
        if lease.failure is not None:
            return KernelReply(failed(lease.failure), name)
        params = {"projectRoot": str(self._host.project_root), "outDir": str(out_dir), "input": input_value}
        with lease:
            pending = lease.call(f"{KERNEL}/{hook_id}", params)
            outcome = _within_budget(call, pending)
        self._host.record_uses(call.context.call_id, pending.uses)
        for use in pending.uses:
            call.report.provider(use.name)
        return KernelReply(outcome, name, tuple(pending.uses))


class BoundHostLink:
    """The link over the host ``hosts`` makes for the call's project, made once for it: a server whose session
    ``project.open`` bound after start has no host of the start. A call with no project, or whose project has no
    host, reaches no kernel provider."""

    def __init__(self, hosts: Callable[[Path], ProviderHost | None]) -> None:
        self._hosts = hosts

    def send(self, call: CallState, hook_id: str, out_dir: Path, input_value: dict[str, Any]) -> KernelReply:
        root = call.context.project_root
        host = None if root is None else self._hosts(root.resolve())
        if host is None:
            return KernelReply(missing_hook(KERNEL, hook_id), "")
        return HostLink(host).send(call, hook_id, out_dir, input_value)
