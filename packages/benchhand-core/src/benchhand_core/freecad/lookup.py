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

A set ``FREECADCMD`` is the only candidate and never falls back (FR-006). A bare name is looked up on PATH, once,
here; a path is made absolute in this process's working folder. Every candidate is absolute before it is checked,
read and returned, so the version read, which runs in the temp folder, runs the file the lookup checked. Otherwise
the places are tried in order: the managed installs (newest first), PATH (``freecadcmd``, ``FreeCADCmd``), the
macOS app bundle and the AppImage location. The first supported or deprecated candidate is selected (FR-005); with
none, the first ``unlisted`` one under ``--allow-unsupported``, else the first one found is refused (FR-042). A
``removed`` version is never usable (FR-009), and a ``candidate`` entry counts as unlisted (FR-054).

A candidate's version is read by running it once with ``--version``: stdin from ``/dev/null``, the allowlisted
provider environment without the server's ``PYTHON*`` and FreeCAD variables, under ``freecad.version_read_timeout_s``
(FR-067, research R3). It starts no provider and opens no socket. A read that fails, times out or prints no version
leaves the version unknown, which counts as unlisted. A read that passed its time limit or its output cap keeps that
reason on the candidate (``Candidate.limit``), so the doctor can report it apart from a FreeCAD that printed no
version; ``probe`` replaces the read's limits, as the doctor's fixed 5 seconds (spec 009, FR-066). A candidate that can't be started at all, such as a script
whose interpreter is missing, is refused and never selected, even under ``--allow-unsupported``.

A managed install is a folder under the managed root whose ``install.json`` is a regular file within the record
text cap that the published ``env/freecad-install`` schema accepts, so a FIFO can't hang the lookup and a ``..``
segment can't name a file outside the install. An executable that still resolves outside its install, through a
link, is skipped with a ``freecad.install_conflict`` warning. Installs are tried newest version first, then by
folder name. No ownership, ancestry or writable-folder check runs (FR-012 removed, ADR-0026). The lookup only
looks: it installs nothing and imports no FreeCAD (FR-034).
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path
from typing import Literal

from benchhand_contracts import Finding, violations
from benchhand_contracts.models.env.freecad_install_schema import FreecadInstall
from benchhand_contracts.models.env.freecad_probe_schema import FreecadListedStatus, FreecadLookupSource
from benchhand_contracts.models.env.freecad_versions_schema import FreecadVersionStatus
from benchhand_contracts.schema_ids import contract_id
from pydantic import ValidationError

from benchhand_core.config import in_force
from benchhand_core.env.probe import ProbeLimits, ProbeOutcome, resolve_program, run_probe
from benchhand_core.freecad import findings
from benchhand_core.freecad.host import Host
from benchhand_core.freecad.limits import LIMITS
from benchhand_core.freecad.versions import VersionList, shipped, version_key
from benchhand_core.providers.process import provider_environment
from benchhand_core.record.formats import MAX_TEXT_BYTES
from benchhand_core.storage.inside import PathOutsideRootError, inside, read_regular

FREECADCMD_VARIABLE = "FREECADCMD"
INSTALL_RECORD = "install.json"
INSTALL_SCHEMA_ID = contract_id("env/freecad-install.schema.json")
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
    limit: ProbeOutcome | None = None
    """``timeout`` or ``output`` when the version read passed that limit, else None."""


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
    limit: ProbeOutcome | None = None
    """The limit the version read passed (``Candidate.limit``), None when it passed none."""


@dataclass(frozen=True)
class Refused:
    """A FreeCAD that is present and not usable: the candidate with its version, its status (None for one that
    can't run or can't be started), the findings and the fix."""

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
    probe: ProbeLimits | None = None,
) -> LookupResult:
    """Find the FreeCAD to use on ``host``. ``versions`` is the shipped list unless a test gives one;
    ``version_read_timeout_s`` is the resolved ``freecad.version_read_timeout_s``, its default when None.
    ``probe``, when given, is the version read's whole limits and wins over ``version_read_timeout_s``: the
    doctor's probe budget (spec 009, FR-066)."""
    listed = shipped() if versions is None else versions
    if listed.versions is None:
        # A broken list judges nothing, so nothing is selected; its finding says what to do.
        return Absent(listed.findings, "reinstall benchhand; if the shipped list is refused again, report it")
    timeout = in_force.value(LIMITS[0]) if version_read_timeout_s is None else version_read_timeout_s
    limits = probe or ProbeLimits(timeout_s=timeout, max_output_bytes=VERSION_READ_MAX_BYTES)
    judge = _Judge(host, listed, limits)
    override = host.environ.get(FREECADCMD_VARIABLE)
    if override:
        return _explicit(judge, override, allow_unsupported)
    notes: list[Finding] = []
    result = _choose(judge, map(judge, _places(host, notes)), allow_unsupported)
    return replace(result, findings=(*result.findings, *notes)) if notes else result


