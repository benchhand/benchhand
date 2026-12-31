# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand install --harness X [--user|--project DIR] [--serve] [--dry-run]`` (spec 009, FR-003; spec 41, FR-003; bead
bhn-dvcjf.9).

The command runs the admin tool ``harness.install`` through the chain on surface ``cli`` and prints its envelope
through ``print_envelope``. The tool holds the work: it merges the ``benchhand`` server into the host's own MCP
configuration. The command parses the arguments and decides the scope:

- ``--project DIR`` is a registration for that project, and starts ``benchhand mcp --project DIR``. The folder is
  resolved as ``benchhand mcp`` resolves it (``edge.resolve_server_project``): one whose ``benchhand.toml`` is a
  regular file inside it. Any other folder is the refusal of FR-011, ``cli.project_required``, and nothing is
  written; one that holds the prototype's layout is the edge's ``project.old_layout`` first.
- Every host but Claude Desktop, with neither option, is a registration for the working directory, as FR-011 says a
  project command takes it, and the same refusal outside a project. Codex's project file is ``.codex/config.toml``
  (read only for a trusted project), OpenCode's is ``opencode.json`` and Kiro's is ``.kiro/settings/mcp.json``. Pi's project file is ``.pi/mcp.json``, and ``--user``
  writes ``~/.pi/agent/mcp.json``; Pi reads the project file only once the user trusts the project, which the
  result's next action says.
- Claude Code also gets the bootstrap skill, ``SKILL.md`` in the project's ``.claude/skills/benchhand/`` or, for
  ``--user``, in the user's ``skills`` folder of Claude Code's configuration directory. Codex, OpenCode and Kiro get
  it in their own skills folders, and one agent profile for each role in their agents folders (``harness.hosts``,
  ``harness.agents``). Claude Desktop and Pi get neither. A profile that differs from what an earlier install wrote
  is a refusal (``harness.profile_edited``) unless ``--force`` replaces it; its old bytes are kept either way.
- ``--user``, or no option for Claude Desktop, which has only a user-level file, is the host's user configuration.
- Giving both options is a usage error, exit 2.
- ``--serve`` registers ``benchhand mcp --serve``, so the host's server starts the bound project's ``benchhand
  serve`` beside it, on ``127.0.0.1`` (bead bhn-bwoeb)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

import typer
from benchhand_contracts import Envelope
from benchhand_contracts.models.harness.install_schema import Harness, InstallResult, Scope

from benchhand.cli.edge import PROJECT_OPTION, Edge, JsonOption, LimitOption
from benchhand.cli.output import print_envelope

TOOL = "harness.install"
USAGE_EXIT = 2

HarnessOption = Annotated[
    Harness,
    typer.Option(
        "--harness",
        metavar="HOST",
        help="The agent host: claude-code, claude-desktop, pi, codex, opencode or kiro.",
    ),
]
UserOption = Annotated[
    bool, typer.Option("--user", help="Register in the host's user configuration, for every project.")
]
InstallProjectOption = Annotated[
    Path | None,
    typer.Option(
        PROJECT_OPTION,
        metavar="DIR",
        help=(
            "Register for this project folder, which holds benchhand.toml; the host starts benchhand mcp on it. "
            "Default for every host but claude-desktop: the working directory."
        ),
    ),
]
DryRunOption = Annotated[bool, typer.Option("--dry-run", help="Show the change and write nothing.")]
ServeOption = Annotated[
    bool,
    typer.Option(
        "--serve",
        help="Register benchhand mcp --serve: the server starts the project's benchhand serve beside it.",
    ),
]

ForceOption = Annotated[
    bool,
    typer.Option(
        "--force",
        help=(
            "Replace an agent profile that differs from what an earlier install wrote, such as one you edited; "
            "its old bytes are kept in the agents folder's .benchhand/recovered/."
        ),
    ),
]

_VERBS = {
    (False, "created"): "created",
    (False, "updated"): "updated",
    (False, "unchanged"): "unchanged",
    (True, "created"): "would create",
    (True, "updated"): "would update",
    (True, "unchanged"): "unchanged",
}


def scope_of(harness: Harness, *, user: bool, project: Path | None) -> Scope:
    """The scope the options name: ``--project`` is the project's, ``--user`` the user's, and neither is the
    working directory's project for every host but Claude Desktop and the user's for Claude Desktop. Both is a usage
    error."""
    if user and project is not None:
        raise typer.BadParameter("give --user or --project DIR, not both")
    if project is not None or (harness is not Harness.claude_desktop and not user):
        return Scope.project
    return Scope.user


def _show_change(envelope: Envelope) -> str:
    """The change in one line, the entry the host will start, and the bootstrap skill's and each agent profile's
    change on a line of its own."""
    result = InstallResult.model_validate(envelope.payload)
    verb = _VERBS[(result.dry_run, result.change.value)]
    started = " ".join([result.registration.command, *result.registration.args])
    text = f"{verb} {result.config_file}: benchhand starts `{started}`\n"
    if result.skill is not None:
        text += f"{_VERBS[(result.dry_run, result.skill.change.value)]} {result.skill.file}: the bootstrap skill\n"
    for agent in result.agents or []:
        text += f"{_VERBS[(result.dry_run, agent.change.value)]} {agent.file}: an agent profile\n"
    return text


def install(  # noqa: PLR0913  (each command takes --limit, --project and --json)
    ctx: typer.Context,
    harness: HarnessOption,
    user: UserOption = False,
    project: InstallProjectOption = None,
    dry_run: DryRunOption = False,
    serve: ServeOption = False,
    force: ForceOption = False,
    limit: LimitOption = None,
    json_output: JsonOption = False,
) -> None:
    """Register benchhand with an agent host.

    The host then starts `benchhand mcp`. Adds one `benchhand` server to the host's own configuration and keeps
    everything else in it. For Claude Code, Codex, OpenCode and Kiro it also writes the bootstrap skill, one file, and
    leaves every other skill alone; for the last three it writes one agent profile for each role too. A second run
    changes nothing, and a file that isn't valid JSON (TOML for Codex) is refused untouched. An agent profile that
    differs from what an earlier install wrote, such as one you edited, is refused untouched too, unless you give
    --force, which replaces it and keeps its old bytes."""
    edge = ctx.find_object(Edge)
    if edge is None:
        raise typer.Exit(USAGE_EXIT)
    scope = scope_of(harness, user=user, project=project)
    if scope is Scope.project:
        edge.require_project(project, tool=TOOL, as_json=json_output)
    else:
        edge.check_project_given(project)
    arguments = json.dumps(
        {
            "harness": harness.value,
            "scope": scope.value,
            "dry_run": dry_run,
            "serve": serve,
            "force": force,
        }
    ).encode()
    envelope = edge.call(TOOL, arguments)
    raise typer.Exit(
        print_envelope(envelope, command="install", as_json=json_output, home=edge.home, show=_show_change)
    )
