# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Where gmsh and ccx are, and whether they report a version the provider accepts (design-v8.7 §6 Install, OA-19;
bead bhn-u9dh5).

For each tool the lookup tries, in this order:

1. the FreeCAD installs that ``benchhand setup`` manages, newest version first. An install is taken only when its
   ``install.json`` is a regular file within ``MAX_RECORD_BYTES`` that the generated ``env/freecad-install`` schema
   accepts, its ``freecadcmd`` is an executable file inside it, and its version, platform, archive kind, URL and
   sha256 are those of one of ``catalogue.BUNDLES`` for this machine's platform: FreeCAD 1.1.4, which ships gmsh
   4.15.0 and CalculiX 2.23 in the folder of its ``freecadcmd``. The installed tree isn't hashed again. A folder
   whose record is anything else is skipped, and why is kept (``Located.skipped``), so ``PATH`` is tried next and
   the probe names the reason. The record is opened without waiting, so a FIFO in its place can't hang the lookup.
   The tools load their libraries through their own RPATH, and nothing is added to the library path
   (``runs.tool_environment``). ``BENCHHAND_FREECAD_ROOT`` replaces the folder of the installs
   (``catalogue.freecad_root``). A candidate whose resolved path leaves its install is not taken;
2. the first ``<tool>`` on an absolute entry of ``PATH``. An empty or relative entry would name another folder for
   the lookup, which runs in the request's ``outDir``, than for the process that hashes the file, so it is skipped.

Nothing is downloaded here, and benchhand never fetches gmsh or CalculiX on their own: upstream's own Linux programs
need system libraries that a stock host can lack, and FreeCAD's bundle carries its own. The bundled tools have been run
on Linux aarch64 only, and not yet on Linux x86-64 or macOS arm64 (``catalogue.BUNDLE_VERIFIED``).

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
import platform
import re
import shutil
import stat
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

import platformdirs
from benchhand_contracts import violations
from benchhand_contracts.models.env.freecad_install_schema import FreecadInstall
from benchhand_contracts.schema_ids import contract_id
from pydantic import ValidationError

from benchhand_solver_calculix import catalogue
from benchhand_solver_calculix.catalogue import BUNDLES, INSTALL_RECORD, TOOLS, Tool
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
    "Skipped",
    "locate",
    "freecad_root",
]

MISSING_CODE = "fea.solver_missing"
UNVERIFIED_CODE = "fea.solver_unverified"
MAX_RECORD_BYTES = 1 << 16
"""The most of an ``install.json`` that is read: a record of a few lines."""
INSTALL_SCHEMA_ID = contract_id("env/freecad-install.schema.json")
_READ = os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC
"""How a record is opened: a FIFO put in its place opens at once, with no writer, instead of waiting for one."""
MAX_EXECUTABLE_BYTES = 1 << 30
"""The largest executable that is hashed: a tool's file is tens of megabytes, and a file past this is not one."""
_CHUNK = 1 << 20


class Place(StrEnum):
    freecad = "freecad"
    path = "path"


@dataclass(frozen=True)
class Found:
    """A tool whose file reports an accepted version. ``version`` is what the tool printed about itself, and
    ``sha256`` is that of the file at ``executable``, an absolute path, the one that was run."""

    tool: Tool
    executable: Path
    version: str
    sha256: str
    place: Place

    def environment(self, environ: Mapping[str, str]) -> dict[str, str]:
        """The environment this tool runs in: what ``runs.tool_environment`` gives, with nothing added."""
        return tool_environment(environ)


@dataclass(frozen=True)
class NotFound:
    """A tool with no usable candidate. ``code`` is ``fea.solver_missing``, or ``fea.timeout`` when the candidate
    ran past its bound."""

    tool: Tool
    reason: str
    code: str = MISSING_CODE


type Result = Found | NotFound


@dataclass(frozen=True)
class Skipped:
    """A folder of the managed installs whose tools aren't taken, and why: its record is missing a field, breaks its
    contract or names a FreeCAD that isn't one of ``catalogue.BUNDLES`` for this machine."""

    folder: Path
    reason: str


