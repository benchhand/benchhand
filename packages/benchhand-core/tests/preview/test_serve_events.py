# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``GET /api/events``: the event source of ``benchhand serve`` (design-v8.8-m6 §M6.1 Events; bead bhn-bn3w.9.3).

The host runs on a free loopback port over a saved and built lamp-fdm, and each test reads its stream with the
standard library's client, as a browser's ``EventSource`` does. A test that needs more events than a save makes
drives the poller with a journal of many build jobs, the one seam: the poller reads it as it reads the real one.
The save and build of another process, through the MCP server, are ``packages/benchhand/tests/api/
test_serve_events.py``'s. The default run blocks sockets, so the module opts in."""

from __future__ import annotations

import contextlib
import hashlib
import http.client
import json
import os
import socket
import sqlite3
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import violations
from benchhand_core.kernel.attach import attach
from benchhand_core.preview import events
from benchhand_core.preview.host import LOOPBACK, PreviewHost, start
from kernel.test_attach import _build
from project.save_support import World, saved, world

pytestmark = pytest.mark.enable_socket

SCHEMA = "https://benchhand.dev/contracts/serve/events.schema.json"
WAIT_S = 5.0
JOB = "01KDG0A1B2C3D4E5F6G7H8J{:03d}"


@dataclass
class Listener:
    """One stream, read in a thread: each message as (id, data) with the time it came."""

    response: http.client.HTTPResponse
    sock: socket.socket
    messages: list[tuple[int, dict[str, Any], float]] = field(default_factory=list)
    thread: threading.Thread | None = None

    def read(self) -> None:
        number = None
        for raw in self.response:
            line = raw.decode().rstrip("\n")
            if line.startswith("id: "):
                number = int(line[4:])
            elif line.startswith("data: ") and number is not None:
                self.messages.append((number, json.loads(line[6:]), time.monotonic()))

    def until(self, kind: str, wait_s: float = WAIT_S) -> tuple[int, dict[str, Any], float]:
        deadline = time.monotonic() + wait_s
        while time.monotonic() < deadline:
            found = [each for each in self.messages if each[1]["type"] == kind]
            if found:
                return found[0]
            time.sleep(0.02)
        raise AssertionError(f"no {kind} within {wait_s} s: {self.messages}")

    def close(self) -> None:
        """Close the client's end, as a browser tab that goes away does."""
        with contextlib.suppress(OSError):
            self.sock.shutdown(socket.SHUT_RDWR)
        self.sock.close()
        if self.thread is not None:
            self.thread.join(WAIT_S)


def _listen(port: int, headers: dict[str, str] | None = None) -> Listener:
    connection = http.client.HTTPConnection(LOOPBACK, port, timeout=30)
    connection.request("GET", "/api/events", headers=headers or {})
    sock = connection.sock
    assert sock is not None
    response = connection.getresponse()
    listener = Listener(response, sock)
    if response.status == 200:  # noqa: PLR2004
        listener.thread = threading.Thread(target=_quiet(listener.read), daemon=True)
        listener.thread.start()
    return listener


def _quiet(read: Any) -> Any:
    def run() -> None:
        try:
            read()
        except (OSError, ValueError, http.client.HTTPException):
            return

    return run


@pytest.fixture(scope="module")
def lamp(tmp_path_factory: pytest.TempPathFactory) -> World:
    project = world(tmp_path_factory.mktemp("events"), lamp=True)
    assert attach(project.open(), _build(project, saved(project.save("the lamp", version="0.1.0")).version))
    return project


@contextmanager
def _serving(project: World) -> Iterator[PreviewHost]:
    host = start(project.folder)
    assert isinstance(host, PreviewHost), host
    thread = threading.Thread(target=host.serve, daemon=True)
    thread.start()
    try:
        yield host
    finally:
        host.stop()
        thread.join(10)


def test_a_save_and_its_build_reach_a_connected_client_as_events_of_the_contract(
    lamp: World,
) -> None:
    with _serving(lamp) as host:
        listener = _listen(host.port)
        assert (listener.response.status, listener.response.getheader("content-type")) == (
            200,
            "text/event-stream",
        )
        time.sleep(0.1)
        spec = lamp.folder / "spec.md"
        spec.write_text(spec.read_text() + "\nA second version.\n")
        began = time.monotonic()
        version = saved(lamp.save("a second version", version="0.2.0")).version
        host.events.poll()
        _, saved_event, saved_at = listener.until("version.saved")
        built = time.monotonic()
        assert attach(lamp.open(), _build(lamp, version))
        host.events.poll()
        _, attached, attached_at = listener.until("build.attached")
        listener.close()

    assert (saved_event["version"], saved_event["tag"]) == ("0.2.0", "v0.2.0")
    assert attached["version"] == "0.2.0"
    assert saved_at - began < WAIT_S and attached_at - built < WAIT_S
    for _, data, _ in listener.messages:
        assert violations(SCHEMA, data) == []


