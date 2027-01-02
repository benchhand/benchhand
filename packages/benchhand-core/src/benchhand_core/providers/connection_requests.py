# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A provider connection's request lifecycle: admission, the queue, deadlines, the sender's turn and the frame it writes.

`Connection` binds each function here as its method of the same name (spec 010, FR-022, FR-075)."""

from __future__ import annotations

import functools
import time
from collections.abc import Callable
from contextlib import suppress
from typing import TYPE_CHECKING, Any

from benchhand_provider import contract, framing

from benchhand_core import telemetry
from benchhand_core.providers import deadlines as timers
from benchhand_core.providers import negotiation, wire
from benchhand_core.providers.admission import busy_out_dir
from benchhand_core.providers.connection_waiters import (
    HOST_VERSION,
    WRITABLE_POLL_SECONDS,
    _closed_failure,
    _each_on_its_own_thread,
    _fail,
    _fail_unsent,
    _handshake_timeout,
    _headroom_timeout,
    _in_turn,
    _Pending,
    _remade,
    _started,
    _timeout_of,
    _Waiter,
    log,
    watch_event,
)
from benchhand_core.providers.diagnostics import (
    DISPLACED_BY,
    INTERNAL_ERROR,
    PROVIDER_EXITED,
    REQUEST_CANCELLED,
    ProviderFailure,
    host_failure,
    provider_failure,
)

if TYPE_CHECKING:
    from benchhand_core.providers.connection import Connection


def _admit(self: Connection, waiter: _Waiter) -> bool:
    """Take a slot for `waiter`, or queue it. Raises when the connection ended, the `outDir` is taken or the
    queue is full. Whether it holds a slot."""
    with self._lock:
        if self._terminal is not None:
            raise self._terminal
        if self._closing:
            raise _closed_failure()
        if waiter.out_dir is not None and waiter.out_dir in self._out_dirs:
            raise busy_out_dir(waiter.out_dir)
        admission = self._admission
        assert admission is not None  # set by initialize, which a ready connection has completed
        admitted = admission.arrive(waiter)
        self._out_dirs.add(waiter.out_dir)
        return admitted


def _check_queued(self: Connection, waiter: _Waiter) -> None:
    """A request that waits is judged now, so that its failure is its caller's at once and not a surprise
    when a slot frees. The id is a stand-in: the real one is assigned when it is sent. A request with a reply
    headroom is checked against its schema only: its send budget isn't known until it is sent, so its size
    is checked on the frame made at its write (`_fresh_frame`)."""
    try:
        self._encode(self._request_message(1, waiter, waiter.seconds), sized=waiter.headroom is None)
    except ProviderFailure:
        self._withdraw(waiter, None)
        self._disarm(waiter)
        raise


def _arm(self: Connection, waiter: _Waiter) -> None:
    """Start the deadline of a request that was admitted or queued, due when it was called for. It is over
    with the request."""
    with self._lock:
        self._live[waiter.future] = waiter
    remaining = waiter.due - self._deadlines.now()
    waiter.timer = self._deadlines.schedule(remaining, lambda: self._deadline_passed(waiter))
    if waiter.headroom is not None:
        waiter.cutoff = self._deadlines.schedule(
            remaining - waiter.headroom, lambda: self._cutoff_passed(waiter)
        )
    waiter.future.add_done_callback(lambda _: self._disarm(waiter))


def _disarm(self: Connection, waiter: _Waiter) -> None:
    """The request is over: its timers have nothing left to do."""
    for timer in (waiter.timer, waiter.grace, waiter.cutoff):
        if timer is not None:
            timer.cancel()
    with self._lock:
        self._live.pop(waiter.future, None)


def _deadline_passed(self: Connection, waiter: _Waiter) -> None:
    """The deadline of a request passed. It fails unsent when it hasn't been sent, and is cancelled when it has."""
    self._stop_request(waiter, _timeout_of(waiter))


def _cutoff_passed(self: Connection, waiter: _Waiter) -> None:
    """No more than the reply headroom is left on a request's deadline. It fails unsent when it hasn't been
    sent; one on the wire runs on to its deadline."""
    self._stop_request(waiter, _headroom_timeout(waiter, waiter.headroom or 0.0), unsent_only=True)


