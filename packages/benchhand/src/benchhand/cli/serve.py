# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand serve [--project DIR] [--open] [--port N]``: the launcher of the preview host (spec 009, FR-003;
bead bhn-dvcjf.10).

The command parses its arguments and hands over to :mod:`benchhand_core.preview.host`. Its project is bound by the
server's rule, a folder whose ``benchhand.toml`` is a regular file inside it (``edge.SERVER_RULE_COMMANDS``), and
outside one it is refused with ``cli.project_required``, exit 1. A project that doesn't open, as
``inspect_project`` judges it with nothing written, and a port that can't be bound are refused with their finding,
exit 1. Otherwise it prints the index's URL on stdout, opens it in the default browser with ``--open``, and serves
until Ctrl-C, then exits 0."""

from __future__ import annotations

import webbrowser
from pathlib import Path
from typing import Annotated

import typer
from benchhand_contracts import Envelope, Finding
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction, EnvelopeStatus
from benchhand_core.project.open import Refused

from benchhand.cli.edge import PROJECT_OPTION, Edge, LimitOption
from benchhand.cli.output import NO_PROVIDER, print_envelope

ServeProjectOption = Annotated[
    Path | None,
    typer.Option(
        PROJECT_OPTION,
        metavar="DIR",
        help="The project folder, which holds benchhand.toml; default: the working directory.",
    ),
]
OpenOption = Annotated[bool, typer.Option("--open", help="Open the index in the default browser.")]
PortOption = Annotated[
    int | None,
    typer.Option(
        "--port",
        metavar="N",
        min=1,
        max=65535,
        help="The port on 127.0.0.1 to listen on; default: a free one.",
    ),
]
COMMAND = "serve"
OPEN_TOOL = "project.open"
USAGE_EXIT = 2


def serve(
    ctx: typer.Context,
    project: ServeProjectOption = None,
    open_browser: OpenOption = False,
    port: PortOption = None,
    limit: LimitOption = None,
) -> None:
    """Serve the viewers and reports of the kept builds on 127.0.0.1.

    Prints the URL of the index, which lists the saved versions; each file is served read-only until Ctrl-C."""
    edge = ctx.find_object(Edge)
    if edge is None:
        raise typer.Exit(USAGE_EXIT)
    root = edge.require_project(project, tool=OPEN_TOOL, as_json=False)
    from benchhand_core.preview.host import PreviewHost, start  # noqa: PLC0415  (the host loads only for this command)

    host = start(root, 0 if port is None else port)
    if not isinstance(host, PreviewHost):
        raise typer.Exit(print_envelope(_not_started(host), command=COMMAND, as_json=False, home=edge.home))
    typer.echo(host.url)
    if open_browser and not webbrowser.open(host.url):
        typer.echo(f"{COMMAND}: no browser could be opened; open {host.url} yourself", err=True)
    host.serve()
    raise typer.Exit(0)


def _not_started(why: Refused | Finding) -> Envelope:
    """The envelope of a host that didn't start: an open's refusal that names the ``project.open`` call that goes on
    is ``refused`` with that call as its next action; any other refusal of the open, and a port that can't be bound,
    is an ``error`` with its finding. Either exits 1."""
    if isinstance(why, Refused) and why.next_arguments is not None:
        action = EnvelopeNextAction(
            tool=OPEN_TOOL,
            arguments=dict(why.next_arguments),
            reason="Open the project with project.open, then run benchhand serve again.",
            needs_user=True,
        )
        return Envelope(
            status=EnvelopeStatus.refused,
            warm=True,
            warm_reason=NO_PROVIDER,
            reason="the preview host didn't start: the project doesn't open",
            findings=[why.finding],
            next_actions=[action],
        )
    finding = why.finding if isinstance(why, Refused) else why
    return Envelope(
        status=EnvelopeStatus.error,
        warm=True,
        warm_reason=NO_PROVIDER,
        findings=[finding],
        next_actions=[],
    )
