# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand mcp``'s session and its project (spec 014, FR-008, FR-025, FR-026, FR-029, FR-055; research R8; bead
bhn-5c5i7).

Each test builds the edge as ``main()`` does for ``benchhand mcp`` (``build_edge(server=True)``) and runs ``serve()``
on two pipes on a thread of its own, with a scripted client that may advertise ``roots`` and answers the server's
``roots/list`` request with the roots it was given, after a delay when told. The projects are copies of
``tests/fixtures/lamp-fdm``, the v8 layout. ``--project`` without a record is a start error in
``test_server_stdio.py``'s ``test_a_project_option_without_a_benchhand_toml_is_a_start_error``."""

from __future__ import annotations

import hashlib
import io
import json
import os
import queue
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import anyio
import pytest
from benchhand.cli.edge import Edge, build_edge
from benchhand.server.serve import bound_value, serve
from benchhand.server.session import RootsDiscovery, file_root
from benchhand_core.middleware import Surface
from benchhand_core.project.open import Opened, open_project
from benchhand_core.tools import project_open
from confirm_support import confirming
from test_server_stdio import LAMP_FDM, WAIT_S, host
from wait_support import poll

ROOTS = {"roots": {"listChanged": True}}
READ_ONLY_SANDBOX = {"experimental": {"codex/sandbox-state": {"sandboxPolicy": {"type": "read-only"}}}}
MODERN = "2026-07-28"


@dataclass
class Script:
    """What the client advertises at ``initialize`` and how it answers ``roots/list``: the root URIs of each answer
    in turn (the last repeats), after ``delay_s``."""

    capabilities: dict[str, Any] = field(default_factory=dict)
    answers: list[list[str]] = field(default_factory=list)
    delay_s: float = 0.0
    asked: int = 0


