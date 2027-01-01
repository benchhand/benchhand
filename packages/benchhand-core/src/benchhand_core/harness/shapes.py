# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What the ``benchhand`` entry of each host looks like, and where in the host's file it lies (bead bhn-spbi9).

Claude Code, Claude Desktop and Pi share one shape, described in ``hosts``. The three hosts added in contract 0.5.0
each have their own, read from their documentation and not from memory:

- Codex CLI and app, https://developers.openai.com/codex/mcp ("Connect Codex to an MCP server") and
  https://developers.openai.com/codex/config-reference. TOML: a ``[mcp_servers.<id>]`` table of ``config.toml``, in
  ``~/.codex`` (``$CODEX_HOME``) for the user and ``.codex/config.toml`` for a trusted project. A stdio server is
  ``command`` and ``args``; ``startup_timeout_sec`` (default 10) and ``tool_timeout_sec`` (default 60) are the
  server's own limits, and ``startup_timeout_ms`` is "an alias for ``startup_timeout_sec`` in milliseconds". The
  keys of a remote server are ``url``, ``auth``, ``bearer_token_env_var``, ``http_headers``, ``env_http_headers``,
  ``http_headers_helper``, ``oauth_resource``, ``oauth`` and ``scopes``. ``enabled = false`` turns a server off.
  The first start of ``benchhand mcp`` can take longer than 10 s, so install writes 120 s for both timeouts.
- OpenCode, https://opencode.ai/docs/mcp-servers ("Config" and "Timeouts"). JSON: ``mcp.servers.<name>`` of
  ``opencode.json``, with ``type: "local"`` and ``command``, which is the executable followed by its arguments in
  one array. ``disabled: true`` turns a server off. ``timeout.startup`` of the server, or ``mcp.timeout.startup`` for
  all, is in milliseconds and defaults to 30 s. A remote server has ``url``, ``headers`` and ``oauth``.
- Kiro CLI, https://kiro.dev/docs/mcp/configuration/. JSON: the ``mcpServers`` object of ``.kiro/settings/mcp.json``
  for a workspace and of ``~/.kiro/settings/mcp.json`` for the user, a stdio server as ``command`` and ``args``.
  ``disabled: true`` turns a server off. A remote server has ``url``, ``headers``, ``oauth`` and ``oauthScopes``.

A ``Shape`` holds those differences as data and four small functions, so the merge, the doctor's checks and the
install's result read any host the same way."""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from benchhand_contracts.models.harness.install_schema import Harness

from benchhand_core.harness.hosts import SERVERS_KEY, desired_entry, entry_command, remote_keys

__all__ = [
    "CODEX_FLOOR_SECONDS",
    "DEFAULT_SHAPE",
    "OPENCODE_STARTUP_DEFAULT_MS",
    "Shape",
    "finite_number",
    "shape_of",
]

CODEX_FLOOR_SECONDS = 120
"""The ``startup_timeout_sec`` and ``tool_timeout_sec`` install writes for Codex, and the least doctor accepts."""
OPENCODE_STARTUP_DEFAULT_MS = 30_000
"""OpenCode's startup timeout when no setting names one (its docs, "Timeouts"), and the least doctor accepts."""
_CODEX_REMOTE = (
    "url",
    "auth",
    "bearer_token_env_var",
    "http_headers",
    "env_http_headers",
    "http_headers_helper",
    "oauth_resource",
    "oauth",
    "scopes",
)
_KIRO_REMOTE = ("url", "headers", "oauth", "oauthScopes")
_OPENCODE_REMOTE = ("url", "headers", "oauth")
_OPENCODE_LOCAL = "local"

Entry = dict[str, object]
"""The entry install writes: plain JSON values, whatever the file's format."""


def _present(keys: tuple[str, ...]) -> Callable[[Mapping[str, object]], list[str]]:
    """The function that lists which of ``keys`` an entry holds, in ``keys``' order."""

    def present(entry: Mapping[str, object]) -> list[str]:
        return [key for key in keys if key in entry]

    return present


def _plain(executable: Path, project_root: Path | None, serve: bool) -> Entry:
    return desired_entry(executable, project_root, serve=serve)


def _same(entry: Entry, _existing: Mapping[str, object] | None) -> Entry:
    return entry


