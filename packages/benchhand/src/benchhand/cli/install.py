# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand install --harness X [--user|--project DIR] [--dry-run]`` (spec 009, FR-003; spec 41, FR-003; bead
bhn-dvcjf.9).

The command runs the admin tool ``harness.install`` through the chain on surface ``cli`` and prints its envelope
through ``print_envelope``. The tool holds the work: it merges the ``benchhand`` server into the host's own MCP
configuration. The command parses the arguments and decides the scope:

- ``--project DIR`` is a registration for that project, and starts ``benchhand mcp --project DIR``. Outside a
  project, or on a folder with no ``benchhand.toml``, it is the refusal of FR-011, and nothing is written.
- ``--user``, or no option for a host that has only a user-level file, is the host's user configuration.
- Claude Code has both a user and a project file, so it needs one of the two options; giving both, or neither, is a
  usage error, exit 2."""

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
    typer.Option("--harness", metavar="HOST", help="The agent host: claude-code or claude-desktop."),
]
UserOption = Annotated[
    bool, typer.Option("--user", help="Register in the host's user configuration, for every project.")
]
InstallProjectOption = Annotated[
    Path | None,
    typer.Option(
        PROJECT_OPTION,
        metavar="DIR",
        help="Register for this project folder, which holds benchhand.toml; the host starts benchhand mcp on it.",
    ),
]
DryRunOption = Annotated[bool, typer.Option("--dry-run", help="Show the change and write nothing.")]

_VERBS = {
    (False, "created"): "created",
    (False, "updated"): "updated",
    (False, "unchanged"): "unchanged",
    (True, "created"): "would create",
    (True, "updated"): "would update",
    (True, "unchanged"): "unchanged",
}


def scope_of(harness: Harness, *, user: bool, project: Path | None) -> Scope:
    """The scope the options name. Claude Code needs exactly one of ``--user`` and ``--project``; a host with only a
    user file takes either, and none."""
    if user and project is not None:
        raise typer.BadParameter("give --user or --project DIR, not both")
    if harness is Harness.claude_code and not user and project is None:
        raise typer.BadParameter("claude-code needs --user or --project DIR")
    return Scope.project if project is not None else Scope.user


def _show_change(envelope: Envelope) -> str:
    """The change in one line, and the entry the host will start on the next."""
    result = InstallResult.model_validate(envelope.payload)
    verb = _VERBS[(result.dry_run, result.change.value)]
    started = " ".join([result.registration.command, *result.registration.args])
    return f"{verb} {result.config_file}: benchhand starts `{started}`\n"


def install(  # noqa: PLR0913  (each command takes --limit, --project and --json)
    ctx: typer.Context,
    harness: HarnessOption,
    user: UserOption = False,
    project: InstallProjectOption = None,
    dry_run: DryRunOption = False,
    limit: LimitOption = None,
    json_output: JsonOption = False,
) -> None:
    """Register benchhand with an agent host.

    The host then starts `benchhand mcp`. Adds one `benchhand` server to the host's own configuration and keeps
    everything else in it. A second run changes nothing, and a file that isn't valid JSON is refused untouched."""
    edge = ctx.find_object(Edge)
    if edge is None:
        raise typer.Exit(USAGE_EXIT)
    scope = scope_of(harness, user=user, project=project)
    if scope is Scope.project:
        edge.require_project(project, tool=TOOL, as_json=json_output)
    else:
        edge.check_project_given(project)
    arguments = json.dumps({"harness": harness.value, "scope": scope.value, "dry_run": dry_run}).encode()
    envelope = edge.call(TOOL, arguments)
    raise typer.Exit(
        print_envelope(envelope, command="install", as_json=json_output, home=edge.home, show=_show_change)
    )
