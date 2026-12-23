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

recovered = typer.Typer(no_args_is_help=True, help="List and clear the files and goals write plans kept.")


@recovered.callback()
def recovered_callback() -> None:
    """List and clear the files and goals write plans kept."""


def _call(
    ctx: typer.Context, tool: str, arguments: dict[str, Any], *, project: Path | None, as_json: bool
) -> None:
    edge = ctx.find_object(Edge)
    if edge is None:
        raise typer.Exit(2)
    folder = Path(os.path.realpath(project if project is not None else Path.cwd()))
    envelope = edge.call(tool, json.dumps({"folder": str(folder), **arguments}).encode())
    show = _show_listed if tool == "recovered.list" else _show_cleared
    raise typer.Exit(
        print_envelope(
            envelope, command=f"recovered {ctx.info_name}", as_json=as_json, home=edge.home, show=show
        )
    )


def _lines(payload: Any) -> list[str]:
    """One line for each slot: its file, the path it came from, its direction, its recorded start and the commit that
    holds it, and whether it is the only copy; then one for each kept goal: its file, its plan, the path it is of,
    its size, and whether that path holds it."""
    lines: list[str] = []
    for slot in payload["slots"]:
        copy = "only copy" if slot["only_copy"] else "a commit holds it"
        lines.append(
            f"{slot['slot']}: {slot['path']}, {slot['direction']}, start {slot['start']}, held by "
            f"{slot['start_held_by']}, {slot['size']} bytes, {slot['at']}, {copy}\n"
        )
    for goal in payload["goals_kept"]:
        path = goal["path"] if goal["path"] is not None else "path unknown"
        state = "installed at its path" if goal["state"] == "installed" else "staged, not at its path"
        lines.append(
            f"{goal['file']}: kept goal of plan {goal['plan_id']}, {path}, {goal['size']} bytes, {state}\n"
        )
    return lines


def _counts(payload: Any) -> str:
    goals = payload["goals_kept"]
    goal_bytes = sum(goal["size"] for goal in goals)
    return f"{len(payload['slots'])} slots, {payload['total_bytes']} bytes; {len(goals)} kept goals, {goal_bytes} bytes"


def _show_listed(envelope: Envelope) -> str:
    """Each slot and kept goal, then their counts."""
    payload: Any = envelope.payload
    return "".join([*_lines(payload), f"{_counts(payload)}\n"])


def _show_cleared(envelope: Envelope) -> str:
    """Each slot and kept goal the clear deleted, then their counts."""
    payload: Any = envelope.payload
    return "".join([*_lines(payload), f"removed {_counts(payload)}\n"])


@recovered.command("list")
def recovered_list(
    ctx: typer.Context,
    limit: LimitOption = None,
    project: ProjectOption = None,
    json_output: JsonOption = False,
) -> None:
    """Show every file a write plan moved aside under .benchhand/recovered/, and every goal it kept there under a
    second name, on a file system with no no-replace rename. Writes nothing."""
    _call(ctx, "recovered.list", {}, project=project, as_json=json_output)


@recovered.command("clear")
def recovered_clear(  # noqa: PLR0913  (each command takes --limit, --project and --json)
    ctx: typer.Context,
    plan_id: Annotated[
        str | None,
        typer.Argument(
            metavar="PLAN", help="The plan whose files and kept goals to delete, as recovered list names it."
        ),
    ] = None,
    all_plans: Annotated[
        bool, typer.Option("--all", help="Delete the files and kept goals of every plan.")
    ] = False,
    limit: LimitOption = None,
    project: ProjectOption = None,
    json_output: JsonOption = False,
) -> None:
    """Delete the files one write plan moved aside, or with --all every plan's, with their records, and the goals
    the plan kept under a second name in .benchhand/recovered/: a kept goal that is staged, not at its path, can be
    the only copy of those bytes. Prints what it removed."""
    arguments: dict[str, Any] = {"all": all_plans}
    if plan_id is not None:
        arguments["plan_id"] = plan_id
    _call(ctx, "recovered.clear", arguments, project=project, as_json=json_output)
