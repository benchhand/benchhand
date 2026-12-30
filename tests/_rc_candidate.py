# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A release candidate as the release tooling builds it, installed outside this checkout, and a user of it: what the
tests that start the installed host's own providers share (tests/test_release_providers.py, and the M3 flow of
tests/_rc_m3.py that the rc.9 smoke and the M3 gate run).

With ``BENCHHAND_RC_DIST`` set, as the release workflows' smoke jobs set it, the candidate is that folder of the
release's own wheels, at the version of its ``benchhand`` wheel, and nothing is stamped or built. A folder with no
``SHA256SUMS`` of the release's is copied with one written over its files (``supplied_wheelhouse``). Without it a
copy of the checkout is stamped and built once, as release.yml's build job does it: ``release_gate stamp``, ``uv build
--all-packages`` and ``uv build`` of each provider's folder (``OWN_PROVIDERS``), with the ``SHA256SUMS`` the release
publishes beside them. The host wheels go into a fresh venv outside the checkout, and each provider's distribution
stays in the wheel folder, which the user's ``BENCHHAND_WHEELHOUSE`` names: the host builds each provider's own
environment from its lock, and fills a kernel lock's placeholder pins of benchhand's own distributions from there.
These are moved here from tests/test_release_providers.py unchanged, for the M3 flow (M3.R, bead bhn-ni4ib.27).
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from _rc_wheels import (
    ROOT,
    UV,
    build_own_providers,
    copy_sources,
    install_host,
    outside_env,
    stamp_and_build,
)
from release_gate.dist import OWN_PROVIDERS, check_kernel_dist, check_own_dist, own_version, wheel_metadata

VERSION = "0.3.0rc1"
"""The version the scratch candidate is stamped at, when no ``BENCHHAND_RC_DIST`` gives the release's wheels."""


@dataclass(frozen=True)
class Candidate:
    """The candidate: the tree its providers' own versions come from, its wheel folder, the venv outside the checkout
    that holds its host, and its version."""

    root: Path
    dist: Path
    venv: Path
    version: str


def release(root: Path, dist: Path) -> None:
    """The candidate's stamp and builds on ``root``, as release.yml's build job runs them, into ``dist``, and the
    ``SHA256SUMS`` it publishes beside them (``sha256sum -- *``)."""
    stamp_and_build(root, dist, VERSION)
    build_own_providers(root, dist)
    write_sums(dist)


def write_sums(dist: Path) -> None:
    """``dist``'s ``SHA256SUMS``, as ``sha256sum -- *`` writes it over the files in it."""
    sums = [
        f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.name}\n" for path in sorted(dist.iterdir())
    ]
    (dist / "SHA256SUMS").write_text("".join(sums), encoding="utf-8")


def supplied_wheelhouse(given: Path, base: Path) -> Path:
    """The wheelhouse of the release's wheels in ``given``: ``given`` itself when it holds the release's own
    ``SHA256SUMS``, which the host then checks each wheel against. A folder without it, such as the workflow's
    ``dist`` before it writes the sums or a local download of the wheels alone, is copied into ``base`` with the
    ``SHA256SUMS`` of the copy's files, since an installed host refuses a wheelhouse without one; ``given`` is never
    written."""
    if (given / "SHA256SUMS").is_file():
        return given
    house = base / "wheelhouse"
    shutil.copytree(given, house)
    write_sums(house)
    return house


def supplied_version(dist: Path) -> str:
    """The version of the one ``benchhand`` wheel in the release's ``dist``: the candidate's."""
    wheels = sorted(dist.glob("benchhand-*.whl"))
    assert len(wheels) == 1, f"{dist} holds {len(wheels)} benchhand wheels, not one"
    return wheel_metadata(wheels[0])[1]


def release_wheels(base: Path) -> tuple[Path, str]:
    """The release's wheels in ``BENCHHAND_RC_DIST`` and their version, or with none given a candidate stamped and built
    in ``base``: the wheels of the workspace and the compile tool's for this host, without the providers' own."""
    given = os.environ.get("BENCHHAND_RC_DIST")
    if given:
        return Path(given), supplied_version(Path(given))
    root, dist = base / "root", base / "wheels"
    root.mkdir(parents=True)
    copy_sources(root)
    stamp_and_build(root, dist, VERSION)
    return dist, VERSION


def build_candidate(base: Path) -> Candidate:
    """The release's wheels in ``BENCHHAND_RC_DIST``, or with none given a candidate stamped and built in ``base``,
    and its host wheels installed into a fresh venv in ``base``, outside the checkout. Each provider's own wheel, and
    its code, stays out of the host's venv."""
    assert UV is not None
    assert not base.resolve().is_relative_to(ROOT)
    base.mkdir(parents=True, exist_ok=True)
    given = os.environ.get("BENCHHAND_RC_DIST")
    if given:
        root, dist = ROOT, supplied_wheelhouse(Path(given), base)
        version = supplied_version(dist)
    else:
        root, dist, version = base / "root", base / "wheels", VERSION
        root.mkdir()
        copy_sources(root)
        release(root, dist)
    for provider in OWN_PROVIDERS:
        assert check_own_dist(dist, version, own_version(root, provider), provider) == [], provider.name
    assert check_kernel_dist(dist, version) == []
    env = {**outside_env(), "UV_CACHE_DIR": str(base / "uv-cache"), "UV_NO_CONFIG": "1"}
    venv = install_host(base, env, dist)
    host_site = {path.name.split("-")[0] for path in venv.glob("lib/python*/site-packages/*.dist-info")}
    own = {provider.project.replace("-", "_") for provider in OWN_PROVIDERS}
    assert not (own | {"flatmat", "scikit_topt"}) & host_site  # the providers' code stays out of the host
    return Candidate(root, dist, venv, version)


def python_dir() -> str:
    """Where this runner's uv keeps its managed Pythons. The host finds an interpreter with ``uv python find``,
    which never downloads one, so a user's host sees the Pythons their own uv installed (``uv python install 3.12``,
    which the ``wheels`` job runs). The child's fresh HOME would hide them, so its ``UV_PYTHON_INSTALL_DIR`` names
    this folder and nothing else of the runner's uv state."""
    assert UV is not None
    done = subprocess.run([UV, "python", "dir"], capture_output=True, text=True, check=True, timeout=60)
    return done.stdout.strip()


def user_of(candidate: Candidate, tmp_path: Path) -> tuple[Path, dict[str, str], Path]:
    """A project of the user's in ``tmp_path``, the installed host's environment with fresh uv and benchhand caches
    and the candidate's wheel folder, and the benchhand cache folder."""
    caches = {name: tmp_path / name for name in ("uv-cache", "benchhand-cache", "config", "state", "home")}
    env = {
        **outside_env(),
        "HOME": str(caches["home"]),
        "UV_CACHE_DIR": str(caches["uv-cache"]),
        "UV_NO_CONFIG": "1",
        "UV_PYTHON_INSTALL_DIR": python_dir(),
        "XDG_CONFIG_HOME": str(caches["config"]),
        "BENCHHAND_CACHE_DIR": str(caches["benchhand-cache"]),
        "BENCHHAND_STATE_DIR": str(caches["state"]),
        "BENCHHAND_WHEELHOUSE": str(candidate.dist),
    }
    project = tmp_path / "project"
    project.mkdir(parents=True)
    (project / "benchhand.toml").write_text(
        '[project]\ntitle = "Lamp"\n', encoding="utf-8"
    )  # benchhand.toml marks a project (design-v8.7 §1)
    (project / "out").mkdir()
    return project, env, caches["benchhand-cache"]
