# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""F1's stdio share keeps a server per project copy; a cell or a write tool's seed that is done with its copy ends
the server (spec 017 R2). A scripted server in place of ``benchhand`` writes its process id into the project it
serves, so a test can tell a server that ended from one that runs. A file in the project holds the seconds the server
takes to answer ``initialize`` (``initialize_seconds``) and a tool call (``call_seconds``). A file
``initialize_error`` makes it answer ``initialize`` with a JSON-RPC error, ``initialize_stderr`` has it print a
traceback first, and each request it gets is appended to ``requests``. A file ``retain_mb`` has each tool call
keep that many megabytes in the server, and ``child_mb`` has it launch a process that keeps that many and outlives the
call (its id is written to ``child_pid``)."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest
from release_eval import runner
from release_eval.boundary import call_results
from release_eval.fuzz import StdioCaller
from release_eval.oracles import CallLimit, OracleId, Outcome, bounded
from release_eval.runner import Breach, ChildLimits, Lane, Placement
from release_eval.sessions import McpStdioSession

CAP = 1 << 30
SERVER = f"""#!{sys.executable}
import json, os, subprocess, sys, time
from pathlib import Path
KEPT = []
CHILD = "import sys, time\\nkept = b'x' * (int(sys.argv[2]) << 20)\\nopen(sys.argv[1] + '/child_ready', 'w').close()\\ntime.sleep(120)"
Path(sys.argv[3], "pid").write_text(str(os.getpid()))
def take(name):
    delay = Path(sys.argv[3], name)
    return float(delay.read_text()) if delay.is_file() else 0.0
for line in sys.stdin:
    message = json.loads(line)
    if "id" not in message:
        continue
    with Path(sys.argv[3], "requests").open("a") as seen:
        seen.write(message["method"] + "\\n")
    time.sleep(take("initialize_seconds" if message["method"] == "initialize" else "call_seconds"))
    if message["method"] == "tools/call":
        KEPT.append(b"x" * (int(take("retain_mb")) << 20))
        if take("child_mb"):
            child = subprocess.Popen([sys.executable, "-c", CHILD, sys.argv[3], str(int(take("child_mb")))], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            Path(sys.argv[3], "child_pid").write_text(str(child.pid))
            while not Path(sys.argv[3], "child_ready").is_file():
                time.sleep(0.02)
            Path(sys.argv[3], "child_ready").unlink()
            time.sleep(0.5)
    if message["method"] == "initialize" and Path(sys.argv[3], "initialize_stderr").is_file():
        print("Traceback (most recent call last):\\n  File \\"x\\", line 1\\nKeyError: 'boom'", file=sys.stderr, flush=True)
    if message["method"] == "initialize" and Path(sys.argv[3], "initialize_error").is_file():
        error = {{"code": -32603, "message": "initialization failed"}}
        print(json.dumps({{"jsonrpc": "2.0", "id": message["id"], "error": error}}), flush=True)
        continue
    if message["method"] == "initialize":
        result = {{"protocolVersion": message["params"]["protocolVersion"], "capabilities": {{}}}}
    else:
        result = {{"structuredContent": {{"status": "ok", "tool": message["params"]["name"]}}}}
    print(json.dumps({{"jsonrpc": "2.0", "id": message["id"], "result": result}}), flush=True)
"""
"""``benchhand mcp --project DIR``, argument 3 being the project folder."""


def caller_of(tmp_path: Path, cap: int = CAP) -> StdioCaller:
    benchhand = tmp_path / "benchhand"
    benchhand.write_text(SERVER, encoding="utf-8")
    benchhand.chmod(benchhand.stat().st_mode | stat.S_IXUSR)
    return StdioCaller(Lane(), benchhand, Placement(tmp_path, tmp_path), ChildLimits(cap))


def project(tmp_path: Path, name: str) -> Path:
    folder = tmp_path / name
    folder.mkdir()
    return folder


def server_of(folder: Path) -> int:
    return int((folder / "pid").read_text(encoding="utf-8"))


