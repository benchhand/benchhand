# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``GET /api/events``: the event source of ``benchhand serve`` (design-v8.8-m6 §M6.1 Events; bead bhn-bn3w.9.3).

The host runs on a free loopback port over a saved and built lamp-fdm, and each test reads its stream with the
standard library's client, as a browser's ``EventSource`` does. A test that needs more events than a save makes
drives the poller with a journal of many build jobs, the one seam: the poller reads it as it reads the real one.
The save and build of another process, through the MCP server, are ``packages/benchhand/tests/api/
test_serve_events.py``'s. The default run blocks sockets, so the module opts in.

No test reads a clock: a wait for an event has no deadline of its own, and pytest-timeout ends a test whose event
never comes (bead bhn-5zvbq)."""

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
from benchhand_core.kernel.attach import attach, build_ref
from benchhand_core.preview import events
from benchhand_core.preview import host as preview_host
from benchhand_core.preview.host import LOOPBACK, MOST_HANDLERS, PreviewHost, start
from kernel.test_attach import _build
from project.save_support import World, saved, world
from wait_support import WAIT, wait_until

pytestmark = pytest.mark.enable_socket

SCHEMA = "https://benchhand.dev/contracts/serve/events.schema.json"
JOIN_S = 10.0
JOB = "01KDG0A1B2C3D4E5F6G7H8J{:03d}"


@dataclass
class Listener:
    """One stream, read in a thread: each message as (id, data), in the order it came."""

    response: http.client.HTTPResponse
    sock: socket.socket
    messages: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    thread: threading.Thread | None = None
    ended: bool = False
    came: threading.Condition = field(default_factory=threading.Condition)

    def read(self) -> None:
        number = None
        try:
            for raw in self.response:
                line = raw.decode().rstrip("\n")
                if line.startswith("id: "):
                    number = line[4:]
                elif line.startswith("data: ") and number is not None:
                    with self.came:
                        self.messages.append((number, json.loads(line[6:])))
                        self.came.notify_all()
        finally:
            with self.came:
                self.ended = True
                self.came.notify_all()

    def until(self, kind: str) -> tuple[str, dict[str, Any]]:
        """The first ``kind`` message, once it came."""
        with self.came:
            self.came.wait_for(lambda: self.ended or any(data["type"] == kind for _, data in self.messages))
            found = [each for each in self.messages if each[1]["type"] == kind]
        assert found, f"no {kind}: {self.messages}"
        return found[0]

    def count(self, many: int) -> list[tuple[str, dict[str, Any]]]:
        """The first ``many`` messages, once they came."""
        with self.came:
            self.came.wait_for(lambda: self.ended or len(self.messages) >= many)
            return list(self.messages[:many])

    def close(self) -> None:
        """Close the client's end, as a browser tab that goes away does."""
        with contextlib.suppress(OSError):
            self.sock.shutdown(socket.SHUT_RDWR)
        self.sock.close()
        if self.thread is not None:
            self.thread.join(JOIN_S)


class Budget:
    """What is left of the time one wait may take, for the socket operations inside it: a poll can't end an
    operation that is blocked, so each is given no more than what is left."""

    def __init__(self, seconds: float = WAIT) -> None:
        self.end = time.monotonic() + seconds

    def left(self) -> float:
        return max(0.1, self.end - time.monotonic())


def _listen(port: int, headers: dict[str, str] | None = None, timeout: float = 30) -> Listener:
    connection = http.client.HTTPConnection(LOOPBACK, port, timeout=timeout)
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
        spec = lamp.folder / "spec.md"
        spec.write_text(spec.read_text() + "\nA second version.\n")
        version = saved(lamp.save("a second version", version="0.2.0")).version
        host.events.poll()
        _, saved_event = listener.until("version.saved")
        assert attach(lamp.open(), _build(lamp, version))
        host.events.poll()
        _, attached = listener.until("build.attached")
        listener.close()

    assert (saved_event["version"], saved_event["tag"]) == ("0.2.0", "v0.2.0")
    assert attached["version"] == "0.2.0"
    for _, data in listener.messages:
        assert violations(SCHEMA, data) == []


def test_a_client_past_the_8_is_refused_with_503_and_one_more_is_taken_once_one_closes(lamp: World) -> None:
    with _serving(lamp) as host:
        open_ = [_listen(host.port) for _ in range(events.MOST_CLIENTS)]
        refused = _listen(host.port)
        body = json.loads(refused.response.read())
        open_[0].close()
        taken: list[Listener] = []
        budget = Budget()

        def place_freed() -> bool:
            again = _listen(host.port, timeout=budget.left())
            if again.response.status == 200:  # noqa: PLR2004
                taken.append(again)
                return True
            again.close()
            return False

        wait_until(
            place_freed, budget.left(), what="the closed client's place to free"
        )  # it frees within 0.25 s
        (again,) = taken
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
    monkeypatch.setattr(events, "_jobs", lambda _folder, _known=None: dict(queued))
    with _serving(lamp) as host:
        for count in (events.RING + 4, events.RING + 10):
            queued.update(_jobs(count))
            host.events.poll()
        assert host.events.newest() == events.RING + 10
        stale = _listen(host.port, {"Last-Event-ID": host.events.event_id(3)})
        held = _listen(host.port, {"Last-Event-ID": host.events.event_id(events.RING + 8)})
        bare = _listen(host.port, {"Last-Event-ID": str(events.RING + 8)})
        got = [each.count(many) for each, many in ((stale, 1), (held, 2), (bare, 1))]
        newest = host.events.event_id(events.RING + 10)
        for each in (stale, held, bare):
            each.close()

    assert got[0] == [(newest, {"type": "resync"})]
    assert [(number, data["job"]) for number, data in got[1]] == [
        (host.events.event_id(events.RING + 9), JOB.format(events.RING + 8)),
        (newest, JOB.format(events.RING + 9)),
    ]
    assert got[2] == [(newest, {"type": "resync"})]  # an id with no run is no id of this one


