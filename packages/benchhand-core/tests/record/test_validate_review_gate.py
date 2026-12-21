# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The validate step of spec 006's review gate (tasks.graph.json T020), run as written on a project with no record.

The gate fails closed: a record validate never read fails the run, where it once returned success (bead
bhn-tc9w8)."""

from __future__ import annotations

import json
import shlex
import subprocess
import sys
from pathlib import Path

GRAPH = Path(__file__).resolve().parents[4] / "specs" / "006-assembly-structure" / "tasks.graph.json"
VALIDATE_IMPORT = "from benchhand_core.record.validate import validate"


def _gate_script() -> str:
    """The Python body of T020's validate line, exactly as the description writes it."""
    nodes = json.loads(GRAPH.read_text(encoding="utf-8"))["nodes"]
    description = next(node["description"] for node in nodes if node.get("key") == "T020")
    (line,) = [line.strip() for line in description.splitlines() if VALIDATE_IMPORT in line]
    words = shlex.split(line)
    assert words[:4] == ["uv", "run", "python", "-c"]
    assert words[5:] == ["$COPY"]
    return words[4]


def _run_gate(project: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-c", _gate_script(), str(project)],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def test_t020_validate_gate_fails_a_record_validate_never_read(tmp_path: Path) -> None:
    project = tmp_path / "project"
    project.mkdir()

    result = _run_gate(project)

    assert (result.returncode, result.stdout) == (1, "1\n")
