# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The serve hosts of this process (``preview/running.py``) and a host's stop (``preview/host.py``; bead bhn-bwoeb).

A host's make reads the project, so it must hold no lock another project's start, or a status read, waits on; and a
stop must not return while a request of its host still runs, as a compare does. Each test holds one step on an
event the test sets, so it reads what runs while that step is held. No test reads a clock: pytest-timeout ends one
whose step never comes."""

from __future__ import annotations

import http.client
import socket
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import Finding
from benchhand_core.preview import host as preview_host
from benchhand_core.preview import running
from benchhand_core.preview.api_reply import Reply
from benchhand_core.preview.host import LOOPBACK, PreviewHost, start
from benchhand_core.record.finding import error
from project.save_support import World, world

pytestmark = pytest.mark.enable_socket


@pytest.fixture
def lamp(tmp_path: Path) -> World:
    return world(tmp_path, lamp=True)


@pytest.fixture(autouse=True)
def _none_left() -> Iterator[None]:
    yield
    running.stop_all()


def test_a_slow_make_of_one_project_s_host_holds_neither_a_status_read_nor_another_project_s_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first project's make holds until the test lets it go. Meanwhile the second project's status answers and
    its start runs to its end: with the registry's lock held through the make, either would wait, and
    pytest-timeout would end the test."""
    slow, other = tmp_path / "slow", tmp_path / "other"
    entered, release = threading.Event(), threading.Event()
    refused: Finding = error("cli.port_unavailable", "--port", "no port, as the test answers")

    def made(folder: Path, **_kwargs: Any) -> Finding:
        if folder == slow.resolve():
            entered.set()
            release.wait()
        return refused

    monkeypatch.setattr(running, "start", made)
    held: list[object] = []
    starting = threading.Thread(target=lambda: held.append(running.start_for(slow)), daemon=True)
    starting.start()
    entered.wait()
    status = running.running(other)
    second = running.start_for(other)
    release.set()
    starting.join()

    assert (status, second, held, running.running(slow)) == (None, refused, [refused], None)


