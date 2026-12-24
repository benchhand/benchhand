# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The doctor's check of the hosts that ``benchhand install`` registered (spec 009, FR-019, research R7's
``host.<harness>``; bead bhn-dvcjf.9).

A host is registered when its MCP configuration holds a ``benchhand`` server. The check looks at the same files
``install`` writes: Claude Desktop's, Claude Code's user file and, in a project, its ``.mcp.json``. For each such
entry it answers whether the registration still starts this benchhand: the entry's ``command`` is the installed
program's absolute path, and its first argument is ``mcp``. A host whose file is missing, can't be read or holds no
``benchhand`` entry isn't one ``install`` registered, so it has no check of its own. With no registered host the
source gives one ``skip`` check that says so.

The check is optional and passive: it reads the files and starts nothing. Neither host has a startup-timeout setting
to check (``harness.hosts``). The text of a check holds the file as ``~`` shows it and the registered command, which
is the user's own configuration, never a file's other content."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import NamedTuple

from benchhand_contracts.models.env.doctor_schema import CheckStatus, DoctorCheck, DoctorFact
from benchhand_contracts.models.harness.install_schema import Harness, Scope

from benchhand_core.env.probe import Probe
from benchhand_core.harness.hosts import (
    SERVER_KEY,
    SERVERS_KEY,
    HostPlaces,
    benchhand_executable,
    config_file,
    entry_command,
    file_label,
)
from benchhand_core.harness.install import Refused, read_document

__all__ = ["HostsCheck"]

_SKIPPED = "No agent host has a benchhand registration that benchhand install wrote."
_SKIP_FIX = "Run benchhand install --harness HOST, with --user or --project DIR for claude-code."


class _Row(NamedTuple):
    id: str
    harness: Harness
    scope: Scope
    title: str


_ROWS = (
    _Row("host.claude_desktop", Harness.claude_desktop, Scope.user, "Claude Desktop registration"),
    _Row("host.claude_code", Harness.claude_code, Scope.user, "Claude Code user registration"),
    _Row("host.claude_code_project", Harness.claude_code, Scope.project, "Claude Code project registration"),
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
    ) -> None:
        self._places = places
        self._executable = executable

    def run(self) -> Sequence[DoctorCheck]:
        program = self._executable()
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
        entry = None if file is None else _registered(file)
        if file is None or entry is None:
            return None
        return _judged(row, file_label(file, self._places.home), entry, program)


def _registered(file: Path) -> Mapping[str, object] | None:
    """The ``benchhand`` entry of ``file``, or None when it isn't there or the file can't be read as one object."""
    try:
        _, document = read_document(file, file.name)
    except Refused:
        return None
    servers = document.get(SERVERS_KEY)
    entry = servers.get(SERVER_KEY) if isinstance(servers, dict) else None
    return entry if isinstance(entry, dict) else None


def _judged(row: _Row, label: str, entry: Mapping[str, object], program: Path | None) -> DoctorCheck:
    where = "--project DIR" if row.scope is Scope.project else "--user"
    fix = f"Run benchhand install --harness {row.harness.value} {where}, then restart the host."
    identity = {"id": row.id, "title": row.title, "owner": "harness", "required": False}
    facts = [DoctorFact(name="file", value=label)]
    started = entry_command(entry)
    if program is None:
        reason = "This benchhand's program was not found, so the registration can't be compared."
        return DoctorCheck(**identity, status=CheckStatus.unknown, reason=reason, fix=fix, facts=facts)
    if started is None:
        reason = "The registration's command and args aren't a text and a list of texts."
        return DoctorCheck(**identity, status=CheckStatus.fail, reason=reason, fix=fix, facts=facts)
    command, args = started
    facts.append(DoctorFact(name="command", value=command))
    if command == str(program) and args[:1] == ["mcp"]:
        return DoctorCheck(**identity, status=CheckStatus.pass_, facts=facts)
    reason = "The registration doesn't start this benchhand's mcp command."
    return DoctorCheck(**identity, status=CheckStatus.fail, reason=reason, fix=fix, facts=facts)
