# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What the candidates' acceptance tests share (docs/release/candidates.md): a fresh venv that holds every workspace
wheel, and the subprocess helpers that drive it from outside this checkout.

With BENCHHAND_RC_DIST set to a directory of release wheels, `install_wheels` installs those: the candidate workflow
runs the acceptance tests against the wheels it is about to publish. Without it the wheels are built from this
checkout. Either way every workspace wheel is installed by path, so no package of that name can come from an index.
A release's ``benchhand-flatmat`` wheel, the sheet-flatmat provider, isn't a workspace wheel and isn't installed: the
host builds that provider's own environment from its lock, so flatmat and OCP stay out of the host's.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
import tomllib
from pathlib import Path
from typing import IO

from release_gate.pypi import OWN, inventory

ROOT = Path(__file__).resolve().parents[1]
UV = shutil.which("uv")


def workspace_distributions() -> set[str]:
    """The wheel file name of every uv workspace member: each pyproject.toml under packages/."""
    names = (
        tomllib.loads(pyproject.read_text(encoding="utf-8"))["project"]["name"]
        for pyproject in sorted((ROOT / "packages").glob("*/pyproject.toml"))
    )
    return {name.replace("-", "_") for name in names}


def _env() -> dict[str, str]:
    return {key: value for key, value in os.environ.items() if key not in ("PYTHONPATH", "VIRTUAL_ENV")}


def run(cwd: Path, *command: str | Path, timeout: float | None = None) -> subprocess.CompletedProcess[str]:
    """``command`` run to its end; with ``timeout``, killed and raised as ``subprocess.TimeoutExpired`` past it."""
    return subprocess.run(
        command, cwd=cwd, env=_env(), capture_output=True, text=True, check=False, timeout=timeout
    )


def ok(cwd: Path, *command: str | Path, timeout: float | None = None) -> str:
    done = run(cwd, *command, timeout=timeout)
    assert done.returncode == 0, f"{command}:\n{done.stdout}{done.stderr}"
    return done.stdout


def start(cwd: Path, *command: str | Path) -> subprocess.Popen[str]:
    """Start ``command`` as ``run`` would, with its stdout on a pipe, for a process the caller ends itself."""
    return subprocess.Popen(command, cwd=cwd, env=_env(), stdout=subprocess.PIPE, text=True)


def first_line(stream: IO[str], seconds: float) -> str:
    """The first line ``stream`` gives within ``seconds``, or "" when it closes or the time runs out, partial line or
    not: the read runs in a daemon thread, which the caller's kill of the writer ends."""
    lines: list[str] = []
    reader = threading.Thread(target=lambda: lines.append(stream.readline()), daemon=True)
    reader.start()
    reader.join(seconds)
    return lines[0] if lines else ""


def install_wheels(root: Path) -> Path:
    """A fresh venv under `root` that holds every workspace wheel: the release's, or ones built from this checkout."""
    assert UV is not None
    given = os.environ.get("BENCHHAND_RC_DIST")
    dist = Path(given) if given else root / "dist"
    if not given:
        ok(root, UV, "build", "--all-packages", "--wheel", "--quiet", "--out-dir", dist, ROOT)
    wheels = host_wheels(dist)
    missing = workspace_distributions() - {wheel.name.split("-")[0] for wheel in wheels}
    assert not missing, f"{dist} has no wheel for workspace distribution(s) {sorted(missing)}"
    venv = root / "venv"
    ok(root, UV, "venv", "--quiet", "--python", sys.executable, venv)
    ok(root, UV, "pip", "install", "--quiet", "--python", venv / "bin" / "python", *wheels)
    return venv


def host_wheels(dist: Path) -> list[Path]:
    """The wheels of ``dist`` the host installs. A provider built from a folder of its own (release_gate.pypi, kind
    own), benchhand-flatmat among them, runs in an environment the host builds for it, so it stays out of the host's,
    as the smoke install leaves it out."""
    own = {source.project.replace("-", "_") for source in inventory(ROOT) if source.kind == OWN}
    return sorted(wheel for wheel in dist.glob("*.whl") if wheel.name.split("-")[0] not in own)
