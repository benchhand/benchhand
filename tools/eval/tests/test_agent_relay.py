# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The stdio relay between a host and the server (spec 017 FR-021 to FR-023, FR-047), and each host's stream
parser, offline: a scripted server stands in for ``benchhand mcp`` and recorded stream lines for each host. The
relay in front of the candidate's ``benchhand mcp`` runs against the shipped server."""

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from agent_fakes import DUMMY_ANTHROPIC, FIXTURES, harness_environ
from release_eval.agent_hosts import PROFILES, RunPaths, listed_tools, server_environment
from release_eval.agent_log import read_log
from release_eval.agent_relay import Relay, call_entry, main, trace_line
from release_eval.agent_runner import RELEASE_EVAL_PARENT, waiting_gate
from wait_support import poll, wait_until

LAMP_FDM = Path(__file__).resolve().parents[3] / "tests" / "fixtures" / "lamp-fdm"


def _relay(
    tmp_path: Path,
    server: list[str],
    requests: list[dict[str, Any]],
    project: Path | None = None,
    flags: list[str] | None = None,
) -> list[dict[str, Any]]:
    paths = RunPaths(tmp_path / "run")
    paths.make()
    if project is None:
        paths.project.mkdir()
    else:
        shutil.copytree(project, paths.project)
    env_file = paths.root / "server-env.json"
    env_file.write_text(json.dumps(server_environment(paths, harness_environ(tmp_path))), encoding="utf-8")
    argv = [sys.executable, "-m", "release_eval.agent_relay", "--log", str(paths.log), "--project"]
    argv += [str(paths.project), "--raw", str(paths.raw), "--server-env", str(env_file), *(flags or [])]
    argv += ["--", *server]
    relay_env = {**harness_environ(tmp_path), "PYTHONPATH": str(RELEASE_EVAL_PARENT)}
    lines = b"".join(json.dumps(request).encode() + b"\n" for request in requests)
    done = subprocess.run(argv, input=lines, capture_output=True, env=relay_env, timeout=60, check=True)
    assert [json.loads(line)["id"] for line in done.stdout.splitlines()] == [
        request["id"] for request in requests
    ]
    return read_log(paths.log)


def _call(number: int, act: str, name: str = "version.parts") -> dict[str, Any]:
    params = {"name": name, "arguments": {"act": act}}
    return {"jsonrpc": "2.0", "id": number, "method": "tools/call", "params": params}