def test_a_client_past_the_8_is_refused_with_503_and_one_more_is_taken_once_one_closes(lamp: World) -> None:
    with _serving(lamp) as host:
        open_ = [_listen(host.port) for _ in range(events.MOST_CLIENTS)]
        refused = _listen(host.port)
        body = json.loads(refused.response.read())
        open_[0].close()
        deadline = time.monotonic() + WAIT_S
        while True:
            again = _listen(host.port)
            if again.response.status == 200 or time.monotonic() > deadline:  # noqa: PLR2004
                break
            again.close()
            time.sleep(0.05)
        for each in (*open_[1:], again):
            each.close()

    assert [each.response.status for each in open_] == [200] * events.MOST_CLIENTS
    assert refused.response.status == 503
    assert violations("https://benchhand.dev/contracts/serve/error.schema.json", body) == []
    assert (body["status"], body["findings"][0]["code"]) == (503, "serve.too_many_clients")
    assert again.response.status == 200


def _jobs(count: int) -> dict[str, tuple[str, str]]:
    return {JOB.format(number): ("queued", "0.1.0") for number in range(count)}


def test_a_reconnect_with_a_last_event_id_older_than_the_ring_gets_resync_and_one_it_holds_resumes(
    lamp: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    queued: dict[str, tuple[str, str]] = {}
    monkeypatch.setattr(events, "_jobs", lambda _folder: dict(queued))
    with _serving(lamp) as host:
        for count in (events.RING + 4, events.RING + 10):
            queued.update(_jobs(count))
            host.events.poll()
        assert host.events.newest() == events.RING + 10
        stale = _listen(host.port, {"Last-Event-ID": "3"})
        held = _listen(host.port, {"Last-Event-ID": str(events.RING + 8)})
        other_run = _listen(host.port, {"Last-Event-ID": "99999"})
        time.sleep(0.3)
        for each in (stale, held, other_run):
            each.close()

    assert [(number, data) for number, data, _ in stale.messages] == [(events.RING + 10, {"type": "resync"})]
    assert [(number, data) for number, data, _ in other_run.messages] == [
        (events.RING + 10, {"type": "resync"})
    ]
    assert [(number, data["job"]) for number, data, _ in held.messages] == [
        (events.RING + 9, JOB.format(events.RING + 8)),
        (events.RING + 10, JOB.format(events.RING + 9)),
    ]


def _files(database: Path) -> dict[str, tuple[str, int]]:
    found = {}
    for suffix in ("", "-wal", "-shm"):
        path = database.with_name(database.name + suffix)
        found[suffix] = (hashlib.sha256(path.read_bytes()).hexdigest(), os.stat(path).st_mtime_ns)
    return found


def _entry(job: str, status: str) -> str:
    return json.dumps(
        {
            "jobId": job,
            "tool": "model.build",
            "kind": "model/build",
            "arguments": {"version": "0.1.0"},
            "status": status,
        }
    )


def test_the_journal_is_read_with_its_file_wal_and_shm_unchanged_and_its_job_moves_are_events(
    lamp: World,
) -> None:
    """A writer holds the WAL journal open, as the job service does; serve's reads change none of its three files."""
    database = lamp.folder / ".benchhand" / "jobs.sqlite"
    writer = sqlite3.connect(database, isolation_level=None)
    try:
        writer.execute("PRAGMA journal_mode=WAL")
        writer.execute(
            "CREATE TABLE jobs (job_id TEXT PRIMARY KEY NOT NULL, claim_key TEXT UNIQUE, status TEXT NOT NULL, finished_at TEXT, entry TEXT NOT NULL) STRICT"
        )
        job = JOB.format(1)
        writer.execute("INSERT INTO jobs VALUES (?, NULL, 'queued', NULL, ?)", (job, _entry(job, "queued")))
        with _serving(lamp) as host:
            listener = _listen(host.port)
            time.sleep(0.1)
            writer.execute(
                "UPDATE jobs SET status = 'running', entry = ? WHERE job_id = ?",
                (_entry(job, "running"), job),
            )
            host.events.poll()
            started = listener.until("build.started")
            writer.execute(
                "UPDATE jobs SET status = 'failed', entry = ? WHERE job_id = ?", (_entry(job, "failed"), job)
            )
            host.events.poll()
            failed = listener.until("build.failed")
            before = _files(database)
            for _ in range(3):
                host.events.poll()
            after = _files(database)
            listener.close()
    finally:
        writer.close()

    assert started[1] == {"type": "build.started", "job": job, "version": "0.1.0"}
    assert failed[1] == {
        "type": "build.failed",
        "job": job,
        "version": "0.1.0",
        "reason": "serve.build_job_failed",
    }
    assert before == after
