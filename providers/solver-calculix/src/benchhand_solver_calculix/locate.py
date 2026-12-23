# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Where gmsh and ccx are, and whether they are a version the provider accepts (design-v8.7 §6 Install, OA-19).

For each tool the lookup tries, in this order:

1. the managed folder, where ``benchhand setup`` published a download: ``<root>/<tool>-<version>/bin/<tool>`` for
   each accepted version, newest first. ``BENCHHAND_SOLVER_ROOT`` replaces the root, which is
   ``<user data folder of benchhand>/solvers`` otherwise;
2. the first ``<tool>`` on ``PATH``.

A candidate is taken only when the tool itself reports an accepted version, whatever its folder is named. The first
one that does is ``Found``, with the sha256 of its bytes. When none does, the tool is ``NotFound`` with the reason of
the first candidate that was refused, or that nothing was there. Nothing is downloaded or written here.
"""

from __future__ import annotations

import hashlib
import shutil
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

import platformdirs

from benchhand_solver_calculix.catalogue import TOOLS, Tool
from benchhand_solver_calculix.runs import (
    VERSION_BOUNDS,
    RunBounds,
    ToolRunFailed,
    run_tool,
    single_thread_environment,
)

ROOT_VARIABLE = "BENCHHAND_SOLVER_ROOT"
"""Replaces the managed folder itself, for a shared or read-only home."""
MISSING_CODE = "fea.solver_missing"
_CHUNK = 1 << 20


class Place(StrEnum):
    managed = "managed"
    path = "path"


@dataclass(frozen=True)
class Found:
    tool: Tool
    executable: Path
    version: str
    sha256: str
    place: Place


@dataclass(frozen=True)
class NotFound:
    tool: Tool
    reason: str


type Result = Found | NotFound


@dataclass(frozen=True)
class Located:
    """What the lookup found for each tool, in the catalogue's order."""

    results: tuple[Result, ...]

    @property
    def found(self) -> tuple[Found, ...]:
        return tuple(result for result in self.results if isinstance(result, Found))

    @property
    def missing(self) -> tuple[NotFound, ...]:
        return tuple(result for result in self.results if isinstance(result, NotFound))

    @property
    def ready(self) -> bool:
        """Whether every tool is there, in a version the provider accepts."""
        return not self.missing

    def reason(self) -> str:
        """Why the analysis can't start, when it can't, as the reason of an ``unknown`` result."""
        return f"{MISSING_CODE}: " + "; ".join(item.reason for item in self.missing)


def managed_root(environ: Mapping[str, str]) -> Path:
    """The folder whose subfolders ``<tool>-<version>`` are the managed downloads, absolute."""
    override = environ.get(ROOT_VARIABLE)
    return (Path(override) if override else platformdirs.user_data_path("benchhand") / "solvers").absolute()


def locate(
    environ: Mapping[str, str],
    cwd: Path,
    *,
    bounds: RunBounds = VERSION_BOUNDS,
    check: Callable[[], None] = lambda: None,
) -> Located:
    """Find each tool, running each candidate in ``cwd`` to read its version."""
    root = managed_root(environ)
    run = _Reader(environ, cwd, bounds, check)
    return Located(tuple(_find(tool, root, environ, run) for tool in TOOLS))


@dataclass(frozen=True)
class _Reader:
    """Reads the version a program reports, under the bounds of a version read."""

    environ: Mapping[str, str]
    cwd: Path
    bounds: RunBounds
    check: Callable[[], None]

    def version(self, tool: Tool, executable: Path) -> str | None:
        """The version ``executable`` reports, or None when it reports none this tool prints."""
        try:
            finished = run_tool(
                [str(executable), *tool.version_args],
                cwd=self.cwd,
                environ=single_thread_environment(self.environ),
                bounds=self.bounds,
                check=self.check,
            )
        except ToolRunFailed:
            return None
        found = tool.version_pattern.search(finished.output.decode("utf-8", "replace"))
        return found.group(1) if finished.returncode == 0 and found else None


def _candidates(tool: Tool, root: Path, environ: Mapping[str, str]) -> list[tuple[Path, Place]]:
    managed = [
        (root / f"{tool.name}-{version}" / "bin" / tool.executable, Place.managed)
        for version in tool.versions
    ]
    managed = [item for item in managed if item[0].is_file()]
    on_path = shutil.which(tool.executable, path=environ.get("PATH", ""))
    return [*managed, *([(Path(on_path), Place.path)] if on_path else [])]


def _find(tool: Tool, root: Path, environ: Mapping[str, str], reader: _Reader) -> Result:
    refusals: list[str] = []
    for executable, place in _candidates(tool, root, environ):
        version = reader.version(tool, executable)
        if version in tool.versions:
            return Found(tool, executable, version, _sha256(executable), place)
        refusals.append(_refusal(tool, place, version))
    if refusals:
        return NotFound(tool, refusals[0])
    return NotFound(tool, f"no {tool.title} ({tool.executable}) in the managed folder or on PATH")


def _refusal(tool: Tool, place: Place, version: str | None) -> str:
    where = "in the managed folder" if place is Place.managed else "on PATH"
    accepted = ", ".join(tool.versions)
    if version is None:
        return f"the {tool.title} {where} reports no version the provider reads (it accepts {accepted})"
    return f"the {tool.title} {where} is version {version}, and the provider accepts {accepted}"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()
