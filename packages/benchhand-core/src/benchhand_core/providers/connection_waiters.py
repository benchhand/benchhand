# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A provider connection's requests in flight: the waiter and pending entries, their frames, budgets and failures.

Split out of `benchhand_core.providers.connection`, which re-exports every name here that its callers use."""

from __future__ import annotations

import copy
import logging
import math
import select
import threading
from collections.abc import Callable
from concurrent.futures import Future, InvalidStateError
from contextlib import suppress
from dataclasses import dataclass
from typing import IO, Any, Literal, Protocol

from benchhand_provider import contract

from benchhand_core.providers import sinks, wire
from benchhand_core.providers.deadlines import DEADLINE_KEY, Timer
from benchhand_core.providers.delivery import callbacks_run
from benchhand_core.providers.diagnostics import (
    INTERNAL_ERROR,
    PROVIDER_EXITED,
    PROVIDER_PROTOCOL_VIOLATION,
    PROVIDER_TIMEOUT,
    ProviderFailure,
    host_failure,
    provider_failure,
)

log = logging.getLogger("benchhand.providers")

READER_JOIN_SECONDS = 2.0  # for the reader to see its pipe close
STDERR_SETTLE_SECONDS = 0.5  # for the stderr reader to deliver what the provider wrote before it ended
EXIT_OBSERVE_SECONDS = 1.0  # for a provider whose output ended inside a frame to be seen to end

DROPPED_NAME_BYTES = 80  # the longest unknown method name kept, and logged
DROPPED_NAMES = 64  # how many unknown method names are kept
WRITABLE_POLL_SECONDS = 0.05  # how often a request whose first bytes don't fit the pipe checks it again

LOG_LEVELS = {
    "debug": logging.DEBUG,
    "info": logging.INFO,
    "warning": logging.WARNING,
    "error": logging.ERROR,
}
# The levels of MCP logging, lowest first. The four of `$/log` are among them.
MCP_LEVELS = ("debug", "info", "notice", "warning", "error", "critical", "alert", "emergency")
HOST_VERSION = "0"  # STUB(bhn-mol-psm3.1): the host's version string, for `initialize`'s host.version
CRASHED = "crashed"  # `Connection.ending`: the provider's process ended on its own
ENDED_BY_HOST = "ended-by-host"  # `Connection.ending`: the host closed it or killed its group


@dataclass(frozen=True)
class HookRequest:
    """One call of a declared hook: its kind and id, and the params of its contract (FR-063: the host carries them
    as they are)."""

    kind: str
    hook_id: str
    params: dict[str, Any]


ProgressCallback = Callable[[dict[str, Any]], None]
McpLogSink = Callable[[str, str], None]


class SlotWatch(Protocol):
    """What a caller hears of a hook request's wait for one of the provider's `maxInFlight` slots, and of its send,
    so it can tell the wait from the request's run (bead bhn-1zdp5). Each runs on a host thread, the caller's or the
    sender's, and must return at once: `sent` runs under the connection's lock, so it only notes the time. What one
    raises is logged and goes no further."""

    def queued(self) -> None:
        """The request found no free slot and waits for one."""
        ...

    def admitted(self) -> None:
        """A request that waited took a slot. It may still end unsent, as when its deadline passes first."""
        ...

    def sent(self) -> None:
        """The request's first bytes went out to the provider, whether it waited or not: it is on the wire."""
        ...


def watch_event(watch: SlotWatch | None, event: Literal["queued", "admitted", "sent"]) -> None:
    """Tell ``watch`` of ``event`` as a callback of the caller's: what it raises is logged."""
    if watch is None:
        return
    try:
        with callbacks_run():
            getattr(watch, event)()
    except Exception:
        log.exception("the slot watch's %s raised", event)