def _stopped(self: Connection, waiter: _Waiter) -> ProviderFailure | None:
    """How a request that mustn't be sent ends, or None while it may be: it was stopped, or its deadline is
    behind on the clock though its timer's action hasn't run yet, which stops it now, or no more than its reply
    headroom is left, which leaves no send budget, or its caller's stop flag reads true. It is asked only before the
    first byte. The caller holds the lock."""
    if waiter.stop is None:
        left = waiter.due - self._deadlines.now()
        if left <= 0:
            waiter.stop = _timeout_of(waiter)
        elif waiter.headroom is not None and left <= waiter.headroom:
            waiter.stop = _headroom_timeout(waiter, left)
        elif waiter.stopped is not None and waiter.stopped():
            waiter.stop = provider_failure(
                REQUEST_CANCELLED, "the caller stopped the request before it was sent"
            )
    return waiter.stop


def _stop_request(
    self: Connection, waiter: _Waiter, outcome: ProviderFailure, *, unsent_only: bool = False
) -> None:
    """End a request with `outcome`: at once and unsent while it waits for a slot or hasn't gone out, else,
    unless `unsent_only`, after `$/cancelRequest` and the cancel grace, unless the provider answers first
    (FR-020)."""
    with self._lock:
        if waiter.future.done() or waiter.stop is not None:
            return
        if unsent_only and waiter.pending is not None:
            return  # its first bytes went out
        waiter.stop = outcome
        unsent, launch = self._unqueue(waiter)
        entry = waiter.pending
        sent = entry is not None and self._pending.get(entry.request_id or 0) is entry
    if launch:
        self._launch_sender()
    if unsent:
        _fail_unsent([waiter], outcome)
    elif sent:
        assert entry is not None and entry.request_id is not None
        self._cancel_in_flight(waiter, entry.request_id)


def _cancel_in_flight(self: Connection, waiter: _Waiter, request_id: int) -> None:
    """`$/cancelRequest` for a request on the wire, with the grace timer started first: the kill doesn't wait
    for the write, which may block on a provider that stopped reading."""
    waiter.grace = self._deadlines.schedule(
        timers.CANCEL_GRACE_SECONDS, lambda: self._grace_over(waiter, request_id)
    )
    message = {"jsonrpc": "2.0", "method": "$/cancelRequest", "params": {"id": request_id}}
    with suppress(ProviderFailure):  # the connection ended, which fails the request
        self._write("Notification", message, wire.params_payload("$/cancelRequest"))


def _grace_over(self: Connection, waiter: _Waiter, request_id: int) -> None:
    """The cancel grace of a request ran out. When the request is still pending, the provider didn't stop: its
    group is killed, every other request fails with `provider-exited`, and this one ends with its own
    outcome, once the group is gone (FR-020, FR-023)."""
    with self._lock:
        entry = self._pending.get(request_id)
        if entry is None or entry is not waiter.pending:
            return  # answered during the grace, or the connection ended
        del self._pending[request_id]
    outcome = waiter.stop
    assert outcome is not None
    log.warning(
        "the provider didn't stop request %d within %s s of its cancel: its group is killed",
        request_id,
        timers.CANCEL_GRACE_SECONDS,
    )
    displaced = host_failure(
        PROVIDER_EXITED,
        f"the provider was killed: request {request_id} didn't stop within {timers.CANCEL_GRACE_SECONDS:g} s "
        "of its cancel",
        detail={DISPLACED_BY: request_id},
    )
    _, settles = self._end_owing(displaced, kill=True, settle=True)
    outcome.stderr_tail = self._stderr_tail()
    _each_on_its_own_thread([lambda: _fail(waiter.future, outcome), *settles])


def _unqueue(self: Connection, waiter: _Waiter) -> tuple[bool, bool]:
    """Take `waiter` out of the queue, or out of the handoffs with its slot given on, so that it retires at
    once without waiting for the requests before it. Whether it was there, and whether a sender must start for
    the waiter that took its slot. The caller holds the lock."""
    if self._admission is not None and self._admission.withdraw(waiter):
        self._out_dirs.discard(waiter.out_dir)
        return True, False
    if waiter in self._handoffs:
        self._handoffs.remove(waiter)
        return True, self._free_slot(waiter.out_dir)
    return False, False


