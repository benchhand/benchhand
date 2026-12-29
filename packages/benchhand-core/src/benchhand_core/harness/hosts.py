# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Where each agent host keeps its MCP registration, and what ``benchhand install`` writes there (spec 009, FR-003;
spec 41, FR-003; bead bhn-dvcjf.9).

The formats are the hosts' own, read from their documentation and not from memory:

- Claude Code, https://code.claude.com/docs/en/mcp. A project's servers are the ``mcpServers`` object of
  ``.mcp.json`` at the project's root. User-scoped servers are stored in ``~/.claude.json``, in the same
  ``mcpServers`` object. An entry with no ``type`` is a stdio server: ``command`` and ``args``; a ``url`` with no
  ``type`` is a configuration error the host skips. A remote entry's ``type`` is ``http`` (or ``streamable-http``),
  ``sse``, ``ws`` or ``sdk``, with ``url``, ``headers``, ``headersHelper`` and ``oauth`` (``REMOTE_KEYS``). The
  file's startup limit ``MCP_TIMEOUT`` is an environment variable of the whole host, and a per-server ``timeout``
  limits a tool call, not the start, so no per-server startup setting exists to write.
- Claude Code's configuration directory, https://code.claude.com/docs/en/claude-directory ("To have Claude Code use
  a different directory for your personal settings, session history, plugins, and ``.claude.json`` file, set the
  ``CLAUDE_CONFIG_DIR`` environment variable") and https://code.claude.com/docs/en/env-vars (``CLAUDE_CONFIG_DIR``:
  "Override the configuration directory (default: ``~/.claude``)"; a path in it must be absolute, and the host
  reports "CLAUDE_CONFIG_DIR needs a full path" otherwise). So with ``CLAUDE_CONFIG_DIR`` set, the user file is
  ``$CLAUDE_CONFIG_DIR/.claude.json``; unset or empty, it is ``~/.claude.json``; a relative value names no file.
- Claude Desktop, https://modelcontextprotocol.io/docs/develop/connect-local-servers. The ``mcpServers`` object of
  ``claude_desktop_config.json``: ``~/Library/Application Support/Claude/`` on macOS, ``%APPDATA%\\Claude\\`` on
  Windows and ``~/.config/Claude/`` on Linux. The entry is ``command`` and ``args``. The docs name no startup
  timeout setting, so none is written (docs/client-support.md: it times out a call before 75 s).

Both hosts take one stdio entry as ``command`` and ``args``, so one entry shape serves both. The server's key is
``benchhand``. The command is the installed program's absolute path, so a host never depends on its own ``PATH``."""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from benchhand_contracts.models.harness.install_schema import Harness, Scope

__all__ = [
    "CONFIG_DIR_VARIABLE",
    "PROJECT_FILE",
    "REMOTE_KEYS",
    "SERVERS_KEY",
    "SERVER_KEY",
    "SERVE_FLAG",
    "HostPlaces",
    "benchhand_executable",
    "config_file",
    "file_label",
    "desired_entry",
    "entry_command",
    "remote_keys",
    "skill_file",
    "user_file",
]

SERVER_KEY = "benchhand"
"""The name of the server in the host's ``mcpServers`` object."""
SERVERS_KEY = "mcpServers"
PROJECT_FILE = ".mcp.json"
SERVE_FLAG = "--serve"
"""The option of ``benchhand mcp`` a registration ends with when the install asked for the serve beside it."""
USER_FILE = ".claude.json"
DESKTOP_FILE = "claude_desktop_config.json"
CONFIG_DIR_VARIABLE = "CLAUDE_CONFIG_DIR"
"""The variable that moves Claude Code's configuration directory, ``.claude.json`` with it (module docstring)."""
CONFIG_DIR_NAME = ".claude"
SKILL_PATH = ("skills", "benchhand", "SKILL.md")
"""Where Claude Code finds a skill, below its ``.claude`` folder (https://code.claude.com/docs/en/skills): the
project's ``.claude/skills/<name>/SKILL.md``, and the user's ``~/.claude/skills/<name>/SKILL.md``."""
STDIO = "stdio"
REMOTE_KEYS = ("type", "url", "headers", "headersHelper", "oauth")
"""The keys of a Claude Code entry that choose or configure a remote transport. An entry with any of them, other
than ``"type": "stdio"``, isn't started as a command."""


def remote_keys(entry: Mapping[str, object]) -> list[str]:
    """The keys of ``entry`` that make it something other than a stdio server, in ``REMOTE_KEYS``'s order:
    ``type`` unless it is ``stdio``, and each other remote key present."""
    return [key for key in REMOTE_KEYS if key in entry and not (key == "type" and entry[key] == STDIO)]


