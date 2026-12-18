# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The validate step of spec 006's review gate (tasks.graph.json T020), run as written on copies of the lamp-arm record.

The gate fails closed: every error-severity finding fails it except the allowed `decision.reference`, so a record
validate never read and an assembly document that fails its schema both fail the run (bead bhn-tc9w8).
"""

from __future__ import annotations

import json
import shlex
import shutil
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


def _hw_only(lamp_arm: Path, target: Path) -> Path:
    """A project holding the lamp-arm record under hw/ and no design/, as the test project lies."""
    shutil.copytree(lamp_arm / "design", target / "hw")
    return target


def test_t020_validate_gate_passes_the_lamp_arm_record_under_hw(lamp_arm: Path, tmp_path: Path) -> None:
    result = _run_gate(_hw_only(lamp_arm, tmp_path / "project"))

    assert (result.returncode, result.stdout) == (0, "0\n")


def test_t020_validate_gate_fails_a_schema_invalid_assembly_document(lamp_arm: Path, tmp_path: Path) -> None:
    project = _hw_only(lamp_arm, tmp_path / "project")
    assembly = project / "hw" / "assembly.yaml"
    assembly.write_text(assembly.read_text(encoding="utf-8") + "unknown_field: 1\n", encoding="utf-8")

    result = _run_gate(project)

    assert (result.returncode, result.stdout) == (1, "1\n")


def test_t020_validate_gate_fails_a_record_validate_never_read(tmp_path: Path) -> None:
    project = tmp_path / "project"
    project.mkdir()

    result = _run_gate(project)

    assert (result.returncode, result.stdout) == (1, "1\n")
