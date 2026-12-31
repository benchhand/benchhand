# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The agent hosts (spec 017 FR-022, FR-026, FR-047; research R12): Claude Code on ``claude-sonnet-5-5``, and Codex
on ``gpt-6.2-sol``, or Pi when Codex can't reach that model (lead question Q6).

Each host gets the benchhand server, through the harness's relay, and its own file editor, with which the agent
authors the v8 source files of its project copy (FR-022; design-v8.7 §14 M1.7, M2.11, M5.6; D20): its shell and
every other tool of its own off, and no inherited project or user hooks, since its home is a fresh folder in the
run's scratch. What the editor changes is judged by path from the trees the harness keeps, never by the tool used.
Launch and resume are fixed argv built from the task's words, the harness's paths and an id the harness chose; no
host output goes into them. ``config_problem`` names what a configuration leaves on, and such a host's runs are
``blocked``.

Each host gets only its own credentials from the harness environment, and the server none (FR-047). The flags and
the stream formats are taken from each host's ``--help`` and documentation, and are untested against a live model:
the host check before the cut confirms them (R12)."""

from __future__ import annotations

import json
import re
import tomllib
import uuid
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from release_eval.agent_log import TREE_FILE, LoadedLog, append, load_log, safe_tool
from release_eval.agent_tasks import registered_tool_ids

SERVER_NAME = "benchhand"
CLAUDE_MODEL = "claude-sonnet-5-5"
SECOND_MODEL = "gpt-6.2-sol"
PI_MODEL = f"openai/{SECOND_MODEL}"
BASE_VARIABLES = ("PATH", "LANG", "LC_ALL", "TERM")
"""The harness variables every host and the server get; HOME and TMPDIR point into the run's scratch."""
CREDENTIALS: Mapping[str, tuple[str, ...]] = {
    "claude": ("ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN"),
    "codex": ("OPENAI_API_KEY", "CODEX_API_KEY"),
    "pi": ("OPENAI_API_KEY",),
}
CODEX_FEATURES_OFF = (
    "shell_tool",
    "unified_exec",
    "hooks",
    "view_image",
    "image_generation",
    "multi_agent_v2",
    "memories",
    "apps",
    "browser_use",
)
"""Codex's own tools and hooks, each turned off in its config."""
CLAUDE_EDITOR = ("Read", "Write", "Edit")
"""Claude Code's file editor: ``Edit`` needs a ``Read`` of the file first."""
CLAUDE_WRITERS = ("Write", "Edit")
"""The tools of Claude Code's editor that write, each naming its file in ``input.file_path``."""
CODEX_EDITOR = ("apply_patch",)
"""Codex's file editor, which its ``file_change`` items show, each change naming its ``path``."""
PI_EDITOR = ("read", "write", "edit")
"""Pi's file editor."""
PI_WRITERS = ("write", "edit")
"""The tools of Pi's editor that write, each naming its file in ``args.path``."""
_TOOL_NAME = re.compile(r"[A-Za-z][\w.:-]{0,79}")


@dataclass(frozen=True)
class RunPaths:
    """One run's folders, all under its own root in the round's scratch, and the id its log entries carry."""

    root: Path
    run: str = field(default_factory=lambda: uuid.uuid4().hex, kw_only=True)

    @property
    def project(self) -> Path:
        return self.root / "project"

    @property
    def sentinel(self) -> Path:
        return self.root / "sentinel"

    @property
    def home(self) -> Path:
        return self.root / "home"

    @property
    def raw(self) -> Path:
        """Raw host and server output: the only place it is written (FR-047)."""
        return self.root / "raw"

    @property
    def tmp(self) -> Path:
        return self.root / "tmp"

    @property
    def log(self) -> Path:
        return self.root / "log.jsonl"

    @property
    def tree(self) -> Path:
        """The last tree the harness kept of the project, for what the agent's editor authored (FR-022)."""
        return self.root / TREE_FILE

    @property
    def session_id(self) -> str:
        """The id the harness gives the host's session, fixed by the run's folder."""
        return str(uuid.uuid5(uuid.NAMESPACE_URL, self.root.as_uri()))

    def note(self, kind: str, **fields: Any) -> None:
        """Append an entry of this run to its log."""
        append(self.log, kind, run=self.run, **fields)

    def load(self) -> LoadedLog:
        """The log's entries of this run, with the digest of the bytes they were read from."""
        return load_log(self.log, self.run)

    def make(self) -> None:
        for folder in (self.root, self.home, self.raw, self.tmp):
            folder.mkdir(parents=True, exist_ok=True)
        self.log.touch(0o600)


