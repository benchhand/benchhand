# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What the candidates' acceptance tests share (docs/release/candidates.md): a fresh venv that holds every workspace
wheel, and the subprocess helpers that drive it from outside this checkout.

With BENCHHAND_RC_DIST set to a directory of release wheels, `install_wheels` installs those: the candidate workflow
runs the acceptance tests against the wheels it is about to publish. Without it the wheels are built from this
checkout. Either way every workspace wheel is installed by path, so no package of that name can come from an index.
A release's wheel of a provider built from a folder of its own (``OWN_PROVIDERS``: ``benchhand-flatmat``,
``benchhand-solver-calculix``, ``benchhand-topopt-scikit``) isn't a workspace wheel and isn't installed: the host builds
that provider's own environment from its lock, so flatmat, OCP and scikit-topt stay out of the host's.
``benchhand-celcheck`` is the one project of its own that the host installs, as benchhand depends on it (bhn-1nxul):
a release holds one wheel of it per platform, so ``celcheck_wheel`` picks the one this host's installer takes, and a
build from this checkout builds that one with the Go toolchain on ``PATH``.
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

from packaging.tags import sys_tags
from packaging.utils import parse_wheel_filename
from release_gate.dist import OWN_PROVIDERS, stamp, workspace_packages
from release_gate.pypi import OWN, inventory

ROOT = Path(__file__).resolve().parents[1]
UV = shutil.which("uv")
CELCHECK = "benchhand-celcheck"
CELCHECK_FOLDER = Path("tools/celcheck")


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
        build_celcheck(ROOT / CELCHECK_FOLDER, dist)
    wheels = host_wheels(dist)
    missing = workspace_distributions() - {wheel.name.split("-")[0] for wheel in wheels}
    assert not missing, f"{dist} has no wheel for workspace distribution(s) {sorted(missing)}"
    venv = root / "venv"
    ok(root, UV, "venv", "--quiet", "--python", sys.executable, venv)
    ok(root, UV, "pip", "install", "--quiet", "--python", venv / "bin" / "python", *wheels)
    return venv


def celcheck_wheel(dist: Path) -> Path | None:
    """The one ``benchhand-celcheck`` wheel of ``dist`` that this host's installer takes, or None where none fits: no
    wheel ships for the platform, and benchhand's dependency on it doesn't apply there either (its marker)."""
    name = CELCHECK.replace("-", "_")
    supported = list(sys_tags())
    fits = [
        wheel
        for wheel in sorted(dist.glob(f"{name}-*.whl"))
        if any(tag in supported for tag in parse_wheel_filename(wheel.name)[3])
    ]
    assert len(fits) <= 1, (
        f"{dist} holds several {CELCHECK} wheels that fit this host: {[w.name for w in fits]}"
    )
    return fits[0] if fits else None


def supplied_constraints(dist: Path, target: Path, *, tool_required: bool) -> Path:
    """A constraints file at `target` that pins each first-party wheel ``host_wheels(dist)`` lists to its file, so an
    install by name takes every ``benchhand*`` package from the supplied artifacts and no index could stand in for
    one. Where benchhand depends on the tool (`tool_required`), `dist` must hold exactly one wheel of it for this host:
    the constraint can't pin a wheel that isn't there, and the install would take the index's copy."""
    if tool_required:
        assert celcheck_wheel(dist) is not None, f"{dist} has no {CELCHECK} wheel that fits this host"
    lines = [
        f"{parse_wheel_filename(wheel.name)[0]} @ {wheel.resolve().as_uri()}" for wheel in host_wheels(dist)
    ]
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return target


def host_wheels(dist: Path) -> list[Path]:
    """The wheels of ``dist`` the host installs. A provider built from a folder of its own (release_gate.pypi, kind
    own), benchhand-flatmat among them, runs in an environment the host builds for it, so it stays out of the host's,
    as the smoke install leaves it out. ``benchhand-celcheck`` is the exception: benchhand depends on it, so the
    wheel of this host's platform goes in, and no installer looks for it on an index."""
    own = {source.project.replace("-", "_") for source in inventory(ROOT) if source.kind == OWN}
    wheels = [wheel for wheel in dist.glob("*.whl") if wheel.name.split("-")[0] not in own]
    tool = celcheck_wheel(dist)
    return sorted([*wheels, *([tool] if tool else [])])


