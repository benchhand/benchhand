# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand replay --resume|--abort`` (design-v8.7 §5 Write plans; bead bhn-y0fx9).

The command runs the tool ``write.replay`` through the chain, on the project folder ``--project DIR`` names, or
the working directory, and prints its envelope through ``print_envelope``. It finishes the write plan that a kill or a
conflict left interrupted: ``--resume`` carries it to its target and ``--abort`` goes back, and exactly one is given,
since the tool takes no default direction. An agent calls the same tool over MCP on its open project. The tool
holds the work; the command only parses its arguments."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Annotated

import typer
from benchhand_contracts import Envelope

from benchhand.cli.edge import Edge, JsonOption, LimitOption, ProjectOption
from benchhand.cli.output import print_envelope

TOOL = "write.replay"


def _show(envelope: Envelope) -> str:
    """What the replay did: the direction, and the commit the head names once the plan finished."""
    payload = envelope.payload
    if not isinstance(payload, dict) or not payload["finished"]:
        return ""
    return f"{payload['direction']}: finished, the head is {payload['to']}\n"


def replay(  # noqa: PLR0913  (the two directions, plus the options every command takes)
    ctx: typer.Context,
    resume: Annotated[
        bool, typer.Option("--resume", help="Finish the interrupted write plan: reach its target.")
    ] = False,
    abort: Annotated[bool, typer.Option("--abort", help="Go back on the interrupted write plan.")] = False,
    limit: LimitOption = None,
    project: ProjectOption = None,
    json_output: JsonOption = False,
) -> None:
    """Finish an interrupted write plan, by --resume or --abort.

    A write plan that a kill or a conflict left interrupted in this worktree blocks every benchhand write until
    then: --resume carries it to its target, --abort puts the files back. A file an editor changed since is kept
    and named, and the plan stays for another replay. Every file it moves aside is kept under
    .benchhand/recovered/. A named save that was interrupted is settled first, whichever flag is given, as every
    benchhand write settles it: the flags choose the direction of the write plan only."""
    if resume == abort:
        raise typer.BadParameter("give exactly one of --resume and --abort", ctx=ctx)
    edge = ctx.find_object(Edge)
    if edge is None:
        raise typer.Exit(2)
    folder = Path(os.path.realpath(project if project is not None else Path.cwd()))
    arguments = {"folder": str(folder), "direction": "resume" if resume else "abort"}
    envelope = edge.call(TOOL, json.dumps(arguments).encode())
    raise typer.Exit(
        print_envelope(envelope, command="replay", as_json=json_output, home=edge.home, show=_show)
    )
