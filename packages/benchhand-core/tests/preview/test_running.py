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