def build_celcheck(source: Path, dist: Path) -> None:
    """``uv build`` of the compile tool's folder `source` into ``dist``: the wheel of this host's platform, as the hook
    builds it with the Go toolchain on ``PATH``. release.yml's build job makes one wheel per platform instead."""
    assert UV is not None
    ok(source, UV, "build", source, "--wheel", "--quiet", "--out-dir", dist, timeout=1800)
    (dist / ".gitignore").unlink(missing_ok=True)


def copy_sources(target: Path) -> None:
    """Every tracked file of the workspace's members, of each provider folder of ``OWN_PROVIDERS`` and of the compile
    tool's, from the working tree, and the root's pyproject.toml: what the release's stamp and builds read."""
    members = [path.parent.relative_to(ROOT) for path in workspace_packages(ROOT).values()]
    folders = [*(provider.folder for provider in OWN_PROVIDERS), CELCHECK_FOLDER]
    listed = subprocess.run(
        ["git", "-C", str(ROOT), "ls-files", "-z", *map(str, [*members, *folders])],
        check=True,
        capture_output=True,
    ).stdout.decode()
    for name in ["pyproject.toml", *listed.split("\0")]:
        if name and (ROOT / name).is_file():
            (target / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(ROOT / name, target / name)


def stamp_and_build(root: Path, dist: Path, version: str) -> None:
    """The candidate's stamp of ``root`` at ``version`` and its ``uv build --all-packages``, as
    release.yml's build job runs them, into ``dist``, with the compile tool's wheel for this host (``build_celcheck``),
    which benchhand's pin of it at the tool's own version needs."""
    assert UV is not None
    stamp(root, version)
    ok(root, UV, "build", "--all-packages", "--wheel", "--quiet", "--out-dir", dist, timeout=1800)
    (dist / ".gitignore").unlink(missing_ok=True)
    build_celcheck(root / CELCHECK_FOLDER, dist)


def build_own_providers(root: Path, dist: Path) -> None:
    """``uv build`` of each provider folder of ``OWN_PROVIDERS`` under `root`, as release.yml's build job runs it, into
    ``dist``."""
    assert UV is not None
    for provider in OWN_PROVIDERS:
        ok(root, UV, "build", root / provider.folder, "--wheel", "--quiet", "--out-dir", dist, timeout=600)
    (dist / ".gitignore").unlink(missing_ok=True)


def outside_env() -> dict[str, str]:
    """This process's environment without what ties a child to this checkout, its venv or its caches."""
    tied = ("PYTHONPATH", "VIRTUAL_ENV", "UV_", "BENCHHAND_", "XDG_CACHE_HOME")
    return {key: value for key, value in os.environ.items() if not key.startswith(tied)}


def ok_in(cwd: Path, env: dict[str, str], *command: str | Path) -> str:
    """``command``'s stdout, run in ``cwd`` with exactly ``env``; it must exit 0 within 30 minutes."""
    done = subprocess.run(
        command, cwd=cwd, env=env, capture_output=True, text=True, check=False, timeout=1800
    )
    assert done.returncode == 0, f"{command}:\n{done.stdout}{done.stderr}"
    return done.stdout


def install_host(root: Path, env: dict[str, str], dist: Path) -> Path:
    """A fresh venv at ``root / "venv"``, made and filled with ``env``, holding the host wheels of ``dist``."""
    assert UV is not None
    venv = root / "venv"
    ok_in(root, env, UV, "venv", "--quiet", "--python", sys.executable, venv)
    ok_in(root, env, UV, "pip", "install", "--quiet", "--python", venv / "bin" / "python", *host_wheels(dist))
    return venv
