# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Whether a project built from a folder of its own still builds the bytes PyPI holds for its version
(docs/release/candidates.md, "PyPI").

PyPI never takes other bytes under a version it already holds. A change to such a project's code, or its test
fixtures, without a bump of its version gives a build that ``pypi.plan`` stops before any upload. This check builds
each such project's sdist and wheel the way a tag build does (``uv build <folder>``) and compares their sha256 with
the files PyPI publishes for that version, read through its JSON API. It runs before a cut, so the owner learns of
the missing bump from a named project, not from a failed release. A version PyPI lacks has nothing to conflict with.

The bytes of a build depend on its inputs, so the check pins them to what a tag build uses: the build backend is an
exact version in the project's ``[build-system] requires`` (a check refuses a project that leaves it open), uv is the
one ``mise.toml`` pins, and ``SOURCE_DATE_EPOCH`` is one constant that release.yml's build sets too.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import tomllib
from collections.abc import Callable
from pathlib import Path

from . import gate, pypi
from .dist import _normalise, platform_wheels_problem

BUILD_TIMEOUT_S = 600
"""A provider builds in seconds; a hung build is stopped rather than waited for."""

Build = Callable[[Path, Path], None]
"""Builds the sdist and wheel of the project in the first folder into the second."""

SOURCE_DATE_EPOCH = "1580601600"
"""The timestamp every build writes into its files (2020-02-02, hatchling's own default when none is set). A tag build
exports the same value, so a project that hasn't changed builds the same bytes on every release, whatever its
commit's time; a commit time would change them each time."""

_NUMERIC = re.compile(r"\d+(?:\.\d+)*")
_PINNED = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*(?:\[[A-Za-z0-9,._-]+\])?\s*==\s*[0-9][A-Za-z0-9.!+_-]*")


def build_project(folder: Path, out: Path) -> None:
    """``uv build <folder> --out-dir <out>`` with the uv that mise.toml pins, never the one on PATH, and
    SOURCE_DATE_EPOCH set to the constant. A project of ``pypi.WHEEL_PLATFORMS`` builds its sdist, then one wheel per
    platform with ``pypi.WHEEL_PLATFORM_ENV`` set to it, as release.yml's build does. Raises RuntimeError when a
    build fails."""
    mise = shutil.which("mise")
    if mise is None:
        raise RuntimeError("mise is not on PATH, so the uv that mise.toml pins can't be run")
    pyproject = folder / "pyproject.toml"
    document = tomllib.loads(pyproject.read_text(encoding="utf-8")) if pyproject.is_file() else {}
    platforms = pypi.WHEEL_PLATFORMS.get(_normalise(str(document.get("project", {}).get("name", ""))), {})
    env = {**os.environ, "SOURCE_DATE_EPOCH": SOURCE_DATE_EPOCH}
    env.pop(pypi.WHEEL_PLATFORM_ENV, None)
    builds: list[tuple[list[str], dict[str, str]]] = [([], env)]
    if platforms:
        builds = [(["--sdist"], env)]
        builds += [(["--wheel"], {**env, pypi.WHEEL_PLATFORM_ENV: platform}) for platform in platforms]
    uv_build = [mise, "exec", "--", "uv", "build", str(folder)]
    for flags, build_env in builds:
        _uv_build([*uv_build, *flags, "--out-dir", str(out)], folder, build_env)


def _uv_build(command: list[str], folder: Path, env: dict[str, str]) -> None:
    try:
        done = subprocess.run(  # noqa: S603 - a fixed argv
            command,
            capture_output=True,
            text=True,
            timeout=BUILD_TIMEOUT_S,
            check=False,
            cwd=gate.REPO_ROOT,
            env=env,
        )
    except subprocess.TimeoutExpired as err:
        raise RuntimeError(f"{folder}: the build took over {BUILD_TIMEOUT_S} s") from err
    if done.returncode != 0:
        raise RuntimeError(f"{folder}: uv build failed ({done.returncode}): {done.stderr.strip()[-500:]}")


