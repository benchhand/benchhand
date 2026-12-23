# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Where gmsh and ccx are, and whether they report a version the provider accepts (design-v8.7 §6 Install, OA-19;
bead bhn-u9dh5).

For each tool the lookup tries, in this order:

1. the FreeCAD installs that ``benchhand setup`` manages, newest version first. Each install's ``install.json`` names
   its ``freecadcmd``, and the pinned FreeCAD ships ``gmsh`` and ``ccx`` in the same ``bin`` folder, with their
   libraries in the ``lib`` folder beside it (gmsh 4.15.0 and CalculiX 2.23 in FreeCAD 1.1.4). The tool runs with that
   ``lib`` folder first in ``LD_LIBRARY_PATH``. ``BENCHHAND_FREECAD_ROOT`` replaces the folder of the installs
   (``catalogue.freecad_root``). A candidate whose resolved path leaves its install is not taken;
2. the first ``<tool>`` on an absolute entry of ``PATH``. An empty or relative entry would name another folder for
   the lookup, which runs in the request's ``outDir``, than for the process that hashes the file, so it is skipped.

Nothing is downloaded here, and benchhand never fetches gmsh or CalculiX on their own: upstream's own Linux programs
need system libraries that a stock host lacks, and FreeCAD's bundle does not.

A candidate is taken only when the tool itself reports an accepted version in full, whatever its folder is named.
That version is the tool's own word: nothing here has asked the tool to mesh or solve, so ``Found`` says the version
is self-reported, and the provider reports readiness as unknown (``provider``). The first candidate that reports an
accepted version is ``Found``, with the sha256 of the very file that was run: its bytes are hashed before and after
the version read, and a candidate whose bytes changed between the two is refused, so no environment key is ever
given for a file other than the one that ran. When none does, the tool is ``NotFound`` with the reason of the
first candidate that was refused, or that nothing was there. A candidate that can't be read, or is larger than
``MAX_EXECUTABLE_BYTES``, is refused before it is run. A run that passes its time bound is its own outcome,
``fea.timeout``. Nothing is written here.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path, PurePosixPath

import platformdirs

from benchhand_solver_calculix import catalogue
from benchhand_solver_calculix.catalogue import INSTALL_RECORD, TOOLS, Tool
from benchhand_solver_calculix.runs import (
    TIMEOUT_CODE,
    VERSION_BOUNDS,
    RunBounds,
    ToolRunFailed,
    ToolTimeout,
    run_tool,
    tool_environment,
)

__all__ = [
    "MAX_EXECUTABLE_BYTES",
    "MISSING_CODE",
    "UNVERIFIED_CODE",
    "Found",
    "Located",
    "NotFound",
    "Place",
    "locate",
    "freecad_root",
]

MISSING_CODE = "fea.solver_missing"
UNVERIFIED_CODE = "fea.solver_unverified"
MAX_RECORD_BYTES = 1 << 16
"""The most of an ``install.json`` that is read: a record of a few lines."""
MAX_EXECUTABLE_BYTES = 1 << 30
"""The largest executable that is hashed: a tool's file is tens of megabytes, and a file past this is not one."""
_CHUNK = 1 << 20


class Place(StrEnum):
    freecad = "freecad"
    path = "path"


@dataclass(frozen=True)
class Found:
    """A tool whose file reports an accepted version. ``version`` is what the tool printed about itself, and
    ``sha256`` is that of the file at ``executable``, an absolute path, the one that was run. ``libraries`` is the
    ``lib`` folder of the FreeCAD install it came from, None for a tool on ``PATH``."""

    tool: Tool
    executable: Path
    version: str
    sha256: str
    place: Place
    libraries: Path | None = None

    def environment(self, environ: Mapping[str, str]) -> dict[str, str]:
        """The environment this tool runs in: what ``runs.tool_environment`` gives, with its own libraries first."""
        return tool_environment(environ, self.libraries)


