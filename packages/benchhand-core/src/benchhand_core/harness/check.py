# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The doctor's check of the hosts that ``benchhand install`` registered (spec 009, FR-019, research R7's
``host.<harness>``; bead bhn-dvcjf.9).

A host is registered when its MCP configuration holds a ``benchhand`` server. The check looks at the same files
``install`` writes, found by the same lookup (``hosts.config_file``): Claude Desktop's, Claude Code's user file
(``CLAUDE_CONFIG_DIR``'s when that is set), Pi's user file (``PI_CODING_AGENT_DIR``'s when that is set), the user
and project files of Codex (``CODEX_HOME``'s when that is set), OpenCode and Kiro, and, in a project, Claude Code's
``.mcp.json`` and Pi's ``.pi/mcp.json``. For each such entry it answers
whether the registration still starts this benchhand: it is a stdio entry (no remote key, ``hosts.REMOTE_KEYS``),
its ``command`` is the installed program's absolute path, and its ``args`` are ``mcp`` alone or ``mcp --project
DIR`` with ``DIR`` an absolute folder that holds a ``benchhand.toml``, as ``benchhand mcp --project`` needs; in a
project's ``.mcp.json``, ``DIR`` is that project. An entry that its host doesn't connect, because it or the project's own ``benchhand`` entry says it is off
(``Shape.off``: ``enabled: false`` for Pi and Codex, ``disabled: true`` for OpenCode and Kiro), is a ``fail``, with
Pi's ``/mcp`` as its fix and the key to remove for the others: install keeps the flag and never turns it on. Codex
needs ``startup_timeout_sec`` and ``tool_timeout_sec`` of at least 120 s, which install writes (a missing one is
Codex's 10 s and 60 s), and OpenCode a startup timeout of at least its 30 s default (``timeout.startup`` of the
entry, else ``mcp.timeout.startup``, else the default): a shorter one is a ``fail`` that names the setting. A host whose file is missing, or holds no ``benchhand`` entry,
isn't one ``install`` registered, so it has no check of its own. A file that is there and can't be read as the one
JSON object ``install`` reads is ``unknown``, with the reason: it may hold a registration, so it never reads as
none. With no registered host the source gives one ``skip`` check that says so.

The check is optional and passive: it reads the files, through a link as the host does, and starts nothing.
Claude Code, Claude Desktop, Pi and Kiro have no startup-timeout setting to check (``harness.hosts``, ``harness.shapes``). The text of a check holds the file as
``~`` shows it and the registered command, which is the user's own configuration, never a file's other content.
The project's files are under the project root, so their bytes go to ``on_read``, which reports them to the
call's provenance (FR-058); the other files lie outside every root."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from types import MappingProxyType
from typing import Any, NamedTuple

from benchhand_contracts.models.env.doctor_schema import CheckStatus, DoctorCheck, DoctorFact
from benchhand_contracts.models.harness.install_schema import Harness, Scope

from benchhand_core.env.probe import Probe
from benchhand_core.harness.hosts import (
    LAYOUTS,
    PI_PROJECT_FILE,
    PROJECT_FILE,
    SERVE_FLAG,
    SERVER_KEY,
    HostPlaces,
    benchhand_executable,
    config_file,
    file_label,
)
from benchhand_core.harness.install import CONFIG_UNREADABLE, Refused, read_document, refusal
from benchhand_core.harness.shapes import (
    CODEX_FLOOR_SECONDS,
    OPENCODE_STARTUP_DEFAULT_MS,
    Shape,
    shape_of,
)

__all__ = ["HostsCheck"]

_SKIPPED = "No agent host has a benchhand registration that benchhand install wrote."
_SKIP_FIX = (
    "Run benchhand install --harness HOST, with --user or --project DIR for every host but claude-desktop."
)
_MARKER = "benchhand.toml"
OnRead = Callable[[str, bytes], None]


class _Row(NamedTuple):
    id: str
    harness: Harness
    scope: Scope
    title: str
    project_file: str = PROJECT_FILE
    """The project's file as the call's provenance names it, relative to the project root."""


def _project_file(harness: Harness) -> str:
    return PI_PROJECT_FILE if harness is Harness.pi else LAYOUTS[harness].project_file


_ROWS = (
    _Row("host.claude_desktop", Harness.claude_desktop, Scope.user, "Claude Desktop registration"),
    _Row("host.claude_code", Harness.claude_code, Scope.user, "Claude Code user registration"),
    _Row("host.claude_code_project", Harness.claude_code, Scope.project, "Claude Code project registration"),
    _Row("host.pi", Harness.pi, Scope.user, "Pi user registration"),
    _Row("host.pi_project", Harness.pi, Scope.project, "Pi project registration", _project_file(Harness.pi)),
    _Row("host.codex", Harness.codex, Scope.user, "Codex user registration"),
    _Row(
        "host.codex_project",
        Harness.codex,
        Scope.project,
        "Codex project registration",
        _project_file(Harness.codex),
    ),
    _Row("host.opencode", Harness.opencode, Scope.user, "OpenCode user registration"),
    _Row(
        "host.opencode_project",
        Harness.opencode,
        Scope.project,
        "OpenCode project registration",
        _project_file(Harness.opencode),
    ),
    _Row("host.kiro", Harness.kiro, Scope.user, "Kiro user registration"),
    _Row(
        "host.kiro_project",
        Harness.kiro,
        Scope.project,
        "Kiro project registration",
        _project_file(Harness.kiro),
    ),
)
_SWITCHED = {Harness.pi: "Pi", Harness.codex: "Codex", Harness.opencode: "OpenCode", Harness.kiro: "Kiro"}
"""The hosts whose entry can be turned off (``Shape.off``) and whose project file overrides the user's, with the
name the checks use for each."""


class _Read(NamedTuple):
    """One read of a host file: its bytes (None for no file), its ``benchhand`` entry (``_NONE`` for none), the whole
    document (for a setting outside the entry) and whether it couldn't be read as the one object install reads."""

    data: bytes | None
    entry: object
    unreadable: bool
    document: Mapping[str, Any] = MappingProxyType({})


_NONE: object = object()
"""What ``_registered`` gives for a file with no ``benchhand`` entry."""
_NO_FILE = _Read(None, _NONE, False)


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
        self._projects: dict[Harness, _Read] = {}

    def run(self) -> Sequence[DoctorCheck]:
        program = self._executable()
        self._projects = {harness: self._read_project(harness) for harness in _SWITCHED}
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
        if row.harness in _SWITCHED and (why := self._why_disabled(row, read.entry)) is not None:
            return _disabled_check(row, label, why)
        checked = _judged(row, label, read, program, project)
        unruled = (
            row.harness in _SWITCHED and row.scope is Scope.user and self._projects[row.harness].unreadable
        )
        return _override_unknown(row, label) if unruled and checked.status is CheckStatus.pass_ else checked

    def _read(self, row: _Row, file: Path, label: str) -> _Read:
        """The file of ``row`` read once: the project file of a host whose entry can be turned off is the snapshot
        ``run`` took, so the project row and the user row's override check judge the same bytes; any other project
        file is read and stamped here."""
        if row.harness in _SWITCHED and row.scope is Scope.project:
            return self._projects[row.harness]
        read = _read_file(file, label, shape_of(row.harness))
        if row.scope is Scope.project:
            self._stamp(row.project_file, read)
        return read

    def _read_project(self, harness: Harness) -> _Read:
        """The project file of ``harness`` read and stamped once, for both the project row and the user row's
        override check; an absent file is an empty read, an unreadable one is ``unreadable``."""
        file = config_file(harness, Scope.project, self._places)
        if file is None:
            return _NO_FILE
        read = _read_file(file, file_label(file, self._places.home), shape_of(harness))
        self._stamp(_project_file(harness), read)
        return read

    def _stamp(self, name: str, read: _Read) -> None:
        if read.data is not None and self._on_read is not None:
            self._on_read(name, read.data)

    def _why_disabled(self, row: _Row, entry: object) -> str | None:
        """Why the host doesn't connect this ``benchhand`` entry, or None when it does: the entry says it is off, or,
        for the user's entry, the project's own ``benchhand`` entry does (it replaces or overrides the user's)."""
        shape, host = shape_of(row.harness), _SWITCHED[row.harness]
        key, value = shape.off
        setting = f"{key}: {str(value).lower()}"
        if shape.says_off(entry):
            return f"The registration says {setting}, so {host} keeps it and doesn't connect it."
        if row.scope is Scope.user and shape.says_off(self._projects[row.harness].entry):
            return f"The project's {_project_file(row.harness)} says {setting} for benchhand, so {host} doesn't connect it there."
        return None


def _read_file(file: Path, label: str, shape: Shape) -> _Read:
    try:
        data, document = read_document(file, label, links=True, toml=shape.toml)
        entry = _registered(document, label, shape)
    except Refused:
        return _Read(None, _NONE, True)
    return _Read(data, entry, False, document)


def _registered(document: dict[str, Any], label: str, shape: Shape) -> object:
    """The ``benchhand`` entry of ``document``, which may be anything, or ``_NONE`` when the entry isn't there. A
    servers object that isn't one raises ``Refused``."""
    node: Any = document
    for key in shape.servers:
        node = node.get(key, {})
        if not isinstance(node, dict):
            raise refusal(CONFIG_UNREADABLE, label, f"{key} in {label} isn't an object.", "Fix it.")
    return node.get(SERVER_KEY, _NONE)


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


def _disabled_check(row: _Row, label: str, reason: str) -> DoctorCheck:
    """The check of a registration the host doesn't connect. Install keeps the flag and never turns it on, so the fix
    is the host's own switch, not another install."""
    key = shape_of(row.harness).off[0]
    if row.harness is Harness.pi:
        fix = "Enable benchhand in Pi's /mcp, then run /reload. benchhand install keeps enabled: false and doesn't clear it."
    else:
        host = _SWITCHED[row.harness]
        fix = f"Remove {key} from the benchhand entry that sets it, then restart {host}. benchhand install keeps {key} and doesn't clear it."
    return _checked(row, CheckStatus.fail, [DoctorFact(name="file", value=label)], reason, fix)


def _fix(row: _Row) -> str:
    where = "--project DIR" if row.scope is Scope.project else "--user"
    return f"Run benchhand install --harness {row.harness.value} {where}, then restart the host."


def _unreadable(row: _Row, label: str) -> DoctorCheck:
    reason = f"{label} is there, but can't be read as the one JSON object (the one TOML table for Codex) install reads, so its registration can't be checked."
    fix = f"Fix {label} so it is one JSON object or TOML table, then run benchhand doctor again."
    facts = [DoctorFact(name="file", value=label)]
    return _checked(row, CheckStatus.unknown, facts, reason, fix)


def _override_unknown(row: _Row, label: str) -> DoctorCheck:
    """The check of a user registration that would pass, but whose project file can't be read, so an entry there
    that turns it off can't be ruled out."""
    name = _project_file(row.harness)
    reason = f"The project's {name} can't be read as the one object install reads, so a project entry that disables {label} can't be ruled out."
    fix = f"Fix {name} so it is one JSON object or TOML table, then run benchhand doctor again."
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


def _seconds(entry: Mapping[str, object], key: str, default: float) -> float | None:
    """The ``key`` of a Codex entry as seconds, ``default`` when it isn't there, None when it isn't a number."""
    if key not in entry:
        return default
    value = entry[key]
    return None if isinstance(value, bool) or not isinstance(value, int | float) else float(value)


def _codex_limits(entry: Mapping[str, object]) -> tuple[list[DoctorFact], str | None]:
    """Codex's startup and tool timeouts of ``entry``, as facts, and why they fail: each must be at least the 120 s
    install writes, while Codex's own defaults are 10 s and 60 s. ``startup_timeout_ms`` is the startup timeout's
    alias, so the shorter of the two counts."""
    startup = [_seconds(entry, "startup_timeout_sec", 10.0)]
    if "startup_timeout_ms" in entry:
        ms = _seconds(entry, "startup_timeout_ms", 0.0)
        startup.append(None if ms is None else ms / 1000)
    tool = _seconds(entry, "tool_timeout_sec", 60.0)
    known = [value for value in startup if value is not None]
    shown = str(min(known)) if len(known) == len(startup) else "invalid"
    facts = [
        DoctorFact(name="startup_timeout_sec", value=shown),
        DoctorFact(name="tool_timeout_sec", value="invalid" if tool is None else str(tool)),
    ]
    short = [value for value in (*startup, tool) if value is None or value < CODEX_FLOOR_SECONDS]
    if not short:
        return facts, None
    return facts, (
        f"The registration's startup or tool timeout is missing, invalid or under {CODEX_FLOOR_SECONDS} s, so "
        "Codex can give up on the first start of benchhand mcp."
    )


def _opencode_startup(entry: Mapping[str, object], document: Mapping[str, Any]) -> object:
    """OpenCode's startup timeout for ``entry``: its own ``timeout.startup``, else the file's ``mcp.timeout.startup``,
    else the default of 30 s, in milliseconds."""
    own = entry.get("timeout")
    if isinstance(own, dict) and "startup" in own:
        return own["startup"]
    shared = document.get("mcp")
    timeouts = shared.get("timeout") if isinstance(shared, dict) else None
    if isinstance(timeouts, dict) and "startup" in timeouts:
        return timeouts["startup"]
    return OPENCODE_STARTUP_DEFAULT_MS


def _opencode_limits(
    entry: Mapping[str, object], document: Mapping[str, Any]
) -> tuple[list[DoctorFact], str | None]:
    """OpenCode's startup timeout as a fact, and why it fails: a positive whole number of milliseconds under its
    30 s default, or not a number, can't give a first start the time the default does."""
    startup = _opencode_startup(entry, document)
    whole = startup if isinstance(startup, int) and not isinstance(startup, bool) else None
    facts = [DoctorFact(name="startup_timeout_ms", value="invalid" if whole is None else str(whole))]
    if whole is not None and whole >= OPENCODE_STARTUP_DEFAULT_MS:
        return facts, None
    return facts, (
        f"OpenCode's startup timeout is invalid or under its default of {OPENCODE_STARTUP_DEFAULT_MS // 1000} s, so "
        "it can give up on the first start of benchhand mcp."
    )


def _limits(row: _Row, read: _Read) -> tuple[list[DoctorFact], str | None]:
    """The timeout facts of ``read``'s entry for a host that has a timeout to check, and why they fail."""
    entry = read.entry
    if not isinstance(entry, dict):
        return [], None
    if row.harness is Harness.codex:
        return _codex_limits(entry)
    if row.harness is Harness.opencode:
        return _opencode_limits(entry, read.document)
    return [], None


def _judged(row: _Row, label: str, read: _Read, program: Path | None, project: Path | None) -> DoctorCheck:
    fix = _fix(row)
    facts = [DoctorFact(name="file", value=label)]
    shape = shape_of(row.harness)
    entry = read.entry
    started = shape.command(entry) if isinstance(entry, dict) else None
    if program is None:
        reason = "This benchhand's program was not found, so the registration can't be compared."
        return _checked(row, CheckStatus.unknown, facts, reason, fix)
    if not isinstance(entry, dict) or started is None:
        reason = "The registration isn't an object whose command and args are a text and a list of texts."
        return _checked(row, CheckStatus.fail, facts, reason, fix)
    command, args = started
    facts.append(DoctorFact(name="command", value=command))
    limits, short = _limits(row, read)
    facts.extend(limits)
    if shape.remote(entry):
        reason = "The registration chooses a remote transport, so the host doesn't start its command."
    elif command != str(program):
        reason = "The registration doesn't start this benchhand's program."
    elif not _starts_mcp(args, project):
        reason = (
            "The registration's args aren't mcp, or mcp --project on a folder that holds a benchhand.toml, "
            "each with --serve or without."
        )
    elif short is not None:
        reason = short
    else:
        return _checked(row, CheckStatus.pass_, facts)
    return _checked(row, CheckStatus.fail, facts, reason, fix)
