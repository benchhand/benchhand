# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The FreeCAD lookup (spec 015, FR-005 to FR-009, FR-011, FR-042, FR-044, FR-054, FR-057, FR-067; research R3;
data-model.md, Lookup).

``lookup()`` finds the FreeCAD benchhand runs under and answers with one of three outcomes (FR-008):

* ``Selected``: the executable, the place that found it, its version and its status, ``supported``, ``deprecated``
  or, only under ``--allow-unsupported``, ``unlisted``;
* ``Refused``: the first FreeCAD found, with its version and status and a fix naming the supported versions and the
  managed download. A FreeCAD that is present but unsupported is never reported absent;
* ``Absent``: no FreeCAD anywhere, with the fix ``benchhand setup``.

A set ``FREECADCMD`` is the only candidate and never falls back (FR-006). Otherwise the places are tried in order:
the managed installs (newest first), PATH (``freecadcmd``, ``FreeCADCmd``), the macOS app bundle and the AppImage
location. The first supported or deprecated candidate is selected (FR-005); with none, the first ``unlisted`` one
under ``--allow-unsupported``, else the first one found is refused (FR-042). A ``removed`` version is never usable
(FR-009), and a ``candidate`` entry counts as unlisted (FR-054).

A candidate's version is read by running it once with ``--version``: stdin from ``/dev/null``, the allowlisted
provider environment without the server's ``PYTHON*`` and FreeCAD variables, under ``freecad.version_read_timeout_s``
(FR-067, research R3). It starts no provider and opens no socket. A read that fails, times out or prints no version
leaves the version unknown, which counts as unlisted. No ownership, ancestry or writable-folder check runs (FR-012
removed, ADR-0026). The lookup only looks: it installs nothing and imports no FreeCAD (FR-034).
"""

from __future__ import annotations

import os
import re
import tempfile
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Literal

from benchhand_contracts import Finding
from benchhand_contracts.models.env.freecad_install_schema import FreecadInstall
from benchhand_contracts.models.env.freecad_probe_schema import FreecadListedStatus, FreecadLookupSource
from benchhand_contracts.models.env.freecad_versions_schema import FreecadVersionStatus
from pydantic import ValidationError

from benchhand_core.env.probe import ProbeLimits, ProbeOutcome, resolve_program, run_probe
from benchhand_core.freecad import findings
from benchhand_core.freecad.host import Host
from benchhand_core.freecad.limits import LIMITS
from benchhand_core.freecad.versions import VersionList, shipped, version_key
from benchhand_core.providers.process import provider_environment

FREECADCMD_VARIABLE = "FREECADCMD"
INSTALL_RECORD = "install.json"
PATH_NAMES = ("freecadcmd", "FreeCADCmd")
MACOS_APP_COMMAND = Path("FreeCAD.app/Contents/Resources/bin/freecadcmd")
APPIMAGE_LINK = Path(".local/bin/freecadcmd")
"""The link the manual AppImage install makes, under the home folder."""
VERSION_READ_MAX_BYTES = 65_536
"""The most output a version read keeps: a FreeCAD prints a line."""

Status = Literal["supported", "deprecated", "unlisted", "removed"]
_ACCEPTED: tuple[Status, ...] = ("supported", "deprecated")
_VERSION = re.compile(r"(?<![\d.])\d+\.\d+\.\d+(?!\.?\d)")


@dataclass(frozen=True)
class Candidate:
    """An executable, the place that found it, and its version when it was read."""

    executable: Path
    source: FreecadLookupSource
    version: str | None = None


@dataclass(frozen=True)
class Selected:
    """The FreeCAD to run under (FR-057): its executable, the place that found it, its version (None for an
    unreadable one under ``--allow-unsupported``) and its status. ``findings`` hold the deprecation warning or the
    ``--allow-unsupported`` warning."""

    executable: Path
    source: FreecadLookupSource
    version: str | None
    status: FreecadListedStatus
    findings: tuple[Finding, ...] = ()


@dataclass(frozen=True)
class Refused:
    """A FreeCAD that is present and not usable: the candidate with its version, its status (None for an
    ``FREECADCMD`` that can't run), the findings and the fix."""

    candidate: Candidate
    status: Status | None
    findings: tuple[Finding, ...]
    fix: str


@dataclass(frozen=True)
class Absent:
    """No FreeCAD at any place: the findings and the fix, ``benchhand setup``."""

    findings: tuple[Finding, ...]
    fix: str


LookupResult = Selected | Refused | Absent


def lookup(
    host: Host,
    *,
    versions: VersionList | None = None,
    allow_unsupported: bool = False,
    version_read_timeout_s: float | None = None,
) -> LookupResult:
    """Find the FreeCAD to use on ``host``. ``versions`` is the shipped list unless a test gives one;
    ``version_read_timeout_s`` is the resolved ``freecad.version_read_timeout_s``, its default when None."""
    listed = shipped() if versions is None else versions
    if listed.versions is None:
        # A broken list judges nothing, so nothing is selected; its finding says what to do.
        return Absent(listed.findings, "reinstall benchhand; if the shipped list is refused again, report it")
    timeout = LIMITS[0].default if version_read_timeout_s is None else version_read_timeout_s
    judge = _Judge(host, listed, timeout)
    override = host.environ.get(FREECADCMD_VARIABLE)
    if override:
        return _explicit(judge, Path(override), allow_unsupported)
    return _choose(judge, _places(host), allow_unsupported)


@dataclass(frozen=True)
class _Judged:
    candidate: Candidate
    status: Status
    why: str
    """What is wrong with a candidate that isn't supported or deprecated, to follow ``FreeCAD <version> at <path>``."""


class _Judge:
    """Reads a candidate's version and sets it against the list."""

    def __init__(self, host: Host, listed: VersionList, timeout: float) -> None:
        self.host = host
        self.listed = listed
        self.timeout = timeout

    def __call__(self, candidate: Candidate) -> _Judged:
        version = read_version(candidate.executable, self.host.environ, self.timeout)
        read = replace(candidate, version=version)
        if version is None:
            return _Judged(read, "unlisted", "gave no version")
        entry = self.listed.find(version)
        if entry is None:
            return _Judged(read, "unlisted", "is not on the supported list")
        if entry.status is FreecadVersionStatus.candidate:
            return _Judged(read, "unlisted", "is a candidate under qualification, not yet supported")
        if entry.status is FreecadVersionStatus.removed:
            return _Judged(read, "removed", "was removed from the supported list")
        return _Judged(read, entry.status.value, "")

    def supported(self) -> list[str]:
        """The versions the list marks ``supported``, newest first, for the fix text."""
        if self.listed.versions is None:
            return []
        found = [
            e.version for e in self.listed.versions.versions if e.status is FreecadVersionStatus.supported
        ]
        return sorted(found, key=version_key, reverse=True)


def _explicit(judge: _Judge, path: Path, allow_unsupported: bool) -> LookupResult:
    """``FREECADCMD`` is the only candidate: a file that can't run is refused by name, never replaced."""
    candidate = Candidate(path, FreecadLookupSource.environment)
    if not _runnable(path):
        fix = findings.refusal_fix(judge.supported())
        reason = "does not exist" if not path.exists() else "is not an executable file"
        found = findings.unusable_override(str(path), reason, fix)
        return Refused(candidate, None, (found,), fix)
    return _choose(judge, iter([candidate]), allow_unsupported)


def _choose(judge: _Judge, candidates: Iterator[Candidate], allow_unsupported: bool) -> LookupResult:
    """The first supported or deprecated candidate, else the first ``unlisted`` one under ``--allow-unsupported``,
    else a refusal of the first one found, else absence. Candidates are read one by one, so a FreeCAD found early
    spares the reads after it."""
    judged: list[_Judged] = []
    for candidate in candidates:
        one = judge(candidate)
        if one.status in _ACCEPTED:
            return _selected(one, judge)
        judged.append(one)
    if not judged:
        return Absent((findings.absent(),), findings.SETUP_FIX)
    if allow_unsupported and (usable := next((j for j in judged if j.status == "unlisted"), None)):
        return _selected(usable, judge)
    return _refused(judged[0], judge)


def _selected(judged: _Judged, judge: _Judge) -> Selected:
    candidate = judged.candidate
    where = str(candidate.executable)
    status = FreecadListedStatus(judged.status)
    if status is FreecadListedStatus.deprecated and candidate.version is not None:
        notes = (findings.deprecated(where, candidate.version, judge.supported()),)
    elif status is FreecadListedStatus.unlisted:
        fix = findings.refusal_fix(judge.supported())
        notes = (findings.unlisted_allowed(where, candidate.version, judged.why, fix),)
    else:
        notes = ()
    return Selected(candidate.executable, candidate.source, candidate.version, status, notes)


def _refused(judged: _Judged, judge: _Judge) -> Refused:
    fix = findings.refusal_fix(judge.supported())
    candidate = judged.candidate
    found = findings.not_accepted(str(candidate.executable), candidate.version, judged.why, fix)
    return Refused(candidate, judged.status, (found,), fix)


def read_version(executable: Path, environ: Mapping[str, str], timeout_s: float) -> str | None:
    """The first three-part version ``executable --version`` prints, or None when it can't be started, doesn't
    end within ``timeout_s``, exits non-zero or prints none (research R3). The child's group is killed on any
    exit from the read."""
    limits = ProbeLimits(timeout_s=timeout_s, max_output_bytes=VERSION_READ_MAX_BYTES)
    try:
        result = run_probe(
            [str(executable), "--version"],
            limits,
            version_read_environment(environ),
            cwd=tempfile.gettempdir(),
        )
    except OSError:
        return None
    if result.outcome is not ProbeOutcome.done or result.returncode != 0:
        return None
    found = _VERSION.search(result.output.decode("utf-8", errors="replace"))
    return found.group(0) if found else None


def version_read_environment(environ: Mapping[str, str]) -> dict[str, str]:
    """The environment of a version read (FR-067): the allowlisted provider environment of ``environ`` without
    any ``PYTHON*`` or FreeCAD variable, and nothing added."""
    allowed = provider_environment({}, inherited=environ)
    return {name: value for name, value in allowed.items() if not name.startswith(("PYTHON", "FREECAD"))}


def _runnable(path: Path) -> bool:
    return path.is_file() and os.access(path, os.X_OK)


def _places(host: Host) -> Iterator[Candidate]:
    """Every candidate in the order of FR-005, lazily."""
    for source, find in (
        (FreecadLookupSource.managed, _managed),
        (FreecadLookupSource.path, _on_path),
        (FreecadLookupSource.macos_app, _macos_app),
        (FreecadLookupSource.appimage, _appimage),
    ):
        seen: set[Path] = set()
        for path in find(host):
            if path not in seen:
                seen.add(path)
                yield Candidate(path, source)


def _managed(host: Host) -> Iterator[Path]:
    """The executable of each install under the managed root that has a valid record, newest version first. A
    folder without a valid record is not an install (data-model.md, Managed install)."""
    installs: list[tuple[FreecadInstall, Path]] = []
    try:
        folders = [entry for entry in host.managed_root.iterdir() if entry.is_dir()]
    except OSError:
        return
    for folder in folders:
        if (record := _record(folder)) is not None:
            installs.append((record, folder))
    for record, folder in sorted(installs, key=lambda pair: version_key(pair[0].version), reverse=True):
        command = folder / record.freecadcmd
        if _runnable(command):
            yield command


def _record(folder: Path) -> FreecadInstall | None:
    try:
        return FreecadInstall.model_validate_json((folder / INSTALL_RECORD).read_bytes())
    except (OSError, ValidationError):
        return None


def _on_path(host: Host) -> Iterator[Path]:
    for name in PATH_NAMES:
        if (found := resolve_program(name, host.environ)) is not None:
            yield Path(found)


def _macos_app(host: Host) -> Iterator[Path]:
    if host.system != "macos":
        return
    for folder in host.applications:
        if _runnable(folder / MACOS_APP_COMMAND):
            yield folder / MACOS_APP_COMMAND


def _appimage(host: Host) -> Iterator[Path]:
    if _runnable(host.home / APPIMAGE_LINK):
        yield host.home / APPIMAGE_LINK
