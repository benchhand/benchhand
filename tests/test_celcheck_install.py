# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A plain install compiles a project's own rules (bead bhn-1nxul).

``benchhand`` depends on ``benchhand-celcheck``, the CEL compile tool's platform wheel, where a wheel ships (the marker
in packages/benchhand/pyproject.toml). This test installs ``benchhand`` by name from the release's wheels into a venv
outside the checkout, as ``uv tool install benchhand`` does, with no ``BENCHHAND_CELCHECK``, no Go on ``PATH`` and no
``benchhand-celcheck`` named in the command, and runs ``benchhand rules compile`` on a project's own rule list. Without
the dependency the compile refuses with ``infra.celcheck.missing``. The same environment with the tool's wheel
removed is what a platform without a wheel gets: benchhand installs there, and the same command names the fix.

It stamps and builds the wheels, or takes the release's from ``BENCHHAND_RC_DIST``: a ``wheel`` test."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from _rc_candidate import release_wheels
from _rc_wheels import ROOT, UV, ok_in, outside_env

pytestmark = [pytest.mark.wheel, pytest.mark.skipif(UV is None, reason="needs uv")]

DISTRIBUTION = "benchhand-celcheck"
LIST = ROOT / "tests" / "fixtures" / "cel" / "stale" / "dispatch.cel.toml"
MISSING = "infra.celcheck.missing"
INIT_SCRIPT = """
import sys
from pathlib import Path

from benchhand_core.project.open import Opened, open_project

opened = open_project(Path(sys.argv[1]), init=True)
assert isinstance(opened, Opened), opened
"""
"""Runs in the installed environment: binds the folder as a project, as the first command of a user's does."""


def _compile(venv: Path, project: Path, env: dict[str, str]) -> tuple[int, dict[str, Any]]:
    """The exit code and the JSON envelope of ``benchhand rules compile --json`` on the project's ``rules/``."""
    done = subprocess.run(
        [venv / "bin" / "benchhand", "rules", "compile", project / "rules", "--json"],
        cwd=project,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=600,
    )
    return done.returncode, json.loads(done.stdout)


@pytest.mark.timeout(3600)
def test_a_plain_install_compiles_a_projects_own_rule_list_and_names_the_fix_without_the_tool(
    tmp_path: Path,
) -> None:
    """PR-justified: the install by name is where benchhand's dependency on its compile tool decides whether a user's
    own rules compile; no test of the workspace venv sees it (its tool is selected by ``BENCHHAND_CELCHECK``)."""
    assert UV is not None
    dist, version = release_wheels(tmp_path / "candidate")
    home = tmp_path / "home"
    home.mkdir()
    env = {
        **outside_env(),
        "UV_CACHE_DIR": str(tmp_path / "uv-cache"),
        "UV_NO_CONFIG": "1",
        "HOME": str(home),
        "XDG_CONFIG_HOME": str(home / "config"),
        "XDG_STATE_HOME": str(home / "state"),
        "XDG_CACHE_HOME": str(home / "cache"),
    }
    venv = tmp_path / "venv"
    ok_in(tmp_path, env, UV, "venv", "--quiet", "--python", sys.executable, venv)
    # The tool's wheel comes from `dist` as a dependency; `--no-build` refuses an sdist, so no Go is needed.
    ok_in(
        tmp_path,
        env,
        UV,
        "pip",
        "install",
        "--quiet",
        "--python",
        venv / "bin" / "python",
        "--find-links",
        dist,
        "--no-build",
        f"benchhand=={version}",
    )
    run_env = {**env, "PATH": f"{venv / 'bin'}:/usr/bin:/bin"}
    assert shutil.which("go", path=run_env["PATH"]) is None
    assert "BENCHHAND_CELCHECK" not in run_env
    project = home / "bracket"
    (project / "rules").mkdir(parents=True)
    ok_in(project, run_env, venv / "bin" / "python", "-I", "-c", INIT_SCRIPT, project)
    shutil.copy(LIST, project / "rules" / "dispatch.cel.toml")

    code, envelope = _compile(venv, project, run_env)

    assert (code, envelope["status"]) == (0, "ok"), json.dumps(envelope)
    assert [(entry["bundle"], entry["reason"]) for entry in envelope["payload"]["bundles"]] == [
        ("rules/dispatch.celbundle.json", "requested")
    ]
    assert (project / "rules" / "dispatch.celbundle.json").is_file()

    # Where no wheel ships the dependency's marker is false and the install has no tool: remove it.
    ok_in(tmp_path, env, UV, "pip", "uninstall", "--quiet", "--python", venv / "bin" / "python", DISTRIBUTION)
    (project / "rules" / "dispatch.celbundle.json").unlink()

    code, envelope = _compile(venv, project, run_env)

    assert (code, envelope["status"]) == (2, "error"), envelope
    findings = {finding["code"]: finding for finding in envelope["findings"]}
    assert MISSING in findings, envelope
    assert DISTRIBUTION in findings[MISSING]["action"], findings[MISSING]
    assert not (project / "rules" / "dispatch.celbundle.json").exists()