def present(host: Host) -> bool:
    """Whether any FreeCAD executable is there to look at, found as ``lookup`` finds its candidates but without
    reading a version: a set ``FREECADCMD`` that names a runnable file, or else any candidate of the places. It runs
    nothing, so it can't say whether the FreeCAD is a supported one, only that ``lookup`` would find none when it is
    False."""
    override = host.environ.get(FREECADCMD_VARIABLE)
    if override:
        found = override if os.sep in override else resolve_program(override, host.environ)
        return found is not None and runnable(Path(found).absolute())
    return next(_places(host, []), None) is not None


@dataclass(frozen=True)
class _Judged:
    candidate: Candidate
    status: Status | None
    """None for a candidate that can't be started."""
    why: str
    """What is wrong with a candidate that isn't supported or deprecated, to follow ``FreeCAD <version> at <path>``."""


class _Judge:
    """Reads a candidate's version and sets it against the list."""

    def __init__(self, host: Host, listed: VersionList, limits: ProbeLimits) -> None:
        self.host = host
        self.listed = listed
        self.limits = limits

    def __call__(self, candidate: Candidate) -> _Judged:
        try:
            outcome = read_version_outcome(candidate.executable, self.host.environ, self.limits)
        except OSError as error:
            return _Judged(candidate, None, f"cannot be started ({error.strerror or type(error).__name__})")
        version = outcome.version
        read = replace(candidate, version=version, limit=outcome.limit)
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
        return self.listed.supported()


def _explicit(judge: _Judge, override: str, allow_unsupported: bool) -> LookupResult:
    """``FREECADCMD`` is the only candidate: one that can't run or can't be started is refused by name, never
    replaced. A bare name is looked up on the host's PATH here, once; a path is made absolute."""
    if os.sep in override:
        path: Path | None = Path(override).absolute()
    else:
        found = resolve_program(override, judge.host.environ)
        path = Path(found) if found is not None else None
    if path is None:
        return _unusable(
            judge,
            Candidate(Path(override), FreecadLookupSource.environment),
            "names no executable file on PATH",
        )
    candidate = Candidate(path, FreecadLookupSource.environment)
    if not runnable(path):
        return _unusable(
            judge, candidate, "does not exist" if not path.exists() else "is not an executable file"
        )
    one = judge(candidate)
    if one.status is None:
        return _unusable(judge, one.candidate, one.why)
    return _choose(judge, iter([one]), allow_unsupported)


def _unusable(judge: _Judge, candidate: Candidate, reason: str) -> Refused:
    fix = findings.refusal_fix(judge.supported())
    return Refused(
        candidate, None, (findings.unusable_override(str(candidate.executable), reason, fix),), fix
    )


def _choose(judge: _Judge, candidates: Iterator[_Judged], allow_unsupported: bool) -> LookupResult:
    """The first supported or deprecated candidate, else the first ``unlisted`` one under ``--allow-unsupported``,
    else a refusal of the first one found, else absence. Candidates are read one by one, so a FreeCAD found early
    spares the reads after it. One that can't be started is never selected."""
    judged: list[_Judged] = []
    for one in candidates:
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
    return Selected(candidate.executable, candidate.source, candidate.version, status, notes, candidate.limit)


def _refused(judged: _Judged, judge: _Judge) -> Refused:
    fix = findings.refusal_fix(judge.supported())
    candidate = judged.candidate
    found = findings.not_accepted(str(candidate.executable), candidate.version, judged.why, fix)
    return Refused(candidate, judged.status, (found,), fix)


@dataclass(frozen=True)
class VersionRead:
    """What one ``--version`` run gave: the version, or None, and ``timeout`` or ``output`` when the run passed
    that limit."""

    version: str | None
    limit: ProbeOutcome | None = None


def read_version(executable: Path, environ: Mapping[str, str], timeout_s: float) -> str | None:
    """The first three-part version ``executable --version`` prints, or None when it doesn't end within
    ``timeout_s``, exits non-zero or prints none (research R3). ``OSError`` when it can't be started. The read
    runs in the temp folder, so ``executable`` is absolute. The child's group is killed on any exit from the
    read."""
    limits = ProbeLimits(timeout_s=timeout_s, max_output_bytes=VERSION_READ_MAX_BYTES)
    return read_version_outcome(executable, environ, limits).version