def next_version(version: str) -> str | None:
    """The version after `version` with its last number raised by one; None when it isn't plain ``N.N.N``."""
    if _NUMERIC.fullmatch(version) is None:
        return None
    *head, last = version.split(".")
    return ".".join([*head, str(int(last) + 1)])


def _bump(source: pypi.Source) -> str:
    suggestion = next_version(source.version or "")
    example = f", for example to {suggestion}" if suggestion else ""
    return f"raise the version in {source.folder / 'pyproject.toml'}{example}"


def _built_problems(dist: Path, source: pypi.Source) -> list[str]:
    """What is wrong with the files a build of `source` made, before PyPI is asked: one sdist and one wheel (one per
    platform for a project of ``pypi.WHEEL_PLATFORMS``), each of the project at its version."""
    kinds: list[str] = []
    problems: list[str] = []
    for path in sorted(dist.iterdir()):
        if path.name == ".gitignore":
            continue
        try:
            artifact = pypi.read_artifact(path)
        except ValueError as err:
            problems.append(str(err))
            continue
        kinds.append(artifact.kind)
        if (artifact.project, artifact.version) != (source.project, source.version):
            problems.append(f"{path.name} is of {artifact.project} {artifact.version}")
    if source.project in pypi.WHEEL_PLATFORMS:
        names = sorted(path.name for path in dist.iterdir() if path.name != ".gitignore")
        if problem := platform_wheels_problem(source.project, names, pypi.WHEEL_PLATFORMS[source.project]):
            problems.append(problem)
    elif kinds.count("sdist") != 1 or kinds.count("wheel") != 1:
        problems.append(f"expected one sdist and one wheel, built {sorted(kinds)}")
    return problems


def _unpinned_requires(source_root: Path) -> list[str]:
    """The ``[build-system] requires`` entries of the project at `source_root` that don't name one exact version, or a
    note that it has none: a build that resolves a newer backend writes other bytes than the one PyPI holds."""
    document = tomllib.loads((source_root / "pyproject.toml").read_text(encoding="utf-8"))
    requires = document.get("build-system", {}).get("requires")
    if not isinstance(requires, list) or not requires:
        return ["has no [build-system] requires, so its backend is whatever the builder picks"]
    return [
        f"[build-system] requires {entry!r}, which is not one exact version (name==x.y.z)"
        for entry in requires
        if not isinstance(entry, str) or _PINNED.fullmatch(entry) is None
    ]


def check_project(source: pypi.Source, root: Path, fetch: pypi.Fetch, build: Build) -> str | None:
    """The problem of one project, or None when what it builds is what PyPI holds, or PyPI holds nothing of that
    version. A project whose build inputs are open or whose build is not the project at its version is a problem of
    its own, which PyPI was never asked about. Raises RuntimeError when the build fails or PyPI can't be asked."""
    head = f"{source.project} {source.version}"
    if open_inputs := _unpinned_requires(root / source.folder):
        return f"{head}: {'; '.join(open_inputs)}; pin the backend in {source.folder / 'pyproject.toml'}"
    with tempfile.TemporaryDirectory(prefix="release-gate-") as scratch:
        dist = Path(scratch)
        build((root / source.folder).resolve(), dist)  # absolute: the builder runs with its own cwd
        if bad_build := _built_problems(dist, source):
            return f"{head}: the build is not the project at its version: {'; '.join(bad_build)}"
        conflicts = pypi.plan(dist, fetch).problems
    if not conflicts:
        return None
    return f"{head}: {'; '.join(conflicts)}. PyPI holds that version: {_bump(source)}"


def check(root: Path, fetch: pypi.Fetch, build: Build) -> tuple[int, list[str]]:
    """The number of projects checked, and a problem for each whose built files differ from the ones PyPI holds for
    its version. Only a project of kind OWN is checked: a workspace member takes the release's version, which is new,
    and a build-only project is never released."""
    sources = [source for source in pypi.inventory(root) if source.kind == pypi.OWN]
    found = (check_project(source, root, fetch, build) for source in sources)
    return len(sources), [problem for problem in found if problem is not None]