@dataclass(frozen=True)
class NotFound:
    """A tool with no usable candidate. ``code`` is ``fea.solver_missing``, or ``fea.timeout`` when the candidate
    ran past its bound."""

    tool: Tool
    reason: str
    code: str = MISSING_CODE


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
        """Whether every tool is there and reports a version the provider accepts. That is the tools' own word, not
        a check that they work: see ``unverified``."""
        return not self.missing

    def reason(self) -> str:
        """Why the analysis can't start, when it can't, as the reason of an ``unknown`` result: the reasons of each
        code together, in the order the codes first appear."""
        codes = list(dict.fromkeys(item.code for item in self.missing))
        return "; ".join(
            f"{code}: " + "; ".join(item.reason for item in self.missing if item.code == code)
            for code in codes
        )

    def unverified(self) -> str:
        """Why a lookup with every tool there is still ``unknown``: the versions are self-reported, and nothing has
        asked either tool to mesh or solve."""
        versions = " and ".join(f"{found.tool.title} {found.version}" for found in self.found)
        return (
            f"{UNVERIFIED_CODE}: {versions} report their versions, which a program can print whatever it is; "
            "no check has asked either to mesh or solve, so whether the solver works is unknown"
        )


def freecad_root(environ: Mapping[str, str]) -> Path:
    """The folder whose subfolders ``<version>`` are the managed FreeCAD installs."""
    return catalogue.freecad_root(environ, platformdirs.user_data_path("benchhand"))


def locate(
    environ: Mapping[str, str],
    cwd: Path,
    *,
    bounds: RunBounds = VERSION_BOUNDS,
    check: Callable[[], None] = lambda: None,
) -> Located:
    """Find each tool, running each candidate in ``cwd`` to read its version."""
    installs = _installs(freecad_root(environ))
    run = _Reader(environ, cwd, bounds, check)
    return Located(tuple(_find(tool, installs, environ, run) for tool in TOOLS))


@dataclass(frozen=True)
class _Reader:
    """Reads the version a program reports, under the bounds of a version read."""

    environ: Mapping[str, str]
    cwd: Path
    bounds: RunBounds
    check: Callable[[], None]

    def version(self, tool: Tool, executable: Path, libraries: Path | None) -> str | None:
        """The whole version ``executable`` reports, or None when it reports none this tool prints, or exits with a
        code outside the tool's ``version_exit_codes``. A run that
        passes its time bound raises ``ToolTimeout``; so does what the caller's ``check`` raises."""
        try:
            finished = run_tool(
                [str(executable), *tool.version_args],
                cwd=self.cwd,
                environ=tool_environment(self.environ, libraries),
                bounds=self.bounds,
                check=self.check,
            )
        except ToolTimeout:
            raise
        except ToolRunFailed:
            return None
        found = tool.version_pattern.search(finished.output.decode("utf-8", "replace"))
        return found.group(1) if finished.returncode in tool.version_exit_codes and found else None


def _absolute_path(environ: Mapping[str, str]) -> str:
    """The absolute entries of ``PATH``: an empty or relative entry names another folder in each working folder."""
    entries = environ.get("PATH", "").split(os.pathsep)
    return os.pathsep.join(entry for entry in entries if os.path.isabs(entry))


@dataclass(frozen=True)
class _Install:
    """One managed FreeCAD install: its folder and the ``bin`` folder that holds its ``freecadcmd``."""

    folder: Path
    bin: Path


@dataclass(frozen=True)
class _Candidate:
    executable: Path
    place: Place
    libraries: Path | None = None


def _version_key(text: str) -> tuple[int, ...]:
    return tuple(int(part) for part in re.findall(r"\d+", text))


def _installs(root: Path) -> list[_Install]:
    """The managed installs under ``root`` with a readable record, newest version first and then by folder name. A
    folder without a record naming a ``freecadcmd`` inside it is not an install."""
    try:
        folders = sorted(entry for entry in root.iterdir() if entry.is_dir())
    except OSError:
        return []
    found = [pair for folder in folders if (pair := _record(folder)) is not None]
    return [install for _, install in sorted(found, key=lambda pair: _version_key(pair[0]), reverse=True)]


def _record(folder: Path) -> tuple[str, _Install] | None:
    """``(version, install)`` from the ``install.json`` of ``folder``, or None when it can't be read in its cap, isn't
    JSON, lacks a ``version`` or a relative ``freecadcmd`` without ``..``, or names a command outside the folder."""
    try:
        with (folder / INSTALL_RECORD).open("rb") as handle:
            text = handle.read(MAX_RECORD_BYTES + 1)
        record = json.loads(text) if len(text) <= MAX_RECORD_BYTES else None
    except (OSError, ValueError):
        return None
    if not isinstance(record, dict):
        return None
    version, command = record.get("version"), record.get("freecadcmd")
    if not isinstance(version, str) or not isinstance(command, str):
        return None
    relative = PurePosixPath(command)
    if relative.is_absolute() or ".." in relative.parts or not relative.name:
        return None
    return version, _Install(folder, (folder / relative).parent)


