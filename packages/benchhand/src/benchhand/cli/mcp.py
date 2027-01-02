# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand mcp [--project DIR] [--serve]``: the launcher of the MCP server on stdio (spec 009, FR-003; spec 014, FR-001;
design-v8.7 §14, M1.7).

``main()`` builds this command's edge as the server's (``build_edge(server=True)``): its session is a
``ServerSession`` bound at start to the ``--project`` folder; otherwise unbound until the root discovery binds a
client root or the working directory that holds a ``benchhand.toml``, or ``project.open`` binds it. A ``--project``
folder that holds none is a start error, exit 2 (spec 014, FR-026). Then it hands over to
``benchhand.server.serve.serve``, whose shutdown ends the process with ``os._exit`` once its cleanup ends or its exit
deadline passes (spec 014, FR-006). With ``--serve``, ``benchhand serve`` runs beside it for the bound project on
``127.0.0.1`` and a free port, its URL on stderr, and ends with it (design-v8.8-m6 §M6.1; bead bhn-bn3w.9.4)."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Annotated

import typer

from benchhand.cli.edge import PROJECT_OPTION, Edge, LimitOption

ServerProjectOption = Annotated[
    Path | None,
    typer.Option(
        PROJECT_OPTION,
        metavar="DIR",
        help="The project folder, which holds benchhand.toml; default: the working directory, when it holds one.",
    ),
]

ServeOption = Annotated[
    bool,
    typer.Option(
        "--serve",
        help="Also run benchhand serve for the bound project on 127.0.0.1 and a free port, until the server ends.",
    ),
]

USAGE_EXIT = 2


def mcp(
    ctx: typer.Context,
    project: ServerProjectOption = None,
    limit: LimitOption = None,
    serve_too: ServeOption = False,
) -> None:
    """Serve the benchhand tools over MCP on stdin and stdout.

    An agent host such as Claude Code starts it as its MCP server."""
    edge = ctx.find_object(Edge)
    if edge is None:
        raise typer.Exit(USAGE_EXIT)
    edge.check_project_given(project)
    from benchhand.metrics import start as start_metrics  # noqa: PLC0415  (the metrics SDK loads only for this command)
    from benchhand.server.serve import serve  # noqa: PLC0415  (the SDK's server loads only for this command)

    def bound_root() -> Path | None:
        binding = edge.session.binding()
        return None if binding is None else binding.root

    metering = start_metrics(bound_root)
    raise typer.Exit(serve(edge, exit=os._exit, signals=True, serve_alongside=serve_too, metering=metering))