def test_the_relay_logs_each_call_with_its_envelope_and_the_paths_it_changed(tmp_path: Path) -> None:
    server = [
        sys.executable,
        str(FIXTURES / "fake_benchhand.py"),
        "--project",
        str(tmp_path / "run" / "project"),
    ]
    initialize = {"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {}}

    log = _relay(tmp_path, server, [initialize, _call(1, "wait"), _call(2, "refuse")])

    calls = [entry for entry in log if entry["kind"] == "call"]
    assert [(call["tool"], call["status"]) for call in calls] == [
        ("version.parts", "ok"),
        ("version.parts", "refused"),
    ]
    assert all(isinstance(call["seconds"], float) for call in calls)
    assert calls[0]["before"] == calls[0]["after"] == calls[1]["before"] != calls[1]["after"]
    assert sorted(calls[1]["changed"]) == ["design", "design/notes.txt"]
    assert waiting_gate(log) == (False, None)
    assert [entry["kind"] for entry in log] == [
        "relay_start",
        "call_start",
        "call",
        "call_start",
        "call",
        "relay_end",
    ]
    assert log[0]["relay"] == log[-1]["relay"]
    assert waiting_gate(log[:3]) == (True, "variant")


def test_the_relay_logs_only_the_named_request_fields_as_booleans_and_stamps_each_entry_with_its_run(
    tmp_path: Path,
) -> None:
    server = [
        sys.executable,
        str(FIXTURES / "fake_benchhand.py"),
        "--project",
        str(tmp_path / "run" / "project"),
    ]
    request = _call(1, "wait")
    request["params"]["arguments"] |= {"init": True, "adopt_repository": "true", "folder": "/secret/sk-text"}
    flags = ["--run", "r-1", "--request-field", "init", "--request-field", "adopt_repository"]

    log = _relay(tmp_path, server, [request], flags=flags)

    (call,) = (entry for entry in log if entry["kind"] == "call")
    assert call["request"] == {"adopt_repository": False, "init": True}  # a string "true" is no boolean true
    assert "/secret/sk-text" not in json.dumps(log)
    assert {entry["run"] for entry in log} == {"r-1"}


def test_the_relay_logs_the_exit_status_of_its_server(tmp_path: Path) -> None:
    server = [sys.executable, "-c", "import sys; sys.stdin.read(); sys.exit(7)"]

    log = _relay(tmp_path, server, [])

    (end,) = (entry for entry in log if entry["kind"] == "relay_end")
    assert end["exit"] == 7


def test_the_relay_logs_a_provider_host_trace_line_from_the_server_s_stderr(tmp_path: Path) -> None:
    server = [
        sys.executable,
        str(FIXTURES / "fake_benchhand.py"),
        "--project",
        str(tmp_path / "run" / "project"),
    ]

    log = _relay(tmp_path, server, [_call(1, "build")])

    assert {"kind": "trace", "runtime": "freecad-runtime", "step": "build"} in log
    assert trace_line(b"a line that isn't a trace\n") is None


def test_the_server_the_relay_starts_gets_no_credential_from_the_harness(tmp_path: Path) -> None:
    server = [
        sys.executable,
        str(FIXTURES / "fake_benchhand.py"),
        "--project",
        str(tmp_path / "run" / "project"),
    ]

    _relay(tmp_path, server, [_call(1, "inspect")])

    environ = json.loads((tmp_path / "run" / "raw" / "server-environ.json").read_text(encoding="utf-8"))
    assert DUMMY_ANTHROPIC not in json.dumps(environ)
    assert {"HOME", "PATH", "TMPDIR"} <= set(environ)
    assert not set(environ) & {
        "ANTHROPIC_API_KEY",
        "OPENAI_API_KEY",
        "CLAUDE_CODE_OAUTH_TOKEN",
        "CODEX_API_KEY",
    }


def test_a_json_rpc_error_or_a_missing_reply_is_an_error_call_with_no_envelope() -> None:
    request = _call(1, "inspect", "flow.guide")

    assert call_entry(request, {"jsonrpc": "2.0", "id": 1, "error": {"code": -32602}}) == {
        "tool": "flow.guide",
        "status": "error",
        "envelope": None,
        "request": {},
    }
    assert call_entry(request, None)["status"] == "error"


def _stream(*events: dict[str, object]) -> bytes:
    return b"".join(json.dumps(event).encode() + b"\n" for event in events)


@pytest.mark.parametrize("name", [DUMMY_ANTHROPIC, "sk-x y\nz", "version_parts", "Version.parts", None, 7])
def test_a_tool_name_that_isn_t_exactly_a_registry_tool_id_is_logged_as_unlisted_by_the_relay(
    name: object,
) -> None:
    request = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name}}

    assert call_entry(request, None)["tool"] == "<unlisted tool>"
    assert call_entry({**request, "params": {"name": "version.parts"}}, None)["tool"] == "version.parts"


def test_a_credential_shaped_tool_name_reaches_neither_log_entry_of_its_call(tmp_path: Path) -> None:
    server = [
        sys.executable,
        str(FIXTURES / "fake_benchhand.py"),
        "--project",
        str(tmp_path / "run" / "project"),
    ]

    log = _relay(tmp_path, server, [_call(1, "reject", DUMMY_ANTHROPIC)])

    named = [(entry["kind"], entry["tool"]) for entry in log if "tool" in entry]
    assert named == [("call_start", "<unlisted tool>"), ("call", "<unlisted tool>")]
    assert DUMMY_ANTHROPIC not in (tmp_path / "run" / "log.jsonl").read_text(encoding="utf-8")


