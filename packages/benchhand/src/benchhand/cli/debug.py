# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand debug call TOOL [JSON]`` (spec 009, FR-046 to FR-048; research R10).

The command calls one tool through the chain as an MCP client does, on surface ``debug``, in process and with no
server: the registry is the edge's own, which ``build_chain`` binds to every tool body. The names it offers are
the tools that surface admits, which leaves out each ``admin`` tool (``ToolRegistry.view``). The chain's own refusal of
a name stays the enforcement.

- An unknown name, or an ``admin`` one, is a usage error: nothing on stdout, the names the surface offers on stderr,
  exit 2.
- The arguments are the positional JSON, or standard input when it is ``-``, and ``{}`` when it is left out. Text
  that isn't JSON is the ``error`` envelope with ``cli.debug.json_invalid`` at the arguments, exit 1; the finding
  gives the position of the fault and never the text. Valid JSON goes to ``Chain.call`` as the bytes given, so a
  schema failure or an over-budget argument is spec 011's own finding. Arguments over the chain's bound aren't
  syntax-checked: a prefix of them says nothing of the whole, so the chain's size finding is what is reported.
- The envelope is printed as ``--json`` or text, and the exit code is the mapping's (FR-048).

A tool that runs as a job answers ``pending``. Waiting for its final result is bhn-mol-rk7c.2's: until it lands the
command prints that envelope on stderr, leaves stdout empty and exits 1, so a job's start is never taken for its
result (STUB(bhn-mol-rk7c.2))."""

from __future__ import annotations

import json
import sys
from typing import Annotated

import typer
from benchhand_contracts import Envelope
from benchhand_contracts.models.common.finding_schema import FindingArgument
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_core.envelope import ResultParts, build
from benchhand_core.middleware import Surface
from benchhand_core.record.finding import argument

from benchhand.cli.edge import Edge, JsonOption, LimitOption, ProjectOption
from benchhand.cli.output import print_envelope, render_json

JSON_INVALID = "cli.debug.json_invalid"
USAGE_EXIT = 2
NO_ARGUMENTS = b"{}"
"""The arguments of a call given none: the empty object."""
JOB_NOT_WAITED = "debug call: the tool started a job, and waiting for its final result isn't built yet"

debug = typer.Typer(no_args_is_help=True, help="Call a tool through the chain, as an MCP client would.")


@debug.callback()
def debug_callback() -> None:
    """Call a tool through the chain, as an MCP client would."""


@debug.command("call")
def debug_call(  # noqa: PLR0913  (each command takes --limit, --project and --json)
    ctx: typer.Context,
    tool: Annotated[str, typer.Argument(metavar="TOOL", help="A tool name the debug surface offers.")],
    arguments: Annotated[
        str | None,
        typer.Argument(metavar="JSON", help="The arguments as JSON, or - for standard input; default {}."),
    ] = None,
    limit: LimitOption = None,
    project: ProjectOption = None,
    json_output: JsonOption = False,
) -> None:
    """Call TOOL with the JSON arguments through the chain, on the debug surface, and print its envelope. A tool
    name that the surface doesn't offer, an admin tool included, exits 2 with the names it does."""
    edge = ctx.find_object(Edge)
    if edge is None:
        raise typer.Exit(USAGE_EXIT)
    edge.check_project_given(project)
    _require_offered(edge, tool)
    raw = _arguments(edge, arguments)
    invalid = _not_json(edge, tool, raw) if len(raw) <= _bound(edge) else None
    if invalid is not None:
        _leave(edge, invalid, json_output)
    envelope = edge.call(tool, raw, surface=Surface.debug)
    if envelope.status is EnvelopeStatus.pending:
        typer.echo(render_json(envelope), err=True)
        typer.echo(JOB_NOT_WAITED, err=True)
        raise typer.Exit(1)
    _leave(edge, envelope, json_output)


def _leave(edge: Edge, envelope: Envelope, as_json: bool) -> None:
    """Print ``envelope`` and exit with its code."""
    raise typer.Exit(
        print_envelope(envelope, command="debug call", as_json=as_json, home=edge.home, show=_show_payload)
    )


def _show_payload(envelope: Envelope) -> str:
    """The payload of an ``ok`` envelope as indented JSON, so the text output shows what the tool returned."""
    if envelope.payload is None:
        return ""
    return json.dumps(envelope.payload, indent=2) + "\n"


def _require_offered(edge: Edge, tool: str) -> None:
    """A usage error unless the debug surface offers ``tool``: the names it does offer on stderr, nothing on stdout."""
    offered = sorted(edge.registry.view(Surface.debug))
    if tool in offered:
        return
    typer.echo("Usage: benchhand debug call [OPTIONS] TOOL [JSON]", err=True)
    typer.echo("", err=True)
    typer.echo("Error: that name is not a tool the debug surface offers. It offers:", err=True)
    for name in offered:
        typer.echo(f"  {name}", err=True)
    raise typer.Exit(USAGE_EXIT)


def _bound(edge: Edge) -> int:
    """The chain's bound on the argument bytes."""
    return edge.limits.values["chain.max_arguments_bytes"].value


def _arguments(edge: Edge, given: str | None) -> bytes:
    """The argument bytes: the positional text, standard input for ``-``, or the empty object. Standard input is read
    to one byte past the chain's own bound, so a stream with no end can't hold the command, and the chain refuses
    what it is given over the bound."""
    if given is None:
        return NO_ARGUMENTS
    if given == "-":
        return sys.stdin.buffer.read(_bound(edge) + 1)
    return given.encode("utf-8", errors="surrogateescape")


def _not_json(edge: Edge, tool: str, raw: bytes) -> Envelope | None:
    """The ``error`` envelope of ``raw`` when it isn't JSON text, else None. The finding names the position of the
    fault, never the text, and the arguments as a whole."""
    try:
        json.loads(raw.decode("utf-8"))
    except UnicodeDecodeError:
        where = "the arguments are not UTF-8 text"
    except json.JSONDecodeError as fault:
        where = f"the arguments are not JSON: {fault.msg} at line {fault.lineno} column {fault.colno}"
    except (ValueError, RecursionError):
        return None  # JSON the parser can't hold, such as a very deep one: the chain's own bound answers it
    else:
        return None
    schema = edge.registry.schemas(tool).input.id
    finding = argument(
        JSON_INVALID,
        FindingArgument(pointer="", schema_path=schema),
        tool,
        f"{where}, so the call was not made",
    )
    return build(ResultParts(status=EnvelopeStatus.error, findings=[finding]))
