# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The doctor's check of the hosts that ``benchhand install`` registered (spec 009, FR-019, research R7's
``host.<harness>``; bead bhn-dvcjf.9).

A host is registered when its MCP configuration holds a ``benchhand`` server. The check looks at the same files
``install`` writes, found by the same lookup (``hosts.config_file``): Claude Desktop's, Claude Code's user file
(``CLAUDE_CONFIG_DIR``'s when that is set), Pi's user file (``PI_CODING_AGENT_DIR``'s when that is set) and, in a
project, Claude Code's ``.mcp.json`` and Pi's ``.pi/mcp.json``. For each such entry it answers
whether the registration still starts this benchhand: it is a stdio entry (no remote key, ``hosts.REMOTE_KEYS``),
its ``command`` is the installed program's absolute path, and its ``args`` are ``mcp`` alone or ``mcp --project
DIR`` with ``DIR`` an absolute folder that holds a ``benchhand.toml``, as ``benchhand mcp --project`` needs; in a
project's ``.mcp.json``, ``DIR`` is that project. A Pi entry that Pi doesn't connect, because it or the project's own ``benchhand`` entry says ``enabled: false``,
is a ``fail`` whose fix is Pi's ``/mcp``: install keeps the flag and never turns it on. A host whose file is missing, or holds no ``benchhand`` entry,
isn't one ``install`` registered, so it has no check of its own. A file that is there and can't be read as the one
JSON object ``install`` reads is ``unknown``, with the reason: it may hold a registration, so it never reads as
none. With no registered host the source gives one ``skip`` check that says so.

The check is optional and passive: it reads the files, through a link as the host does, and starts nothing.
No host has a startup-timeout setting to check (``harness.hosts``). The text of a check holds the file as
``~`` shows it and the registered command, which is the user's own configuration, never a file's other content.
The project's ``.mcp.json`` and ``.pi/mcp.json`` are under the project root, so their bytes go to ``on_read``, which reports them to the
call's provenance (FR-058); the other files lie outside every root."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import NamedTuple

from benchhand_contracts.models.env.doctor_schema import CheckStatus, DoctorCheck, DoctorFact
from benchhand_contracts.models.harness.install_schema import Harness, Scope

from benchhand_core.env.probe import Probe
from benchhand_core.harness.hosts import (
    PI_PROJECT_FILE,
    PROJECT_FILE,
    SERVE_FLAG,
    SERVER_KEY,
    SERVERS_KEY,
    HostPlaces,
    benchhand_executable,
    config_file,
    entry_command,
    file_label,
    remote_keys,
)
from benchhand_core.harness.install import CONFIG_UNREADABLE, Refused, read_document, refusal

__all__ = ["HostsCheck"]

_SKIPPED = "No agent host has a benchhand registration that benchhand install wrote."
_SKIP_FIX = "Run benchhand install --harness HOST, with --user or --project DIR for claude-code and pi."
_MARKER = "benchhand.toml"
OnRead = Callable[[str, bytes], None]


class _Row(NamedTuple):
    id: str
    harness: Harness
    scope: Scope
    title: str
    project_file: str = PROJECT_FILE
    """The project's file as the call's provenance names it, relative to the project root."""


_ROWS = (
    _Row("host.claude_desktop", Harness.claude_desktop, Scope.user, "Claude Desktop registration"),
    _Row("host.claude_code", Harness.claude_code, Scope.user, "Claude Code user registration"),
    _Row("host.claude_code_project", Harness.claude_code, Scope.project, "Claude Code project registration"),
    _Row("host.pi", Harness.pi, Scope.user, "Pi user registration"),
    _Row("host.pi_project", Harness.pi, Scope.project, "Pi project registration", PI_PROJECT_FILE),
)


class HostsCheck:
    """``host`` (optional; owner ``harness``): one check for each registered host, or one ``skip`` when none is."""

    id = "host"
    title = "Agent host registrations"
    owner = "harness"
    required = False
    probe: Probe | None = None

    def __init__(
        self,
        places: HostPlaces,
        executable: Callable[[], Path | None] = benchhand_executable,
        on_read: OnRead | None = None,
    ) -> None:
        self._places = places
        self._executable = executable
        self._on_read = on_read
        self._pi_project = _Read(None, _NONE, False)

    def run(self) -> Sequence[DoctorCheck]:
        program = self._executable()
        self._pi_project = self._read_pi_project()
        found = [check for row in _ROWS if (check := self._row(row, program)) is not None]
        return found or [self._skipped()]

    def _skipped(self) -> DoctorCheck:
        return DoctorCheck(
            id=self.id,
            title=self.title,
            owner=self.owner,
            required=self.required,
            status=CheckStatus.skip,
            reason=_SKIPPED,
            fix=_SKIP_FIX,
        )

    def _row(self, row: _Row, program: Path | None) -> DoctorCheck | None:
        file = config_file(row.harness, row.scope, self._places)
        if file is None:
            return None
        label = file_label(file, self._places.home)
        read = self._read(row, file, label)
        if read.unreadable:
            return _unreadable(row, label)
        if read.entry is _NONE:
            return None
        project = self._places.project_root if row.scope is Scope.project else None
        if row.harness is Harness.pi and (why := self._why_disabled(row, read.entry)) is not None:
            return _disabled_check(row, label, why)
        checked = _judged(row, label, read.entry, program, project)
        unruled = row.harness is Harness.pi and row.scope is Scope.user and self._pi_project.unreadable
        return _override_unknown(row, label) if unruled and checked.status is CheckStatus.pass_ else checked

    def _read(self, row: _Row, file: Path, label: str) -> _Read:
        """The file of ``row`` read once: Pi's project file is the snapshot ``run`` took, so the project row and the
        user row's override check judge the same bytes; any other project file is read and stamped here."""
        if row.harness is Harness.pi and row.scope is Scope.project:
            return self._pi_project
        read = _read_file(file, label)
        if row.scope is Scope.project:
            self._stamp(row.project_file, read)
        return read

    def _read_pi_project(self) -> _Read:
        """Pi's project file read and stamped once, for both the project row and the user row's override check; an
        absent project file is an empty read, an unreadable one is ``unreadable``."""
        file = config_file(Harness.pi, Scope.project, self._places)
        if file is None:
            return _Read(None, _NONE, False)
        read = _read_file(file, file_label(file, self._places.home))
        self._stamp(PI_PROJECT_FILE, read)
        return read

    def _stamp(self, name: str, read: _Read) -> None:
        if read.data is not None and self._on_read is not None:
            self._on_read(name, read.data)

    def _why_disabled(self, row: _Row, entry: object) -> str | None:
        """Why Pi doesn't connect this ``benchhand`` entry, or None when it does: the entry says ``enabled: false``,
        or, for the user's entry, the project's own ``benchhand`` entry does (it replaces or overrides the user's)."""
        if _says_disabled(entry):
            return "The registration says enabled: false, so Pi keeps it and doesn't connect it."
        if row.scope is Scope.user and _says_disabled(self._pi_project.entry):
            return "The project's .pi/mcp.json says enabled: false for benchhand, so Pi doesn't connect it there."
        return None


class _Read(NamedTuple):
    """One read of a host file: its bytes (None for no file), its ``benchhand`` entry (``_NONE`` for none), and
    whether it couldn't be read as the one JSON object install reads."""

    data: bytes | None
    entry: object
    unreadable: bool


def _read_file(file: Path, label: str) -> _Read:
    try:
        data, entry = _registered(file, label)
    except Refused:
        return _Read(None, _NONE, True)
    return _Read(data, entry, False)


_NONE: object = object()
"""What ``_registered`` gives for a file with no ``benchhand`` entry."""


def _registered(file: Path, label: str) -> tuple[bytes | None, object]:
    """The bytes of ``file`` and its ``benchhand`` entry, which may be anything, or ``_NONE`` when the file or the
    entry isn't there. A file that can't be read as one JSON object, or whose ``mcpServers`` isn't one, raises
    ``Refused``."""
    data, document = read_document(file, label, links=True)
    servers = document.get(SERVERS_KEY, {})
    if not isinstance(servers, dict):
        raise refusal(CONFIG_UNREADABLE, label, f"{SERVERS_KEY} in {label} isn't an object.", "Fix it.")
    return data, servers.get(SERVER_KEY, _NONE)


def _checked(
    row: _Row, status: CheckStatus, facts: list[DoctorFact], reason: str | None = None, fix: str | None = None
) -> DoctorCheck:
    """The optional check of ``row``, owned by ``harness``."""
    return DoctorCheck(
        id=row.id,
        title=row.title,
        owner="harness",
        required=False,
        status=status,
        reason=reason,
        fix=fix,
        facts=facts,
    )


def _says_disabled(entry: object) -> bool:
    """Whether ``entry`` is an object with ``enabled`` set to ``false``, the one value Pi reads as off."""
    return isinstance(entry, dict) and entry.get("enabled") is False


def _disabled_check(row: _Row, label: str, reason: str) -> DoctorCheck:
    """The check of a Pi registration that Pi doesn't connect. Install keeps the flag and never turns it on, so the
    fix is Pi's own ``/mcp``, not another install."""
    fix = "Enable benchhand in Pi's /mcp, then run /reload. benchhand install keeps enabled: false and doesn't clear it."
    return _checked(row, CheckStatus.fail, [DoctorFact(name="file", value=label)], reason, fix)


def _fix(row: _Row) -> str:
    where = "--project DIR" if row.scope is Scope.project else "--user"
    return f"Run benchhand install --harness {row.harness.value} {where}, then restart the host."


def _unreadable(row: _Row, label: str) -> DoctorCheck:
    reason = f"{label} is there, but can't be read as the one JSON object install reads, so its registration can't be checked."
    fix = f"Fix {label} so it is one JSON object, then run benchhand doctor again."
    facts = [DoctorFact(name="file", value=label)]
    return _checked(row, CheckStatus.unknown, facts, reason, fix)


def _override_unknown(row: _Row, label: str) -> DoctorCheck:
    """The check of a Pi user registration that would pass, but whose project's ``.pi/mcp.json`` can't be read, so
    an override that disables it can't be ruled out."""
    reason = f"The project's {PI_PROJECT_FILE} can't be read as the one JSON object install reads, so a project entry that disables {label} can't be ruled out."
    fix = f"Fix {PI_PROJECT_FILE} so it is one JSON object, then run benchhand doctor again."
    return _checked(row, CheckStatus.unknown, [DoctorFact(name="file", value=label)], reason, fix)


def _a_project(text: str, project: Path | None) -> bool:
    """Whether ``benchhand mcp --project text`` starts on a project: ``text`` is an absolute folder whose
    ``benchhand.toml`` is a regular file inside it, and is ``project`` when that is given."""
    folder = Path(text)
    if not folder.is_absolute():
        return False
    try:
        root = folder.resolve()
        marker = (root / _MARKER).resolve()
        here = project is None or root == project.resolve()
    except (OSError, RuntimeError):
        return False
    return here and marker.is_relative_to(root) and marker.is_file()


def _starts_mcp(args: list[str], project: Path | None) -> bool:
    """Whether ``args`` start ``benchhand mcp`` as ``install`` registers it: ``mcp`` alone, or ``mcp --project DIR``
    on a project, the given one when that isn't None, either one ending with ``--serve`` when the install asked
    for the serve beside it."""
    if args[-1:] == [SERVE_FLAG]:
        args = args[:-1]
    if args == ["mcp"]:
        return True
    return len(args) == 3 and args[:2] == ["mcp", "--project"] and _a_project(args[2], project)


def _judged(row: _Row, label: str, entry: object, program: Path | None, project: Path | None) -> DoctorCheck:
    fix = _fix(row)
    facts = [DoctorFact(name="file", value=label)]
    started = entry_command(entry) if isinstance(entry, dict) else None
    if program is None:
        reason = "This benchhand's program was not found, so the registration can't be compared."
        return _checked(row, CheckStatus.unknown, facts, reason, fix)
    if not isinstance(entry, dict) or started is None:
        reason = "The registration isn't an object whose command and args are a text and a list of texts."
        return _checked(row, CheckStatus.fail, facts, reason, fix)
    command, args = started
    facts.append(DoctorFact(name="command", value=command))
    if remote_keys(entry):
        reason = "The registration chooses a remote transport, so the host doesn't start its command."
    elif command != str(program):
        reason = "The registration doesn't start this benchhand's program."
    elif not _starts_mcp(args, project):
        reason = (
            "The registration's args aren't mcp, or mcp --project on a folder that holds a benchhand.toml, "
            "each with --serve or without."
        )
    else:
        return _checked(row, CheckStatus.pass_, facts)
    return _checked(row, CheckStatus.fail, facts, reason, fix)
