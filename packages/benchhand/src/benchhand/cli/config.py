# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand config list|get|set`` (spec 009, FR-001, FR-054, FR-055, FR-075; research R16).

Each command runs one admin tool, ``config.list``, ``config.get`` or ``config.set``, through the chain, and prints
its envelope through ``print_envelope``, with the stdout, stderr and exit code of FR-064. ``--project DIR`` names the project whose file joins the merge of ``list`` and ``get`` (outside a
project the merge has no project layer), and makes ``set`` write that project's file instead of the user's. The
tools hold the work; the command only parses its arguments."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated, Any

import typer
from benchhand_contracts import Envelope
from benchhand_core.config.tools import refuse_no_project

from benchhand.cli.edge import Edge, JsonOption, LimitOption, ProjectOption, parse_limit_number
from benchhand.cli.output import print_envelope

JSON_SAFE = 2**53 - 1
"""The largest whole number the chain takes in a call's arguments (RFC 8785). A value past it is far past every limit's
ceiling, so the command gives the bound itself and the body refuses it as out of range."""

config = typer.Typer(no_args_is_help=True, help="Read and write the limits in benchhand.toml.")
NAME = Annotated[
    str,
    typer.Argument(
        metavar="NAME", help="The limit's name, <table>.<field>, such as chain.max_arguments_bytes."
    ),
]


@config.callback()
def config_callback() -> None:
    """Read and write the limits in benchhand.toml."""


def _edge(ctx: typer.Context) -> Edge:
    edge = ctx.find_object(Edge)
    if edge is None:
        raise typer.Exit(2)
    return edge


def _call(
    ctx: typer.Context, tool: str, arguments: dict[str, Any], *, project: Path | None, as_json: bool
) -> None:
    """Run ``tool``, print its envelope and leave with its exit code. An explicit ``--project`` that isn't a
    project is one refusal, as an envelope in both modes, before any call: the merge never quietly drops the layer
    the user named. With no ``--project`` the merge is the user's and the defaults outside a project."""
    edge = _edge(ctx)
    command = f"config {ctx.info_name}"
    if project is not None:
        edge.check_project_given(project)
        if edge.project_root is None:
            envelope = refuse_no_project(given=True)
            raise typer.Exit(print_envelope(envelope, command=command, as_json=as_json, home=edge.home))
    envelope = edge.call(tool, json.dumps(arguments).encode())
    raise typer.Exit(
        print_envelope(envelope, command=command, as_json=as_json, home=edge.home, show=_show_limits)
    )


def _show_limits(envelope: Envelope) -> str:
    """One line for each limit of the payload: its value, source, default and range."""
    payload: Any = envelope.payload
    lines: list[str] = []
    for item in payload["limits"]:
        where = f", {item['file']}" if "file" in item else ""
        lines.append(
            f"{item['name']} = {item['value']} ({item['source']}{where}); default {item['default']}, "
            f"range {item['minimum']} to {item['ceiling']} {item['unit']}\n"
        )
    return "".join(lines)


@config.command("list")
def config_list(
    ctx: typer.Context,
    limit: LimitOption = None,
    project: ProjectOption = None,
    json_output: JsonOption = False,
) -> None:
    """Show every limit with its value, default, minimum, ceiling and source. Writes nothing."""
    _call(ctx, "config.list", {}, project=project, as_json=json_output)


@config.command("get")
def config_get(  # noqa: PLR0913  (each command takes --limit, --project and --json)
    ctx: typer.Context,
    name: NAME,
    limit: LimitOption = None,
    project: ProjectOption = None,
    json_output: JsonOption = False,
) -> None:
    """Show one limit with its value, default, minimum, ceiling and source. Writes nothing."""
    _call(ctx, "config.get", {"name": name}, project=project, as_json=json_output)


@config.command("set")
def config_set(  # noqa: PLR0913  (each command takes --limit, --project and --json)
    ctx: typer.Context,
    name: NAME,
    value: Annotated[str, typer.Argument(metavar="VALUE", help="The whole number to write.")],
    limit: LimitOption = None,
    project: ProjectOption = None,
    json_output: JsonOption = False,
) -> None:
    """Write one limit into the user's benchhand.toml, or with --project DIR into that project's. Keeps the file's
    comments and layout, and refuses an unknown name or a value out of range, writing nothing."""
    number = parse_limit_number(value)
    target = "user" if project is None else "project"
    # A value that is no whole number goes to the chain as text, which its input check refuses with a coded finding.
    given: int | str = value if number is None else max(-JSON_SAFE, min(JSON_SAFE, number))
    _call(
        ctx,
        "config.set",
        {"name": name, "value": given, "target": target},
        project=project,
        as_json=json_output,
    )
