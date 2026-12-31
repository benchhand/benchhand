# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand serve [--project DIR] [--open] [--port N]``: the launcher of the preview host (spec 009, FR-003;
bead bhn-dvcjf.10).

The command parses its arguments and hands over to :mod:`benchhand_core.preview.host`. Its project is bound by the
server's rule, a folder whose ``benchhand.toml`` is a regular file inside it (``edge.resolve_server_project``), and
outside one it is refused with ``cli.project_required``, exit 1. A project that doesn't open, as
``inspect_project`` judges it with nothing written, and a port that can't be bound are refused with their finding,
exit 1. Otherwise it prints the companion page's URL on stdout, opens it in the default browser with ``--open`` once the
socket listens, from a thread of its own so a launcher that waits for its browser never holds the host, and serves
until Ctrl-C, then exits 0. A project ``benchhand.toml`` that gives no settings is the open's refusal too, exit 1
(``edge.OPEN_JUDGES_PROJECT_SETTINGS``)."""

from __future__ import annotations

import threading
import webbrowser
from pathlib import Path
from typing import TYPE_CHECKING, Annotated

import typer
from benchhand_contracts import Envelope, Finding
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction, EnvelopeStatus
from benchhand_core.project.open import Refused

from benchhand.cli.edge import PROJECT_OPTION, Edge, LimitOption
from benchhand.cli.output import NO_PROVIDER, print_envelope

if TYPE_CHECKING:
    from benchhand_core.preview.api_diff import Kernel

ServeProjectOption = Annotated[
    Path | None,
    typer.Option(
        PROJECT_OPTION,
        metavar="DIR",
        help="The project folder, which holds benchhand.toml; default: the working directory.",
    ),
]
OpenOption = Annotated[bool, typer.Option("--open", help="Open the companion page in the default browser.")]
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

    Prints the URL of the companion page, which shows the record and the model of the saved versions; the index of the
    kept builds is at /builds. Each file is served read-only until Ctrl-C."""
    edge = ctx.find_object(Edge)
    if edge is None:
        raise typer.Exit(USAGE_EXIT)
    root = edge.require_project(project, tool=OPEN_TOOL, as_json=False)
    from benchhand_core.preview.host import PreviewHost, start  # noqa: PLC0415  (the host loads only for this command)

    host = start(root, 0 if port is None else port, kernel=_kernel(edge), limits=edge.limits)
    if not isinstance(host, PreviewHost):
        raise typer.Exit(print_envelope(_not_started(host), command=COMMAND, as_json=False, home=edge.home))
    typer.echo(host.url)
    if open_browser:
        # The socket listens from ``start`` on, so the browser's request waits in its backlog until ``serve``
        # answers it. A launcher that waits for its browser to exit runs in a thread of its own, so it never holds
        # the host, and Ctrl-C reaches ``serve`` (PR #1407 review r1, P1).
        opener = threading.Thread(target=_open_browser, args=(host.url,), name="serve-open", daemon=True)
        opener.start()
    else:
        opener = None
    host.serve()
    if opener is not None:
        # The launcher has been asked before ``serve`` returns, so a short-lived session still opens its browser;
        # one that hangs is left to the daemon thread after this bounded wait (bhn-ehhwf).
        opener.join(OPEN_JOIN_SECONDS)
    raise typer.Exit(0)


OPEN_JOIN_SECONDS = 10.0
"""How long ``serve`` waits, once it stops, for the browser launcher it started with ``--open``."""


def _kernel(edge: Edge) -> Kernel | None:
    """The kernel the compare route's exact partition runs on: the run's provider host's kernel provider, with a call
    state of its own for each request; None when the run has no provider host."""
    if edge.providers is None:
        return None
    from benchhand_core.kernel.link import HostLink  # noqa: PLC0415  (the host loads only for this command)
    from benchhand_core.middleware import CallState  # noqa: PLC0415
    from benchhand_core.preview.api_diff import Kernel  # noqa: PLC0415

    return Kernel(HostLink(edge.providers), lambda: CallState(descriptor=None, context=edge.context()))


def _open_browser(url: str) -> None:
    if not webbrowser.open(url):
        typer.echo(f"{COMMAND}: no browser could be opened; open {url} yourself", err=True)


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