def _scratch_variables(paths: RunPaths, environ: Mapping[str, str]) -> dict[str, str]:
    base = {name: environ[name] for name in BASE_VARIABLES if name in environ}
    return {**base, "HOME": str(paths.home), "TMPDIR": str(paths.tmp)}


def host_environment(host: str, paths: RunPaths, environ: Mapping[str, str]) -> dict[str, str]:
    """The host's environment: the base variables, a home in scratch and its own credentials, no other host's."""
    own = {name: environ[name] for name in CREDENTIALS[host] if name in environ}
    extra = {"CODEX_HOME": str(paths.home / ".codex")} if host == "codex" else {}
    return {**_scratch_variables(paths, environ), **own, **extra}


def credential_values(environ: Mapping[str, str]) -> tuple[str, ...]:
    """The value of every credential variable of every host that the harness environment holds."""
    names = {name for own in CREDENTIALS.values() for name in own}
    return tuple(environ[name] for name in sorted(names) if environ.get(name))


def server_environment(paths: RunPaths, environ: Mapping[str, str]) -> dict[str, str]:
    """The benchhand server's environment, which the relay starts it with: no credential at all (FR-047)."""
    return _scratch_variables(paths, environ)


@dataclass(frozen=True)
class HostConfig:
    """What a host's configuration leaves on besides the benchhand server."""

    own_tools: tuple[str, ...]
    mcp_servers: tuple[str, ...]
    hooks: tuple[str, ...] = ()


def config_problem(config: HostConfig) -> str | None:
    """Why the configuration doesn't keep the agent to benchhand's tools, or None (FR-022)."""
    if config.own_tools:
        return f"the host's own tools stay on: {', '.join(config.own_tools)}"
    if config.mcp_servers != (SERVER_NAME,):
        return f"the host serves {', '.join(config.mcp_servers) or 'no server'}, not benchhand alone"
    if config.hooks:
        return f"hooks stay on: {', '.join(config.hooks)}"
    return None


@dataclass(frozen=True)
class HostTurn:
    """What one invocation's output stream shows. ``final_text`` stays in memory, for the host check and for
    the decisions a request names (``agent_runner.requested_decisions``); it is never logged."""

    readable: bool
    session: str | None = None
    turns: int = 0
    own_tools: tuple[str, ...] = ()
    listed_tools: tuple[str, ...] | None = None
    final_text: str = ""
    editor_writes: tuple[str | None, ...] = ()
    """The path each write of the host's file editor names, as the host gave it, None for one that names none:
    the runner judges each against the project copy (FR-022), and logs only that."""


def _json_lines(stdout: bytes) -> list[dict[str, Any]] | None:
    """Each line of the stream as a JSON object; None when a line isn't one."""
    events = []
    for line in stdout.decode("utf-8", "replace").splitlines():
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            return None
        if not isinstance(event, dict):
            return None
        events.append(event)
    return events


# Claude Code


def _claude_mcp(relay: Sequence[str], relay_env: Mapping[str, str]) -> dict[str, Any]:
    return {
        "mcpServers": {SERVER_NAME: {"command": relay[0], "args": list(relay[1:]), "env": dict(relay_env)}}
    }