class RootsClient:
    """``serve()`` on two pipes, and a client that answers the server's ``roots/list`` by ``script``."""

    def __init__(self, edge: Edge, script: Script, *, initialize: bool = True) -> None:
        self.edge = edge
        self.script = script
        self.exit: int | None = None
        self._replies: queue.Queue[dict[str, Any]] = queue.Queue()
        self._lock = threading.Lock()
        self._next = 0
        self.in_call = False
        self.server_requests: list[tuple[str, bool]] = []
        """Each request the server made of the client: its method, and whether a call was in flight."""
        in_read, in_write = os.pipe()
        out_read, out_write = os.pipe()
        self._to_server = os.fdopen(in_write, "wb")
        self._from_server = os.fdopen(out_read, "rb")
        self._server = threading.Thread(
            target=self._serve, args=(os.fdopen(in_read, "rb"), os.fdopen(out_write, "wb")), daemon=True
        )
        self._server.start()
        threading.Thread(target=self._read, daemon=True).start()
        if initialize:
            params = {
                "protocolVersion": "2025-06-18",
                "capabilities": script.capabilities,
                "clientInfo": {"name": "test", "version": "0"},
            }
            self.request("initialize", params)
            self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def _serve(self, stdin: Any, stdout: Any) -> None:
        sink = io.TextIOWrapper(stdout, encoding="utf-8")
        try:
            self.exit = serve(self.edge, stdin=stdin, stdout=anyio.wrap_file(sink))
        finally:
            sink.close()

    def _read(self) -> None:
        while line := self._from_server.readline():
            message = json.loads(line)
            if "method" in message:
                self.server_requests.append((message["method"], self.in_call))
            if message.get("method") == "roots/list":
                threading.Thread(target=self._answer, args=(message["id"],), daemon=True).start()
            elif "id" in message:
                self._replies.put(message)

    def _answer(self, request_id: object) -> None:
        answers = self.script.answers
        uris = answers[min(self.script.asked, len(answers) - 1)] if answers else []
        self.script.asked += 1
        time.sleep(self.script.delay_s)
        self.send({"jsonrpc": "2.0", "id": request_id, "result": {"roots": [{"uri": uri} for uri in uris]}})

    def send(self, message: dict[str, Any]) -> None:
        with self._lock:
            self._to_server.write(json.dumps(message).encode() + b"\n")
            self._to_server.flush()

    def request(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            self._next += 1
            number = self._next
        self.send({"jsonrpc": "2.0", "id": number, "method": method, "params": params})
        reply = self._replies.get(timeout=WAIT_S)
        assert reply["id"] == number, reply
        return reply

    def call(
        self, tool: str, arguments: dict[str, Any], meta: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """``ask``, and for an ``init`` the server refuses as unconfirmed, the call its refusal names (the user's yes,
        ``confirm_support``)."""
        return confirming(self.ask, tool, arguments, meta)

    def ask(self, tool: str, arguments: dict[str, Any], meta: dict[str, Any] | None = None) -> dict[str, Any]:
        params: dict[str, Any] = {"name": tool, "arguments": arguments}
        if meta is not None:
            params["_meta"] = meta
        self.in_call = True
        try:
            reply = self.request("tools/call", params)
        finally:
            self.in_call = False
        assert "result" in reply, reply
        return reply["result"]["structuredContent"]

    def end_input(self) -> int | None:
        self._to_server.close()
        self._server.join(WAIT_S)
        assert not self._server.is_alive(), "the server kept serving after end of input"
        return self.exit


@pytest.fixture
def clients() -> Iterator[list[RootsClient]]:
    started: list[RootsClient] = []
    yield started
    for client in started:
        if client.exit is None:
            client.end_input()
        client.edge.close()


def _lamp(tmp_path: Path, name: str) -> Path:
    copy = tmp_path / name
    shutil.copytree(LAMP_FDM, copy)
    return copy.resolve()


def _empty(tmp_path: Path, name: str) -> Path:
    folder = tmp_path / name
    folder.mkdir()
    return folder.resolve()


def _start(
    clients: list[RootsClient],
    tmp_path: Path,
    cwd: Path,
    script: Script | None = None,
    *,
    options: dict[str, Any] | None = None,
) -> RootsClient:
    """A client of a server started in ``cwd``; ``options`` may give ``given``, the ``--project`` folder,
    ``initialize``, False for a client that sends no ``initialize``, and ``state``, the ``BENCHHAND_STATE_DIR``."""
    found = options or {}
    started = host(cwd, tmp_path)
    if "state" in found:
        started = replace(started, environ={**started.environ, "BENCHHAND_STATE_DIR": str(found["state"])})
    edge = build_edge(found.get("given"), started, server=True)
    client = RootsClient(edge, script or Script(), initialize=found.get("initialize", True))
    clients.append(client)
    return client


def _opened(client: RootsClient) -> tuple[str | None, str | None]:
    """The root and source ``project.open`` with no folder reports, opening the bound lamp copy with ``init``, since
    it holds no project id yet; ``(None, None)`` for a session with no project, which refuses it as not bound."""
    envelope = client.call("project.open", {"init": True})
    if envelope["status"] == "refused":
        assert [finding["code"] for finding in envelope["findings"]] == ["project.not_bound"], envelope
        return None, None
    assert envelope["status"] == "ok", envelope
    payload = envelope["payload"]
    return payload.get("root"), payload.get("source")


def test_the_project_option_binds_at_start_as_option(tmp_path: Path, clients: list[RootsClient]) -> None:
    lamp = _lamp(tmp_path, "lamp")
    client = _start(clients, tmp_path, _empty(tmp_path, "work"), options={"given": lamp})

    assert _opened(client) == (str(lamp), "option")


def test_the_server_asks_only_for_roots_and_only_between_calls(
    tmp_path: Path, clients: list[RootsClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-009: over a session, the only request the server makes is ``roots/list``, once after ``initialized`` and
    once after a roots change, and none while a call is in flight; it sends no elicitation or sampling. Each call
    waits until the server took the answer before it, as the request alone may still have its answer on the way."""
    lamp = _lamp(tmp_path, "lamp")
    other = _empty(tmp_path, "other")
    answered = _answered(monkeypatch)
    client = _start(clients, tmp_path, other, Script(ROOTS, answers=[[], [lamp.as_uri()]]))
    assert answered.get(timeout=WAIT_S) == []
    client.call("flow.guide", {})
    client.send({"jsonrpc": "2.0", "method": "notifications/roots/list_changed"})
    assert answered.get(timeout=WAIT_S) == [lamp.as_uri()]
    opened = client.call("project.open", {"init": True})
    client.call("flow.guide", {})
    assert client.end_input() == 0

    assert opened["payload"]["root"] == str(lamp)
    assert client.server_requests == [("roots/list", False), ("roots/list", False)]


def test_the_one_root_that_holds_a_record_binds_as_root(tmp_path: Path, clients: list[RootsClient]) -> None:
    lamp, empty = _lamp(tmp_path, "lamp"), _empty(tmp_path, "empty")
    script = Script(ROOTS, [[empty.as_uri(), lamp.as_uri()]])
    client = _start(clients, tmp_path, _empty(tmp_path, "work"), script)

    assert _opened(client) == (str(lamp), "root")


def test_the_working_directory_binds_when_no_root_holds_a_record(
    tmp_path: Path, clients: list[RootsClient]
) -> None:
    lamp = _lamp(tmp_path, "lamp")
    script = Script(ROOTS, [[_empty(tmp_path, "empty").as_uri()]])
    client = _start(clients, tmp_path, lamp, script)

    assert _opened(client) == (str(lamp), "working_directory")


def test_symlinked_project_option_binds_its_resolved_folder(
    tmp_path: Path, clients: list[RootsClient]
) -> None:
    """Ported from the prototype's ``test_output_budget.py:116``: a symlinked root counts as its resolved form."""
    lamp = _lamp(tmp_path, "lamp")
    link = tmp_path / "link"
    link.symlink_to(lamp)
    client = _start(clients, tmp_path, _empty(tmp_path, "work"), options={"given": link})

    assert _opened(client) == (str(lamp), "option")


def test_a_late_root_before_the_deadline_outranks_a_working_directory_with_another_record(
    tmp_path: Path, clients: list[RootsClient]
) -> None:
    """The root answers 0.3 s after ``initialized``, within the 2 s deadline; the first call, sent at once, waits
    for it rather than binding the working directory."""
    lamp, here = _lamp(tmp_path, "lamp"), _lamp(tmp_path, "here")
    client = _start(clients, tmp_path, here, Script(ROOTS, [[lamp.as_uri()]], delay_s=0.3))

    assert _opened(client) == (str(lamp), "root")


def test_a_client_with_no_roots_capability_binds_the_working_directory(
    tmp_path: Path, clients: list[RootsClient]
) -> None:
    lamp = _lamp(tmp_path, "lamp")
    client = _start(clients, tmp_path, lamp, Script({}, [[_lamp(tmp_path, "other").as_uri()]]))

    assert _opened(client) == (str(lamp), "working_directory")
    assert client.script.asked == 0


def test_two_roots_with_records_and_neither_the_working_directory_bind_nothing(
    tmp_path: Path, clients: list[RootsClient]
) -> None:
    first, second = _lamp(tmp_path, "first"), _lamp(tmp_path, "second")
    client = _start(
        clients, tmp_path, _lamp(tmp_path, "here"), Script(ROOTS, [[first.as_uri(), second.as_uri()]])
    )

    assert _opened(client) == (None, None)
    assert client.edge.session.binding() is None


def test_of_two_roots_with_records_the_one_equal_to_the_working_directory_binds(
    tmp_path: Path, clients: list[RootsClient]
) -> None:
    here, other = _lamp(tmp_path, "here"), _lamp(tmp_path, "other")
    client = _start(clients, tmp_path, here, Script(ROOTS, [[other.as_uri(), here.as_uri()]]))

    assert _opened(client) == (str(here), "root")


def test_a_client_advertising_a_read_only_sandbox_has_it_on_its_own_profile(
    tmp_path: Path, clients: list[RootsClient]
) -> None:
    """Task review T7: one server per client on stdio, so each sees its own client's state only."""
    sandboxed = _start(clients, tmp_path, _lamp(tmp_path, "sandboxed"), Script(READ_ONLY_SANDBOX))
    plain = _start(clients, tmp_path, _lamp(tmp_path, "plain"), Script({}))

    assert sandboxed.call("project.open", {"init": True})["payload"]["read_only"] is True
    assert plain.call("project.open", {"init": True})["payload"]["read_only"] is False


def _modern_meta(capabilities: dict[str, Any]) -> dict[str, Any]:
    return {
        "io.modelcontextprotocol/protocolVersion": MODERN,
        "io.modelcontextprotocol/clientInfo": {"name": "test", "version": "0"},
        "io.modelcontextprotocol/clientCapabilities": capabilities,
    }


def test_on_2026_07_28_each_request_carries_its_own_profile(
    tmp_path: Path, clients: list[RootsClient]
) -> None:
    """FR-008: a profile from one request's metadata reaches that request only."""
    client = _start(clients, tmp_path, _lamp(tmp_path, "lamp"), options={"initialize": False})

    sandboxed = client.call("project.open", {"init": True}, _modern_meta(READ_ONLY_SANDBOX))
    plain = client.call("project.open", {"init": True}, _modern_meta({}))

    assert (sandboxed["payload"]["read_only"], plain["payload"]["read_only"]) == (True, False)


def test_on_2026_07_28_discovery_starts_at_the_first_request(
    tmp_path: Path, clients: list[RootsClient]
) -> None:
    """FR-026: no ``initialized`` comes, so nothing binds before the first request, which ends the discovery."""
    lamp = _lamp(tmp_path, "lamp")
    client = _start(clients, tmp_path, lamp, options={"initialize": False})
    time.sleep(0.2)  # a quiet period: a wrong bind before the first request has no event to wait for
    before = client.edge.session.binding()

    client.request("tools/list", {"_meta": _modern_meta(ROOTS)})

    assert before is None
    binding = client.edge.session.binding()
    assert binding is not None
    assert (binding.root, binding.source) == (lamp, "working_directory")


def test_a_symlinked_root_binds_its_target(tmp_path: Path, clients: list[RootsClient]) -> None:
    lamp = _lamp(tmp_path, "lamp")
    link = tmp_path / "link"
    link.symlink_to(lamp)
    client = _start(clients, tmp_path, _empty(tmp_path, "work"), Script(ROOTS, [[link.as_uri()]]))

    assert _opened(client) == (str(lamp), "root")


def test_a_product_file_that_links_outside_its_folder_is_refused(
    tmp_path: Path, clients: list[RootsClient]
) -> None:
    """Beside it, a root that holds a record binds alone: had the linked one counted, two roots would hold a record
    and nothing would bind."""
    outside, lamp = _lamp(tmp_path, "outside"), _lamp(tmp_path, "lamp")
    linked = _empty(tmp_path, "linked")
    (linked / "benchhand.toml").symlink_to(outside / "benchhand.toml")
    script = Script(ROOTS, [[linked.as_uri(), lamp.as_uri()]])
    client = _start(clients, tmp_path, _empty(tmp_path, "work"), script)

    assert _opened(client) == (str(lamp), "root")


def test_a_product_file_that_is_a_fifo_is_refused_without_being_read(
    tmp_path: Path, clients: list[RootsClient]
) -> None:
    """A read of the FIFO would block, with no writer, past the client's wait. Beside it, a root that holds a record
    binds alone: had the FIFO counted, two roots would hold a record and nothing would bind."""
    fifo, lamp = _empty(tmp_path, "fifo"), _lamp(tmp_path, "lamp")
    os.mkfifo(fifo / "benchhand.toml")
    script = Script(ROOTS, [[fifo.as_uri(), lamp.as_uri()]])
    client = _start(clients, tmp_path, _empty(tmp_path, "work"), script)

    assert _opened(client) == (str(lamp), "root")


def test_a_root_of_another_scheme_is_ignored(tmp_path: Path, clients: list[RootsClient]) -> None:
    lamp = _lamp(tmp_path, "lamp")
    remote = "https://example.invalid" + str(_lamp(tmp_path, "remote"))
    client = _start(clients, tmp_path, _empty(tmp_path, "work"), Script(ROOTS, [[remote, lamp.as_uri()]]))

    assert _opened(client) == (str(lamp), "root")


def test_no_client_root_sets_a_named_root(tmp_path: Path, clients: list[RootsClient]) -> None:
    """FR-018, FR-055: a root only selects the project folder; the named roots stay the edge's."""
    lamp = _lamp(tmp_path, "lamp")
    client = _start(clients, tmp_path, _empty(tmp_path, "work"), Script(ROOTS, [[lamp.as_uri()]]))
    before = client.edge.context(Surface.mcp)

    assert _opened(client) == (str(lamp), "root")
    after = client.edge.context(Surface.mcp)
    assert (after.user_config_root, after.package_roots, after.provider_roots) == (
        before.user_config_root,
        before.package_roots,
        before.provider_roots,
    )


PENDING_WRITE = """
import os, signal, sys, tomllib
from pathlib import Path
from benchhand_core.project.faults import fault_hook
from benchhand_core.project.onepath import OnePathWrite, sha256_of, write_one_path
from benchhand_core.project.store import find_store
from benchhand_core.storage.lock import hold_store_lock

folder = Path(sys.argv[1])
start = (folder / "spec.md").read_bytes()
project_id = tomllib.loads((folder / "benchhand.toml").read_text())["project"]["id"]
def kill(point):
    if point == "plan.synced":
        os.kill(os.getpid(), signal.SIGKILL)
with hold_store_lock(find_store(folder).common_dir, project_id), fault_hook(kill):
    write_one_path(folder, OnePathWrite("spec.md", sha256_of(start), b"# Lamp, edited\\n"))
"""
"""A one-path write of ``spec.md`` in the project ``argv[1]``, killed once its ``plan.json`` is synced, so the
project's next open settles the write plan it left."""


def _pending(tmp_path: Path, name: str) -> Path:
    """A lamp copy opened with ``init``, holding the pending write plan of a one-path write a kill left."""
    folder = _lamp(tmp_path, name)
    assert isinstance(open_project(folder, init=True), Opened)
    killed = subprocess.run([sys.executable, "-c", PENDING_WRITE, str(folder)], check=False)
    assert killed.returncode == -signal.SIGKILL
    assert list(folder.glob(".benchhand/tmp/write-*/plan.json")), "the kill left no write plan"
    return folder


def _tree(root: Path) -> dict[str, str]:
    """Every entry under ``root``, its git dir and refs included: a file's sha256, a link's target, or ``folder``."""
    entries: dict[str, str] = {}
    for folder, folders, files in os.walk(root):
        for name in (*folders, *files):
            path = Path(folder) / name
            key = path.relative_to(root).as_posix()
            if path.is_symlink():
                entries[key] = f"link:{os.readlink(path)}"
            else:
                entries[key] = "folder" if path.is_dir() else hashlib.sha256(path.read_bytes()).hexdigest()
    return entries


@dataclass
class Race:
    """The changed root list that races an open: ``answered`` once the server has taken the answer that names
    ``root``, whatever it bound."""

    root: Path
    answered: threading.Event = field(default_factory=threading.Event)


def _answered(monkeypatch: pytest.MonkeyPatch) -> queue.Queue[list[str]]:
    """The root answers the server takes, in order, each put once it has taken it, whatever it bound."""
    taken: queue.Queue[list[str]] = queue.Queue()
    found = RootsDiscovery._found  # noqa: SLF001 - the one step after which the answer is taken

    def recorded(discovery: RootsDiscovery, uris: list[str]) -> None:
        found(discovery, uris)
        taken.put(uris)

    monkeypatch.setattr(RootsDiscovery, "_found", recorded)
    return taken


def _raced_root(
    tmp_path: Path,
    clients: list[RootsClient],
    monkeypatch: pytest.MonkeyPatch,
    options: dict[str, Any] | None = None,
) -> tuple[RootsClient, Race]:
    """A client, of a server started with ``options``, whose first root answer names two records, so nothing binds,
    and whose next one names ``first`` alone, and the race of that next answer."""
    first, second = _lamp(tmp_path, "first"), _lamp(tmp_path, "second")
    race = Race(first)
    taken = RootsDiscovery._found  # noqa: SLF001 - the one step after which the answer is taken

    def found(discovery: RootsDiscovery, uris: list[str]) -> None:
        taken(discovery, uris)
        if uris == [first.as_uri()]:
            race.answered.set()

    monkeypatch.setattr(RootsDiscovery, "_found", found)
    script = Script(ROOTS, [[first.as_uri(), second.as_uri()], [first.as_uri()]])
    client = _start(clients, tmp_path, _empty(tmp_path, "work"), script, options=options)
    assert _opened(client) == (None, None)
    return client, race


def _in_background(client: RootsClient, folder: Path) -> tuple[threading.Thread, list[dict[str, Any]]]:
    """``project.open`` of ``folder`` with ``init``, on a thread of its own: the thread, and the envelope once it
    returned."""
    answers: list[dict[str, Any]] = []
    thread = threading.Thread(
        target=lambda: answers.append(client.call("project.open", {"folder": str(folder), "init": True})),
        daemon=True,
    )
    thread.start()
    return thread, answers


def test_a_changed_root_list_while_an_open_writes_waits_and_never_replaces_its_binding(
    tmp_path: Path, clients: list[RootsClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1203 review r1 (P0), B first: ``project.open(B, init=true)`` pauses after its check, before its first
    write; a changed root list names A meanwhile. The open holds the session, so it settles B's pending write plan
    and binds B, and A, answered while it held, binds nothing.

    PR-justified: near 1 s with its kill of a write; the one-binding rule (FR-026) keeps an open from writing a
    folder its session then refuses, and a break there writes into the user's project, too late for the nightly
    run."""
    client, race = _raced_root(tmp_path, clients, monkeypatch)
    opened = _pending(tmp_path, "opened")
    entered, release = threading.Event(), threading.Event()

    def paused(folder: Path, **options: bool) -> object:
        entered.set()
        assert release.wait(WAIT_S), "the test never released the open"
        return open_project(folder, **options)

    monkeypatch.setattr(project_open, "open_project", paused)
    thread, answers = _in_background(client, opened)
    assert entered.wait(WAIT_S), "the open never reached its first write"
    client.send({"jsonrpc": "2.0", "method": "notifications/roots/list_changed"})
    assert race.answered.wait(WAIT_S), "the changed root list was never answered"
    during = client.edge.session.binding()
    release.set()
    thread.join(WAIT_S)

    assert during is None
    [raced] = answers
    assert raced["status"] == "ok", raced
    binding = client.edge.session.binding()
    assert binding is not None
    assert (binding.root, binding.source) == (opened, "project_open")
    assert list(opened.glob(".benchhand/tmp/write-*")) == []  # the open settled the write plan it held
    assert _opened(client) == (str(opened), "project_open")


def _refused_after_its_check(
    client: RootsClient, race: Race, opened: Path, monkeypatch: pytest.MonkeyPatch
) -> dict[str, Any]:
    """``project.open(opened, init=true)`` paused right after its eligibility check while a changed root list binds
    ``race.root``: the envelope of the open, once it returned."""
    session = client.edge.session
    checked, release = threading.Event(), threading.Event()
    accepts = session.accepts

    def paused(folder: Path) -> bool:
        answer = accepts(folder)
        checked.set()
        assert release.wait(WAIT_S), "the test never released the open"
        return answer

    monkeypatch.setattr(session, "accepts", paused)
    thread, answers = _in_background(client, opened)
    assert checked.wait(WAIT_S), "the open never checked its folder"
    client.send({"jsonrpc": "2.0", "method": "notifications/roots/list_changed"})
    assert race.answered.wait(WAIT_S), "the changed root list was never answered"
    release.set()
    thread.join(WAIT_S)
    [raced] = answers
    return raced


def test_a_root_bound_after_an_open_s_check_refuses_the_open_before_it_writes(
    tmp_path: Path, clients: list[RootsClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1203 review r1 (P0), A first: ``project.open(B, init=true)`` pauses right after its eligibility check,
    and a changed root list binds A. The open is refused with ``project.session_bound``, and B's files, Git refs and
    pending write plan are as they were.

    PR-justified: near 1 s with its kill of a write; a refused open must write nothing into the folder it refused
    (FR-026), and a break there writes into the user's project, too late for the nightly run."""
    client, race = _raced_root(tmp_path, clients, monkeypatch)
    opened = _pending(tmp_path, "opened")
    before = _tree(opened)

    raced = _refused_after_its_check(client, race, opened, monkeypatch)

    assert [finding["code"] for finding in raced["findings"]] == ["project.session_bound"], raced
    binding = client.edge.session.binding()
    assert binding is not None
    assert (binding.root, binding.source) == (race.root, "root")
    assert _tree(opened) == before
    assert list(opened.glob(".benchhand/tmp/write-*/plan.json"))


def test_an_open_refused_at_its_reservation_logs_nothing_into_its_folder_holding_the_state_directory(
    tmp_path: Path, clients: list[RootsClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1203 review fix1 (P0): as above, with ``BENCHHAND_STATE_DIR`` inside B. The call started unbound, so its
    audit entry and chain log go to the state directory; the reservation's refusal names B as the folder it refused,
    so they are written nowhere in B, ``chain.audit.not_written`` says so, and B's logs, Git refs and pending write
    plan stay as they were.

    PR-justified: near 1 s with its kill of a write; a refused open must write nothing into the folder it refused
    (FR-026), and a break there writes into the user's project, too late for the nightly run."""
    opened = _pending(tmp_path, "opened")
    client, race = _raced_root(tmp_path, clients, monkeypatch, {"state": opened / "state"})
    assert list((opened / "state").rglob("*.jsonl")), "the unbound calls before logged nothing into the state"
    before = _tree(opened)

    raced = _refused_after_its_check(client, race, opened, monkeypatch)

    assert _tree(opened) == before
    assert list(opened.glob(".benchhand/tmp/write-*/plan.json"))
    codes = [finding["code"] for finding in raced["findings"]]
    assert codes == ["project.session_bound", "chain.audit.not_written"], raced
    binding = client.edge.session.binding()
    assert binding is not None
    assert (binding.root, binding.source) == (race.root, "root")


def test_a_root_the_client_withdrew_while_an_open_held_the_session_never_binds(
    tmp_path: Path, clients: list[RootsClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1203 review fix1 (P0): ``project.open(B)`` of a folder with no record holds the session and will be
    refused. Meanwhile the client's roots change to ``[A]``, A a project with a pending write plan, and then to
    ``[]``, in a working directory with no record. The empty answer supersedes A's waiting offer, so once B's open is
    refused the session stays unbound, and a folderless open leaves A's pending write plan and its whole tree as
    they were.

    PR-justified: near 1 s with its kill of a write; a root the client withdrew must never bind, and a break there
    settles writes in a project the user took out of the session, too late for the nightly run."""
    withdrawn, other = _pending(tmp_path, "withdrawn"), _lamp(tmp_path, "other")
    answered = _answered(monkeypatch)
    script = Script(ROOTS, [[withdrawn.as_uri(), other.as_uri()], [withdrawn.as_uri()], []])
    client = _start(clients, tmp_path, _empty(tmp_path, "work"), script)
    assert answered.get(timeout=WAIT_S) == [withdrawn.as_uri(), other.as_uri()]
    assert _opened(client) == (None, None)
    before = _tree(withdrawn)
    entered, release = threading.Event(), threading.Event()

    def paused(folder: Path, **options: bool) -> object:
        entered.set()
        assert release.wait(WAIT_S), "the test never released the open"
        return open_project(folder, **options)

    monkeypatch.setattr(project_open, "open_project", paused)
    answers: list[dict[str, Any]] = []
    empty = _empty(tmp_path, "empty")
    thread = threading.Thread(
        target=lambda: answers.append(client.call("project.open", {"folder": str(empty)})), daemon=True
    )
    thread.start()
    assert entered.wait(WAIT_S), "the open never reached its first write"
    for uris in ([withdrawn.as_uri()], []):
        client.send({"jsonrpc": "2.0", "method": "notifications/roots/list_changed"})
        assert answered.get(timeout=WAIT_S) == uris
    release.set()
    thread.join(WAIT_S)

    [refused] = answers
    assert [finding["code"] for finding in refused["findings"]] == ["project.not_found"], refused
    assert client.edge.session.binding() is None
    folderless = client.call("project.open", {})
    assert (folderless["status"], [each["code"] for each in folderless["findings"]]) == (
        "refused",
        ["project.not_bound"],
    ), folderless
    assert client.edge.session.binding() is None
    assert _tree(withdrawn) == before
    assert list(withdrawn.glob(".benchhand/tmp/write-*/plan.json"))


def test_on_python_3_12_a_root_binds_ahead_of_a_record_in_the_working_directory(
    tmp_path: Path, clients: list[RootsClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1203 review r1 (P1): Python 3.12, which the package supports, has no ``Path.from_uri``; the root's URI
    is still read, so the root outranks the working directory's record."""
    monkeypatch.delattr(Path, "from_uri", raising=False)
    lamp, here = _lamp(tmp_path, "lamp"), _lamp(tmp_path, "here")
    client = _start(clients, tmp_path, here, Script(ROOTS, [[lamp.as_uri()]]))

    assert _opened(client) == (str(lamp), "root")


def test_a_root_whose_authority_names_another_host_never_binds_a_local_record(
    tmp_path: Path, clients: list[RootsClient]
) -> None:
    """PR #1203 review r1 (P1): ``file://<first folder>/<rest>`` names ``/<rest>`` on the host ``<first folder>``.
    Python 3.13's ``Path.from_uri`` reads it as ``//<first folder>/<rest>``, which POSIX resolves to the local
    record; had it counted, two roots would hold a record and nothing would bind."""
    remote, lamp = _lamp(tmp_path, "remote"), _lamp(tmp_path, "lamp")
    authority, _, rest = remote.as_posix().removeprefix("/").partition("/")
    assert rest, "the record's path needs a folder below its first one"
    script = Script(ROOTS, [[f"file://{authority}/{rest}", lamp.as_uri()]])
    client = _start(clients, tmp_path, _empty(tmp_path, "work"), script)

    assert _opened(client) == (str(lamp), "root")


def test_a_root_whose_path_holds_an_escaped_nul_is_skipped_and_the_next_root_binds(
    tmp_path: Path, clients: list[RootsClient]
) -> None:
    """PR #1203 review r1 (P1): the NUL fails that root alone, never the answer's later roots."""
    lamp = _lamp(tmp_path, "lamp")
    nul = f"{_lamp(tmp_path, 'nul').as_uri()}%00"
    client = _start(clients, tmp_path, _empty(tmp_path, "work"), Script(ROOTS, [[nul, lamp.as_uri()]]))

    assert _opened(client) == (str(lamp), "root")


@pytest.mark.parametrize(
    ("uri", "folder"),
    [
        ("file:///srv/lamp", "/srv/lamp"),
        ("file:/srv/lamp", "/srv/lamp"),
        ("file://localhost/srv/lamp", "/srv/lamp"),
        ("FILE://LocalHost/srv/lamp", "/srv/lamp"),
        ("file:///srv/my%20lamp", "/srv/my lamp"),
        ("file://srv/lamp", None),
        ("file://user@localhost/srv/lamp", None),
        ("file://localhost:80/srv/lamp", None),
        ("file:////srv/lamp", None),
        ("file:srv/lamp", None),
        ("file:///srv/lamp%00", None),
        ("file:///srv/lamp%ff", None),
        ("file:///srv/lamp?x=1", None),
        ("file:///srv/lamp#top", None),
        ("https://example.invalid/srv/lamp", None),
        ("file:///srv/la%09mp", "/srv/la\tmp"),
        ("file:///srv/lamp%0A", "/srv/lamp\n"),
        ("file://local\thost/srv/lamp", None),
        ("file:///srv/la\tmp", None),
        ("file:///srv/lamp\r", None),
        ("file:///srv/\nlamp", None),
        ("file:///srv/lamp\x01", None),
        ("file:///srv/lamp\x7f", None),
        ("\x00file:///srv/lamp", None),
        (" file:///srv/lamp", None),
    ],
)
def test_a_file_root_names_a_folder_of_this_host_only(uri: str, folder: str | None) -> None:
    """PR #1203 review r1 (P1): the root's URI is parsed the same on every supported Python, ``Path.from_uri`` or
    none: no authority or ``localhost`` (RFC 8089), an absolute path that decodes as UTF-8 and holds no NUL."""
    assert file_root(uri) == (None if folder is None else Path(folder))


@pytest.mark.parametrize("where", ["authority", "path"])
def test_a_root_with_a_raw_tab_never_binds_the_record_it_normalizes_to(
    tmp_path: Path, clients: list[RootsClient], where: str
) -> None:
    """PR #1203 review fix1 (P0): ``urlsplit`` drops a raw TAB, so ``file://local<TAB>host/<X>`` and
    ``file:///<X with a TAB>`` would name the record X. Each is skipped, so the valid root after it binds alone, and
    X is untouched; had it counted, two roots would hold a record and nothing would bind."""
    normalized, lamp = _lamp(tmp_path, "normalized"), _lamp(tmp_path, "lamp")
    before = _tree(normalized)
    path = normalized.as_posix()
    raw = f"file://local\thost{path}" if where == "authority" else f"file://{path[:-2]}\t{path[-2:]}"
    script = Script(ROOTS, [[raw, lamp.as_uri()]])
    client = _start(clients, tmp_path, _empty(tmp_path, "work"), script)

    assert _opened(client) == (str(lamp), "root")
    assert _tree(normalized) == before


def test_the_session_id_is_32_random_url_safe_bytes(tmp_path: Path, clients: list[RootsClient]) -> None:
    """FR-025: 43 URL-safe characters, fresh for each server."""
    work = _empty(tmp_path, "work")
    ids = [_start(clients, tmp_path, work).edge.session_id for _ in range(2)]

    assert all(re.fullmatch(r"[A-Za-z0-9_-]{43}", each) for each in ids)
    assert ids[0] != ids[1]


def _mixed(tmp_path: Path, name: str, marker: str) -> Path:
    """A lamp copy with the prototype's ``marker`` beside its ``benchhand.toml``: a file there holds ``OLD_TEXT``."""
    lamp = _lamp(tmp_path, name)
    (lamp / marker).mkdir(parents=True)
    (lamp / marker / "kept.yaml").write_text(OLD_TEXT, encoding="utf-8")
    return lamp


OLD_TEXT = "the prototype's record, which benchhand no longer serves\n"


@pytest.mark.parametrize("marker", ["design", ".benchhand/sealed"])
@pytest.mark.parametrize("route", ["root", "working_directory"])
def test_a_folder_that_holds_the_prototypes_layout_never_binds_and_record_read_gets_nothing_from_it(
    tmp_path: Path, clients: list[RootsClient], marker: str, route: str
) -> None:
    """Root discovery checks the old-layout marker before it binds: a client root, or the working directory, that
    holds ``benchhand.toml`` beside ``design/`` or ``.benchhand/sealed/`` binds nothing, so ``record.read`` reads
    nothing of it. Naming the folder to ``project.open`` gives the opener's ``project.old_layout`` and its fix."""
    mixed = _mixed(tmp_path, "mixed", marker)
    if route == "root":
        client = _start(clients, tmp_path, _empty(tmp_path, "work"), Script(ROOTS, [[mixed.as_uri()]]))
    else:
        client = _start(clients, tmp_path, mixed, Script(ROOTS, [[]]))

    read = client.call("record.read", {"path": f"{marker}/kept.yaml"})
    v8_file = client.call("record.read", {"path": "benchhand.toml"})
    unbound = client.call("project.open", {})
    refused = client.call("project.open", {"folder": str(mixed)})

    assert read["status"] != "ok", read
    assert OLD_TEXT.strip() not in json.dumps(read)
    assert v8_file["status"] != "ok", v8_file
    assert [finding["code"] for finding in unbound["findings"]] == ["project.not_bound"], unbound
    assert [finding["code"] for finding in refused["findings"]] == ["project.old_layout"], refused
    assert "start a new project in another folder" in refused["findings"][0]["message"]
    assert client.call("record.read", {"path": f"{marker}/kept.yaml"})["status"] != "ok"


# The binding snapshot (spec 014, FR-040, FR-056; bead bhn-8c6eo): what the limits, the configuration and the chain of
# a project bound after start are, and that a call finishes under the snapshot it was admitted under. Each case asserts
# an envelope's status and codes, a transport error's code or a fact of ``env.doctor``, never a message.

TOO_LARGE = "chain.validation.arguments_too_large"
OUT_OF_RANGE = "settings.limit_out_of_range"
GUIDE_STAGE = "ground"
"""The stage a freshly created lamp is at, which ``flow.guide`` gives the guidance of."""
REQUEST_TOO_LARGE = "server.request_too_large"
EDIT_PART = "parts/LMP-0001/part.toml"


def _with_settings(tmp_path: Path, name: str, head: str) -> Path:
    """A lamp copy whose ``benchhand.toml`` holds ``head`` first."""
    lamp = _lamp(tmp_path, name)
    settings = lamp / "benchhand.toml"
    settings.write_text(head + settings.read_text(encoding="utf-8"), encoding="utf-8")
    return lamp


def _codes(envelope: dict[str, Any]) -> list[str]:
    return [finding["code"] for finding in envelope.get("findings", [])]


def _edit(client: RootsClient, size: int) -> dict[str, Any]:
    """The JSON-RPC reply to a ``record.edit`` of ``size`` characters: a transport error, or the call's answer."""
    arguments = {"path": EDIT_PART, "start": "0" * 64, "text": "x" * size}
    return client.request("tools/call", {"name": "record.edit", "arguments": arguments})


def _envelope_of(reply: dict[str, Any]) -> dict[str, Any]:
    """The envelope of a reply that is a result, never a transport error."""
    assert "result" in reply, reply
    return reply["result"]["structuredContent"]


def _host_made(client: RootsClient, root: Path) -> object | None:
    """The provider host the server made for ``root``, or None; asking makes nothing."""
    runtime = client.edge.runtime
    assert runtime is not None
    return runtime.hosts.made(root)


def _warm_ups_started(client: RootsClient) -> list[Path]:
    """The project root of each provider warm-up the server starts from now on, filled as the warm-ups start."""
    runtime = client.edge.runtime
    assert runtime is not None
    assert runtime.hosts.warm is not None
    real, roots = runtime.hosts.warm, []

    def recorded(host: Any, root: Path) -> None:
        roots.append(root)
        real(host, root)

    runtime.hosts.warm = recorded
    return roots


def _warm_ups_returned() -> None:
    """Wait until every warm-up thread the server started has returned, so ``_warm_ups_started`` is complete."""
    for each in threading.enumerate():
        if each.name == "benchhand-warm-up":
            each.join(WAIT_S)
            assert not each.is_alive(), "a warm-up never returned"


def _provider_checks(envelope: dict[str, Any]) -> list[str]:
    """The ids of the provider checks of an ``env.doctor`` envelope: those of a provider host's inspection."""
    return [each["id"] for each in envelope["payload"]["checks"] if each["id"].startswith("provider.")]


def _config_facts(client: RootsClient) -> dict[str, str]:
    """The facts of ``env.doctor``'s ``config`` check: each limit in force that isn't the default, with its source."""
    doctor = client.call("env.doctor", {})
    check = next(each for each in doctor["payload"]["checks"] if each["id"] == "config")
    return {fact["name"]: fact["value"] for fact in check.get("facts", [])}


LOWERED = "[server]\nmax_request_bytes = 1048576\n\n[chain]\nmax_arguments_bytes = 262144\n\n"
"""The start's 2 MiB request bound lowered to 1 MiB, with the chain's argument bound at 256 KiB."""


def test_binding_snapshot_of_a_late_root_lowers_the_request_bound_from_the_binding_on(
    tmp_path: Path, clients: list[RootsClient]
) -> None:
    lamp = _with_settings(tmp_path, "lamp", LOWERED)
    client = _start(
        clients, tmp_path, _empty(tmp_path, "work"), Script(ROOTS, [[lamp.as_uri()]], delay_s=0.4)
    )

    before = _edit(client, 1_500_000)  # read under the start's 2 MiB, while the root is still to come
    after = _edit(client, 1_500_000)

    assert TOO_LARGE in _codes(_envelope_of(before))
    assert after["error"]["data"]["code"] == REQUEST_TOO_LARGE


def test_binding_snapshot_by_project_open_in_a_fresh_server_lowers_the_request_bound_from_the_binding_on(
    tmp_path: Path, clients: list[RootsClient]
) -> None:
    lamp = _with_settings(tmp_path, "lamp", LOWERED)
    client = _start(clients, tmp_path, _empty(tmp_path, "work"))

    before = _edit(client, 1_500_000)
    opened = client.call("project.open", {"folder": str(lamp), "init": True})
    after = _edit(client, 1_500_000)

    assert "result" in before, before  # read, and answered by the chain: no project was bound
    assert opened["status"] == "ok", opened
    assert after["error"]["data"]["code"] == REQUEST_TOO_LARGE


def test_binding_snapshot_of_a_project_that_sets_the_argument_bound_to_256_kib_has_a_chain_that_enforces_it(
    tmp_path: Path, clients: list[RootsClient]
) -> None:
    lamp = _with_settings(tmp_path, "lamp", LOWERED)
    client = _start(clients, tmp_path, _empty(tmp_path, "work"))

    opened = client.call("project.open", {"folder": str(lamp), "init": True})
    over = _envelope_of(_edit(client, 300_000))
    within = _envelope_of(_edit(client, 200_000))

    # the project's 1 MiB request bound leaves less than 64 KiB over the default 1 MiB argument bound, so it stands
    # only because the cross-check ran against the 256 KiB this snapshot's chain enforces
    assert OUT_OF_RANGE not in _codes(opened)
    assert TOO_LARGE in _codes(over)
    assert TOO_LARGE not in _codes(within)


def test_binding_snapshot_keeps_the_start_limit_flag_over_a_late_roots_value(
    tmp_path: Path, clients: list[RootsClient]
) -> None:
    lamp = _with_settings(tmp_path, "lamp", "[chain]\nmax_arguments_bytes = 4096\n\n")
    edge = build_edge(
        None, host(_empty(tmp_path, "work"), tmp_path), {"chain.max_arguments_bytes": 65536}, server=True
    )
    client = RootsClient(edge, Script(ROOTS, [[lamp.as_uri()]]))
    clients.append(client)

    edit = _envelope_of(_edit(client, 5000))
    bound = client.edge.session.binding()
    facts = _config_facts(client)

    assert bound is not None  # the root bound: the start's chain alone proves nothing
    assert bound.root == lamp.resolve()
    assert facts.get("chain.max_arguments_bytes") == "65536 (cli)"
    assert TOO_LARGE not in _codes(edit)


def test_binding_snapshot_applies_the_valid_value_of_a_file_whose_other_value_fails_the_cross_check(
    tmp_path: Path, clients: list[RootsClient]
) -> None:
    # 2 MiB arguments can't fit the start's 2 MiB request bound, so it is ignored; the 16 KiB result bound applies
    lamp = _with_settings(
        tmp_path,
        "lamp",
        "[chain]\nmax_arguments_bytes = 2097152\n\n[envelope]\nresult_bound_bytes = 16384\n\n",
    )
    (lamp / "notes.txt").write_text("a line of notes\n" * 900, encoding="utf-8")
    client = _start(clients, tmp_path, _empty(tmp_path, "work"))

    opened = client.call("project.open", {"folder": str(lamp), "init": True})
    read = client.call("record.read", {"path": "notes.txt"})
    facts = _config_facts(client)
    over = _envelope_of(_edit(client, 1_100_000))

    assert opened["status"] == "ok", _codes(opened)
    assert OUT_OF_RANGE in _codes(opened)
    assert "next_offset" in read["payload"]  # the valid value applies: record.read pages to the 16 KiB bound
    assert "chain.max_arguments_bytes" not in facts  # the start's 1 MiB stays, as its default
    assert facts.get("envelope.result_bound_bytes") == "16384 (project, benchhand.toml)"
    assert TOO_LARGE in _codes(over)


def test_binding_snapshot_applies_a_higher_shutdown_grace_within_its_ceiling(
    tmp_path: Path, clients: list[RootsClient]
) -> None:
    lamp = _with_settings(tmp_path, "lamp", "[server]\nshutdown_grace_s = 60\n\n")
    client = _start(clients, tmp_path, _empty(tmp_path, "work"))
    grace = bound_value(client.edge, "server.shutdown_grace_s")

    before = grace()
    client.call("project.open", {"folder": str(lamp), "init": True})

    assert (before, grace()) == (10, 60)


def test_binding_snapshot_puts_the_late_projects_limit_in_force_for_a_call(
    tmp_path: Path, clients: list[RootsClient]
) -> None:
    lamp = _with_settings(tmp_path, "lamp", "[envelope]\nresult_bound_bytes = 16384\n\n")
    client = _start(clients, tmp_path, _empty(tmp_path, "work"))

    before = _config_facts(client)
    client.call("project.open", {"folder": str(lamp), "init": True})
    after = _config_facts(client)

    assert "envelope.result_bound_bytes" not in before
    assert after.get("envelope.result_bound_bytes") == "16384 (project, benchhand.toml)"


def test_binding_snapshot_leaves_the_session_unbound_and_open_refused_when_the_loader_refuses_the_file(
    tmp_path: Path, clients: list[RootsClient]
) -> None:
    lamp = _with_settings(tmp_path, "lamp", "[chain]\nmax_arguments_bytes = 16777217\n\n")
    client = _start(clients, tmp_path, _empty(tmp_path, "work"))

    refused = client.call("project.open", {"folder": str(lamp), "init": True})
    unbound = client.call("project.open", {})

    assert (refused["status"], _codes(refused)) == ("error", [OUT_OF_RANGE])
    assert [finding["code"] for finding in unbound["findings"]] == ["project.not_bound"]


def test_binding_snapshot_of_a_failed_rebind_leaves_the_earlier_snapshot_in_force(
    tmp_path: Path, clients: list[RootsClient]
) -> None:
    first = _with_settings(tmp_path, "first", "[chain]\nmax_arguments_bytes = 4096\n\n")
    other = _with_settings(tmp_path, "other", "[chain]\nmax_arguments_bytes = 16777217\n\n")
    client = _start(clients, tmp_path, _empty(tmp_path, "work"))
    warms = _warm_ups_started(client)
    opened = client.call("project.open", {"folder": str(first), "init": True})
    host = _host_made(client, first)

    elsewhere = client.call("project.open", {"folder": str(other), "init": True})
    _warm_ups_returned()
    settings = first / "benchhand.toml"
    settings.write_text(
        settings.read_text(encoding="utf-8").replace("= 4096", "= 16777217"), encoding="utf-8"
    )
    edit = _envelope_of(_edit(client, 5000))
    bound = client.call("project.open", {})

    assert opened["status"] == "ok", _codes(opened)
    assert (elsewhere["status"], _codes(elsewhere)) == ("refused", ["project.session_bound"])
    assert bound["payload"]["root"] == str(first)
    assert host is not None  # FR-054: the first project's host stays the one its calls use
    assert _host_made(client, first) is host
    assert _host_made(client, other) is None  # no host for the refused project, so none to warm
    assert warms == [first]
    assert TOO_LARGE in _codes(
        edit
    )  # the first file's 4096, as it was bound: a file edited since changes nothing


def _doctor_facts(reply: dict[str, Any]) -> dict[str, str]:
    """The facts of the ``config`` check of an ``env.doctor`` reply."""
    check = next(each for each in _envelope_of(reply)["payload"]["checks"] if each["id"] == "config")
    return {fact["name"]: fact["value"] for fact in check.get("facts", [])}


def _held_while_a_root_binds(
    client: RootsClient, monkeypatch: pytest.MonkeyPatch, tool: str
) -> tuple[dict[str, Any], Any]:
    """The reply of a ``tool`` call held inside the chain, as admitted, while the root discovery binds the session,
    and the binding made meanwhile."""
    chain = client.edge.chain
    real = chain.call
    admitted, release = threading.Event(), threading.Event()

    def held(name: str, raw: bytes, context: Any) -> Any:
        if name == tool and not admitted.is_set():
            admitted.set()
            assert release.wait(WAIT_S)  # the root binds while this call is admitted
        return real(name, raw, context)

    monkeypatch.setattr(chain, "call", held)
    client.send(
        {"jsonrpc": "2.0", "id": 900, "method": "tools/call", "params": {"name": tool, "arguments": {}}}
    )
    assert admitted.wait(WAIT_S)
    client.send({"jsonrpc": "2.0", "method": "notifications/roots/list_changed"})
    poll(lambda: client.edge.session.binding() is not None, WAIT_S)
    bound = client.edge.session.binding()
    release.set()
    reply = client._replies.get(timeout=WAIT_S)  # noqa: SLF001 - the reply of the raw request above
    assert reply["id"] == 900
    return reply, bound


def test_binding_snapshot_leaves_a_call_admitted_before_the_bind_under_the_snapshot_it_was_admitted_under(
    tmp_path: Path, clients: list[RootsClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    lamp = _with_settings(tmp_path, "lamp", "[chain]\nmax_arguments_bytes = 4096\n\n")
    client = _start(clients, tmp_path, _empty(tmp_path, "work"), Script(ROOTS, [[], [lamp.as_uri()]]))

    admitted_call, bound = _held_while_a_root_binds(client, monkeypatch, "env.doctor")
    next_call = client.request("tools/call", {"name": "env.doctor", "arguments": {}})
    after = _doctor_facts(next_call)

    assert bound is not None
    assert "chain.max_arguments_bytes" not in _doctor_facts(admitted_call)  # the start's, as at its admission
    assert after.get("chain.max_arguments_bytes") == "4096 (project, benchhand.toml)"
    # FR-054, FR-056: no provider host as at its admission, though the bind made the lamp's while it was held
    assert _provider_checks(_envelope_of(admitted_call)) == []
    assert _host_made(client, bound.root) is not None
    assert _provider_checks(_envelope_of(next_call)) != []


def test_binding_snapshot_gives_a_guide_admitted_before_the_bind_the_guidance_of_no_project(
    tmp_path: Path, clients: list[RootsClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    lamp = _with_settings(tmp_path, "lamp", "[chain]\nmax_arguments_bytes = 4096\n\n")
    assert isinstance(open_project(lamp, init=True), Opened)  # a project, at its first stage
    client = _start(clients, tmp_path, _empty(tmp_path, "work"), Script(ROOTS, [[], [lamp.as_uri()]]))

    admitted_call, bound = _held_while_a_root_binds(client, monkeypatch, "flow.guide")
    guided = _envelope_of(admitted_call)
    after = client.call("flow.guide", {})

    assert bound is not None
    assert [each["tool"] for each in guided["next_actions"]] == ["project.open"]  # no project, as admitted
    assert "stage" not in guided["payload"], guided["payload"]
    assert after["payload"].get("stage") == GUIDE_STAGE, after["payload"]
    assert "project.open" not in [each["tool"] for each in after["next_actions"]]


def test_binding_snapshot_warns_on_stderr_of_a_value_the_cross_check_ignored(
    tmp_path: Path, clients: list[RootsClient], caplog: pytest.LogCaptureFixture
) -> None:
    lamp = _with_settings(tmp_path, "lamp", "[chain]\nmax_arguments_bytes = 2097152\n\n")
    client = _start(clients, tmp_path, _empty(tmp_path, "work"), Script(ROOTS, [[lamp.as_uri()]]))

    client.call("project.open", {})

    logged = [record.getMessage() for record in caplog.records if record.name == "benchhand.server"]
    assert [message.split(":")[0] for message in logged if OUT_OF_RANGE in message] == [OUT_OF_RANGE]


def test_binding_snapshot_logs_nothing_for_a_folder_whose_open_is_refused_after_its_settings_were_read(
    tmp_path: Path, clients: list[RootsClient], caplog: pytest.LogCaptureFixture
) -> None:
    mixed = _mixed(tmp_path, "mixed", "design")
    settings = mixed / "benchhand.toml"
    settings.write_text("[chain]\nmax_arguments_bytes = 2097152\n\n" + settings.read_text(encoding="utf-8"))
    client = _start(clients, tmp_path, _empty(tmp_path, "work"))
    warms = _warm_ups_started(client)

    refused = client.call("project.open", {"folder": str(mixed)})
    _warm_ups_returned()

    logged = [record.getMessage() for record in caplog.records if record.name == "benchhand.server"]
    assert (refused["status"], _codes(refused)) == ("error", ["project.old_layout"])
    assert client.edge.session.binding() is None
    assert _host_made(client, mixed) is None  # FR-054: no host made for the refused folder, so none warms
    assert warms == []
    assert not [message for message in logged if OUT_OF_RANGE in message]  # nothing bound, so nothing is used
