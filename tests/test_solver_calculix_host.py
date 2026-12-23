# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The solver-calculix provider, started by the real provider host from its shipped manifest (bead bhn-ni4ib.30).

The provider's own suite starts the already-installed provider under the conformance kit, so it never reads the
manifest's lock. Here a user runs ``benchhand solver-calculix probe`` in a project of theirs, with this checkout's
``benchhand``: the CLI's edge (``Host.current()``, given no built-in folder) finds
``providers/solver-calculix/benchhand-provider.toml`` built-in, at the path its ``CHECKOUT_PROVIDERS`` entry names
(``checkout_builtins``), reads it and its lock as shipped, builds the environment with the real ``uv`` (the provider
and benchhand's two packages it needs from wheels built from this checkout, the rest from the lock's hashed pins),
starts ``python -m benchhand_solver_calculix`` from it and calls its ``probe`` entry. Stand-in ``gmsh`` and ``ccx``
programs on PATH are the only fakes.
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import sys
from pathlib import Path

import pytest
from benchhand.cli import main


def _stand_in(folder: Path, name: str, output: str) -> None:
    path = folder / name
    path.write_text(f"#!{sys.executable}\nimport sys\nsys.stdout.write({output!r})\n", encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


def _user(root: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A project of the user's, the working folder, with their folders, the environment cache and the managed
    solver root in ``root``, all fresh. The user's file is left as it is, so nothing lists the manifest."""
    project = root / "project"
    (project / "design").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(root / "home"))
    for name in ("XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME", "XDG_DATA_HOME"):
        monkeypatch.setenv(name, str(root / "home" / name.lower()))
    monkeypatch.setenv("BENCHHAND_CACHE_DIR", str(root / "cache"))
    monkeypatch.setenv("BENCHHAND_SOLVER_ROOT", str(root / "managed"))
    for name in ("BENCHHAND_STATE_DIR", "BENCHHAND_WHEELHOUSE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(project)
    return project


def test_the_checkout_cli_starts_the_provider_from_its_shipped_manifest_and_lock_and_probe_answers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert shutil.which("uv") is not None, "the host test needs uv on PATH"
    tools = tmp_path / "tools"
    tools.mkdir()
    _stand_in(tools, "gmsh", "5.0.0\n")
    _stand_in(tools, "ccx", "\n  This is Version 2.24\n")
    monkeypatch.setenv("PATH", f"{tools}{os.pathsep}{os.environ['PATH']}")
    _user(tmp_path, monkeypatch)
    code = 0
    try:
        main(["solver-calculix", "probe", "--json"])
    except SystemExit as leave:
        code = leave.code if isinstance(leave.code, int) else 1
    out = capsys.readouterr().out
    envelope = json.loads(out)
    # A probe's coverage is unknown, so the run exits 1 (exit_codes.py): what matters is that it got that far.
    assert (code, envelope["status"], envelope["verdict"]) == (1, "ok", "unknown"), envelope["findings"]
    assert envelope["payload"]["coverage"]["reason"].startswith("fea.solver_unverified")
    inputs = {(each.get("root"), each["path"]) for each in envelope["provenance"]["inputs"]}
    assert {
        ("package", "solver-calculix/benchhand-provider.toml"),
        ("package", "solver-calculix/locks/requirements.txt"),
    } <= inputs
    tools_seen = envelope["payload"]["output"]["tools"]
    assert {name: tool["reportedVersion"] for name, tool in tools_seen.items()} == {
        "gmsh": "5.0.0",
        "ccx": "2.24",
    }
    kept = {path.name.split("-")[0] for path in (tmp_path / "cache" / "workspace-wheels").rglob("*.whl")}
    assert kept == {"benchhand_contracts", "benchhand_provider", "benchhand_solver_calculix"}