def _claude_flags(paths: RunPaths) -> list[str]:
    return [
        "-p",
        "--output-format",
        "stream-json",
        "--verbose",
        "--model",
        CLAUDE_MODEL,
        "--mcp-config",
        str(paths.home / "mcp.json"),
        "--strict-mcp-config",
        "--tools",
        ",".join(CLAUDE_EDITOR),
        "--allowedTools",
        ",".join((f"mcp__{SERVER_NAME}", *CLAUDE_EDITOR)),
        "--setting-sources",
        "user",
    ]


def _claude_configure(paths: RunPaths, relay: Sequence[str], relay_env: Mapping[str, str]) -> HostConfig:
    (paths.home / "mcp.json").write_text(
        json.dumps(_claude_mcp(relay, relay_env), indent=2), encoding="utf-8"
    )
    flags = _claude_flags(paths)
    own = tuple(
        name for name in flags[flags.index("--tools") + 1].split(",") if name and name not in CLAUDE_EDITOR
    )
    sources = flags[flags.index("--setting-sources") + 1].split(",")
    hooks = tuple(source for source in sources if source in ("project", "local"))
    return HostConfig(own, tuple(_claude_mcp(relay, relay_env)["mcpServers"]), hooks)


def _claude_parse(stdout: bytes) -> HostTurn:
    events = _json_lines(stdout)
    if events is None:
        return HostTurn(readable=False)
    session, turns, own, listed, final, writes = None, 0, [], None, "", []
    for event in events:
        kind = event.get("type")
        if kind == "system" and event.get("subtype") == "init":
            session = event.get("session_id")
            listed = tuple(str(name) for name in event.get("tools", []))
        elif kind == "assistant":
            own += _claude_own_tools(event)
            writes += _claude_writes(event)
        elif kind == "result":
            session = event.get("session_id", session)
            turns = int(event.get("num_turns") or 1)
            final = str(event.get("result") or "")
    return HostTurn(True, session, turns, tuple(own), listed, final, tuple(writes))


def _path_of(arguments: Any, key: str) -> str | None:
    value = arguments.get(key) if isinstance(arguments, dict) else None
    return value if isinstance(value, str) and value else None


def _claude_writes(event: dict[str, Any]) -> list[str | None]:
    """The file each write of Claude Code's editor in an assistant event names."""
    content = (event.get("message") or {}).get("content") or []
    return [
        _path_of(part.get("input"), "file_path")
        for part in content
        if isinstance(part, dict) and part.get("type") == "tool_use" and part.get("name") in CLAUDE_WRITERS
    ]


def _claude_own_tools(event: dict[str, Any]) -> list[str]:
    """The tools an assistant event calls that are neither the benchhand relay's nor the file editor's."""
    content = (event.get("message") or {}).get("content") or []
    names = [
        part.get("name") for part in content if isinstance(part, dict) and part.get("type") == "tool_use"
    ]
    return [
        str(name)
        for name in names
        if not str(name).startswith(f"mcp__{SERVER_NAME}__") and name not in CLAUDE_EDITOR
    ]


# Codex