def read_version_outcome(executable: Path, environ: Mapping[str, str], limits: ProbeLimits) -> VersionRead:
    """``read_version`` under ``limits``, keeping the limit a failed read passed."""
    result = run_probe(
        [str(executable), "--version"],
        limits,
        version_read_environment(environ),
        cwd=tempfile.gettempdir(),
    )
    if result.outcome is not ProbeOutcome.done:
        return VersionRead(None, result.outcome)
    if result.returncode != 0:
        return VersionRead(None)
    found = _VERSION.search(result.output.decode("utf-8", errors="replace"))
    return VersionRead(found.group(0) if found else None)


def version_read_environment(environ: Mapping[str, str]) -> dict[str, str]:
    """The environment of a version read (FR-067): the allowlisted provider environment of ``environ`` without
    any ``PYTHON*`` or FreeCAD variable, and nothing added."""
    allowed = provider_environment({}, inherited=environ)
    return {name: value for name, value in allowed.items() if not name.startswith(("PYTHON", "FREECAD"))}


def runnable(path: Path) -> bool:
    """Whether ``path`` is a file this process may run: the test of every candidate, which the download step also
    applies to the ``freecadcmd`` it records."""
    return path.is_file() and os.access(path, os.X_OK)


def _places(host: Host, notes: list[Finding]) -> Iterator[Candidate]:
    """Every candidate in the order of FR-005, lazily, each absolute. A skipped managed install adds its finding
    to ``notes``."""
    finders: tuple[tuple[FreecadLookupSource, Callable[[Host], Iterator[Path]]], ...] = (
        (FreecadLookupSource.managed, partial(_managed, notes=notes)),
        (FreecadLookupSource.path, _on_path),
        (FreecadLookupSource.macos_app, _macos_app),
        (FreecadLookupSource.appimage, _appimage),
    )
    for source, find in finders:
        seen: set[Path] = set()
        for found in find(host):
            path = found.absolute()
            if path not in seen:
                seen.add(path)
                yield Candidate(path, source)


def _managed(host: Host, notes: list[Finding]) -> Iterator[Path]:
    """The executable of each install under the managed root that has a valid record, newest version first and
    then by folder name. A folder without a valid record is not an install (data-model.md, Managed install); one
    whose executable leads out of the folder is skipped with a finding in ``notes``."""
    try:
        folders = sorted((entry for entry in host.managed_root.iterdir() if entry.is_dir()), key=str)
    except OSError:
        return
    installs = [(record, folder) for folder in folders if (record := read_record(folder)) is not None]
    # A stable sort, so installs of one version keep their folder order.
    installs.sort(key=lambda pair: version_key(pair[0].version), reverse=True)
    for record, folder in installs:
        command = folder / record.freecadcmd
        if _leads_out(folder, record.freecadcmd):
            notes.append(findings.install_outside(str(folder), record.freecadcmd))
        elif runnable(command):
            yield command


def read_record(folder: Path) -> FreecadInstall | None:
    """The install record of ``folder`` when it is a regular file within the cap that the published schema
    accepts, else None."""
    try:
        data = json.loads(read_regular(folder / INSTALL_RECORD, MAX_TEXT_BYTES))
    except (OSError, ValueError, RecursionError):
        return None
    if violations(INSTALL_SCHEMA_ID, data):
        return None
    try:
        return FreecadInstall.model_validate(data)
    except ValidationError:
        return None


def _leads_out(folder: Path, relative: str) -> bool:
    """Whether ``relative`` resolves outside ``folder``. One that can't be resolved is left to ``runnable``."""
    try:
        inside(folder, relative)
    except PathOutsideRootError:
        return True
    except OSError:
        return False
    return False


def _on_path(host: Host) -> Iterator[Path]:
    for name in PATH_NAMES:
        if (found := resolve_program(name, host.environ)) is not None:
            yield Path(found)


def _macos_app(host: Host) -> Iterator[Path]:
    if host.system != "macos":
        return
    for folder in host.applications:
        if runnable(folder / MACOS_APP_COMMAND):
            yield folder / MACOS_APP_COMMAND


def _appimage(host: Host) -> Iterator[Path]:
    if runnable(host.home / APPIMAGE_LINK):
        yield host.home / APPIMAGE_LINK