def _release(self: Connection, out_dir: str | None) -> None:
    """A request that held a slot is over: give its `outDir` back and hand the slot to the next waiter, or
    tell a close that waits for one."""
    with self._lock:
        launch = self._free_slot(out_dir)
    if launch:
        self._launch_sender()


def _free_slot(self: Connection, out_dir: str | None) -> bool:
    """Give `out_dir` and its slot back. The next waiter takes the slot and joins the handoffs, which one
    sender thread sends in the order they queued: the reader, which frees most slots, mustn't block on a write
    while the provider blocks on writing to it. Whether a sender must start, which the caller does once it
    holds no lock. The caller holds the lock."""
    self._out_dirs.discard(out_dir)
    if self._admission is None or self._terminal is not None:
        return False
    successor = self._admission.leave()
    self._slot_freed.notify_all()
    if successor is None:
        return False
    self._handoffs.append(successor)
    if self._sending:
        return False
    self._sending = True
    return True


def _launch_sender(self: Connection) -> None:
    """Start a sender for the handoffs; the caller has set `_sending`. When no thread can start, each handoff
    gives its slot on and fails with `internal-error`, and a sender starts for the waiters that took the
    slots, until one starts or none is left. The failures come last, once the queue has moved on."""
    stranded: list[_Waiter] = []
    while not _started(self._run_sender):
        with self._lock:
            self._sending = False
            batch = list(self._handoffs)
            self._handoffs.clear()
            launch = [self._free_slot(waiter.out_dir) for waiter in batch]
        stranded += batch
        if not any(launch):
            break
    _fail_unsent(
        stranded, provider_failure(INTERNAL_ERROR, "the host couldn't start a thread to send the request")
    )


def _run_sender(self: Connection) -> None:
    """The sender: the handoffs, one at a time in the order they queued, each written whole before the next
    takes the write lock. It completes no future while it is the sender: a handoff that fails is settled only
    once its slot went on and another thread took over the handoffs, so a callback that waits for a later
    request can't hold that request back."""
    while (waiter := self._next_handoff()) is not None:
        watch_event(waiter.watch, "admitted")  # every handoff waited in the queue; it isn't sent yet
        owed: list[Callable[[], None]] = []
        with suppress(ProviderFailure):
            self._send_request(waiter, owed)
        if owed:
            self._pass_sending_on()
            _in_turn(owed)()
            return


def _next_handoff(self: Connection) -> _Waiter | None:
    """The next handoff to send, its future set running; None, with the sender done, when none is left or the
    connection ended. A handoff cancelled in the instant before gives its slot on."""
    with self._lock:
        self._in_hand = None
        while self._handoffs and self._terminal is None:
            waiter = self._handoffs.popleft()
            if waiter.future.set_running_or_notify_cancel():
                self._in_hand = waiter
                return waiter
            self._free_slot(waiter.out_dir)  # this thread is the sender, so none starts
        self._sending = False
        return None


def _pass_sending_on(self: Connection) -> None:
    """This thread stops being the sender, before it completes a future: a new one takes the handoffs."""
    with self._lock:
        self._in_hand = None
        self._sending = bool(self._handoffs) and self._terminal is None
        launch = self._sending
    if launch:
        self._launch_sender()


def _send_admitted(self: Connection, waiter: _Waiter) -> None:
    """Send a request that holds a slot. A waiter cancelled in the instant before gives its slot on; a
    failure to send gives the slot and the `outDir` back and is raised."""
    if not waiter.future.set_running_or_notify_cancel():
        self._release(waiter.out_dir)
        return
    self._send_request(waiter)


def _drain_waiters(self: Connection) -> list[_Waiter]:
    """Every waiter out of the queue, with its `outDir` given back. The caller holds the lock."""
    waiting = self._admission.drain() if self._admission is not None else []
    for waiter in waiting:
        self._out_dirs.discard(waiter.out_dir)
    return waiting