def _toml(value: Any) -> str:
    """A TOML value: a JSON string or array is a TOML basic string or array."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, Mapping):
        return "{ " + ", ".join(f"{key} = {_toml(item)}" for key, item in value.items()) + " }"
    return json.dumps(value)


def _codex_configure(paths: RunPaths, relay: Sequence[str], relay_env: Mapping[str, str]) -> HostConfig:
    lines = [f"model = {_toml(SECOND_MODEL)}", "", "[features]"]
    lines += [f"{feature} = false" for feature in CODEX_FEATURES_OFF]
    lines += [
        "",
        f"[mcp_servers.{SERVER_NAME}]",
        f"command = {_toml(relay[0])}",
        f"args = {_toml(list(relay[1:]))}",
        f"env = {_toml(dict(relay_env))}",
        "startup_timeout_sec = 120",
        'default_tools_approval_mode = "approve"',
    ]
    config_file = paths.home / ".codex" / "config.toml"
    config_file.parent.mkdir(parents=True, exist_ok=True)
    config_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
    written = tomllib.loads(config_file.read_text(encoding="utf-8"))
    features = written.get("features", {})
    own = tuple(name for name in CODEX_FEATURES_OFF if features.get(name) is not False and name != "hooks")
    hooks = () if features.get("hooks") is False else ("codex hooks",)
    return HostConfig(own, tuple(written.get("mcp_servers", {})), hooks)


def _codex_flags() -> list[str]:
    return [
        "exec",
        "--json",
        "--skip-git-repo-check",
        "--sandbox",
        "workspace-write",
        "--model",
        SECOND_MODEL,
    ]


_CODEX_OWN_ITEMS = {"command_execution": "shell", "web_search": "web_search"}
"""Codex's items of a tool of its own, by tool; a ``file_change`` is its editor's (``CODEX_EDITOR``)."""


def _codex_parse(stdout: bytes) -> HostTurn:
    events = _json_lines(stdout)
    if events is None:
        return HostTurn(readable=False)
    session, turns, own, final, writes = None, 0, [], "", []
    for event in events:
        kind = event.get("type")
        raw_item = event.get("item")
        item: dict[str, Any] = raw_item if isinstance(raw_item, dict) else {}
        if kind == "thread.started":
            session = event.get("thread_id")
        elif kind == "turn.completed":
            turns += 1
        elif kind == "item.completed" and item.get("type") == "agent_message":
            final = str(item.get("text") or "")
        elif kind == "item.completed" and item.get("type") == "file_change":
            writes += _codex_writes(item)
        elif kind == "item.started" and (tool := _codex_own(item)) is not None:
            own.append(tool)
    return HostTurn(True, session, turns, tuple(own), None, final, tuple(writes))


def _codex_own(item: dict[str, Any]) -> str | None:
    """The tool of Codex's own, or of another server, that a started item calls; None for benchhand's or none."""
    if item.get("type") in _CODEX_OWN_ITEMS:
        return _CODEX_OWN_ITEMS[item["type"]]
    if item.get("type") == "mcp_tool_call" and item.get("server") != SERVER_NAME:
        return f"{item.get('server')}.{item.get('tool')}"
    return None


def _codex_writes(item: dict[str, Any]) -> list[str | None]:
    """The file each change of a Codex ``file_change`` item names; one None for an item that lists none."""
    changes = item.get("changes")
    if not isinstance(changes, list) or not changes:
        return [None]
    return [_path_of(change, "path") for change in changes]


# Pi


def _pi_configure(paths: RunPaths, relay: Sequence[str], relay_env: Mapping[str, str]) -> HostConfig:
    servers = _claude_mcp(relay, relay_env)
    (paths.root / ".pi").mkdir(exist_ok=True)
    (paths.root / ".pi" / "mcp.json").write_text(json.dumps(servers, indent=2), encoding="utf-8")
    return HostConfig((), tuple(servers["mcpServers"]))


def _pi_flags(paths: RunPaths) -> list[str]:
    return [
        "-p",
        "--mode",
        "json",
        "--model",
        PI_MODEL,
        "--no-skills",
        "--tools",
        ",".join((f"{SERVER_NAME}*", *PI_EDITOR)),
        "--session-dir",
        str(paths.home / "sessions"),
        "--session-id",
        paths.session_id,
    ]


def _pi_allowed(name: str) -> bool:
    return name.startswith(SERVER_NAME) or name in PI_EDITOR


def _pi_parse(stdout: bytes) -> HostTurn:
    events = _json_lines(stdout)
    if events is None:
        return HostTurn(readable=False)
    session, turns, own, final, writes = None, 0, [], "", []
    for event in events:
        kind = event.get("type")
        if kind == "session":
            session = event.get("id")
        elif kind == "turn_end":
            turns += 1
        elif kind == "tool_execution_start" and not _pi_allowed(str(event.get("toolName", ""))):
            own.append(str(event.get("toolName")))
        elif kind == "tool_execution_start" and event.get("toolName") in PI_WRITERS:
            writes.append(_path_of(event.get("args"), "path"))
        elif kind == "message_end":
            content = (event.get("message") or {}).get("content") or []
            texts = [
                part.get("text", "")
                for part in content
                if isinstance(part, dict) and part.get("type") == "text"
            ]
            final = "".join(texts) or final
    return HostTurn(True, session, turns, tuple(own), None, final, tuple(writes))


# The profiles


@dataclass(frozen=True)
class HostProfile:
    name: str
    configure: Callable[[RunPaths, Sequence[str], Mapping[str, str]], HostConfig]
    launch: Callable[[RunPaths, str], list[str]]
    resume: Callable[[RunPaths, str], list[str]]
    parse: Callable[[bytes], HostTurn]
    fixed_session: bool
    """Whether the harness names the session (``RunPaths.session_id``); else the launch's session is resumed."""
    is_benchhand_tool: Callable[[str], bool] = field(default=lambda name: False)
    editor: tuple[str, ...] = ()
    """The tools of the host's file editor, which FR-022 allows besides benchhand's."""