def _candidates(tool: Tool, installs: list[_Install], environ: Mapping[str, str]) -> list[_Candidate]:
    bundled = [
        _Candidate(install.bin / tool.executable, Place.freecad, install.bin.parent / "lib")
        for install in installs
        if _inside(install.bin / tool.executable, install.folder)
    ]
    on_path = shutil.which(tool.executable, path=_absolute_path(environ))
    return [*bundled, *([_Candidate(Path(on_path), Place.path)] if on_path else [])]


def _inside(path: Path, root: Path) -> bool:
    """Whether ``path`` is a file whose resolved path stays inside ``root``: a link out of a FreeCAD install is not
    one of its tools."""
    return path.is_file() and path.resolve().is_relative_to(root.resolve())


def _find(tool: Tool, installs: list[_Install], environ: Mapping[str, str], reader: _Reader) -> Result:
    refusals: list[NotFound] = []
    for candidate in _candidates(tool, installs, environ):
        found = _read(tool, candidate, reader)
        if isinstance(found, Found):
            return found
        refusals.append(found)
    if refusals:
        return refusals[0]
    return NotFound(
        tool,
        f"no {tool.title} ({tool.executable}) in a FreeCAD install or on PATH: FEA needs the FreeCAD that "
        f"benchhand setup installs (about 1 GB), which carries it, or {tool.executable} on PATH",
    )


def _read(tool: Tool, candidate: _Candidate, reader: _Reader) -> Result:
    """``candidate`` as ``Found`` when it reports an accepted version and its bytes hash the same before and after
    it is run, so the digest is that of the file that ran; a ``NotFound`` that says why not otherwise."""
    executable, place = candidate.executable, candidate.place
    before = _sha256(executable)
    if before is None:
        return NotFound(tool, _unreadable(tool, place))
    try:
        version = reader.version(tool, executable, candidate.libraries)
    except ToolTimeout:
        return NotFound(tool, _timeout(tool, place, reader.bounds), TIMEOUT_CODE)
    if version not in tool.versions:
        return NotFound(tool, _refusal(tool, place, version))
    after = _sha256(executable)
    if after is None:
        return NotFound(tool, _unreadable(tool, place))
    if after != before:
        return NotFound(tool, _changed(tool, place))
    return Found(tool, executable, version, after, place, candidate.libraries)


def _where(place: Place) -> str:
    return "in the FreeCAD install" if place is Place.freecad else "on PATH"


def _refusal(tool: Tool, place: Place, version: str | None) -> str:
    accepted = ", ".join(tool.versions)
    if version is None:
        return (
            f"the {tool.title} {_where(place)} reports no version the provider reads (it accepts {accepted})"
        )
    return f"the {tool.title} {_where(place)} is version {version}, and the provider accepts {accepted}"


def _timeout(tool: Tool, place: Place, bounds: RunBounds) -> str:
    return f"the {tool.title} {_where(place)} didn't print its version within {bounds.timeout_s:g} s"


def _unreadable(tool: Tool, place: Place) -> str:
    return (
        f"the {tool.title} {_where(place)} can't be read in full, or is larger than {MAX_EXECUTABLE_BYTES} bytes, "
        "so its bytes can't be keyed"
    )


def _changed(tool: Tool, place: Place) -> str:
    return (
        f"the bytes of the {tool.title} {_where(place)} changed while its version was read, so the file that ran "
        "isn't known and can't be keyed"
    )


def _sha256(path: Path) -> str | None:
    """The sha256 of the bytes of ``path``, or None when they can't be read or are over ``MAX_EXECUTABLE_BYTES``."""
    digest, total = hashlib.sha256(), 0
    try:
        with path.open("rb") as handle:
            while chunk := handle.read(_CHUNK):
                total += len(chunk)
                if total > MAX_EXECUTABLE_BYTES:
                    return None
                digest.update(chunk)
    except OSError:
        return None
    return digest.hexdigest()