@dataclass(frozen=True)
class Located:
    """What the lookup found for each tool, in the catalogue's order, and the install folders it skipped."""

    results: tuple[Result, ...]
    skipped: tuple[Skipped, ...] = ()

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
        reason = "; ".join(
            f"{code}: " + "; ".join(item.reason for item in self.missing if item.code == code)
            for code in codes
        )
        return reason + self.skip_note()

    def skip_note(self) -> str:
        """The install folders skipped and why, as a sentence to follow a reason, or nothing with none skipped."""
        if not self.skipped:
            return ""
        return (
            " ("
            + "; ".join(f"skipped the FreeCAD install {item.folder}: {item.reason}" for item in self.skipped)
            + ")"
        )

    def unverified(self) -> str:
        """Why a lookup with every tool there is still ``unknown``: the versions are self-reported, and nothing has
        asked either tool to mesh or solve."""
        versions = " and ".join(f"{found.tool.title} {found.version}" for found in self.found)
        return (
            f"{UNVERIFIED_CODE}: {versions} report their versions, which a program can print whatever it is; "
            "no check has asked either to mesh or solve, so whether the solver works is unknown"
            + self.skip_note()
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
    here = catalogue.host_platform(sys.platform, platform.machine())
    installs, skipped = _installs(freecad_root(environ), here)
    run = _Reader(environ, cwd, bounds, check)
    return Located(tuple(_find(tool, installs, environ, run) for tool in TOOLS), skipped)


@dataclass(frozen=True)
class _Reader:
    """Reads the version a program reports, under the bounds of a version read."""

    environ: Mapping[str, str]
    cwd: Path
    bounds: RunBounds
    check: Callable[[], None]

    def version(self, tool: Tool, executable: Path) -> str | None:
        """The whole version ``executable`` reports, or None when it reports none this tool prints, or exits with a
        code outside the tool's ``version_exit_codes``. A run that
        passes its time bound raises ``ToolTimeout``; so does what the caller's ``check`` raises."""
        try:
            finished = run_tool(
                [str(executable), *tool.version_args],
                cwd=self.cwd,
                environ=tool_environment(self.environ),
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
    """One managed FreeCAD install: its folder, its version and the ``bin`` folder that holds its ``freecadcmd``."""

    folder: Path
    version: str
    bin: Path


@dataclass(frozen=True)
class _Candidate:
    executable: Path
    place: Place


def _version_key(text: str) -> tuple[int, ...]:
    return tuple(int(part) for part in re.findall(r"\d+", text))


def _installs(root: Path, here: str | None) -> tuple[list[_Install], tuple[Skipped, ...]]:
    """The managed installs under ``root`` that are pinned bundles for the platform ``here``, newest version first
    and then by folder name, and each folder skipped, with why. A folder with no record at all is not an install,
    and is not named."""
    try:
        folders = sorted(entry for entry in root.iterdir() if entry.is_dir())
    except OSError:
        return [], ()
    found: list[_Install] = []
    skipped: list[Skipped] = []
    for folder in folders:
        outcome = _install(folder, here)
        if isinstance(outcome, _Install):
            found.append(outcome)
        elif outcome is not None:
            skipped.append(Skipped(folder, outcome))
    return sorted(found, key=lambda install: _version_key(install.version), reverse=True), tuple(skipped)


def _install(folder: Path, here: str | None) -> _Install | str | None:
    """The install in ``folder``, the reason it isn't one the tools are taken from, or None with no record."""
    record = _record(folder / INSTALL_RECORD)
    if record is None or isinstance(record, str):
        return record
    if (problem := _unpinned(record, here)) is not None:
        return problem
    command = folder / record.freecadcmd
    if not _inside(command, folder) or not os.access(command, os.X_OK):
        return f"its freecadcmd {record.freecadcmd} isn't an executable file inside it"
    return _Install(folder, record.version, command.parent)


def _record(path: Path) -> FreecadInstall | str | None:
    """The record at ``path`` as the ``env/freecad-install`` contract reads it, why it can't be read so, or None
    when there is none."""
    try:
        text = _read_regular(path, MAX_RECORD_BYTES)
    except FileNotFoundError:
        return None
    except OSError as problem:
        return f"its {INSTALL_RECORD} can't be read ({problem.strerror or type(problem).__name__})"
    except ValueError as problem:
        return f"its {INSTALL_RECORD} {problem}"
    try:
        data = json.loads(text)
    except (ValueError, RecursionError):
        return f"its {INSTALL_RECORD} isn't JSON"
    if found := violations(INSTALL_SCHEMA_ID, data):
        return f"its {INSTALL_RECORD} breaks the env/freecad-install contract at {found[0].pointer or '/'}"
    try:
        return FreecadInstall.model_validate(data)
    except ValidationError:
        return f"its {INSTALL_RECORD} breaks the env/freecad-install contract"


def _read_regular(path: Path, cap: int) -> bytes:
    """The bytes of the regular file ``path``, at most ``cap`` of them. Anything else, such as a FIFO, raises
    ``ValueError`` before it is opened, and is checked again once it is open; it is opened without waiting, so a
    FIFO swapped in between can't hang the read. A file past ``cap`` raises ``ValueError``."""
    if not stat.S_ISREG(os.stat(path).st_mode):
        raise ValueError("isn't a regular file")
    descriptor = os.open(path, _READ)
    with os.fdopen(descriptor, "rb") as handle:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("isn't a regular file")
        if info.st_size > cap:
            raise ValueError(f"is larger than {cap} bytes")
        text = handle.read(cap + 1)
    if len(text) > cap:
        raise ValueError(f"is larger than {cap} bytes")
    return text


def _unpinned(record: FreecadInstall, here: str | None) -> str | None:
    """Why ``record`` names no pinned bundle for the platform ``here``, or None when it names one."""
    named = catalogue.Bundle(
        record.version, record.platform.value, record.kind.value, record.url, record.sha256
    )
    if named.platform != here:
        return (
            f"it is FreeCAD for {named.platform}, and this machine is {here or 'not one FreeCAD ships for'}"
        )
    if named in BUNDLES:
        return None
    pinned = sorted({bundle.version for bundle in BUNDLES if bundle.platform == here}, key=_version_key)
    if named.version not in pinned:
        return f"it is FreeCAD {named.version}, and the tools are taken only from FreeCAD {', '.join(pinned)}"
    return f"its archive kind, URL or sha256 isn't the one pinned for FreeCAD {named.version} on {here}"


def _candidates(tool: Tool, installs: list[_Install], environ: Mapping[str, str]) -> list[_Candidate]:
    bundled = [
        _Candidate(install.bin / tool.executable, Place.freecad)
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
    versions = " or ".join(sorted(tool.versions, key=_version_key))
    return NotFound(
        tool,
        f"no {tool.title} ({tool.executable}) in a FreeCAD install or on PATH: put {tool.executable} {versions} on "
        "PATH, or install FreeCAD 1.1.4 (about 1 GB), which carries it; its bundled tools have run on Linux aarch64 "
        "only, and not yet on Linux x86-64 or macOS arm64",
    )


def _read(tool: Tool, candidate: _Candidate, reader: _Reader) -> Result:
    """``candidate`` as ``Found`` when it reports an accepted version and its bytes hash the same before and after
    it is run, so the digest is that of the file that ran; a ``NotFound`` that says why not otherwise."""
    executable, place = candidate.executable, candidate.place
    before = _sha256(executable)
    if before is None:
        return NotFound(tool, _unreadable(tool, place))
    try:
        version = reader.version(tool, executable)
    except ToolTimeout:
        return NotFound(tool, _timeout(tool, place, reader.bounds), TIMEOUT_CODE)
    if version not in tool.versions:
        return NotFound(tool, _refusal(tool, place, version))
    after = _sha256(executable)
    if after is None:
        return NotFound(tool, _unreadable(tool, place))
    if after != before:
        return NotFound(tool, _changed(tool, place))
    return Found(tool, executable, version, after, place)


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
