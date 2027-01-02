# SPDX-FileCopyrightText: 2027 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The provider request path's metrics (ADR-0035, bead bhn-rtqgr): a hook request counts as sent once its first byte
is written, and then records its wait and its time, by provider and hook; one refused or cancelled before that
byte records nothing.

Each test runs one real provider connection, for one wire round trip: the points are recorded on its done callback,
which no in-memory fake of the connection would run the same way."""

from __future__ import annotations

import threading
from collections.abc import Callable
from concurrent.futures import Future
from typing import Any

import benchhand_core.providers.connection as connection_module
import pytest
from benchhand_core.providers import ProviderFailure
from job_support import wait_until
from metrics_support import Point, collected, drained, reader

from .support import (
    KILLED_SECONDS,
    WAIT_SECONDS,
    Release,
    Session,
    build_request,
    hook_out_dirs,
    raised_failure,
    request_in,
)

REQUEST_METRICS = ("benchhand.provider.request.wait", "benchhand.provider.request.duration")
HELD = b'"/project/out/1"'  # the outDir of the request whose first write the pipe holds back


class FullPipe:
    """The pipe takes none of the held request's frame until :meth:`open`; every other frame goes out."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.tried = threading.Event()
        self._room = threading.Event()
        take = connection_module._write_nonblocking

        def full_until_open(stream: Any, view: memoryview) -> int:
            if HELD in bytes(view) and not self._room.is_set():
                self.tried.set()
                return 0
            return take(stream, view)

        monkeypatch.setattr(connection_module, "_write_nonblocking", full_until_open)

    def open(self) -> None:
        self._room.set()


def recorded_until(count: int) -> list[Point]:
    """The request points recorded from now, once ``count`` of them are in: the done callback records them on the
    thread that ended the request, which may run after ``result()`` returns."""
    points: list[Point] = []

    def enough() -> bool:
        points.extend(each for each in collected() if each.metric in REQUEST_METRICS)
        return len(points) >= count

    assert wait_until(enough, WAIT_SECONDS), points
    return points


def request_points() -> list[Point]:
    return [each for each in collected() if each.metric in REQUEST_METRICS]


def queued_behind_a_held_slot(each: Session, release: Release) -> Future[Any]:
    """Request 1, queued behind request 0 on the one slot, then handed to the sender thread once request 0 ends:
    a call with a free slot writes on the caller's thread, which a held pipe would hold too. Request 0's points
    are drained."""
    holder = each.connection.call(request_in(0, hold="h0"))
    pending = each.connection.call(request_in(1))
    release.release("h0")
    holder.result(timeout=KILLED_SECONDS)
    recorded_until(2)
    return pending


@pytest.fixture
def started(session: Callable[..., Session], release: Release) -> Session:
    reader()
    each = session(release.config(reply={"limits": {"maxMessageBytes": 65536, "maxInFlight": 1}}))
    each.connection.start()
    drained()
    return each


def test_a_request_held_at_its_first_write_then_sent_records_one_wait_and_one_time(
    started: Session, release: Release, monkeypatch: pytest.MonkeyPatch
) -> None:
    pipe = FullPipe(monkeypatch)
    pending = queued_behind_a_held_slot(started, release)
    assert pipe.tried.wait(WAIT_SECONDS)
    assert request_points() == []  # nothing is sent yet
    pipe.open()
    pending.result(timeout=KILLED_SECONDS)
    points = recorded_until(2)
    assert sorted((point.metric, point.attributes, point.amount) for point in points) == sorted(
        (name, {"provider": "synthetic", "hook": "kernel.build"}, 1) for name in REQUEST_METRICS
    )


def settled(pending: Future[Any]) -> None:
    """Wait until every done callback of ``pending`` ran. The connection adds its metrics callback when the call is
    made, and callbacks run in the order they were added, on one thread, so this one runs after it."""
    ran = threading.Event()
    pending.add_done_callback(lambda _done: ran.set())
    assert ran.wait(KILLED_SECONDS)


def test_a_request_cancelled_while_the_pipe_holds_back_its_first_byte_records_nothing(
    started: Session, release: Release, monkeypatch: pytest.MonkeyPatch
) -> None:
    pipe = FullPipe(monkeypatch)
    pending = queued_behind_a_held_slot(started, release)
    assert pipe.tried.wait(WAIT_SECONDS)
    assert started.connection.cancel(pending)
    settled(pending)
    assert raised_failure(pending).code == "provider.request_cancelled"
    assert request_points() == []
    assert hook_out_dirs(started) == ["/project/out/0"]  # nothing of request 1 went out


def test_a_request_refused_for_its_size_records_nothing(started: Session) -> None:
    with pytest.raises(ProviderFailure) as refused:  # refused on the caller's thread, its future failed first
        started.connection.call(request_in(1, pad="a" * 65536))
    assert refused.value.code == "provider.message_too_large"
    assert request_points() == []


def test_a_sent_request_records_its_wait_and_its_time_by_provider_and_hook(started: Session) -> None:
    started.connection.call(build_request()).result(timeout=KILLED_SECONDS)
    points = recorded_until(2)
    assert sorted((point.metric, point.attributes, point.amount) for point in points) == sorted(
        (name, {"provider": "synthetic", "hook": "kernel.build"}, 1) for name in REQUEST_METRICS
    )
