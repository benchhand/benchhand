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
"""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from collections.abc import Callable
from pathlib import Path

from . import pypi

BUILD_TIMEOUT_S = 600
"""A provider builds in seconds; a hung build is stopped rather than waited for."""

Build = Callable[[Path, Path], None]
"""Builds the sdist and wheel of the project in the first folder into the second."""

_NUMERIC = re.compile(r"\d+(?:\.\d+)*")


def build_project(folder: Path, out: Path) -> None:
    """``uv build <folder> --out-dir <out>``, as the tag builds run it. Raises RuntimeError when it fails."""
    uv = shutil.which("uv")
    if uv is None:
        raise RuntimeError("uv is not on PATH, so the providers can't be built")
    command = [uv, "build", str(folder), "--out-dir", str(out)]
    try:
        done = subprocess.run(  # noqa: S603 - a fixed argv
            command, capture_output=True, text=True, timeout=BUILD_TIMEOUT_S, check=False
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
    """What is wrong with the files a build of `source` made, before PyPI is asked: one sdist, one wheel, each of
    the project at its version."""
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
    if kinds.count("sdist") != 1 or kinds.count("wheel") != 1:
        problems.append(f"expected one sdist and one wheel, built {sorted(kinds)}")
    return problems


def check_project(source: pypi.Source, root: Path, fetch: pypi.Fetch, build: Build) -> str | None:
    """The problem of one project, or None when what it builds is what PyPI holds, or PyPI holds nothing of that
    version. Raises RuntimeError when the build fails or PyPI can't be asked."""
    with tempfile.TemporaryDirectory(prefix="release-gate-") as scratch:
        dist = Path(scratch)
        build(root / source.folder, dist)
        problems = _built_problems(dist, source)
        if not problems:
            problems = pypi.plan(dist, fetch).problems
    if not problems:
        return None
    return (
        f"{source.project} {source.version}: {'; '.join(problems)}. PyPI holds that version: {_bump(source)}"
    )


def check(root: Path, fetch: pypi.Fetch, build: Build) -> tuple[int, list[str]]:
    """The number of projects checked, and a problem for each whose built files differ from the ones PyPI holds for
    its version. Only a project of kind OWN is checked: a workspace member takes the release's version, which is new,
    and a build-only project is never released."""
    sources = [source for source in pypi.inventory(root) if source.kind == pypi.OWN]
    found = (check_project(source, root, fetch, build) for source in sources)
    return len(sources), [problem for problem in found if problem is not None]
