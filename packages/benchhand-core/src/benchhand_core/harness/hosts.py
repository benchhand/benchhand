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
- Pi, its ``docs/mcp.md`` ("Configure servers"; Pi 1.12). The ``mcpServers`` object of ``~/.pi/agent/mcp.json``
  for the user and of ``.pi/mcp.json`` for a project, in the same format as the other clients: a ``command`` selects a
  stdio server, and ``command`` is one executable with its ``args``. Pi reads the project file only after the user
  grants project trust, so an install can't make a project registration take effect by itself. The agent directory
  moves with ``PI_CODING_AGENT_DIR`` (default ``~/.pi/agent``; ``--agent-dir`` overrides it for one run, which
  an install can't see). A project entry replaces a user entry of the same name. Pi connects a server in the
  background, and its per-server ``timeout`` limits a request, not the start, so no startup setting is written.

Codex, OpenCode and Kiro (contract 0.5.0) have their own entry shapes, in ``shapes``, and their files and folders
are in ``LAYOUTS`` below, each read from the host's documentation:

- Codex, https://developers.openai.com/codex/mcp, /codex/subagents and /codex/skills. ``config.toml`` in
  ``$CODEX_HOME`` (default ``~/.codex``) for the user and ``.codex/config.toml`` of a trusted project; custom agents
  are standalone TOML files in ``agents/`` of the same folders; skills are ``.agents/skills/<name>/SKILL.md`` of
  the project and ``~/.agents/skills`` of the user.
- OpenCode, https://opencode.ai/docs/config, /docs/skills and /docs/agents. ``opencode.json`` at the project's root
  and ``~/.config/opencode/opencode.json`` for the user, which is ``$XDG_CONFIG_HOME/opencode`` when that variable is
  set (OpenCode's own lookup; a relative value names no folder). A ``.jsonc`` sibling is also read, so a project or
  user with one is left to hand-registration, and the doctor reads it as strict JSON only; skills and Markdown agents are in ``.opencode/skills|agents`` of the
  project and ``skills|agents`` of that user folder. The doctor reads the whole documented chain (``harness.check``).
- Kiro, https://kiro.dev/docs/mcp/configuration/, /docs/skills/ and /docs/custom-agents/configuration-reference/.
  ``.kiro/settings/mcp.json`` of a workspace and ``~/.kiro/settings/mcp.json`` for the user; skills are
  ``.kiro/skills/<name>/SKILL.md`` and agents are JSON files in ``.kiro/agents``, in the project and under ``~``.

All three older hosts take one stdio entry as ``command`` and ``args``, so one entry shape serves all. The server's key is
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
    "CODEX_HOME_VARIABLE",
    "LAYOUTS",
    "PI_AGENT_DIR_VARIABLE",
    "PI_PROJECT_FILE",
    "PROJECT_FILE",
    "PROJECT_MARKER",
    "REMOTE_KEYS",
    "SERVERS_KEY",
    "SERVER_KEY",
    "SERVE_FLAG",
    "XDG_CONFIG_VARIABLE",
    "HostPlaces",
    "Layout",
    "agents_folder",
    "benchhand_executable",
    "config_file",
    "file_label",
    "desired_entry",
    "holds_project",
    "entry_command",
    "remote_keys",
    "skill_file",
    "user_file",
]

SERVER_KEY = "benchhand"
"""The name of the server in the host's ``mcpServers`` object."""
SERVERS_KEY = "mcpServers"
PROJECT_FILE = ".mcp.json"
PROJECT_MARKER = "benchhand.toml"
"""The file that marks a folder benchhand project: ``benchhand mcp --project DIR`` starts only on a folder that holds it."""
SERVE_FLAG = "--serve"
"""The option of ``benchhand mcp`` a registration ends with when the install asked for the serve beside it."""
PI_PROJECT_FILE = ".pi/mcp.json"
"""Pi's project file, relative to the project's root."""
PI_AGENT_DIR_VARIABLE = "PI_CODING_AGENT_DIR"
"""The variable that moves Pi's agent directory, its user ``mcp.json`` with it (module docstring)."""
PI_FILE = "mcp.json"
PI_AGENT_DIR = (".pi", "agent")
USER_FILE = ".claude.json"
DESKTOP_FILE = "claude_desktop_config.json"
CONFIG_DIR_VARIABLE = "CLAUDE_CONFIG_DIR"
"""The variable that moves Claude Code's configuration directory, ``.claude.json`` with it (module docstring)."""
CONFIG_DIR_NAME = ".claude"
SKILL_NAME_PATH = ("benchhand", "SKILL.md")
"""The skill's folder and file below a ``skills`` folder."""
SKILL_PATH = ("skills", "benchhand", "SKILL.md")
"""Where Claude Code finds a skill, below its ``.claude`` folder (https://code.claude.com/docs/en/skills): the
project's ``.claude/skills/<name>/SKILL.md``, and the user's ``~/.claude/skills/<name>/SKILL.md``."""
XDG_CONFIG_VARIABLE = "XDG_CONFIG_HOME"
"""The variable that moves OpenCode's configuration folder (its ``opencode`` folder is in it, else in ``~/.config``)."""
CODEX_HOME_VARIABLE = "CODEX_HOME"
"""The variable that moves Codex's configuration folder, ``config.toml`` and ``agents`` with it."""
STDIO = "stdio"
REMOTE_KEYS = ("type", "url", "headers", "headersHelper", "oauth")
"""The keys of a Claude Code entry that choose or configure a remote transport. An entry with any of them, other
than ``"type": "stdio"``, isn't started as a command."""


@dataclass(frozen=True)
class Layout:
    """Where a host keeps what install writes, as ``/``-separated paths: the project's file, agents folder and skills
    folder below the project's root; the user's configuration folder below the home folder (or in the variable
    ``moved_by`` when that is set and absolute) with the config file and agents folder below it; and the user's
    skills folder below the home folder."""

    project_file: str
    project_agents: str
    project_skills: str
    user_folder: str
    user_file: str
    user_agents: str
    user_skills: str
    moved_by: str | None = None
    moved_below: tuple[str, str] | None = None
    """A variable and a folder name: the user's folder is that folder in the variable's absolute path, when it is set
    (OpenCode keeps its files in ``opencode`` of ``XDG_CONFIG_HOME``, else of ``~/.config``)."""
    skills_in_user_folder: bool = False
    """The user's skills folder is ``user_skills`` below the user's configuration folder, whichever way it moved."""


LAYOUTS: Mapping[Harness, Layout] = {
    Harness.codex: Layout(
        ".codex/config.toml",
        ".codex/agents",
        ".agents/skills",
        ".codex",
        "config.toml",
        "agents",
        ".agents/skills",
        CODEX_HOME_VARIABLE,
    ),
    Harness.opencode: Layout(
        "opencode.json",
        ".opencode/agents",
        ".opencode/skills",
        ".config/opencode",
        "opencode.json",
        "agents",
        "skills",
        moved_below=(XDG_CONFIG_VARIABLE, "opencode"),
        skills_in_user_folder=True,
    ),
    Harness.kiro: Layout(
        ".kiro/settings/mcp.json",
        ".kiro/agents",
        ".kiro/skills",
        ".kiro",
        "settings/mcp.json",
        "agents",
        ".kiro/skills",
    ),
}


def _user_folder(layout: Layout, places: HostPlaces) -> Path | None:
    """The user's configuration folder of ``layout``: the variable's absolute path when it is set, else the folder
    below the home. None for a relative variable, which names no folder the install can be sure the host reads, or
    for no home."""
    moved = places.environ.get(layout.moved_by) if layout.moved_by else None
    if moved:
        folder = Path(moved)
        return folder if folder.is_absolute() else None
    if layout.moved_below is not None and (base := places.environ.get(layout.moved_below[0])):
        folder = Path(base)
        return folder / layout.moved_below[1] if folder.is_absolute() else None
    return None if places.home is None else places.home.joinpath(*layout.user_folder.split("/"))


def _laid_out(layout: Layout, scope: Scope, places: HostPlaces, *, project: str, user: str) -> Path | None:
    """``project`` below the project's root, or ``user`` below the user's configuration folder, by ``scope``; None
    when that base is unknown."""
    if scope is Scope.project:
        root = places.project_root
        return None if root is None else root.joinpath(*project.split("/"))
    base = _user_folder(layout, places)
    return None if base is None else base.joinpath(*user.split("/"))


def agents_folder(harness: Harness, scope: Scope, places: HostPlaces) -> Path | None:
    """The folder of ``harness``'s agent profiles for ``scope``, or None for a host that gets none or when its folder
    is unknown (as ``config_file``)."""
    layout = LAYOUTS.get(harness)
    if layout is None:
        return None
    return _laid_out(layout, scope, places, project=layout.project_agents, user=layout.user_agents)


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


def holds_project(folder: Path) -> bool:
    """Whether ``benchhand mcp --project folder`` can start: ``folder``'s ``benchhand.toml``, with links resolved, is a
    regular file inside it. The file isn't read. A folder without it is still one a host's project file may lie in."""
    try:
        root = folder.resolve()
        marker = (root / PROJECT_MARKER).resolve()
        return marker.is_relative_to(root) and marker.is_file()
    except (OSError, RuntimeError, ValueError):  # ValueError: a path that holds a NUL
        return False


def desired_entry(executable: Path, project_root: Path | None, *, serve: bool = False) -> dict[str, object]:
    """The ``command`` and ``args`` that start ``benchhand mcp``, with ``--project`` for a project registration and
    then ``--serve`` when ``serve`` is set, so the server starts the bound project's serve beside it. ``project_root``
    is None for a registration that names no folder: the server then binds to the project the agent opens."""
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
    relative ``CLAUDE_CONFIG_DIR``, ``PI_CODING_AGENT_DIR`` or ``CODEX_HOME``, or no project for a project
    registration. Claude Desktop has only the user's file."""
    if harness is Harness.claude_desktop:
        return desktop_file(places)
    if harness is Harness.pi:
        return pi_file(scope, places)
    layout = LAYOUTS.get(harness)
    if layout is not None:
        return _laid_out(layout, scope, places, project=layout.project_file, user=layout.user_file)
    if scope is Scope.project:
        return None if places.project_root is None else places.project_root / PROJECT_FILE
    return user_file(places)


def pi_file(scope: Scope, places: HostPlaces) -> Path | None:
    """Pi's ``mcp.json`` for ``scope``: the project's ``.pi/mcp.json``, or the user's, in ``PI_CODING_AGENT_DIR``
    when that is set, else in ``~/.pi/agent``. None for no project or no home, or for a relative
    ``PI_CODING_AGENT_DIR``, which names no file the install can be sure Pi reads."""
    if scope is Scope.project:
        return (
            None if places.project_root is None else places.project_root.joinpath(*PI_PROJECT_FILE.split("/"))
        )
    moved = places.environ.get(PI_AGENT_DIR_VARIABLE)
    if moved:
        folder = Path(moved)
        return folder / PI_FILE if folder.is_absolute() else None
    return None if places.home is None else places.home.joinpath(*PI_AGENT_DIR, PI_FILE)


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
    Desktop and Pi) or when its folder is unknown: no project for a project install, no home, or a relative
    ``CLAUDE_CONFIG_DIR``. The user's folder is ``skills`` in ``CLAUDE_CONFIG_DIR`` when that is set, else in
    ``~/.claude`` (module docstring)."""
    layout = LAYOUTS.get(harness)
    if layout is not None:
        return _skill_in(layout, scope, places)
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


def _skill_in(layout: Layout, scope: Scope, places: HostPlaces) -> Path | None:
    """The skill file of a host with a ``Layout``: below the project's root, or below the home folder."""
    if scope is Scope.project:
        root = places.project_root
        return None if root is None else root.joinpath(*layout.project_skills.split("/"), *SKILL_NAME_PATH)
    if layout.skills_in_user_folder:
        base = _user_folder(layout, places)
        return None if base is None else base.joinpath(*layout.user_skills.split("/"), *SKILL_NAME_PATH)
    home = places.home
    return None if home is None else home.joinpath(*layout.user_skills.split("/"), *SKILL_NAME_PATH)


def file_label(path: Path, home: Path | None) -> str:
    """How a finding or a report names a host's file: ``~/...`` below ``home``, else the absolute path. The folder
    of a project registration is the user's own, so it is shown whole (FR-065)."""
    if home is not None and path.is_relative_to(home):
        return f"~/{path.relative_to(home).as_posix()}"
    return str(path)