def test_a_malformed_cursor_is_a_resync_and_charges_no_client_slot(lamp: World) -> None:
    """``str.isdigit`` accepts a superscript two, which ``int`` rejects; a cursor of thousands of digits is no
    cursor either. Either gave an error after the slot was charged, so enough of them filled all of the slots
    (bead bhn-a4rv2)."""
    with _serving(lamp) as host:
        run = host.events.run
        for cursor in ("\u00b2", "\u0663", "9" * 5000, "-1", ""):
            for _ in range(events.MOST_CLIENTS + 1):
                with host.events.stream(f"{run}-{cursor}") as stream:
                    assert stream is not None
                    assert stream.resync
        opened = [host.events.stream(None) for _ in range(events.MOST_CLIENTS)]
        with contextlib.ExitStack() as stack:
            streams = [stack.enter_context(each) for each in opened]

    assert all(each is not None for each in streams)


def test_a_resync_leaves_the_stream_at_the_sequence_it_advertised(
    lamp: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A poll lands between the stream's admission and its first read: the resync carries the newer sequence, and
    nothing older follows it (bead bhn-a4rv2)."""
    queued: dict[str, tuple[str, str]] = {}
    monkeypatch.setattr(events, "_jobs", lambda _folder, _known=None: dict(queued))
    with _serving(lamp) as host, host.events.stream("another-run-1") as stream:
        assert stream is not None
        queued.update(_jobs(3))
        host.events.poll()
        newest = host.events.newest()
        assert newest >= 3  # noqa: PLR2004 - a job event for each
        first = stream.next(0)
        after = stream.next(0)

    assert first == [(newest, {"type": "resync"})]
    assert after == []


def test_a_reconnect_after_a_restart_gets_resync_even_when_the_new_run_holds_its_old_number(
    lamp: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The old host's id 3 names an event the new host's ring holds, as its own 3, too: it is another run's, so
    the client gets resync, never the new run's events after 3 as if it had read the first three."""
    queued: dict[str, tuple[str, str]] = {}
    monkeypatch.setattr(events, "_jobs", lambda _folder, _known=None: dict(queued))
    with _serving(lamp) as old:
        queued.update(_jobs(4))
        old.events.poll()
        listener = _listen(old.port, {"Last-Event-ID": old.events.event_id(1)})
        last, _ = listener.count(3)[-1]
        listener.close()
    queued.clear()
    with _serving(lamp) as new:
        queued.update(_jobs(6))
        new.events.poll()
        assert new.events.newest() == 6  # noqa: PLR2004
        again = _listen(new.port, {"Last-Event-ID": last})
        got = again.count(1)
        again.close()

    assert last == old.events.event_id(4)
    assert old.events.run != new.events.run
    assert got == [(new.events.event_id(6), {"type": "resync"})]


def _files(database: Path) -> dict[str, tuple[str, int]]:
    found = {}
    for suffix in ("", "-wal", "-shm"):
        path = database.with_name(database.name + suffix)
        found[suffix] = (hashlib.sha256(path.read_bytes()).hexdigest(), os.stat(path).st_mtime_ns)
    return found


def _entry(job: str, status: str, version: str = "0.1.0") -> str:
    return json.dumps(
        {
            "jobId": job,
            "tool": "model.build",
            "kind": "model/build",
            "arguments": {"version": version},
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


def _journal(database: Path) -> sqlite3.Connection:
    database.parent.mkdir(parents=True, exist_ok=True)
    writer = sqlite3.connect(database, isolation_level=None)
    writer.execute(
        "CREATE TABLE jobs (job_id TEXT PRIMARY KEY NOT NULL, claim_key TEXT UNIQUE, status TEXT NOT NULL, finished_at TEXT, entry TEXT NOT NULL) STRICT"
    )
    return writer


def test_a_cancelled_build_job_is_told_so_the_page_stops_showing_it_as_building(tmp_path: Path) -> None:
    """Bead bhn-fv377: a cancelled job was told no event, so the companion showed it building until a reload. A job
    seen running and then cancelled is told ``build.cancelled``; one first seen cancelled is told queued, then
    cancelled, as it may never have started."""
    project = world(tmp_path, lamp=True)
    writer = _journal(project.folder / ".benchhand" / "jobs.sqlite")
    running, never = JOB.format(1), JOB.format(2)
    try:
        writer.execute(
            "INSERT INTO jobs VALUES (?, NULL, 'running', NULL, ?)", (running, _entry(running, "running"))
        )
        with _serving(project) as host:
            listener = _listen(host.port)
            try:
                writer.execute(
                    "UPDATE jobs SET status = 'cancelled', entry = ? WHERE job_id = ?",
                    (_entry(running, "cancelled"), running),
                )
                writer.execute(
                    "INSERT INTO jobs VALUES (?, NULL, 'cancelled', NULL, ?)",
                    (never, _entry(never, "cancelled", "0.2.0")),
                )
                host.events.poll()
                with listener.came:
                    listener.came.wait_for(
                        lambda: (
                            listener.ended
                            or sum(data["type"] == "build.cancelled" for _, data in listener.messages) >= 2
                        ),
                        timeout=JOIN_S,  # a missing event fails here, never waits on the feed's heartbeats
                    )
            finally:
                listener.close()
    finally:
        writer.close()

    told = [data for _, data in listener.messages if data.get("job") in (running, never)]
    assert told == [
        {"type": "build.cancelled", "job": running, "version": "0.1.0"},
        {"type": "build.queued", "job": never, "version": "0.2.0"},
        {"type": "build.cancelled", "job": never, "version": "0.2.0"},
    ]


def test_a_bad_journal_row_neither_stops_nor_silences_the_feed(tmp_path: Path) -> None:
    """One row's arguments are a list, not an object, and another's version isn't one, so its event doesn't fit
    the contract. The save and the good job of the same poll still reach the client, and the poller still runs:
    the good job's start comes from its own poll, with no poll of the test's."""
    project = world(tmp_path, lamp=True)
    good, listed, unversioned = (JOB.format(number) for number in (1, 2, 3))
    writer = _journal(project.folder / ".benchhand" / "jobs.sqlite")
    try:
        with _serving(project) as host:
            listener = _listen(host.port)
            rows = [
                (good, "queued", _entry(good, "queued")),
                (listed, "queued", json.dumps({"tool": "model.build", "arguments": ["0.1.0"]})),
                (unversioned, "queued", json.dumps({"tool": "model.build", "arguments": {"version": "v1"}})),
            ]
            writer.executemany("INSERT INTO jobs VALUES (?, NULL, ?, NULL, ?)", rows)
            assert saved(project.save("the lamp", version="0.1.0")).version == "0.1.0"
            host.events.poll()
            _, version_saved = listener.until("version.saved")
            _, queued = listener.until("build.queued")
            writer.execute(
                "UPDATE jobs SET status = 'running', entry = ? WHERE job_id = ?",
                (_entry(good, "running"), good),
            )
            _, started = listener.until("build.started")
            listener.close()
    finally:
        writer.close()

    assert version_saved["version"] == "0.1.0"
    assert queued == {"type": "build.queued", "job": good, "version": "0.1.0"}
    assert started == {"type": "build.started", "job": good, "version": "0.1.0"}
    assert [data.get("job") for _, data in listener.messages if data["type"].startswith("build.")] == [
        good,
        good,
    ]


def _read_all(sock: socket.socket) -> bytes:
    data = b""
    while chunk := sock.recv(4096):
        data += chunk
    return data


def test_a_connection_past_the_most_handlers_gets_a_bare_503_and_one_more_is_answered_once_one_closes(
    lamp: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """:data:`MOST_HANDLERS` connections that send nothing hold every place, as stalled clients do; the read
    timeout is raised so none lets go before the test does. The next connection, which sends nothing either so the
    host's close can't race its request, is answered 503 with no thread of its own; once one holder closes, a GET
    is answered again."""
    monkeypatch.setattr(preview_host._Handler, "timeout", 600)  # noqa: SLF001 - the holders must outlast the test
    monkeypatch.setattr(preview_host, "HEADER_DEADLINE_S", 600.0, raising=False)
    with _serving(lamp) as host:
        holders = [socket.create_connection((LOOPBACK, host.port), timeout=60) for _ in range(MOST_HANDLERS)]
        past = socket.create_connection((LOOPBACK, host.port), timeout=60)
        refused = _read_all(past)
        past.close()
        holders.pop().close()
        statuses: list[int | None] = []
        budget = Budget()

        def answered() -> bool:
            statuses.append(_probe(host.port, budget.left()))
            return statuses[-1] != 503  # noqa: PLR2004 - the closed holder's thread frees its place once its read ends

        wait_until(answered, budget.left(), what="the closed holder's place to free")
        status = statuses[-1]
        for each in holders:
            each.close()

    head, _, body = refused.partition(b"\r\n\r\n")
    assert head.splitlines()[0] == b"HTTP/1.0 503 Service Unavailable"
    assert body == b"serve answers its most connections at once; try it again\n"
    assert status == 200  # noqa: PLR2004


def _probe(port: int, timeout: float = 60) -> int | None:
    """The status of a ``GET /``, None when the connection failed or took past ``timeout`` seconds."""
    connection = http.client.HTTPConnection(LOOPBACK, port, timeout=timeout)
    try:
        connection.request("GET", "/")
        answer = connection.getresponse()
        answer.read()
        return answer.status
    except (OSError, http.client.HTTPException):
        return None
    finally:
        connection.close()


def test_clients_that_send_their_headers_a_byte_at_a_time_are_closed_at_the_header_deadline(
    lamp: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """:data:`MOST_HANDLERS` clients each send a byte every round, so none of their reads ever times out: only a
    deadline on the request line and headers as a whole frees their places (bead bhn-asfud). The probe is the
    first request the host answers again; the deadline is lowered so it comes within rounds, and the round
    count only bounds the loop, pytest-timeout ends a host that never frees a place."""
    monkeypatch.setattr(preview_host, "HEADER_DEADLINE_S", 0.3, raising=False)
    monkeypatch.setattr(preview_host._Handler, "timeout", 600)  # noqa: SLF001 - no read of its own ends a client
    with _serving(lamp) as host:
        tricklers = [
            socket.create_connection((LOOPBACK, host.port), timeout=60) for _ in range(MOST_HANDLERS)
        ]
        for each in tricklers:
            each.sendall(b"GET / HTTP/1.1\r\nX-Slow: ")
        statuses: list[int | None] = []
        budget = Budget()

        def a_place_freed() -> bool:
            for each in tricklers:
                with contextlib.suppress(OSError):  # a closed one is the deadline's
                    each.sendall(b"a")
            statuses.append(_probe(host.port, budget.left()))
            return statuses[-1] == 200  # noqa: PLR2004

        wait_until(a_place_freed, budget.left(), what="the header deadline to free a place")
        status = statuses[-1]
        closed = []
        for each in tricklers:
            each.settimeout(60)
            try:
                closed.append(each.recv(4096) == b"")
            except OSError:
                closed.append(True)  # reset: the host closed it with the rest of its bytes unread
            each.close()

    assert status == 200  # noqa: PLR2004
    assert all(closed)


def _save_again(project: World, version: str) -> str:
    """Save the project as ``version`` after a one-line edit, and its version commit."""
    spec = project.folder / "spec.md"
    spec.write_text(spec.read_text() + f"\nVersion {version}.\n")
    assert saved(project.save(f"version {version}", version=version)).version == version
    return project.git("rev-parse", f"v{version}^{{commit}}").strip()


def test_a_walk_past_the_ref_limit_reads_as_unreadable_and_tells_the_build_once_the_walk_fits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The walk of the repository's refs is cut at :data:`~events.MOST_REFS_WALKED`: a poll past it reads no refs,
    keeps the last state and tells nothing, rather than a part of them; the build attached meanwhile is told by the
    first poll the walk fits (bead bhn-asfud). The host's own poller never wakes during the test (its period is
    set past the run), so the only polls are the two this test makes: one of its ticks between the attach and the
    cut would tell the build before the walk is cut (bead bhn-r33is)."""
    project = world(tmp_path, lamp=True)
    version = saved(project.save("the lamp", version="0.1.0")).version
    monkeypatch.setattr(events, "POLL_S", 3600.0)
    with _serving(project) as host:
        listener = _listen(host.port)
        assert attach(project.open(), _build(project, version))
        monkeypatch.setattr(events, "MOST_REFS_WALKED", 1, raising=False)
        host.events.poll()
        cut = [data["type"] for _, data in listener.count(host.events.newest())]
        monkeypatch.setattr(events, "MOST_REFS_WALKED", 100_000, raising=False)
        host.events.poll()
        _, attached = listener.until("build.attached")
        listener.close()

    assert cut == ["feed.degraded"]  # told once, in place of the build and the refs it can't read
    assert attached["version"] == "0.1.0"


def test_a_poll_looks_at_the_first_new_refs_only_and_the_rest_are_told_by_the_polls_after_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = world(tmp_path, lamp=True)
    commits = {version: _save_again(project, version) for version in ("0.1.0", "0.2.0", "0.3.0")}
    monkeypatch.setattr(events, "MOST_NEW_REFS", 1, raising=False)
    monkeypatch.setattr(
        events, "POLL_S", 3600.0
    )  # only the four polls below run: a tick of the host's would take a ref first (bhn-r33is)
    told = []
    with _serving(project) as host:
        for version, commit in commits.items():
            project.git("update-ref", f"refs/tags/release/v{version}", commit)
        for _ in range(4):
            before = host.events.newest()
            host.events.poll()
            told.append(host.events.newest() - before)
        listener = _listen(host.port, {"Last-Event-ID": host.events.event_id(0)})
        messages = listener.count(3)
        listener.close()

    assert told == [1, 1, 1, 0]
    assert sorted(data["version"] for _, data in messages) == ["0.1.0", "0.2.0", "0.3.0"]
    assert {data["type"] for _, data in messages} == {"release.composed"}


def test_a_build_ref_that_is_no_whole_build_of_its_version_tells_no_build_attached(tmp_path: Path) -> None:
    """A ref under ``<P>/builds/`` whose commit isn't the version's build, its parent another, tells nothing;
    the whole build attached for real is told (bead bhn-asfud)."""
    project = world(tmp_path, lamp=True)
    saved(project.save("the lamp", version="0.1.0"))
    commit = _save_again(project, "0.2.0")
    ref = build_ref(project.open().project_id, commit)
    with _serving(project) as host:
        listener = _listen(host.port)
        project.git(
            "update-ref", ref, commit
        )  # the version's own commit: its parent is not the version commit
        host.events.poll()
        bogus = host.events.newest()
        project.git("update-ref", "-d", ref)
        host.events.poll()
        assert attach(project.open(), _build(project, "0.2.0"))
        host.events.poll()
        _, attached = listener.until("build.attached")
        listener.close()

    assert bogus == 0
    assert attached["version"] == "0.2.0"
    assert [data["type"] for _, data in listener.messages].count("build.attached") == 1


def test_a_build_ref_nested_below_another_version_credits_that_version_with_no_build(tmp_path: Path) -> None:
    """``<P>/builds/<A>/<B>`` at B's real build is no build of A: the event is labelled by the version commit the
    ref's name opens with, so it is told only for the exact ``<P>/builds/<A>`` of A's own build (PR #1541 r1)."""
    project = world(tmp_path, lamp=True)
    first = _save_again(project, "0.1.0")
    second = _save_again(project, "0.2.0")
    assert attach(project.open(), _build(project, "0.2.0"))
    project_id = project.open().project_id
    b_build = project.git("rev-parse", build_ref(project_id, second)).strip()
    nested = f"{build_ref(project_id, first)}/{second}"
    with _serving(project) as host:
        listener = _listen(host.port)
        project.git("update-ref", nested, b_build)
        host.events.poll()
        nested_told = host.events.newest()
        project.git("update-ref", "-d", nested)
        assert attach(project.open(), _build(project, "0.1.0"))
        host.events.poll()
        _, attached = listener.until("build.attached")
        listener.close()

    assert nested_told == 0
    a_build = project.git("rev-parse", build_ref(project_id, first)).strip()
    assert (attached["version"], attached["build_commit"]) == ("0.1.0", a_build)
    assert [data["type"] for _, data in listener.messages].count("build.attached") == 1


def test_the_journal_read_looks_at_the_newest_rows_only_and_skips_a_long_entry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The limit is taken before the length is read: of the two newest rows the long one is no job, and the older
    rows are not looked at, so the work of a read is bounded by the limit, not by the journal (bead bhn-86eah)."""
    project = world(tmp_path, lamp=True)
    writer = _journal(project.folder / ".benchhand" / "jobs.sqlite")
    try:
        jobs = [JOB.format(number) for number in range(5)]
        writer.executemany(
            "INSERT INTO jobs VALUES (?, NULL, 'succeeded', NULL, ?)",
            [(job, _entry(job, "succeeded")) for job in jobs],
        )
        long = JOB.format(9)
        writer.execute(
            "INSERT INTO jobs VALUES (?, NULL, 'succeeded', NULL, ?)",
            (long, _entry(long, "succeeded") + " " * 400),
        )
        monkeypatch.setattr(events, "ENTRY_MAX_CHARS", 300, raising=False)
        monkeypatch.setattr(events, "MOST_JOB_ROWS", 2, raising=False)
        found = events._jobs(project.folder)  # noqa: SLF001 - the poller's read of the journal
    finally:
        writer.close()

    assert found == {jobs[4]: ("succeeded", "0.1.0")}


def test_a_live_build_is_read_whatever_newer_rows_the_journal_holds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A job that moves from queued to running keeps its place in the journal, so newer final rows don't hide it:
    with room for one row of each kind, the running build is still read (bead bhn-86eah, PR #1541 r1)."""
    project = world(tmp_path, lamp=True)
    writer = _journal(project.folder / ".benchhand" / "jobs.sqlite")
    try:
        live, newer = JOB.format(1), JOB.format(2)
        writer.execute("INSERT INTO jobs VALUES (?, NULL, 'queued', NULL, ?)", (live, _entry(live, "queued")))
        writer.execute(
            "INSERT INTO jobs VALUES (?, NULL, 'succeeded', NULL, ?)", (newer, _entry(newer, "succeeded"))
        )
        writer.execute(
            "UPDATE jobs SET status = 'running', entry = ? WHERE job_id = ?", (_entry(live, "running"), live)
        )
        monkeypatch.setattr(events, "MOST_JOB_ROWS", 1, raising=False)
        found = events._jobs(project.folder)  # noqa: SLF001 - the poller's read of the journal
    finally:
        writer.close()

    assert found == {live: ("running", "0.1.0"), newer: ("succeeded", "0.1.0")}


def test_a_repository_with_more_tags_than_the_limit_reads_no_versions_and_tells_the_save_once_it_fits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The tags are counted by name before any tag's object or manifest is read; past :data:`~events.MOST_TAGS_WALKED`
    the poll keeps the last state and tells nothing, and the save made meanwhile is told by the first poll that
    fits (bead bhn-86eah)."""
    project = world(tmp_path, lamp=True)
    saved(project.save("the lamp", version="0.1.0"))
    monkeypatch.setattr(events, "MOST_TAGS_WALKED", 1, raising=False)
    with _serving(project) as host:
        listener = _listen(host.port)
        _save_again(project, "0.2.0")
        host.events.poll()
        cut = [data["type"] for _, data in listener.count(host.events.newest())]
        monkeypatch.setattr(events, "MOST_TAGS_WALKED", 5_000, raising=False)
        host.events.poll()
        _, told = listener.until("version.saved")
        listener.close()

    assert cut == ["feed.degraded"]
    assert told["version"] == "0.2.0"


def test_a_build_ref_repaired_in_place_is_told_once_it_is_a_whole_build(tmp_path: Path) -> None:
    """A poll that rejects a build ref remembers what the ref named, not that it exists: the same ref moved to the
    version's real build, with no delete between, is a new ref and tells ``build.attached`` (bead bhn-86eah, PR
    #1541 r1)."""
    project = world(tmp_path, lamp=True)
    commit = _save_again(project, "0.1.0")
    assert attach(project.open(), _build(project, "0.1.0"))
    ref = build_ref(project.open().project_id, commit)
    build = project.git("rev-parse", ref).strip()
    with _serving(project) as host:
        listener = _listen(host.port)
        project.git("update-ref", ref, commit)  # in place: the version's own commit is no build of it
        host.events.poll()
        rejected = host.events.newest()
        project.git("update-ref", ref, build)
        host.events.poll()
        told = host.events.newest()
        assert (rejected, told) == (0, 1)  # before the wait, which an unrepaired ref would never end
        _, attached = listener.until("build.attached")
        listener.close()

    assert attached == {"type": "build.attached", "version": "0.1.0", "build_commit": build}


def _unrelated_tags(project: World, count: int) -> None:
    """``count`` tags of other projects and releases: names under no prefix of this project."""
    commit = project.git("rev-parse", "HEAD").strip()
    for number in range(count):
        project.git("update-ref", f"refs/tags/other-{number}", commit)


def test_tags_of_other_projects_never_cross_the_tag_limit_so_the_build_is_followed_to_its_attachment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1563 r1 P0: the limit counted every tag of the repository, so a shared one silenced the tag and ref events
    while the journal's ``build.started`` still came, and the band stayed on Building. Only the tags under this
    project's prefix count: with room for two, five of others change nothing, and the save, the build's start and
    end and its attachment are all told (bead bhn-86eah)."""
    project = world(tmp_path, lamp=True)
    saved(project.save("the lamp", version="0.1.0"))
    monkeypatch.setattr(events, "MOST_TAGS_WALKED", 2, raising=False)
    _unrelated_tags(project, 5)
    monkeypatch.setattr(
        events, "POLL_S", 3600.0
    )  # only this test's polls run, so the attachment and the end share one (bhn-r33is)
    writer = _journal(project.folder / ".benchhand" / "jobs.sqlite")
    try:
        with _serving(project) as host:
            listener = _listen(host.port)
            commit = _save_again(project, "0.2.0")
            job = JOB.format(1)
            writer.execute(
                "INSERT INTO jobs VALUES (?, NULL, 'running', NULL, ?)",
                (job, _entry(job, "running", "0.2.0")),
            )
            host.events.poll()
            assert attach(project.open(), _build(project, "0.2.0"))
            writer.execute(
                "UPDATE jobs SET status = 'succeeded', entry = ? WHERE job_id = ?",
                (_entry(job, "succeeded", "0.2.0"), job),
            )
            host.events.poll()
            _, attached = listener.until("build.attached")
            listener.until("build.finished")
            degraded = host.events.degraded
            listener.close()
    finally:
        writer.close()

    assert not degraded
    types = [data["type"] for _, data in listener.messages]
    assert "feed.degraded" not in types
    assert {"version.saved", "build.started", "build.finished", "build.attached"} <= set(types)
    assert attached["version"] == "0.2.0"
    assert commit == project.git("rev-parse", "v0.2.0^{commit}").strip()


def _near_miss_tags(project: World, names: list[str]) -> None:
    """Tags that start with the project's prefix ``v`` or hold a semver under another prefix, none of them a version
    of this project: a tag that is a prefix of the project and a valid semver is what counts."""
    commit = project.git("rev-parse", "HEAD").strip()
    for name in names:
        project.git("update-ref", f"refs/tags/{name}", commit)


def test_tags_that_only_start_with_the_prefix_or_end_in_a_semver_never_cross_the_tag_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bead bhn-b2486: ``ver-0.1.0`` starts with ``v`` and ``rel-1.0.0`` ends in a semver, and neither is this
    project's tag, as the save side's overlap rule reads ``prefix + semver``. With room for two, six of them change
    nothing: the save is told and the feed isn't degraded."""
    project = world(tmp_path, lamp=True)
    saved(project.save("the lamp", version="0.1.0"))
    monkeypatch.setattr(events, "MOST_TAGS_WALKED", 2, raising=False)
    _near_miss_tags(
        project,
        ["ver-0.1.0", "ver-0.2.0", "vnext", "v-wip", "rel-1.0.0", "release/v1.0.0"],
    )
    with _serving(project) as host:
        listener = _listen(host.port)
        _save_again(project, "0.2.0")
        host.events.poll()
        _, told = listener.until("version.saved")
        degraded = host.events.degraded
        listener.close()

    assert told["version"] == "0.2.0"
    assert not degraded


def test_the_tags_of_a_prefix_the_settings_no_longer_name_count_when_serve_starts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bead bhn-b2486: two versions were saved under ``v`` and the settings now say ``r``. On a cold start the poller
    has no version of its own to take the old prefix from, so it reads the project's recorded prefixes: its two
    tags count, and past a limit of one the feed is degraded as serve starts."""
    project = world(tmp_path, lamp=True)
    saved(project.save("the lamp", version="0.1.0"))
    _save_again(project, "0.2.0")
    config = project.folder / "benchhand.toml"
    config.write_text(config.read_text() + '\n[git]\ntag_prefix = "r"\n')
    monkeypatch.setattr(events, "MOST_TAGS_WALKED", 1, raising=False)
    with _serving(project) as host:
        degraded = host.events.degraded

    assert degraded


def _saved_under_ver(project: World) -> Path:
    """Save 0.1.0 and 0.2.0 under the prefix ``ver-``, then set the prefix to ``v``; the settings file."""
    config = project.folder / "benchhand.toml"
    original = config.read_text()
    config.write_text(original + '\n[git]\ntag_prefix = "ver-"\n')
    for version in ("0.1.0", "0.2.0"):
        spec = project.folder / "spec.md"
        spec.write_text(spec.read_text() + f"\nVersion {version}.\n")
        assert saved(project.save(f"version {version}", version=version)).version == version
    config.write_text(original + '\n[git]\ntag_prefix = "v"\n')
    return config


def test_a_feed_past_the_ref_limit_as_serve_starts_stays_degraded_until_the_tags_of_a_past_prefix_fit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bead bhn-b2486, PR #1576 r1 P0: two versions saved under ``ver-``, the settings now ``v``, room for one tag,
    and one ref over the ref limit as serve starts. The first poll under the ref limit counts the tags under the
    prefixes it derives from that same pass, ``ver-`` too, so the feed stays degraded and tells no ``resync``."""
    project = world(tmp_path, lamp=True)
    _saved_under_ver(project)
    refs = len(project.git("for-each-ref", "--format=%(refname)").split())
    commit = project.git("rev-parse", "HEAD").strip()
    project.git("update-ref", "refs/heads/extra", commit)
    monkeypatch.setattr(events, "MOST_REFS_WALKED", refs, raising=False)
    monkeypatch.setattr(events, "MOST_TAGS_WALKED", 1, raising=False)
    with _serving(project) as host:
        assert host.events.degraded  # the ref limit, as serve starts
        project.git("update-ref", "-d", "refs/heads/extra")
        host.events.poll()
        degraded = host.events.degraded
        told = [data["type"] for _, data in host.events.wait(0, 0) or []]

    assert degraded
    assert "resync" not in told


def test_a_start_that_can_not_read_the_recorded_prefixes_is_degraded_not_healthy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bead bhn-b2486, PR #1576 r1 P0: two tags under the current prefix and room for one, and the read of the
    project's versions fails with an ``OSError``. The prefixes can't be derived, so the feed fails closed: degraded,
    where it used to start with no verdict, which reads as healthy; and the poll that reads again ends it."""
    project = world(tmp_path, lamp=True)
    saved(project.save("the lamp", version="0.1.0"))
    _save_again(project, "0.2.0")
    monkeypatch.setattr(events, "MOST_TAGS_WALKED", 1, raising=False)
    real = events.saved_versions

    def failing(*args: Any, **kwargs: Any) -> Any:
        raise OSError("no read")

    monkeypatch.setattr(events, "saved_versions", failing)
    with _serving(project) as host:
        starts_degraded = host.events.degraded
        host.events.poll()
        stays_degraded = host.events.degraded
        monkeypatch.setattr(events, "saved_versions", real)
        monkeypatch.setattr(events, "MOST_TAGS_WALKED", 5_000, raising=False)
        host.events.poll()
        recovered = not host.events.degraded
        told = [data["type"] for _, data in host.events.wait(0, 0) or []]

    assert starts_degraded
    assert stays_degraded
    assert recovered
    assert told == ["resync"]


def test_a_prefix_the_project_never_saved_under_is_not_kept_and_cannot_degrade_the_feed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bead bhn-b2486, PR #1576 r1 P2: an unsaved project that served with ``v`` and now says ``r`` counts only the
    tags under ``r``: two unrelated ``v`` names with room for one leave the feed healthy."""
    project = world(tmp_path, lamp=True)
    with _serving(project) as host:
        config = project.folder / "benchhand.toml"
        config.write_text(config.read_text() + '\n[git]\ntag_prefix = "r"\n')
        host.events.poll()
        monkeypatch.setattr(events, "MOST_TAGS_WALKED", 1, raising=False)
        _near_miss_tags(project, ["v1.0.0", "v2.0.0"])
        host.events.poll()
        degraded = host.events.degraded

    assert not degraded


def test_a_feed_past_the_tag_limit_says_so_to_a_new_stream_and_ends_it_with_a_resync_when_it_fits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1563 r1 P0: past the limit the feed no longer goes quiet. It tells ``feed.degraded`` once, tells it to a
    stream that opens meanwhile, and the first poll that reads the tags again tells the saves it missed and then
    ``resync``, so a client drops what it showed from the feed and reads the routes."""
    project = world(tmp_path, lamp=True)
    saved(project.save("the lamp", version="0.1.0"))
    monkeypatch.setattr(events, "MOST_TAGS_WALKED", 1, raising=False)
    with _serving(project) as host:
        first = _listen(host.port)
        _save_again(project, "0.2.0")
        host.events.poll()
        host.events.poll()  # told once, not once a poll
        late = _listen(host.port)
        _, opened = late.until("feed.degraded")
        monkeypatch.setattr(events, "MOST_TAGS_WALKED", 5_000, raising=False)
        host.events.poll()
        first.until("resync")
        first.until("version.saved")
        recovered = host.events.degraded
        first.close()
        late.close()

    assert [data["type"] for _, data in first.messages] == ["feed.degraded", "version.saved", "resync"]
    assert opened == {"type": "feed.degraded"}
    assert not recovered


def test_a_serve_that_starts_past_the_limit_recovers_with_a_resync_not_a_silent_baseline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1563 r1 P0: with the limit crossed as serve started, the first readable poll took the state as its
    baseline and told nothing of the gap. It sends ``resync``, and a stream that opened before says ``feed.degraded``."""
    project = world(tmp_path, lamp=True)
    saved(project.save("the lamp", version="0.1.0"))
    _save_again(project, "0.2.0")
    monkeypatch.setattr(events, "MOST_TAGS_WALKED", 1, raising=False)
    with _serving(project) as host:
        listener = _listen(host.port)
        _, told = listener.until("feed.degraded")
        host.events.poll()
        before = host.events.newest()
        monkeypatch.setattr(events, "MOST_TAGS_WALKED", 5_000, raising=False)
        host.events.poll()
        _, resync = listener.until("resync")
        listener.close()

    assert told == {"type": "feed.degraded"}
    assert before == 0  # nothing but the notice to the stream that opened
    assert resync == {"type": "resync"}


def test_a_known_live_builds_failure_is_told_whatever_newer_oversized_rows_the_journal_holds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1563 r1 P0: once the build failed in place its row fell into the window of final rows, where a newer
    oversized row took the one place and was then dropped by its length, so ``build.failed`` was never told and
    the band stayed on Building. A job the last poll saw live is read by its key (bead bhn-86eah)."""
    project = world(tmp_path, lamp=True)
    monkeypatch.setattr(events, "MOST_JOB_ROWS", 1, raising=False)
    monkeypatch.setattr(events, "ENTRY_MAX_CHARS", 300, raising=False)
    older, newer = JOB.format(1), JOB.format(2)
    writer = _journal(project.folder / ".benchhand" / "jobs.sqlite")
    try:
        writer.execute(
            "INSERT INTO jobs VALUES (?, NULL, 'queued', NULL, ?)", (older, _entry(older, "queued"))
        )
        with _serving(project) as host:
            listener = _listen(host.port)
            writer.execute(
                "UPDATE jobs SET status = 'running', entry = ? WHERE job_id = ?",
                (_entry(older, "running"), older),
            )
            host.events.poll()
            listener.until("build.started")
            writer.execute(
                "INSERT INTO jobs VALUES (?, NULL, 'succeeded', NULL, ?)",
                (newer, _entry(newer, "succeeded") + " " * 400),
            )
            writer.execute(
                "UPDATE jobs SET status = 'failed', entry = ? WHERE job_id = ?",
                (_entry(older, "failed"), older),
            )
            host.events.poll()
            _, failed = listener.until("build.failed")
            listener.close()
    finally:
        writer.close()

    assert failed == {
        "type": "build.failed",
        "job": older,
        "version": "0.1.0",
        "reason": "serve.build_job_failed",
    }


def test_a_live_job_the_read_can_no_longer_reach_degrades_the_feed_rather_than_leaving_building_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1563 r1 P0: with more live jobs than are read by key, an older job that started, became the one a client
    shows, and ended behind newer oversized final rows was never told, so Building stayed up. The feed says it can
    no longer tell (``feed.degraded``, which clears Building), and ends it with a ``resync`` once the job is no
    longer one it waits for (bead bhn-86eah)."""
    project = world(tmp_path, lamp=True)
    monkeypatch.setattr(events, "MOST_KNOWN_LIVE", 1, raising=False)
    monkeypatch.setattr(events, "MOST_JOB_ROWS", 2, raising=False)
    monkeypatch.setattr(events, "ENTRY_MAX_CHARS", 300, raising=False)
    older, newer, big_a, big_b = (JOB.format(number) for number in (1, 2, 3, 4))
    writer = _journal(project.folder / ".benchhand" / "jobs.sqlite")
    try:
        for job in (older, newer):
            writer.execute(
                "INSERT INTO jobs VALUES (?, NULL, 'queued', NULL, ?)", (job, _entry(job, "queued"))
            )
        with _serving(project) as host:
            listener = _listen(host.port)
            writer.execute(
                "UPDATE jobs SET status = 'running', entry = ? WHERE job_id = ?",
                (_entry(older, "running"), older),
            )
            host.events.poll()
            listener.until("build.started")
            for job in (big_a, big_b):
                writer.execute(
                    "INSERT INTO jobs VALUES (?, NULL, 'succeeded', NULL, ?)",
                    (job, _entry(job, "succeeded") + " " * 400),
                )
            writer.execute(
                "UPDATE jobs SET status = 'failed', entry = ? WHERE job_id = ?",
                (_entry(older, "failed"), older),
            )
            host.events.poll()
            _, degraded = listener.until("feed.degraded")
            host.events.poll()
            _, resync = listener.until("resync")
            listener.close()
    finally:
        writer.close()

    assert degraded == {"type": "feed.degraded"}
    assert resync == {"type": "resync"}
    assert "build.failed" not in [data["type"] for _, data in listener.messages]
