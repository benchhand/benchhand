# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The sheet-flatmat provider from a release candidate's own artifacts, installed outside this checkout (design-v8.7
§6 Sheet metal, C-15; M3.24; docs/release/candidates.md, Install a candidate).

A copy of the checkout is stamped and built as release-candidate.yml does it: ``release_gate stamp``, ``uv build
--all-packages`` and ``uv build providers/sheet-flatmat``. The host wheels go into a fresh venv outside the checkout,
with fresh uv and benchhand caches, and benchhand-flatmat stays in the downloaded wheel folder. The installed host's
edge builds the provider's environment from the stamped lock, whose pins of benchhand's own three distributions are
on no index: ``BENCHHAND_WHEELHOUSE`` names the wheel folder, and the build takes them from there by their sha256. The
provider then unfolds sheet-bracket's BRK-0001. The builds and the install of flatmat and OCP make it a ``wheel`` test.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from _rc_wheels import UV, host_wheels, ok
from release_gate.dist import FLATMAT_FOLDER, check_flatmat_dist, flatmat_version, stamp, workspace_packages

pytestmark = [pytest.mark.wheel, pytest.mark.skipif(UV is None, reason="needs uv")]

ROOT = Path(__file__).resolve().parents[1]
VERSION = "0.3.0rc1"
BRACKET = ROOT / FLATMAT_FOLDER / "tests" / "fixtures" / "BRK-0001.step"
"""sheet-bracket's BRK-0001: a 40 mm U of 2 mm DC01, 30 mm deep. At a K of 0.42 its flat length is
32 + 2 * 16 + 2 * (pi / 2) * (2 + 0.42 * 2) = 72.922123 mm (packages/benchhand-core/tests/api/test_sheet_flatmat_host.py)."""
UNFOLD = """
import json, sys
from pathlib import Path
from benchhand.cli.edge import Host, build_edge
from benchhand_core.middleware.step import ToolReport

project = Path.cwd()
edge = build_edge(None, Host.current())
host = edge.providers
report = ToolReport(edge.context())
inputs = host.open_inputs(report, ["sheet-flatmat"])
out = project / "out"
unfold = {"step": str(project / "BRK-0001.step"), "kFactor": 0.42, "dxf": str(out / "BRK-0001.dxf")}
params = {"projectRoot": str(project), "outDir": str(out), "input": unfold}
try:
    with host.lease("sheet-flatmat", report=report, inputs=inputs) as lease:
        outcome = lease.call("cad-app/unfold", params).result(1200)
finally:
    host.close()
failure = outcome.failure
print(json.dumps({
    "failure": None if failure is None else str(failure),
    "coverage": outcome.coverage,
    "output": None if outcome.result is None else outcome.result["output"],
    "artifacts": [[each.name, each.role] for each in outcome.artifacts],
}))
"""
"""What the installed host runs from the project folder: the edge's own provider host, a lease on sheet-flatmat
over the call's opened inputs, and one unfold, printed as JSON."""


def _copy_sources(target: Path) -> None:
    """Every tracked file of the workspace's members and of providers/sheet-flatmat, from the working tree, and the
    root's pyproject.toml: what the release's stamp and builds read."""
    members = [path.parent.relative_to(ROOT) for path in workspace_packages(ROOT).values()]
    listed = subprocess.run(
        ["git", "-C", str(ROOT), "ls-files", "-z", *map(str, [*members, FLATMAT_FOLDER])],
        check=True,
        capture_output=True,
    ).stdout.decode()
    for name in ["pyproject.toml", *listed.split("\0")]:
        if name and (ROOT / name).is_file():
            (target / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(ROOT / name, target / name)


def _release(root: Path, dist: Path) -> None:
    """The candidate's stamp and builds on ``root``, as release-candidate.yml runs them, into ``dist``."""
    assert UV is not None
    stamp(root, VERSION)
    ok(root, UV, "build", "--all-packages", "--wheel", "--quiet", "--out-dir", dist, timeout=1800)
    ok(root, UV, "build", root / FLATMAT_FOLDER, "--wheel", "--quiet", "--out-dir", dist, timeout=600)
    (dist / ".gitignore").unlink(missing_ok=True)


def test_an_installed_candidate_builds_sheet_flatmat_from_its_wheel_folder_and_unfolds_sheet_bracket(
    tmp_path: Path,
) -> None:
    assert UV is not None
    assert not tmp_path.resolve().is_relative_to(ROOT)
    root, dist = tmp_path / "root", tmp_path / "wheels"
    root.mkdir()
    _copy_sources(root)
    _release(root, dist)
    own = flatmat_version(root)
    assert check_flatmat_dist(dist, VERSION, own) == []

    caches = {name: tmp_path / name for name in ("uv-cache", "benchhand-cache", "config", "state")}
    env = {
        **_outside_env(),
        "UV_CACHE_DIR": str(caches["uv-cache"]),
        "UV_NO_CONFIG": "1",
        "XDG_CONFIG_HOME": str(caches["config"]),
        "BENCHHAND_CACHE_DIR": str(caches["benchhand-cache"]),
        "BENCHHAND_STATE_DIR": str(caches["state"]),
        "BENCHHAND_WHEELHOUSE": str(dist),
    }
    venv = tmp_path / "venv"
    _ok(tmp_path, env, UV, "venv", "--quiet", "--python", sys.executable, venv)
    _ok(
        tmp_path,
        env,
        UV,
        "pip",
        "install",
        "--quiet",
        "--python",
        venv / "bin" / "python",
        *host_wheels(dist),
    )
    host_site = {path.name.split("-")[0] for path in venv.glob("lib/python*/site-packages/*.dist-info")}
    assert not {"benchhand_flatmat", "flatmat"} & host_site  # the provider's code stays out of the host

    project = tmp_path / "project"
    (project / "design").mkdir(parents=True)
    (project / "out").mkdir()
    shutil.copyfile(BRACKET, project / "BRK-0001.step")
    script = tmp_path / "script" / "unfold.py"
    script.parent.mkdir()
    script.write_text(UNFOLD, encoding="utf-8")
    found = json.loads(_ok(project, env, venv / "bin" / "python", script).strip().splitlines()[-1])

    assert found["failure"] is None, found["failure"]
    assert found["coverage"] == "pass"
    output = found["output"]
    assert (output["flatSize"], len(output["bends"]), output["readback"]) == (
        {"x": 72.922123, "y": 30.0},
        2,
        {"agrees": True, "problems": []},
    )
    assert found["artifacts"] == [["BRK-0001.dxf", "dxf"]]
    envs = caches["benchhand-cache"] / "envs"
    installed = {path.name for path in envs.glob("*/lib/python*/site-packages/*.dist-info")}
    assert {f"benchhand_flatmat-{own}.dist-info", f"benchhand_provider-{VERSION}.dist-info"} <= installed
    assert not (
        caches["benchhand-cache"] / "workspace-wheels"
    ).exists()  # no checkout wheel took a pin's place


def _ok(cwd: Path, env: dict[str, str], *command: str | Path) -> str:
    done = subprocess.run(
        command, cwd=cwd, env=env, capture_output=True, text=True, check=False, timeout=1800
    )
    assert done.returncode == 0, f"{command}:\n{done.stdout}{done.stderr}"
    return done.stdout


def _outside_env() -> dict[str, str]:
    """This process's environment without what ties a child to this checkout, its venv or its caches."""
    tied = ("PYTHONPATH", "VIRTUAL_ENV", "UV_", "BENCHHAND_", "XDG_CACHE_HOME")
    return {key: value for key, value in os.environ.items() if not key.startswith(tied)}