def _take_handoffs(self: Connection, failure: ProviderFailure) -> tuple[list[_Waiter], _Waiter | None]:
    """For a connection that ends: every handoff that wasn't sent, out of the handoffs with its slot and
    `outDir` given back, and the one the sender holds unsent, stopped with `failure`. That one gives its slot
    back as the sender gives it up. The caller holds the lock and drained the queue first, so the slots stay
    free, for `shutdown`."""
    handed = list(self._handoffs)
    self._handoffs.clear()
    for waiter in handed:
        self._out_dirs.discard(waiter.out_dir)
        if self._admission is not None:
            self._admission.leave()
    self._slot_freed.notify_all()
    held = self._in_hand
    if held is None or held.pending is not None:
        return handed, None  # none, or registered: it is on the wire, and pending
    held.stop = held.stop or failure
    return handed, held


def _seconds_left(self: Connection, waiter: _Waiter) -> float:
    """The seconds left on a request's deadline, read off the clock now, under the write lock. Raises how the
    request ends unsent when it was stopped or has no more than its reply headroom left."""
    with self._lock:
        left = waiter.due - self._deadlines.now()  # read first: the check after it sees no more time left
        stop = self._stopped(waiter)
        if stop is not None:
            raise stop
        return left


def _send_request(
    self: Connection, waiter: _Waiter, deferred: list[Callable[[], None]] | None = None
) -> None:
    """Send a hook request that holds a slot. With `deferred`, a failure that this send owns goes there, for
    the caller to run, and isn't completed here."""
    method = contract.hook_method(waiter.request.kind, waiter.request.hook_id)
    entry = _Pending(
        method,
        waiter.future,
        waiter.on_result,
        hook=True,
        out_dir=waiter.out_dir,
        progress=waiter.progress,
        waiter=waiter,
        deferred=deferred,
    )
    self._transmit(
        lambda request_id: self._request_message(request_id, waiter, self._seconds_left(waiter)), entry
    )


def measured(provider: str, waiter: _Waiter) -> None:
    """Record the metrics of ``provider``'s hook request ``waiter``, which ended: its wait for a slot and the write
    lock and for room in the pipe, and its time from its first byte to its end; neither for a request whose first
    byte never went out (:func:`~benchhand_core.telemetry.provider_request`). ``sent_at`` is set only once
    ``Connection._start_frame`` wrote that byte."""
    sent = waiter.sent_at
    if sent is None:
        return
    hook = f"{waiter.request.kind}/{waiter.request.hook_id}"
    telemetry.provider_request(
        provider, hook, wait_s=sent - waiter.queued_at, duration_s=time.monotonic() - sent
    )


def _transmit(self: Connection, make: Callable[[int], dict[str, Any]], entry: _Pending) -> None:
    """Give `entry` the next id and write its request, all under the write lock, so ids reach the wire in
    increasing order. The entry is registered, and its id taken, as the first bytes of its frame go out, so a
    refused request leaves no gap. Raises the failure that stops it, with `entry` forgotten and its future
    failed by its owner once the write lock is free."""
    try:
        self._take_write_lock(entry.waiter)
        try:
            self._write_request(entry, make)
        finally:
            self._write_lock.release()
    except ProviderFailure as failure:
        # A request that was stopped ends with its own outcome, though the kill that stopped it broke the pipe.
        own = entry.waiter.stop if entry.waiter is not None else None
        self._give_up(entry, own or failure)
        raise (own or failure) from None
    except Exception as exc:
        raise self._give_up_unexpected(entry) from exc


def _write_request(self: Connection, entry: _Pending, make: Callable[[int], dict[str, Any]]) -> None:
    """Write the request `make` makes, for the next id; the caller holds the write lock. A frame a request
    with a reply headroom carries is made again at its write (`_fresh_frame`), so the size limit binds that
    one, not the frame made here. A failure the host didn't expect, once the first bytes are out, marks the
    stream cut short before the write lock is free: no other frame's bytes may follow them."""
    self._refuse_after_cut()
    request_id = self._next_id
    body = self._encode(make(request_id), sized=not _remade(entry))
    try:
        self._write_locked(body, lambda view: self._start_frame(view, request_id, entry, make))
    except ProviderFailure:
        raise
    except Exception:
        if entry.request_id is not None:
            self._cut_short = True
        raise