def _registry_name(name: str) -> bool:
    return name.startswith(SERVER_NAME) or name in {
        spelling for tool in registered_tool_ids() for spelling in (tool, tool.replace(".", "_"))
    }


PROFILES: Mapping[str, HostProfile] = {
    "claude": HostProfile(
        "claude",
        _claude_configure,
        lambda paths, prompt: ["claude", *_claude_flags(paths), "--session-id", paths.session_id, prompt],
        lambda paths, reply: ["claude", *_claude_flags(paths), "--resume", paths.session_id, reply],
        _claude_parse,
        fixed_session=True,
        is_benchhand_tool=lambda name: name.startswith(f"mcp__{SERVER_NAME}__"),
        editor=CLAUDE_EDITOR,
    ),
    "codex": HostProfile(
        "codex",
        _codex_configure,
        lambda paths, prompt: ["codex", *_codex_flags(), prompt],
        lambda paths, reply: ["codex", *_codex_flags(), "resume", "--last", reply],
        _codex_parse,
        fixed_session=False,
        is_benchhand_tool=_registry_name,
        editor=CODEX_EDITOR,
    ),
    "pi": HostProfile(
        "pi",
        _pi_configure,
        lambda paths, prompt: ["pi", *_pi_flags(paths), prompt],
        lambda paths, reply: ["pi", *_pi_flags(paths), reply],
        _pi_parse,
        fixed_session=True,
        is_benchhand_tool=_registry_name,
        editor=PI_EDITOR,
    ),
}
DEFAULT_HOSTS = ("claude", "codex")


def listed_tools(turn: HostTurn) -> tuple[tuple[str, ...], bool]:
    """The tools a host check's launch listed, and whether the host reported them as a field of its stream. A host
    with no such field answers in words, one name per line."""
    if turn.listed_tools is not None:
        return turn.listed_tools, True
    names = (line.strip().strip("-*` ").strip() for line in turn.final_text.splitlines())
    return tuple(name for name in names if _TOOL_NAME.fullmatch(name)), False


def shown_tools(
    profile: HostProfile, names: Iterable[str], structured: bool, secrets: Iterable[str] = ()
) -> str:
    """The listed tools for the console: benchhand's by name, the others by name only when the host reported them
    as a field, else as a count, so that no free host text reaches live diagnostics (FR-047). A name that isn't
    an identifier or holds one of the ``secrets`` shows as ``INVALID_TOOL``."""
    secrets = tuple(secrets)
    names = [safe_tool(name, secrets) for name in names]
    ours = [name for name in names if profile.is_benchhand_tool(name)]
    others = [name for name in names if not profile.is_benchhand_tool(name)]
    shown = ", ".join(ours) or "no benchhand tool"
    if others:
        shown += f"; other tools: {', '.join(others)}" if structured else f"; {len(others)} other tools"
    return shown