@dataclass(frozen=True)
class Shape:
    """One host's entry: where the servers object lies in the file (``servers``), whether the file is TOML, which
    ``(key, value)`` of an entry turns the server off (``off``), the aliases of a key install writes (``aliases``)
    and that key (``alias_of``), the key that sets the directory the host starts the server in (``cwd``, None for a
    host that has none), and the four functions that differ: ``desired`` makes the entry to write, ``settle`` keeps a larger timeout the
    user already set, ``command`` reads the program and arguments back, and ``remote`` names the keys that choose a
    transport other than a started command."""

    servers: tuple[str, ...] = (SERVERS_KEY,)
    toml: bool = False
    off: tuple[str, bool] = ("enabled", False)
    aliases: tuple[str, ...] = ()
    alias_of: str | None = None
    cwd: str | None = "cwd"
    desired: Callable[[Path, Path | None, bool], Entry] = _plain
    settle: Callable[[Entry, Mapping[str, object] | None], Entry] = _same
    command: Callable[[Mapping[str, object]], tuple[str, list[str]] | None] = entry_command
    remote: Callable[[Mapping[str, object]], list[str]] = remote_keys

    def says_off(self, entry: object) -> bool:
        """Whether ``entry`` is an object that holds the host's off switch, in the one value the host reads as off."""
        key, value = self.off
        return isinstance(entry, dict) and entry.get(key) is value

    def removed(self, existing: Mapping[str, object], entry: Mapping[str, object]) -> tuple[str, ...]:
        """The keys of an ``existing`` entry that install removes when it writes ``entry``: the remote keys that
        ``entry`` doesn't set itself, and the aliases of a key it does."""
        remote = [key for key in self.remote(existing) if key not in entry]
        return (*remote, *(key for key in self.aliases if key in existing))


def finite_number(value: object) -> float | None:
    """``value`` when it is a finite number that isn't a bool, else None: TOML's ``nan`` and ``inf`` are no duration."""
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        return None
    return float(value)


def _whole(number: float) -> int | float:
    return int(number) if number == int(number) else number


def _codex_entry(executable: Path, project_root: Path | None, serve: bool) -> Entry:
    entry = desired_entry(executable, project_root, serve=serve)
    return {**entry, "startup_timeout_sec": CODEX_FLOOR_SECONDS, "tool_timeout_sec": CODEX_FLOOR_SECONDS}


def _codex_settle(entry: Entry, existing: Mapping[str, object] | None) -> Entry:
    """``entry`` with the timeouts the user already set kept where they are larger than the floor: a merge never
    shortens a limit. ``startup_timeout_ms`` counts as the startup timeout it is an alias of."""
    held = existing or {}
    ms = finite_number(held.get("startup_timeout_ms"))
    startup = [finite_number(held.get("startup_timeout_sec")), None if ms is None else ms / 1000]
    tool = finite_number(held.get("tool_timeout_sec"))
    floor = float(CODEX_FLOOR_SECONDS)
    return {
        **entry,
        "startup_timeout_sec": _whole(max([floor, *(value for value in startup if value is not None)])),
        "tool_timeout_sec": _whole(floor if tool is None else max(floor, tool)),
    }


def _opencode_entry(executable: Path, project_root: Path | None, serve: bool) -> Entry:
    started = desired_entry(executable, project_root, serve=serve)
    args = started["args"]
    assert isinstance(args, list)
    return {"type": _OPENCODE_LOCAL, "command": [str(started["command"]), *args]}


def _opencode_command(entry: Mapping[str, object]) -> tuple[str, list[str]] | None:
    """The program and arguments of an OpenCode entry, whose ``command`` is one array of texts, or None."""
    command = entry.get("command")
    if not isinstance(command, list) or not command or not all(isinstance(each, str) for each in command):
        return None
    return command[0], list(command[1:])


def _opencode_remote(entry: Mapping[str, object]) -> list[str]:
    """``type`` unless it is ``local``, and each of the keys of a remote server that the entry holds."""
    found = ["type"] if entry.get("type", _OPENCODE_LOCAL) != _OPENCODE_LOCAL else []
    return [*found, *(key for key in _OPENCODE_REMOTE if key in entry)]


_SHAPES: Mapping[Harness, Shape] = {
    Harness.codex: Shape(
        servers=("mcp_servers",),
        toml=True,
        aliases=("startup_timeout_ms",),
        alias_of="startup_timeout_sec",
        desired=_codex_entry,
        settle=_codex_settle,
        remote=_present(_CODEX_REMOTE),
    ),
    Harness.opencode: Shape(
        servers=("mcp", "servers"),
        off=("disabled", True),
        cwd=None,
        desired=_opencode_entry,
        command=_opencode_command,
        remote=_opencode_remote,
    ),
    Harness.kiro: Shape(off=("disabled", True), remote=_present(_KIRO_REMOTE)),
}
DEFAULT_SHAPE = Shape()
"""The shape of Claude Code, Claude Desktop and Pi."""


def shape_of(harness: Harness) -> Shape:
    """The shape of ``harness``'s entry: Claude Code, Claude Desktop and Pi share the default."""
    return _SHAPES.get(harness, DEFAULT_SHAPE)