def test_a_host_s_stop_waits_for_the_request_in_flight_before_it_returns(
    lamp: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A request's answer holds until the test lets it go, as a compare's partition does. The stop is asked while
    it runs, and the test lets it go only once the stop has waited a second: a stop that returned by then, without
    the drain, finds the request still running."""
    entered, release = threading.Event(), threading.Event()
    answered: list[bool] = []

    def held(*_args: Any) -> Reply:
        entered.set()
        release.wait()
        answered.append(True)
        return Reply(200, b"{}", "application/json")

    monkeypatch.setattr(preview_host, "_answered", held)
    host = start(lamp.folder)
    assert isinstance(host, PreviewHost), host
    serving = threading.Thread(target=host.serve, daemon=True)
    serving.start()
    statuses: list[int] = []

    def ask() -> None:
        connection = http.client.HTTPConnection(LOOPBACK, host.port, timeout=60)
        connection.request("GET", "/api/project")
        statuses.append(connection.getresponse().status)
        connection.close()

    asking = threading.Thread(target=ask, daemon=True)
    asking.start()
    entered.wait()
    at_stop: list[bool] = []
    stopping = threading.Thread(target=lambda: (host.stop(), at_stop.append(bool(answered))), daemon=True)
    stopping.start()
    stopping.join(
        1.0
    )  # not a measure: the drain holds the stop until the release below, however long that is
    release.set()
    stopping.join()
    asking.join()
    serving.join()

    assert at_stop == [True]
    assert statuses == [200]


def test_a_status_asked_once_a_start_behind_returned_reads_the_host_that_start_makes(lamp: World) -> None:
    """``mcp --serve``'s start runs on a thread of its own; it holds the project's start before it returns, so the
    status asked next waits for it and gives its URL, never None for a serve that is on its way."""
    outcomes: list[object] = []
    began = running.start_behind(lamp.folder, outcomes.append)
    url = running.running(lamp.folder)

    assert began is True
    assert url is not None and url.startswith(f"http://{LOOPBACK}:")
    assert running.stop(lamp.folder) is True


def test_a_host_made_while_stop_all_ran_is_stopped_by_its_start_and_never_published(
    lamp: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``stop_all`` snapshots the hosts running; a start still making its host isn't among them. That start must
    stop the host it made when it finds the close passed it, and say so, so no serve outlives the server's close
    (bead bhn-asfud)."""
    entered, release = threading.Event(), threading.Event()
    made: list[PreviewHost] = []
    real = running.start

    def slow(folder: Path, **kwargs: Any) -> Any:
        entered.set()
        release.wait()
        found = real(folder, **kwargs)
        assert isinstance(found, PreviewHost), found
        made.append(found)
        return found

    monkeypatch.setattr(running, "start", slow)
    outcomes: list[object] = []
    starting = threading.Thread(target=lambda: outcomes.append(running.start_for(lamp.folder)), daemon=True)
    starting.start()
    entered.wait()
    running.stop_all()
    release.set()
    starting.join()

    (outcome,) = outcomes
    assert isinstance(outcome, Finding)
    assert outcome.code == running.CANCELLED
    assert running.running(lamp.folder) is None
    (host,) = made
    with pytest.raises(OSError), socket.create_connection((LOOPBACK, host.port), timeout=10):
        pass  # the stopped host's socket is closed: nothing answers its port


def test_a_start_behind_admitted_before_stop_all_is_cancelled_though_its_thread_had_not_begun(
    lamp: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``start_behind`` takes the project's start before its worker runs. A ``stop_all`` between the two must still
    cancel it: the worker is held before its start and released after the close, and no host is published (bead
    bhn-86eah, PR #1541 r1)."""
    entered, release, done = threading.Event(), threading.Event(), threading.Event()
    real = running._held_start  # noqa: SLF001 - the worker's first step
    outcomes: list[object] = []

    def held(*args: Any) -> Any:
        entered.set()
        release.wait()
        return real(*args)

    def outcome(found: object) -> None:
        outcomes.append(found)
        done.set()

    monkeypatch.setattr(running, "_held_start", held)
    assert running.start_behind(lamp.folder, outcome) is True
    entered.wait()
    running.stop_all()
    release.set()
    done.wait()

    (found,) = outcomes
    assert isinstance(found, Finding)
    assert found.code == running.CANCELLED
    assert running.running(lamp.folder) is None


def test_a_start_after_stop_all_publishes_its_host_as_before(lamp: World) -> None:
    running.stop_all()
    found = running.start_for(lamp.folder)

    assert isinstance(found, running.Started) and found.started
    assert running.running(lamp.folder) == found.url


def test_a_stop_past_the_drain_deadline_returns_with_the_request_still_running_and_its_connection_shut(
    lamp: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The drain's deadline, not only its normal end: a request that outlives it isn't waited for. Stop returns
    with the handler still held, shuts its connection down so its answer reaches no one, and the handler ends once
    the test lets it go (bead bhn-asfud, bhn-bwoeb P2)."""
    entered, release = threading.Event(), threading.Event()
    finished = threading.Event()

    def held(*_args: Any) -> Reply:
        entered.set()
        release.wait()
        finished.set()
        return Reply(200, b"{}", "application/json")

    monkeypatch.setattr(preview_host, "_answered", held)
    monkeypatch.setattr(preview_host, "_DRAIN_WAIT_S", 0.2)
    monkeypatch.setattr(preview_host, "REQUEST_TIMEOUT_S", 0.2)
    host = start(lamp.folder)
    assert isinstance(host, PreviewHost), host
    serving = threading.Thread(target=host.serve, daemon=True)
    serving.start()
    outcomes: list[str] = []

    def ask() -> None:
        connection = http.client.HTTPConnection(LOOPBACK, host.port, timeout=60)
        try:
            connection.request("GET", "/api/project")
            outcomes.append(str(connection.getresponse().status))
        except (OSError, http.client.HTTPException) as failure:
            outcomes.append(type(failure).__name__)
        finally:
            connection.close()

    asking = threading.Thread(target=ask, daemon=True)
    asking.start()
    entered.wait()
    host.stop()
    still_running = not finished.is_set()
    release.set()
    asking.join()
    serving.join()
    assert finished.wait(60)

    assert still_running
    assert outcomes and outcomes[0] != "200"  # the answer went to a shut connection
