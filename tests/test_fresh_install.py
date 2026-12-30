# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A fresh install of the `benchhand` wheel alone, as a user runs `uv tool install benchhand` (bead bhn-ph5oq).

The owner's rc.9 test installed `benchhand` by name with the release's wheels as `UV_FIND_LINKS`, so only what the
`benchhand` wheel depends on came with it. That install had no kernel provider, so no part could build (F3), its
doctor gave placeholder fixes that named no real step (F4, F9) and a fix that sent the user to a `benchhand setup`
with nothing to set up (F1), and the MCP `env.doctor` of a server that `project.open` bound listed no provider check
(F2). This test installs the same way, into a venv and a home of its own outside the checkout, and checks each of
those on the installed CLI and the installed `benchhand mcp` over stdio. It builds no provider environment: the
journey tests build parts.

It stamps and builds the wheels, or takes the release's from `BENCHHAND_RC_DIST`: a `wheel` test."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest
from _rc_candidate import VERSION, supplied_version
from _rc_mcp import Served, open_or_init
from _rc_wheels import UV, copy_sources, ok_in, outside_env, stamp_and_build

pytestmark = [pytest.mark.wheel, pytest.mark.skipif(UV is None, reason="needs uv")]

KERNELS = ("provider.manifest.kernel_build123d", "provider.manifest.kernel_cadquery")
WARM_FIX = "benchhand doctor --warm"
SETTLE_S = 300
"""The longest the test waits for the bind's warm-up of a kernel to end; with no index of the candidate it ends
before any build."""


def _wheels(base: Path) -> tuple[Path, str]:
    """The release's wheels in ``BENCHHAND_RC_DIST`` and their version, or a candidate stamped and built in
    ``base``."""
    given = os.environ.get("BENCHHAND_RC_DIST")
    if given:
        return Path(given), supplied_version(Path(given))
    root, dist = base / "root", base / "wheels"
    root.mkdir(parents=True)
    copy_sources(root)
    stamp_and_build(root, dist, VERSION)
    return dist, VERSION


def _fixes(checks: list[dict[str, Any]]) -> dict[str, str]:
    return {check["id"]: check["fix"] for check in checks if check.get("fix")}


@pytest.mark.timeout(3600)
def test_the_benchhand_wheel_alone_installs_a_kernel_and_a_doctor_whose_fixes_name_real_steps(
    tmp_path: Path,
) -> None:
    """PR-justified: the one install by name that every new user runs; each wheel's dependencies decide it, which
    no test of the workspace venv sees."""
    assert UV is not None
    dist, version = _wheels(tmp_path / "candidate")
    home = tmp_path / "home"
    home.mkdir()
    env = {
        **outside_env(),
        "UV_CACHE_DIR": str(tmp_path / "uv-cache"),
        "UV_NO_CONFIG": "1",
        "HOME": str(home),
    }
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
        f"benchhand=={version}",
    )
    project = home / "bracket"
    project.mkdir()
    subprocess.run(["git", "init", "--quiet", str(project)], check=True, env=env)
    work = home / "work"
    work.mkdir()

    path = os.pathsep.join([str(venv / "bin"), str(Path(UV).parent), "/usr/bin", "/bin"])
    served = Served(venv, work, home, {"PATH": path, "UV_CACHE_DIR": str(tmp_path / "uv-cache")})
    try:
        assert open_or_init(served, project)["status"] == "ok"
        mcp = _settled_doctor(served)
    finally:
        served.close()
    cli_env = {**env, "PATH": path}
    done = subprocess.run(
        [venv / "bin" / "benchhand", "doctor", "--json"],
        cwd=project,
        env=cli_env,
        capture_output=True,
        text=True,
        check=False,
        timeout=600,
    )
    cli = json.loads(done.stdout)["payload"]["checks"]

    for checks in (mcp, cli):
        ids = {check["id"] for check in checks}
        assert set(KERNELS) <= ids, sorted(ids)
        fixes = _fixes(checks)
        assert not [fix for fix in fixes.values() if "Upgrade benchhand" in fix], fixes
    # The CLI's doctor runs no warm-up, so no environment is built yet, and each such fix names the command that
    # builds it; the server's started its warm-up at the bind, so its states depend on how far that got.
    environments = {key: fix for key, fix in _fixes(cli).items() if key.startswith("provider.environment.")}
    assert environments, cli
    assert all(WARM_FIX in fix for fix in environments.values()), environments
    # The server's warm-up of a kernel fails before it builds anything: with no BENCHHAND_WHEELHOUSE the host asks
    # uv's index, PyPI here, for the candidate's own wheels the kernel's lock pins, and it has none at the candidate's
    # version (bhn-l1veq). Its check names both ways to give them, and the command that builds it again.
    kernel = _fixes(mcp)["provider.environment.kernel_build123d"]
    assert "BENCHHAND_WHEELHOUSE" in kernel and WARM_FIX in kernel, kernel


def _settled_doctor(served: Served) -> list[dict[str, Any]]:
    """The checks of the server's ``env.doctor`` once the bind's warm-up of kernel-build123d has ended."""
    deadline = time.monotonic() + SETTLE_S
    while True:
        checks = served.call("env.doctor", {})["payload"]["checks"]
        state = {check["id"]: check for check in checks}.get("provider.environment.kernel_build123d", {})
        if state.get("status") != "unknown" or time.monotonic() > deadline:
            return checks
        time.sleep(1)
