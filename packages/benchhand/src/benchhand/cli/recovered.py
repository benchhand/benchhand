# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand recovered list|clear`` (design-v8.7 §5 Write plans, Completion; bead bhn-gp6tx.2) [FI-2].

Each command runs one admin tool, ``recovered.list`` or ``recovered.clear``, through the chain, on the project
folder ``--project DIR`` names, or the working directory, and prints its envelope through ``print_envelope``. No MCP
tool lists or clears the slots: cleanup is the user's. The tools hold the work; the command only parses its
arguments."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Annotated, Any

import typer
from benchhand_contracts import Envelope

from benchhand.cli.edge import Edge, JsonOption, LimitOption, ProjectOption
from benchhand.cli.output import print_envelope

recovered = typer.Typer(no_args_is_help=True, help="List and clear the files write plans moved aside.")


@recovered.callback()
def recovered_callback() -> None:
    """List and clear the files write plans moved aside."""


def _call(
    ctx: typer.Context, tool: str, arguments: dict[str, Any], *, project: Path | None, as_json: bool
) -> None:
    edge = ctx.find_object(Edge)
    if edge is None:
        raise typer.Exit(2)
    folder = Path(os.path.realpath(project if project is not None else Path.cwd()))
    envelope = edge.call(tool, json.dumps({"folder": str(folder), **arguments}).encode())
    raise typer.Exit(
        print_envelope(
            envelope, command=f"recovered {ctx.info_name}", as_json=as_json, home=edge.home, show=_show_slots
        )
    )


def _show_slots(envelope: Envelope) -> str:
    """One line for each slot: its file, the path it came from, its direction, its recorded start and the commit that
    holds it, and whether it is the only copy."""
    payload: Any = envelope.payload
    lines: list[str] = []
    for slot in payload["slots"]:
        copy = "only copy" if slot["only_copy"] else "a commit holds it"
        lines.append(
            f"{slot['slot']}: {slot['path']}, {slot['direction']}, start {slot['start']}, held by "
            f"{slot['start_held_by']}, {slot['size']} bytes, {slot['at']}, {copy}\n"
        )
    lines.append(f"{len(payload['slots'])} slots, {payload['total_bytes']} bytes\n")
    return "".join(lines)


@recovered.command("list")
def recovered_list(
    ctx: typer.Context,
    limit: LimitOption = None,
    project: ProjectOption = None,
    json_output: JsonOption = False,
) -> None:
    """Show every file a write plan moved aside under .benchhand/recovered/. Writes nothing."""
    _call(ctx, "recovered.list", {}, project=project, as_json=json_output)


@recovered.command("clear")
def recovered_clear(  # noqa: PLR0913  (each command takes --limit, --project and --json)
    ctx: typer.Context,
    plan_id: Annotated[
        str | None,
        typer.Argument(metavar="PLAN", help="The plan whose files to delete, as recovered list names it."),
    ] = None,
    all_plans: Annotated[bool, typer.Option("--all", help="Delete the files of every plan.")] = False,
    limit: LimitOption = None,
    project: ProjectOption = None,
    json_output: JsonOption = False,
) -> None:
    """Delete the files one write plan moved aside, or with --all every plan's, with their records."""
    arguments: dict[str, Any] = {"all": all_plans}
    if plan_id is not None:
        arguments["plan_id"] = plan_id
    _call(ctx, "recovered.clear", arguments, project=project, as_json=json_output)