def _refuse_after_cut(self: Connection) -> None:
    """Raise, with nothing written, once a frame was cut short; the caller holds the write lock."""
    if self._cut_short:
        raise self._terminal or provider_failure(
            INTERNAL_ERROR, "the connection is ending: the host cut a frame short"
        )


def _give_up_unexpected(self: Connection, entry: _Pending) -> ProviderFailure:
    """A request that failed in a way the host didn't expect gives its slot and `outDir` back like any other
    that didn't go out whole. When its first bytes were out, the frame is cut short, so the connection ends
    too, as a cancel grace that runs out ends it: each request it fails completes on a thread of its own, so
    a callback that waits for another of them can't hold that one back. The failure to raise."""
    log.exception("the host failed to send a request")
    failure = provider_failure(INTERNAL_ERROR, "the host failed to send a request")
    if entry.request_id is None:
        self._give_up(entry, failure)
        return failure
    failure, settles = self._end_owing(failure, kill=True, settle=True)
    self._give_up(entry, failure)  # the end took the request out of the table and fails it
    _each_on_its_own_thread(settles)
    return failure


def _take_write_lock(self: Connection, waiter: _Waiter | None) -> None:
    """The write lock, for a hook request only until it is stopped or its deadline passes: a write that
    blocks under the lock, on a provider that stopped reading, mustn't hold the request past its deadline.
    Raises how the request ends then, with nothing sent."""
    if waiter is None:
        self._write_lock.acquire()
        return
    while not self._write_lock.acquire(timeout=WRITABLE_POLL_SECONDS):
        with self._lock:
            stop = self._stopped(waiter)
        if stop is not None:
            raise stop


def _fresh_frame(
    self: Connection,
    view: memoryview,
    request_id: int,
    entry: _Pending,
    make: Callable[[int], dict[str, Any]],
) -> memoryview:
    """The frame to write now. A request with a reply headroom carries a send budget, read off the clock as
    it is made, so it is made again here, at each try for its first byte: a frame that waited for the write
    or for room in the pipe would carry a budget that is out of date. The caller holds no lock."""
    if not _remade(entry):
        return view
    return memoryview(framing.encode_frame(self._encode(make(request_id))))


def _give_up(self: Connection, entry: _Pending, failure: ProviderFailure) -> None:
    """A request that didn't go out whole. A hook gives its slot and `outDir` back first, so a close that
    waits for a slot gets it, then the future fails, unless the connection's end took the request out of
    the table first and owns it. A sender's failure is deferred to it, through `entry.deferred`."""
    owned = True
    if entry.request_id is not None:
        with self._lock:
            owned = self._pending.pop(entry.request_id, None) is not None
    if entry.hook:
        self._release(entry.out_dir)
    if owned and entry.deferred is not None:
        entry.deferred.append(functools.partial(_fail, entry.future, failure))
    elif owned:
        _fail(entry.future, failure)


def _handshake(self: Connection, seconds: float) -> negotiation.Negotiated:
    """`initialize`, its reply within `seconds`, then `initialized`; ready unless the timer ran out first."""
    future = self._send(
        "initialize",
        negotiation.initialize_params(
            self._manifest, self._project_root, HOST_VERSION, framing.DEFAULT_MAX_MESSAGE_BYTES
        ),
        on_result=self._accept_initialize,
    )
    self._reader.start()
    negotiated = future.result(timeout=seconds)
    self._notify("initialized")
    with self._lock:
        self._ready = not self._overdue
    if not self._ready:
        raise _handshake_timeout()
    return negotiated


def _handshake_overdue(self: Connection) -> None:
    """The `initialize` timer ran out. A handshake that hasn't completed is stopped: the group is killed."""
    with self._lock:
        if self._ready:
            return
        self._overdue = True
    self._stop(_handshake_timeout())
