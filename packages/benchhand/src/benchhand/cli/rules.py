# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand rules compile [ROOT]`` (spec 009, FR-043 to FR-045; research R9).

The command runs the admin tool ``rules.compile`` through the chain on surface ``cli`` and prints its envelope
through ``print_envelope``, with the stdout, stderr and exit code of FR-064: a missing or unpinned compile tool is an
``infra.celcheck.*`` error and exits 2. The tool holds the work, spec 002's one compile operation; the command only
names the root. A relative ``ROOT`` is the user's path from the working directory, so the command makes it absolute
before the call. With no ``ROOT`` the command compiles the project's own ``rules/``."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated, Any

import typer
from benchhand_contracts import Envelope
from benchhand_core.cel.bundle import PROJECT_LISTS

from benchhand.cli.edge import Edge, JsonOption, LimitOption, ProjectOption
from benchhand.cli.output import print_envelope

TOOL = "rules.compile"
PROJECT_RULES = PROJECT_LISTS
"""The folder of a project's own rule lists, which ``rules compile`` takes by default."""

rules = typer.Typer(no_args_is_help=True, help="Compile rule lists.")


@rules.callback()
def rules_callback() -> None:
    """Compile rule lists."""


def _show_bundles(envelope: Envelope) -> str:
    """One line for each list compiled: the list, its bundle and the bundle's digest."""
    payload: Any = envelope.payload
    return "".join(
        f"compiled {item['file']} -> {item['bundle']} (sha256 {item['sha256']})\n"
        for item in payload["bundles"]
    )


@rules.command("compile")
def rules_compile(  # noqa: PLR0913  (each command takes --limit, --project and --json)
    ctx: typer.Context,
    root: Annotated[
        Path | None,
        typer.Argument(
            metavar="ROOT",
            help="The folder that holds the rule lists: a provider's, or a project's rules/ (default).",
        ),
    ] = None,
    limit: LimitOption = None,
    project: ProjectOption = None,
    json_output: JsonOption = False,
) -> None:
    """Compile each rule list under ROOT with spec 002's compile tool. Each list gets its bundle beside it, a policy
    provider's as a project's own in rules/, as a host load writes them. A missing or unpinned compile tool exits 2
    and writes nothing."""
    edge = ctx.find_object(Edge)
    if edge is None:
        raise typer.Exit(2)
    if root is None:
        # the default root is the project's, so a run outside a project is the refusal of FR-011
        folder = edge.require_project(project, tool=TOOL, as_json=json_output) / PROJECT_RULES
    else:
        edge.check_project_given(project)
        folder = root.absolute()
    envelope = edge.call(TOOL, json.dumps({"root": str(folder)}).encode())
    raise typer.Exit(
        print_envelope(
            envelope, command="rules compile", as_json=json_output, home=edge.home, show=_show_bundles
        )
    )