@dataclass(eq=False)
class _Waiter:
    """A hook request that is admitted or queued: where its answer goes and what it holds once it is sent."""

    request: HookRequest
    future: Future[Any]
    out_dir: str | None
    progress: ProgressCallback | None
    method: str = ""
    seconds: float = 0.0  # the deadline, from the call
    due: float = 0.0  # when it passes, on the clock of the deadlines
    timer: Timer | None = None  # the deadline's
    grace: Timer | None = None  # the cancel grace's, once a cancel went out
    cutoff: Timer | None = None  # with a reply headroom: when only the headroom is left
    stop: ProviderFailure | None = (
        None  # how the request ends when it is stopped: nothing is sent after it is set
    )
    pending: _Pending | None = None  # set once it is registered, as its first bytes go out
    on_result: Callable[[Any], Any] | None = None
    headroom: float | None = None  # the reply headroom: with it, the send budget goes in `input.budget_s`
    cap: float | None = None  # the most the send budget may be
    watch: SlotWatch | None = None  # told when the request waits for a slot, and when it takes one
    deadline: bool = False  # the provider listed `deadline`: its seconds left go in `deadlineSeconds`
    queued_at: float = 0.0  # when the call was made, on the monotonic clock, for its metrics
    sent_at: float | None = None  # when its first byte went out, on the monotonic clock; None while unsent

    def went_out(self, at: float) -> None:
        """Its first bytes went out at ``at``, on the monotonic clock: the one point it counts as sent, for its
        metrics (``sent_at``) and for its watch (``SlotWatch.sent``). Runs under the connection's lock."""
        self.sent_at = at
        watch_event(self.watch, "sent")


@dataclass
class _Pending:
    method: str
    future: Future[Any]
    on_result: Callable[[Any], Any] | None = None
    hook: bool = False  # a hook request holds a slot and its outDir until it is answered
    out_dir: str | None = None
    progress: ProgressCallback | None = None
    fraction: float | None = None
    request_id: int | None = None  # set once it is registered, as its first bytes go out
    waiter: _Waiter | None = None  # the hook request that this entry sends
    deferred: list[Callable[[], None]] | None = None  # a sender's: where its failure goes, to run later


def message_kind(value: Any) -> str | None:
    """Which handler reads a message: `request`, `notification`, `response` or `error`; None for the rest."""
    if not isinstance(value, dict):
        return None
    if "method" in value:
        return "request" if "id" in value else "notification"
    if "result" in value:
        return "response"
    return "error" if "error" in value else None


def _wait_writable(stream: IO[bytes], seconds: float) -> None:
    poller = select.poll()
    poller.register(stream.fileno(), select.POLLOUT)
    poller.poll(seconds * 1000)


def _fail(future: Future[Any], failure: ProviderFailure) -> None:
    """Fail `future` unless it is complete already: a path that comes second gives way and doesn't raise. Its done
    callbacks, the caller's, run here, marked as such."""
    with suppress(InvalidStateError), callbacks_run():
        future.set_exception(failure)


def snapshot_params(params: dict[str, Any]) -> dict[str, Any]:
    """A copy of a request's params, so that a change the caller makes after `call()` changes nothing that is
    sent or checked. A value that can't be copied isn't JSON either: the original is kept, and the schema check
    refuses it."""
    try:
        return copy.deepcopy(params)
    except Exception:
        return params


def _closed_failure() -> ProviderFailure:
    return host_failure(PROVIDER_EXITED, "the connection was closed")


def _handshake_timeout() -> ProviderFailure:
    return host_failure(PROVIDER_TIMEOUT, "the provider didn't complete initialize in time")


def _remade(entry: _Pending) -> bool:
    """Whether the frame of `entry` is made again at its write: a hook request with a reply headroom, whose send
    budget is read off the clock then, or one that carries its deadline, read off the clock too."""
    return entry.waiter is not None and (entry.waiter.headroom is not None or entry.waiter.deadline)


def _message_maker(method: str, params: Any) -> Callable[[int], dict[str, Any]]:
    """The request of the host's own `method`, for the id it is given."""

    def message(request_id: int) -> dict[str, Any]:
        body = {"jsonrpc": "2.0", "id": request_id, "method": method}
        return {**body, "params": params} if params is not None else body

    return message


def _in_turn(settles: list[Callable[[], None]]) -> Callable[[], None]:
    """One step that runs `settles` in turn."""

    def run() -> None:
        for settle in settles:
            settle()

    return run


def _started(target: Callable[[], None]) -> bool:
    """Whether a sender thread running `target` started."""
    try:
        threading.Thread(target=target, name="provider-send", daemon=True).start()
    except RuntimeError:
        log.exception("the host couldn't start a thread to send the queued requests")
        return False
    return True


