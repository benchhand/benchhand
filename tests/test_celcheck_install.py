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
import os
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Any

import pytest
from _rc_candidate import release_wheels
from _rc_wheels import ROOT, UV, ok_in, outside_env, supplied_constraints
from packaging.requirements import Requirement

pytestmark = [pytest.mark.wheel, pytest.mark.skipif(UV is None, reason="needs uv")]

DISTRIBUTION = "benchhand-celcheck"
SYSTEM_FOLDERS = (Path("/usr/bin"), Path("/bin"))
GO_PROGRAMS = frozenset({"go", "gofmt"})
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


def _go_free_folder(folder: Path) -> Path:
    """A folder of links to the programs of the system's folders but Go's: a hosted runner has a Go in ``/usr/bin``,
    and the mise-pinned one is on the ``PATH`` of the job that runs this test."""
    folder.mkdir()
    for source in SYSTEM_FOLDERS:
        for program in sorted(source.iterdir()) if source.is_dir() else []:
            link = folder / program.name
            if program.name not in GO_PROGRAMS and not link.is_symlink():
                link.symlink_to(program)
    return folder


def _needs_the_tool() -> bool:
    """Whether the committed marker holds on this host, so that benchhand's install brings the tool's wheel."""
    document = tomllib.loads((ROOT / "packages" / "benchhand" / "pyproject.toml").read_text(encoding="utf-8"))
    [ours] = [
        requirement
        for requirement in map(Requirement, document["project"]["dependencies"])
        if requirement.name == DISTRIBUTION
    ]
    return ours.marker is None or ours.marker.evaluate()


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
    # No Go anywhere on the PATH of the install or of the run: a build of the tool's sdist can't succeed, and the
    # wheel is the only way the tool arrives.
    system = _go_free_folder(tmp_path / "system-bin")
    env = {
        **outside_env(),
        "PATH": str(system),
        "UV_CACHE_DIR": str(tmp_path / "uv-cache"),
        "UV_NO_CONFIG": "1",
        "HOME": str(home),
        "XDG_CONFIG_HOME": str(home / "config"),
        "XDG_STATE_HOME": str(home / "state"),
        "XDG_CACHE_HOME": str(home / "cache"),
    }
    assert shutil.which("go", path=env["PATH"]) is None
    covered = _needs_the_tool()
    # Every benchhand* package comes from `dist`, the tool's wheel included, so no index copy can stand in for one the
    # release lacks (an index holds `benchhand-celcheck` at this version once it is published); the packages of other
    # projects come from the index, and `--no-build` refuses any sdist.
    constraints = supplied_constraints(dist, tmp_path / "constraints.txt", tool_required=covered)
    venv = tmp_path / "venv"
    ok_in(tmp_path, env, UV, "venv", "--quiet", "--python", sys.executable, venv)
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
        "--constraint",
        constraints,
        "--no-build",
        f"benchhand=={version}",
    )
    listed = json.loads(
        ok_in(tmp_path, env, UV, "pip", "list", "--format", "json", "--python", venv / "bin" / "python")
    )
    installed = {entry["name"] for entry in listed if entry["name"].startswith("benchhand")}
    pinned = {line.split(" @ ")[0] for line in constraints.read_text(encoding="utf-8").splitlines()}
    assert installed <= pinned, f"{sorted(installed - pinned)} came from an index, not from {dist}"
    assert (DISTRIBUTION in installed) == covered, sorted(installed)
    run_env = {**env, "PATH": f"{venv / 'bin'}{os.pathsep}{system}"}
    assert shutil.which("go", path=run_env["PATH"]) is None
    assert "BENCHHAND_CELCHECK" not in run_env
    project = home / "bracket"
    (project / "rules").mkdir(parents=True)
    ok_in(project, run_env, venv / "bin" / "python", "-I", "-c", INIT_SCRIPT, project)
    shutil.copy(LIST, project / "rules" / "dispatch.cel.toml")

    if covered:
        code, envelope = _compile(venv, project, run_env)

        assert (code, envelope["status"]) == (0, "ok"), json.dumps(envelope)
        assert [(entry["bundle"], entry["reason"]) for entry in envelope["payload"]["bundles"]] == [
            ("rules/dispatch.celbundle.json", "requested")
        ]
        assert (project / "rules" / "dispatch.celbundle.json").is_file()

        # Where no wheel ships the dependency's marker is false and the install has no tool: remove it.
        ok_in(
            tmp_path,
            env,
            UV,
            "pip",
            "uninstall",
            "--quiet",
            "--python",
            venv / "bin" / "python",
            DISTRIBUTION,
        )
        (project / "rules" / "dispatch.celbundle.json").unlink()

    code, envelope = _compile(venv, project, run_env)

    assert (code, envelope["status"]) == (2, "error"), envelope
    findings = {finding["code"]: finding for finding in envelope["findings"]}
    assert MISSING in findings, envelope
    assert DISTRIBUTION in findings[MISSING]["action"], findings[MISSING]
    assert not (project / "rules" / "dispatch.celbundle.json").exists()
