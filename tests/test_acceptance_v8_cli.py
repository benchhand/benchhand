# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The read-only commands 0.3.0 keeps on a v8 project, from installed wheels (design-v8.7 §13, ``cli/``; bead
bhn-i04ke).

The wheels are installed into a fresh venv (tests/_rc_wheels.py). tests/_rc_mcp.py's scripted stdio client starts
that venv's `benchhand mcp` beside a copy of `tests/fixtures/lamp-fdm`, opens the copy with `init`, creates the
lamp's printer `h2d`, saves, raises LMP-0004's `knuckle_r` and saves again. It then asks `version.list`,
`version.diff`, `machine.list` and `machine.show`, and closes the server. In the copy, with the same home folder,
the venv's `benchhand versions`, `diff`, `machine list` and `machine show` give the server's findings and payloads.
`benchhand inspect` and `benchhand parts list`, which 0.3.0 retires there, are refused with
`cli.command_retired` and exit 1."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
from _rc_mcp import Served, init_open
from _rc_wheels import ROOT, UV, install_wheels

LAMP_FDM = ROOT / "tests" / "fixtures" / "lamp-fdm"
PART = "parts/LMP-0004/part.toml"
OLD, NEW = "knuckle_r = 9.0", "knuckle_r = 9.5"
H2D = {"build_volume_mm": [325, 320, 325], "nozzle_mm": [0.4], "hotend_max_c": 350, "bed_max_c": 120}
KEPT = (
    (("versions",), "version.list", {}),
    (("diff", "--from", "0.1.0", "--to", "0.1.1"), "version.diff", {"from": "0.1.0", "to": "0.1.1"}),
    (("machine", "list"), "machine.list", {}),
    (("machine", "show"), "machine.show", {}),
)
"""Each kept command's words, the MCP tool it runs, and that tool's arguments."""
RETIRED = (("inspect",), ("parts", "list"))
CLI_TIMEOUT_S = 120

pytestmark = [pytest.mark.wheel, pytest.mark.skipif(UV is None, reason="needs uv")]


def ok(envelope: dict[str, Any]) -> dict[str, Any]:
    assert envelope["status"] == "ok", envelope
    return envelope["payload"]


def save_twice(served: Served, project: Path) -> None:
    """Open the copy, create its machine, save, change one parameter and save again, as M2.11's flow does."""
    ok(init_open(served.call, {"folder": str(project), "init": True}))
    ok(served.call("machine.new", {"process": "fdm", "id": "h2d", "fields": H2D}))
    ok(served.call("version.save", {"message": "The first lamp", "op_id": "01JH0000000000000000000001"}))
    read = ok(served.call("record.read", {"path": PART}))
    ok(
        served.call(
            "record.edit", {"path": PART, "start": read["sha256"], "text": read["text"].replace(OLD, NEW)}
        )
    )
    ok(served.call("version.save", {"message": "A larger knuckle", "op_id": "01JH0000000000000000000002"}))


def command(venv: Path, project: Path, home: Path, words: tuple[str, ...]) -> tuple[int, dict[str, Any]]:
    """The exit code and the `--json` envelope of the venv's `benchhand <words>` run in `project`."""
    environ = {"PATH": str(venv / "bin"), "HOME": str(home), "BENCHHAND_STATE_DIR": str(home / "state")}
    done = subprocess.run(  # noqa: S603 - the installed console script, with fixed arguments
        [str(venv / "bin" / "benchhand"), *words, "--json"],
        cwd=project,
        env=environ,
        capture_output=True,
        text=True,
        timeout=CLI_TIMEOUT_S,
        check=False,
    )
    return done.returncode, json.loads(done.stdout)


def run_scenario(venv: Path, root: Path) -> None:
    project = root / "lamp-fdm"
    shutil.copytree(LAMP_FDM, project)
    project = project.resolve()
    home = root / "home"
    home.mkdir()
    served = Served(venv, root, home)
    try:
        save_twice(served, project)
        answers = {tool: served.call(tool, arguments) for _, tool, arguments in KEPT}
        served.close()
    finally:
        served.kill()

    assert [change["key"] for change in ok(answers["version.diff"])["changes"]] == ["LMP-0004/knuckle_r"]
    assert [entry["version"] for entry in ok(answers["version.list"])["versions"]] == ["0.1.0", "0.1.1"]
    for words, tool, _ in KEPT:
        code, envelope = command(venv, project, home, words)
        served_envelope = answers[tool]
        assert (code, envelope["status"], envelope["provenance"]["tool"]) == (0, "ok", tool), envelope
        assert (envelope["findings"], envelope["payload"]) == (
            served_envelope["findings"],
            served_envelope["payload"],
        ), words
    for words in RETIRED:
        code, envelope = command(venv, project, home, words)
        assert (code, envelope["status"]) == (1, "refused"), envelope
        assert [finding["code"] for finding in envelope["findings"]] == ["cli.command_retired"], words


def test_from_installed_wheels_each_kept_command_answers_as_the_server_and_each_retired_one_is_refused(
    tmp_path: Path,
) -> None:
    """PR-justified: none; it builds and installs every wheel, so it runs with the `wheel` tests, outside PRs."""
    run_scenario(install_wheels(tmp_path), tmp_path)
