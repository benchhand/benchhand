# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand providers [--all]`` (beads bhn-sdf1k, bhn-3ed7c).

The command runs the admin tool ``provider.list`` through the chain on the project's own provider host and prints its
envelope through ``print_envelope``. The tool holds the work: it lists the providers the project selects, or with
``--all`` every provider found, each with its state (``missing`` or ``unknown``), its subcommands and whether they are
mounted. It starts no provider and runs no program. Outside a project there is no host and no selection, so the command refuses there as the other
commands that work on a project do."""

from __future__ import annotations

import json
from typing import Annotated

import typer
from benchhand_contracts import Envelope
from benchhand_contracts.models.provider.listing_schema import ProviderListing

from benchhand.cli.edge import Edge, JsonOption, LimitOption, ProjectOption
from benchhand.cli.output import print_envelope

TOOL = "provider.list"
USAGE_EXIT = 2
AllOption = Annotated[
    bool,
    typer.Option("--all", help="List every provider found, those the project doesn't select included."),
]


def _show(envelope: Envelope) -> str:
    """One line for each provider: its name, state and commands, then the reason, the fix and why its commands aren't
    mounted."""
    listing = ProviderListing.model_validate(envelope.payload)
    lines: list[str] = []
    for each in listing.providers:
        commands = ", ".join(command.name for command in each.commands) or "none"
        chosen = "" if each.selected else " (not selected)"
        lines.append(f"{each.name} {each.version}: {each.state.value}{chosen}; commands: {commands}\n")
        lines.append(f"  why: {each.reason}\n")
        if each.fix:
            lines.append(f"  fix: {each.fix}\n")
        if each.unmounted:
            lines.append(f"  not mounted: {each.unmounted}\n")
    return "".join(lines) or "no providers\n"


def providers(
    ctx: typer.Context,
    all_providers: AllOption = False,
    limit: LimitOption = None,
    project: ProjectOption = None,
    json_output: JsonOption = False,
) -> None:
    """List the providers and whether each can run.

    Lists the providers the project selects, or with --all every provider found, each with its state and its
    subcommands. missing: something it needs isn't there, and the fix says what to do. unknown: nothing showed more,
    because nothing starts a provider or runs a program here; `benchhand PROVIDER probe` starts one and checks it.
    Works on a project."""
    del limit  # in force through Edge.limits, which main() read before this command ran
    edge = ctx.find_object(Edge)
    if edge is None:
        raise typer.Exit(USAGE_EXIT)
    edge.require_project(project, tool=TOOL, as_json=json_output)
    envelope = edge.call(TOOL, json.dumps({"all": all_providers}).encode())
    raise typer.Exit(
        print_envelope(envelope, command="providers", as_json=json_output, home=edge.home, show=_show)
    )