def runs(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def test_a_call_on_a_server_of_its_own_gives_its_envelope_and_ends_the_server(tmp_path: Path) -> None:
    caller = caller_of(tmp_path)
    folder = project(tmp_path, "seed")

    _, envelope = caller.call_envelope_once(folder, "version.save", "{}", 30.0)

    assert envelope == {"status": "ok", "tool": "version.save"}
    assert not runs(server_of(folder))


def test_closing_one_project_s_server_leaves_the_others_and_a_later_call_starts_a_new_one(
    tmp_path: Path,
) -> None:
    caller = caller_of(tmp_path)
    done, running = project(tmp_path, "done"), project(tmp_path, "running")
    caller.call_envelope(done, "version.list", "{}", 30.0)
    caller.call_envelope(running, "version.list", "{}", 30.0)
    first = server_of(done)

    caller.close_project(done)

    try:
        assert not runs(first)
        assert runs(server_of(running))
        _, envelope = caller.call_envelope(done, "version.list", "{}", 30.0)
        assert envelope == {"status": "ok", "tool": "version.list"}
        assert runs(server_of(done)) and server_of(done) != first
    finally:
        caller.close()
    assert not runs(server_of(done)) and not runs(server_of(running))


def test_closing_a_project_that_has_no_server_does_nothing(tmp_path: Path) -> None:
    caller = caller_of(tmp_path)

    caller.close_project(project(tmp_path, "never-called"))


def test_a_start_that_runs_past_the_deadline_sends_nothing_and_leaves_no_server_for_the_next_call(
    tmp_path: Path,
) -> None:
    caller = caller_of(tmp_path)
    folder = project(tmp_path, "slow-start")
    (folder / "initialize_seconds").write_text("60", encoding="utf-8")

    run, envelope = caller.call_envelope(folder, "version.list", "{}", 0.3)

    assert envelope is None
    assert (run.breach, run.deadline_seconds) == (Breach.deadline, 0.3)
    assert not runs(server_of(folder))
    (folder / "initialize_seconds").unlink()
    first = server_of(folder)
    try:
        _, envelope = caller.call_envelope(folder, "version.list", "{}", 30.0)
        assert envelope == {"status": "ok", "tool": "version.list"}
        assert server_of(folder) != first
    finally:
        caller.close()


def test_a_call_gets_what_is_left_of_its_deadline_after_the_start_and_reports_the_whole(
    tmp_path: Path,
) -> None:
    caller = caller_of(tmp_path)
    folder = project(tmp_path, "slow-both")
    (folder / "initialize_seconds").write_text("0.4", encoding="utf-8")
    (folder / "call_seconds").write_text("0.4", encoding="utf-8")
    started = time.monotonic()

    try:
        run, envelope = caller.call_envelope(folder, "version.list", "{}", 0.6)
    finally:
        caller.close()

    assert envelope is None
    assert (run.breach, run.deadline_seconds) == (Breach.deadline, 0.6)
    assert 0.4 <= run.elapsed_seconds <= time.monotonic() - started


def requests_of(folder: Path) -> list[str]:
    seen = folder / "requests"
    return seen.read_text(encoding="utf-8").split() if seen.is_file() else []


class FakeClock:
    """The runner's and the caller's ``time``: it moves only when the runner sleeps or a test moves it."""

    def __init__(self) -> None:
        self.now = 1000.0

    def monotonic(self) -> float:
        return self.now

    def time(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


def test_a_reply_that_comes_after_the_call_s_deadline_is_a_breach_whatever_moment_its_request_went_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = FakeClock()
    entered = clock.now
    available = {1: entered + 0.4, 2: entered + 1.1}  # initialize at 0.4 s, the valid tool reply at 1.1 s
    real_next_line, real_call_tool, held = runner._BoundedStream.next_line, McpStdioSession.call_tool, {}

    def next_line(self: runner._BoundedStream) -> bytes | None:
        line = held.pop(id(self), None) or real_next_line(self)
        if line is not None and clock.now < available[json.loads(line)["id"]]:
            held[id(self)] = line
            return None
        return line

    def call_tool(self: McpStdioSession, *args: object, **kwargs: object):  # noqa: ANN202
        clock.now += 0.3  # the arguments are encoded and the request is out at 0.7 s
        return real_call_tool(self, *args, **kwargs)  # type: ignore[arg-type]

    caller = caller_of(tmp_path)
    folder = project(tmp_path, "late-reply")
    monkeypatch.setattr(runner, "time", clock)
    monkeypatch.setattr("release_eval.fuzz.time", clock)
    monkeypatch.setattr(runner._BoundedStream, "next_line", next_line)
    monkeypatch.setattr(McpStdioSession, "call_tool", call_tool)

    try:
        run, envelope = caller.call_envelope(folder, "version.list", "{}", 1.0)
    finally:
        caller.close()

    assert envelope is None
    assert (run.breach, run.deadline_seconds) == (Breach.deadline, 1.0)
    results = call_results([run], [envelope], "version.list", CallLimit("version.list", 60.0, None))
    assert results[OracleId.O2].outcome is Outcome.incomplete  # the cap ran out, not the call's own limit
    assert results[OracleId.O3].outcome is Outcome.incomplete


def test_an_initialize_error_is_a_failed_start_that_sends_no_call_and_leaves_no_server(
    tmp_path: Path,
) -> None:
    caller = caller_of(tmp_path)
    folder = project(tmp_path, "init-error")
    (folder / "initialize_error").write_text("", encoding="utf-8")

    run, envelope = caller.call_envelope(folder, "version.list", "{}", 30.0)

    assert envelope is None
    assert requests_of(folder) == ["initialize"]
    assert run.deadline_seconds == 30.0 and b"initialization failed" not in run.stderr
    assert not runs(server_of(folder))
    (folder / "initialize_error").unlink()
    first = server_of(folder)
    try:
        _, envelope = caller.call_envelope(folder, "version.list", "{}", 30.0)
        assert envelope == {"status": "ok", "tool": "version.list"}
        assert server_of(folder) != first
    finally:
        caller.close()


def test_a_traceback_a_server_wrote_while_it_started_stays_in_the_call_s_evidence(tmp_path: Path) -> None:
    caller = caller_of(tmp_path)
    folder = project(tmp_path, "noisy-start")
    (folder / "initialize_stderr").write_text("", encoding="utf-8")

    try:
        run, envelope = caller.call_envelope(folder, "version.list", "{}", 30.0)
    finally:
        caller.close()

    assert envelope == {"status": "ok", "tool": "version.list"}
    assert b"KeyError" in run.stderr


def test_a_census_that_failed_while_the_server_started_leaves_the_call_unobserved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    caller = caller_of(tmp_path)
    folder = project(tmp_path, "unwatched-start")
    real, state = runner.process_table, {"failed": False}

    def fail_the_start_s_census(timeout: float = 5.0) -> list[runner.Process]:
        if not state["failed"]:  # the first census is the start's
            state["failed"] = True
            raise subprocess.TimeoutExpired(["ps"], timeout)
        return real(timeout)

    monkeypatch.setattr(runner, "process_table", fail_the_start_s_census)
    try:
        run, envelope = caller.call_envelope(folder, "version.list", "{}", 30.0)
    finally:
        caller.close()

    assert state["failed"] and envelope is not None
    assert not run.monitored
    assert bounded(run, CallLimit("version.list", 60.0, None)).outcome is Outcome.incomplete


# A server that serves a tool's next cell (spec 017 R2): O2 stays each call's own


MB = 1 << 20


def serve(caller: StdioCaller, folder: Path, tool: str = "version.list") -> tuple[runner.ContainedRun, int]:
    """One call on the server of ``folder``, and the process id of the server that answered it."""
    run, envelope = caller.call_envelope(folder, tool, "{}", 30.0)
    assert envelope == {"status": "ok", "tool": tool}
    return run, server_of(folder)


def test_a_server_that_a_cell_left_clean_serves_the_next_cell(tmp_path: Path) -> None:
    caller = caller_of(tmp_path)
    folder = project(tmp_path, "shared")
    _, first = serve(caller, folder)

    try:
        kept = caller.keep_if_clean(folder)
        _, second = serve(caller, folder)
    finally:
        caller.close()

    assert kept
    assert second == first


def test_a_process_a_call_left_running_ends_the_server_before_the_next_cell(tmp_path: Path) -> None:
    caller = caller_of(tmp_path)
    folder = project(tmp_path, "leaky")
    (folder / "child_mb").write_text("1", encoding="utf-8")
    _, first = serve(caller, folder)
    child = int((folder / "child_pid").read_text(encoding="utf-8"))
    assert runs(child)

    try:
        kept = caller.keep_if_clean(folder)
    finally:
        caller.close()

    assert not kept
    assert not runs(first)
    assert not runs(child)


def test_memory_a_call_kept_in_the_server_ends_the_server_before_the_next_cell(tmp_path: Path) -> None:
    caller = caller_of(tmp_path)
    folder = project(tmp_path, "growing")
    (folder / "retain_mb").write_text(str(CAP // 16 // MB + 50), encoding="utf-8")
    _, first = serve(caller, folder)

    try:
        kept = caller.keep_if_clean(folder)
    finally:
        caller.close()

    assert not kept
    assert not runs(first)


def test_a_server_with_less_kept_than_the_allowance_stays(tmp_path: Path) -> None:
    caller = caller_of(tmp_path)
    folder = project(tmp_path, "small-growth")
    (folder / "retain_mb").write_text("20", encoding="utf-8")
    _, first = serve(caller, folder)

    try:
        kept = caller.keep_if_clean(folder)
        running = runs(first)
    finally:
        caller.close()

    assert kept
    assert running


def test_a_server_nobody_counted_is_not_kept(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    caller = caller_of(tmp_path)
    folder = project(tmp_path, "uncounted")
    _, first = serve(caller, folder)

    real, state = runner.process_table, {"failed": False}

    def fail_the_first(timeout: float = 5.0) -> list[runner.Process]:
        if not state["failed"]:  # the count of the group; the cleanup's census after it answers
            state["failed"] = True
            raise subprocess.TimeoutExpired(["ps"], timeout)
        return real(timeout)

    monkeypatch.setattr(runner, "process_table", fail_the_first)
    try:
        kept = caller.keep_if_clean(folder)
    finally:
        caller.close()

    assert state["failed"]
    assert not kept
    assert not runs(first)


def test_a_call_that_leaks_over_the_cap_on_a_kept_server_fails_o2_for_its_own_cell(tmp_path: Path) -> None:
    """The cell's call launches a process that keeps more than the cap: the call's census sums it with the server's,
    whether the server is fresh or one the last cell left clean, and O2 fails."""
    caller = caller_of(tmp_path, cap=300 * MB)
    folder = project(tmp_path, "kept")
    serve(caller, folder)
    assert caller.keep_if_clean(folder)
    (folder / "child_mb").write_text("400", encoding="utf-8")

    try:
        run, _ = caller.call_envelope(folder, "version.list", "{}", 30.0)
    finally:
        caller.close()

    assert run.breach is Breach.memory
    assert (
        call_results([run], [None], "version.list", CallLimit("version.list", 30.0, None))[
            OracleId.O2
        ].outcome
        is Outcome.failed
    )


def test_a_leak_of_one_cell_is_not_charged_to_the_next(tmp_path: Path) -> None:
    """Two cells' calls each launch a process that keeps 200 MB, under a 300 MB cap on the group: together they would
    breach it. The server ends between the cells, so the second passes O2 as it would on a server of its own."""
    caller = caller_of(tmp_path, cap=300 * MB)
    folder = project(tmp_path, "two-cells")
    (folder / "child_mb").write_text("200", encoding="utf-8")
    try:
        first, _ = serve(caller, folder)
        caller.keep_if_clean(folder)
        second, _ = serve(caller, folder)
    finally:
        caller.close()

    limit = CallLimit("version.list", 30.0, None)
    assert [bounded(run, limit).outcome for run in (first, second)] == [Outcome.passed, Outcome.passed]
