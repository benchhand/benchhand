# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""F1's stdio share keeps a server per project copy; a cell or a write tool's seed that is done with its copy ends
the server (spec 017 R2). A scripted server in place of ``benchhand`` writes its process id into the project it
serves, so a test can tell a server that ended from one that runs."""

from __future__ import annotations

import os
import stat
import sys
from pathlib import Path

from release_eval.fuzz import StdioCaller
from release_eval.runner import ChildLimits, Lane, Placement

CAP = 1 << 30
SERVER = f"""#!{sys.executable}
import json, os, sys
from pathlib import Path
Path(sys.argv[3], "pid").write_text(str(os.getpid()))
for line in sys.stdin:
    message = json.loads(line)
    if "id" not in message:
        continue
    if message["method"] == "initialize":
        result = {{"protocolVersion": message["params"]["protocolVersion"], "capabilities": {{}}}}
    else:
        result = {{"structuredContent": {{"status": "ok", "tool": message["params"]["name"]}}}}
    print(json.dumps({{"jsonrpc": "2.0", "id": message["id"], "result": result}}), flush=True)
"""
"""``benchhand mcp --project DIR``, argument 3 being the project folder."""


def caller_of(tmp_path: Path) -> StdioCaller:
    benchhand = tmp_path / "benchhand"
    benchhand.write_text(SERVER, encoding="utf-8")
    benchhand.chmod(benchhand.stat().st_mode | stat.S_IXUSR)
    return StdioCaller(Lane(), benchhand, Placement(tmp_path, tmp_path), ChildLimits(CAP))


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