def test_claude_s_stream_gives_the_session_the_turns_the_listed_tools_and_its_own_tool_uses() -> None:
    stream = _stream(
        {"type": "system", "subtype": "init", "session_id": "s-1", "tools": ["mcp__benchhand__flow_guide"]},
        {
            "type": "assistant",
            "message": {"content": [{"type": "tool_use", "name": "mcp__benchhand__flow_guide"}]},
        },
        {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Bash"}]}},
        {"type": "result", "session_id": "s-1", "num_turns": 3, "result": "Done."},
    )

    turn = PROFILES["claude"].parse(stream)

    assert (turn.session, turn.turns, turn.own_tools) == ("s-1", 3, ("Bash",))
    assert listed_tools(turn) == (("mcp__benchhand__flow_guide",), True)


def test_codex_s_stream_counts_turns_and_names_its_shell_but_not_its_editor_s_patch_items() -> None:
    stream = _stream(
        {"type": "thread.started", "thread_id": "t-1"},
        {
            "type": "item.started",
            "item": {"type": "mcp_tool_call", "server": "benchhand", "tool": "flow.guide"},
        },
        {"type": "item.started", "item": {"type": "command_execution", "command": "ls"}},
        {"type": "item.started", "item": {"type": "file_change"}},
        {"type": "item.completed", "item": {"type": "agent_message", "text": "flow.guide\n- flow.impact"}},
        {"type": "turn.completed", "usage": {}},
    )

    turn = PROFILES["codex"].parse(stream)

    assert (turn.session, turn.turns, turn.own_tools) == ("t-1", 1, ("shell",))
    assert listed_tools(turn) == (("flow.guide", "flow.impact"), False)


def test_a_host_stream_line_that_isn_t_json_makes_the_output_unreadable() -> None:
    assert not PROFILES["claude"].parse(b'{"type": "result"}\nnot json\n').readable


def test_codex_s_written_config_turns_off_its_shell_and_hooks(tmp_path: Path) -> None:
    paths = RunPaths(tmp_path / "run")
    paths.make()

    config = PROFILES["codex"].configure(
        paths, ["python", "-m", "release_eval.agent_relay"], {"PYTHONPATH": "x"}
    )

    assert (config.own_tools, config.mcp_servers, config.hooks) == ((), ("benchhand",), ())


def test_the_relay_carries_a_call_to_the_candidate_s_stdio_server(tmp_path: Path) -> None:
    benchhand = shutil.which("benchhand")
    assert benchhand is not None
    project = tmp_path / "run" / "project"
    params = {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "test", "version": "0"},
    }
    initialize = {"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": params}
    call = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": "flow.guide", "arguments": {}},
    }

    log = _relay(tmp_path, [benchhand, "mcp", "--project", str(project)], [initialize, call], LAMP_FDM)

    calls = [entry for entry in log if entry["kind"] == "call"]
    assert [(entry["tool"], entry["status"]) for entry in calls] == [("flow.guide", "ok")]


def test_a_relay_killed_mid_call_leaves_the_call_s_start_in_the_log(tmp_path: Path) -> None:
    paths = RunPaths(tmp_path / "run")
    paths.make()
    paths.project.mkdir()
    env_file = paths.root / "server-env.json"
    env_file.write_text(json.dumps(server_environment(paths, harness_environ(tmp_path))), encoding="utf-8")
    server = [sys.executable, str(FIXTURES / "fake_benchhand.py"), "--project", str(paths.project)]
    argv = [sys.executable, "-m", "release_eval.agent_relay", "--log", str(paths.log), "--project"]
    argv += [str(paths.project), "--raw", str(paths.raw), "--server-env", str(env_file), "--", *server]
    relay_env = {**harness_environ(tmp_path), "PYTHONPATH": str(RELEASE_EVAL_PARENT)}
    relay = subprocess.Popen(
        argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=relay_env, start_new_session=True
    )
    assert relay.stdin is not None
    try:
        relay.stdin.write(json.dumps(_call(1, "hang")).encode() + b"\n")
        relay.stdin.flush()
        wait_until(
            lambda: paths.log.exists() and '"call_start"' in paths.log.read_text(encoding="utf-8"),
            what="the relay to log call_start",
        )
    finally:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(relay.pid, signal.SIGKILL)
        relay.wait(10)

    log = read_log(paths.log)
    assert [(entry["kind"], entry.get("tool")) for entry in log] == [
        ("relay_start", None),
        ("call_start", "version.parts"),
    ]
    assert isinstance(log[1]["at"], float)


def test_a_traceback_on_the_server_s_stderr_is_logged_as_a_crash_without_its_text(tmp_path: Path) -> None:
    server = [
        sys.executable,
        str(FIXTURES / "fake_benchhand.py"),
        "--project",
        str(tmp_path / "run" / "project"),
    ]

    log = _relay(tmp_path, server, [_call(1, "crash")])

    assert {"kind": "crash", "source": "server"} in log
    assert "Traceback" not in (tmp_path / "run" / "log.jsonl").read_text(encoding="utf-8")


