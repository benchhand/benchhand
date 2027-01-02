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
it afterwards. Each folder from the project folder down is opened with no link followed, so a linked ``.benchhand``,
``work`` or ``kernel`` folder sends no scratch or provider output elsewhere: it is ``kernel.work_refused``, and
nothing is made. ``with_request_root`` turns that refusal into the tool's error envelope. The tool prepares each
destination before it sends (``kernel.staging.prepare_destinations``)."""

from __future__ import annotations

import contextlib
import os
import shutil
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from benchhand_core.kernel import estimate
from benchhand_core.kernel.common import error_envelope
from benchhand_core.kernel.staging import new_request_root
from benchhand_core.middleware import Envelope
from benchhand_core.middleware.step import CallState
from benchhand_core.providers import ProviderFailure, ProviderHost, ProviderUse
from benchhand_core.providers.calls import HookOutcome, PendingCall, failed, missing_hook
from benchhand_core.providers.diagnostics import PROVIDER_TIMEOUT, host_failure
from benchhand_core.providers.uses import report_cold_start, report_sent
from benchhand_core.record.finding import error
from benchhand_core.storage.inside import LinkedFolderError, open_folder_below

__all__ = [
    "CLEANUP_RESERVE_S",
    "KERNEL_PROVIDERS",
    "BoundHostLink",
    "HostLink",
    "KernelLink",
    "KernelReply",
    "WorkRefusedError",
    "request_root",
    "with_request_root",
]

KERNEL = "kernel"
KERNEL_PROVIDERS = ("kernel-build123d", "kernel-cadquery")
"""The providers a kernel tool asks, in order: build123d is the default kernel (FR-010)."""
WORK_FOLDER = (".benchhand", "work", "kernel")
"""The kernel work folder's names below the project folder."""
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


class WorkRefusedError(Exception):
    """A folder on the way to the kernel work folder is a link or not a folder: ``kernel.work_refused``."""


def _work_folder(root: Path) -> Path:
    """``.benchhand/work/kernel/`` of the project folder ``root``, each folder from ``root`` down opened with no link
    followed and a missing one made. ``WorkRefusedError`` for a link or a file at one of the names, before anything
    is made below it."""
    try:
        fd = open_folder_below(root, WORK_FOLDER, create=True, sync_above=True)
    except (ValueError, LinkedFolderError) as refused:
        message = f"the kernel work folder isn't a folder below the project, with no link: {refused}"
        raise WorkRefusedError(message[:4000]) from None
    if fd is not None:  # None only for a missing folder, and each one was made
        os.close(fd)
    return root.joinpath(*WORK_FOLDER)


@contextlib.contextmanager
def request_root(root: Path) -> Iterator[Path]:
    """A fresh, empty request root below the project folder ``root``'s ``.benchhand/work/kernel/``, removed on exit
    with what is in it. ``WorkRefusedError`` when a folder on the way is a link."""
    folder = Path(new_request_root(_work_folder(root)))
    try:
        yield folder
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def with_request_root(root: Path, tool: str, run: Callable[[Path], Envelope]) -> Envelope:
    """``run`` over a fresh request root of the project folder ``root``, or, when the work folder is a link, the error
    envelope of ``tool`` with ``kernel.work_refused``: nothing was made and nothing is sent."""
    with contextlib.ExitStack() as stack:
        try:
            out_dir = stack.enter_context(request_root(root))
        except WorkRefusedError as refused:
            return error_envelope(
                [error("kernel.work_refused", ".benchhand/work/kernel", str(refused), subject=tool)]
            )
        return run(out_dir)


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
        """Send one kernel call, admitted by the host (``ProviderHost.admit``) before the kernel is chosen and for the
        whole call: the choice, the inputs it opens and the lease all read one launch of each provider, as no launch
        change is adopted until the call ends (PR #1804 review r1)."""
        try:
            with self._host.admit():
                return self._admitted(call, hook_id, out_dir, input_value)
        except ProviderFailure as refused:  # the admission's refusal: a changed file, or a change held back
            return KernelReply(failed(refused), "")

    def _admitted(
        self, call: CallState, hook_id: str, out_dir: Path, input_value: dict[str, Any]
    ) -> KernelReply:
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
            report_cold_start(call.report, lease)
            pending = lease.call(f"{KERNEL}/{hook_id}", params)
            report_sent(self._host, call.report, pending)
            outcome = _within_budget(call, pending)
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