@dataclass(frozen=True)
class HostPlaces:
    """What a host's file is found from: the home folder, the process environment, the project folder of a project
    registration and the platform name (``sys.platform``)."""

    home: Path | None
    environ: Mapping[str, str]
    project_root: Path | None
    platform: str = sys.platform


def benchhand_executable() -> Path | None:
    """The ``benchhand`` program of the environment this code runs in, as an absolute path that keeps the
    environment's own folder: its ``bin`` (``Scripts`` on Windows) beside the running Python, which a link
    resolved to its target would leave. None when no such file is there."""
    name = "benchhand.exe" if sys.platform == "win32" else "benchhand"
    found = Path(os.path.abspath(sys.executable)).parent / name
    return found if found.is_file() else None


def desired_entry(executable: Path, project_root: Path | None, *, serve: bool = False) -> dict[str, object]:
    """The ``command`` and ``args`` that start ``benchhand mcp``, with ``--project`` for a project registration and
    then ``--serve`` when ``serve`` is set, so the server starts the bound project's serve beside it."""
    args = ["mcp"] if project_root is None else ["mcp", "--project", str(project_root)]
    if serve:
        args.append(SERVE_FLAG)
    return {"command": str(executable), "args": args}


def entry_command(entry: Mapping[str, object]) -> tuple[str, list[str]] | None:
    """The ``command`` and ``args`` of a registered entry, or None when they aren't a text and a list of texts."""
    command, args = entry.get("command"), entry.get("args", [])
    if not isinstance(command, str) or not isinstance(args, list):
        return None
    if not all(isinstance(each, str) for each in args):
        return None
    return command, list(args)


def desktop_file(places: HostPlaces) -> Path | None:
    """Claude Desktop's configuration file on ``places.platform``, or None without the folder it lies below."""
    if places.platform == "win32":
        appdata = places.environ.get("APPDATA")
        return None if not appdata else Path(appdata) / "Claude" / DESKTOP_FILE
    if places.home is None:
        return None
    if places.platform == "darwin":
        return places.home / "Library" / "Application Support" / "Claude" / DESKTOP_FILE
    return places.home / ".config" / "Claude" / DESKTOP_FILE


def config_file(harness: Harness, scope: Scope, places: HostPlaces) -> Path | None:
    """The file a registration of ``harness`` for ``scope`` is in, or None when its folder is unknown: no home, a
    relative ``CLAUDE_CONFIG_DIR``, or no project for a project registration of Claude Code. Claude Desktop has only
    the user's file."""
    if harness is Harness.claude_desktop:
        return desktop_file(places)
    if scope is Scope.project:
        return None if places.project_root is None else places.project_root / PROJECT_FILE
    return user_file(places)


def user_file(places: HostPlaces) -> Path | None:
    """Claude Code's user file: ``.claude.json`` in ``CLAUDE_CONFIG_DIR`` when that is set, else in the home folder
    (module docstring). None for a relative ``CLAUDE_CONFIG_DIR``, which the host refuses too, or for no home."""
    moved = places.environ.get(CONFIG_DIR_VARIABLE)
    if moved:
        folder = Path(moved)
        return folder / USER_FILE if folder.is_absolute() else None
    return None if places.home is None else places.home / USER_FILE


def skill_file(harness: Harness, scope: Scope, places: HostPlaces) -> Path | None:
    """The bootstrap skill's file for ``harness`` and ``scope``, or None for a host that gets no skill (Claude
    Desktop) or when its folder is unknown: no project for a project install, no home, or a relative
    ``CLAUDE_CONFIG_DIR``. The user's folder is ``skills`` in ``CLAUDE_CONFIG_DIR`` when that is set, else in
    ``~/.claude`` (module docstring)."""
    if harness is not Harness.claude_code:
        return None
    if scope is Scope.project:
        return (
            None
            if places.project_root is None
            else places.project_root.joinpath(CONFIG_DIR_NAME, *SKILL_PATH)
        )
    moved = places.environ.get(CONFIG_DIR_VARIABLE)
    if moved:
        folder = Path(moved)
        return folder.joinpath(*SKILL_PATH) if folder.is_absolute() else None
    return None if places.home is None else places.home.joinpath(CONFIG_DIR_NAME, *SKILL_PATH)


def file_label(path: Path, home: Path | None) -> str:
    """How a finding or a report names a host's file: ``~/...`` below ``home``, else the absolute path. The folder
    of a project registration is the user's own, so it is shown whole (FR-065)."""
    if home is not None and path.is_relative_to(home):
        return f"~/{path.relative_to(home).as_posix()}"
    return str(path)