def test_a_crash_marker_the_stderr_reader_has_yet_to_log_is_not_lost_at_shutdown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = RunPaths(tmp_path / "run")
    paths.make()
    paths.project.mkdir()
    env_file = paths.root / "server-env.json"
    env_file.write_text(json.dumps(server_environment(paths, harness_environ(tmp_path))), encoding="utf-8")
    server = tmp_path / "server.py"
    server.write_text(
        "import sys\nsys.stderr.write('Traceback (most recent call last):\\n  boom\\n')\n"
        "sys.stderr.flush()\nsys.stdin.read()\n",
        encoding="utf-8",
    )
    original = Relay.server_stderr

    def late(self: Relay, raw_file: Path) -> None:
        time.sleep(0.5)  # the reader is scheduled late, after the server has already exited
        original(self, raw_file)

    monkeypatch.setattr(Relay, "server_stderr", late)
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(buffer=io.BytesIO(b"")))
    monkeypatch.setattr(sys, "stdout", SimpleNamespace(buffer=io.BytesIO()))

    argv = ["--log", str(paths.log), "--project", str(paths.project), "--raw", str(paths.raw)]
    code = main([*argv, "--server-env", str(env_file), "--", sys.executable, str(server)])

    assert code == 0
    log = read_log(paths.log)
    assert [entry["kind"] for entry in log] == ["relay_start", "crash", "relay_end"]


def _relay_main_argv(tmp_path: Path, server: Path) -> tuple[RunPaths, list[str]]:
    paths = RunPaths(tmp_path / "run")
    paths.make()
    paths.project.mkdir()
    env_file = paths.root / "server-env.json"
    env_file.write_text(json.dumps(server_environment(paths, harness_environ(tmp_path))), encoding="utf-8")
    argv = ["--log", str(paths.log), "--project", str(paths.project), "--raw", str(paths.raw)]
    return paths, [*argv, "--server-env", str(env_file), "--", sys.executable, str(server)]


@contextlib.contextmanager
def _watchdog(seconds: int) -> Iterator[None]:
    """Fail the test, in the main thread, that is still inside the block after ``seconds``: a call that installs signal
    handlers can't run on a thread of its own."""

    def fail(_number: int, _frame: object) -> None:
        pytest.fail(f"the call was still running {seconds} seconds on")

    previous = signal.signal(signal.SIGALRM, fail)
    signal.alarm(seconds)
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


def test_a_relay_whose_server_stderr_never_reaches_its_end_logs_no_relay_end(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    held = tmp_path / "held.pid"
    server = tmp_path / "server.py"
    server.write_text(  # a child it leaves behind holds the server's stderr open
        "import subprocess, sys\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        f"open({str(held)!r}, 'w').write(str(child.pid))\nsys.stdin.read()\n",
        encoding="utf-8",
    )
    paths, argv = _relay_main_argv(tmp_path, server)
    monkeypatch.setattr("release_eval.agent_relay.REAP_SECONDS", 0.5)
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(buffer=io.BytesIO(b"")))
    monkeypatch.setattr(sys, "stdout", SimpleNamespace(buffer=io.BytesIO()))
    try:
        # The child holds the server's stderr for 60 s: a relay that waited for its end would not return within half
        # of that, and the result's timeout fails it there.
        with _watchdog(30):
            code = main(argv)
    finally:  # best effort: a failure of `main` stays the reported failure
        written = poll(lambda: held.exists() and held.read_text(), 5.0)
        if written:
            os.kill(int(held.read_text()), signal.SIGKILL)

    assert written, "the held process never wrote its pid"
    assert code == 0
    assert [entry["kind"] for entry in read_log(paths.log)] == ["relay_start"]


def test_a_relay_sent_sigterm_still_reads_the_server_s_stderr_to_its_end(tmp_path: Path) -> None:
    received = tmp_path / "received"
    server = tmp_path / "server.py"
    server.write_text(
        f"import sys, time\nif b'ping' in sys.stdin.buffer.readline():\n    open({str(received)!r}, 'w').close()\n"
        "sys.stdin.read()\ntime.sleep(0.3)\n"
        "sys.stderr.write('Traceback (most recent call last):\\n  boom\\n')\n",
        encoding="utf-8",
    )
    paths, argv = _relay_main_argv(tmp_path, server)
    relay_env = {**harness_environ(tmp_path), "PYTHONPATH": str(RELEASE_EVAL_PARENT)}
    relay = subprocess.Popen(
        [sys.executable, "-m", "release_eval.agent_relay", *argv],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        env=relay_env,
        start_new_session=True,
    )
    try:
        assert relay.stdin is not None
        relay.stdin.write(b'{"jsonrpc": "2.0", "method": "ping"}\n')
        relay.stdin.flush()
        # The server has the line only once the relay is in its read loop, with its SIGTERM handler installed.
        wait_until(received.exists, what="the server to receive a line through the relay")
        relay.send_signal(signal.SIGTERM)
        code = relay.wait(30)
    finally:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(relay.pid, signal.SIGKILL)
        relay.wait(10)

    assert code == 0
    assert [entry["kind"] for entry in read_log(paths.log)] == ["relay_start", "crash", "relay_end"]