def _each_on_its_own_thread(settles: list[Callable[[], None]]) -> None:
    """Run each of `settles` on a thread of its own, so a callback that one of them runs, and that waits for
    another future, can't hold that future back."""
    for settle in settles:
        threading.Thread(target=settle, name="provider-outcome", daemon=True).start()


def _timeout_of(waiter: _Waiter) -> ProviderFailure:
    return host_failure(
        PROVIDER_TIMEOUT,
        f"the hook {waiter.method} passed its deadline of {waiter.seconds:g} s",
        detail={DEADLINE_KEY: waiter.seconds},
    )


def _headroom_timeout(waiter: _Waiter, left: float) -> ProviderFailure:
    return host_failure(
        PROVIDER_TIMEOUT,
        f"the hook {waiter.method} had {max(left, 0.0):.3g} s left of its deadline of {waiter.seconds:g} s, no more "
        f"than its reply headroom of {waiter.headroom:g} s: nothing was sent",
        detail={DEADLINE_KEY: waiter.seconds},
    )


BUDGET_FIELD = (
    "budget_s"  # where a request with a reply headroom carries its send budget, in `input` (spec 016)
)
DEADLINE_FIELD = "deadlineSeconds"  # where a request carries the seconds left on its deadline (schema 2.41.0)


def _seconds_above_zero(name: str, value: float | None) -> float | None:
    """`value` as a built-in float, so that the arithmetic on it later can't fail after admission, or None when
    it is None. Refuses, with nothing sent, one that isn't a number of seconds above 0."""
    if value is None:
        return None
    if isinstance(value, int | float) and not isinstance(value, bool):
        with suppress(OverflowError):
            seconds = float(value)
            if math.isfinite(seconds) and seconds > 0:
                return seconds
    raise provider_failure(INTERNAL_ERROR, f"{name} must be a finite number of seconds above 0")


def _checked_budget_ask(
    params: dict[str, Any], headroom: float | None, cap: float | None
) -> tuple[float | None, float | None]:
    """The reply headroom and the budget cap as built-in floats. Refuses, with nothing sent, one that isn't a
    number above 0, a cap without a headroom, or a headroom for params whose `input` isn't an object that can
    carry the budget."""
    headroom = _seconds_above_zero("reply_headroom", headroom)
    cap = _seconds_above_zero("budget_cap", cap)
    if cap is not None and headroom is None:
        raise provider_failure(
            INTERNAL_ERROR, "a budget_cap caps the send budget, which only a reply_headroom asks for"
        )
    if headroom is not None and not isinstance(params.get("input"), dict):
        raise provider_failure("invalid-params", "a request with a reply headroom needs an input object")
    return headroom, cap


def _budgeted(waiter: _Waiter, left: float) -> dict[str, Any]:
    """The params to send: the request's, with the `left` seconds in `deadlineSeconds` when the provider listed
    `deadline`, and, when it has a reply headroom, the send budget in `input`."""
    params = waiter.request.params
    if waiter.deadline:
        params = {**params, DEADLINE_FIELD: left}
    if waiter.headroom is None:
        return params
    budget = left - waiter.headroom
    if waiter.cap is not None:
        budget = min(budget, waiter.cap)
    return {**params, "input": {**params["input"], BUDGET_FIELD: budget}}


def _fail_unsent(waiting: list[_Waiter], failure: ProviderFailure) -> None:
    """Fail the waiters taken out of the queue; a cancelled one stays cancelled."""
    for waiter in waiting:
        if waiter.future.set_running_or_notify_cancel():
            _fail(waiter.future, failure)


def _log_ignored(request_id: Any) -> None:
    if request_id is None:
        log.warning("the provider sent an error with no id: ignored")
    else:
        log.warning("the provider answered request %d, which isn't pending: ignored", request_id)


def _no_kind(value: Any) -> ProviderFailure:
    """The violation of a message that is no request, notification or response, with the schema path."""
    _, found = contract.receive("", value)
    if found:
        return wire.violation_failure(found, "the message")
    return host_failure(PROVIDER_PROTOCOL_VIOLATION, "the message is no request, notification or response")


def provider_error_failure(error: dict[str, Any]) -> ProviderFailure:
    """A provider's own error as a failure with the code `provider.<name>` (FR-065)."""
    data = error["data"]
    return provider_failure(
        data["code"],
        sinks.cap(error["message"], sinks.ERROR_MESSAGE_BYTES),
        detail=sinks.error_extras(data),
    )
