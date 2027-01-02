# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The mount of the providers' subcommands: ``benchhand <provider> <name>`` for each ``cli`` entry a runnable provider
declares (spec 010, FR-051 to FR-054; research R16; critique C3; bead bhn-07u5).

At start the mount reads ``ProviderHost.inspect()``, which starts nothing, and adds one group for each runnable
provider with a command for each entry it kept, the entry's summary as the command's help. The commands come from the
run's registry: an entry whose declared access is ``read`` runs the tool ``provider.cli``, one that declares ``admin``
runs ``provider.cli_admin``, and a registry that doesn't hold the tool gives no command for it. A running command
builds ``{provider, command, args}`` and calls ``Edge.call``, so it passes spec 011's chain on surface ``cli``: the
chain's budget, policy, audit, provenance and outbound steps. The tool body (``benchhand_core.tools.provider_cli``)
takes the lease, chooses the ``outDir`` and calls ``cli/run``; the CLI never reaches the provider itself. An entry
whose declared access differs from the tool's gives ``provider.cli_access_mismatch`` there.

The CLI prints the envelope through the shared printer, and the exit code is its shared table's (spec 009, FR-006): a
start failure, a timeout and a protocol error are ``error`` envelopes with an ``infra.`` finding first, exit 2. This
module keeps no list of codes.

A provider whose name is a core command's is not mounted (spec 009's rule, FR-053, owns the finding): every name
``CORE_COMMANDS`` reserves, registered yet or not, as well as every command and group the app holds. Words after the
command go to the provider, unknown options included; ``--project``, ``--limit``, ``--json`` and ``--allow-unsupported``
are the CLI's own, and ``--`` ends them. ``--allow-unsupported`` lets the host select a FreeCAD the supported list
doesn't hold, whose results are UNKNOWN (spec 015, FR-009, FR-057)."""

from __future__ import annotations

import copy
import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Annotated, Any

import typer
from benchhand_contracts import Envelope
from benchhand_core.middleware import Surface

from benchhand.cli.app import CORE_COMMANDS
from benchhand.cli.edge import Edge, JsonOption, LimitOption, ProjectOption
from benchhand.cli.output import print_envelope

READ_TOOL = "provider.cli"
ADMIN_TOOL = "provider.cli_admin"
TOOLS = {"read": READ_TOOL, "admin": ADMIN_TOOL}
"""The tool each declared access runs under (spec 010, FR-053; spec 011, A-15)."""
AllowUnsupportedOption = Annotated[
    bool,
    typer.Option(
        "--allow-unsupported",
        help=(
            "Run a provider that needs FreeCAD under a FreeCAD the supported list doesn't hold. Its results are "
            "UNKNOWN, never PASS (spec 015, FR-009)."
        ),
    ),
]
"""The CLI's own option of every provider command, as ``doctor`` has it: the host's locator may then select an
``unlisted`` FreeCAD, under which the host makes every verdict UNKNOWN (FR-057)."""
_SETTINGS: dict[str, Any] = {"ignore_unknown_options": True, "allow_extra_args": True}
"""A provider's words reach it as they are: an option the CLI doesn't know is one of them."""


@dataclass(frozen=True)
class MountedCommand:
    """One ``cli`` entry of a provider as a command: its name, the summary that is its help and the tool it runs."""

    name: str
    summary: str
    tool: str


Mount = Mapping[str, Sequence[MountedCommand]]
"""The commands to mount, by provider name, in manifest order."""


def provider_mount(edge: Edge) -> dict[str, list[MountedCommand]]:
    """The commands of every runnable provider of ``edge``'s host: each kept ``cli`` entry whose tool the run's
    registry holds on the CLI surface. Starts nothing (FR-074). Empty when the run has no host, outside a project."""
    if edge.providers is None:
        return {}
    built = edge.registry.view(Surface.cli)
    mount: dict[str, list[MountedCommand]] = {}
    for provider in edge.providers.inspect().providers:
        if provider.authorization != "runnable":
            continue
        commands = [
            MountedCommand(entry.name, entry.summary, TOOLS[entry.access.value])
            for entry in provider.cli
            if TOOLS[entry.access.value] in built
        ]
        if commands:
            mount[provider.name] = commands
    return mount


def with_providers(app: typer.Typer, mount: Mount) -> typer.Typer:
    """A copy of ``app`` with a group for each provider of ``mount``; ``app`` itself is left as it is. A provider whose
    name is already a command or group of ``app``, or a name ``CORE_COMMANDS`` reserves, gets none, so a provider
    never shadows a core command, nor takes the name of one that isn't registered yet."""
    copied = copy.copy(app)
    copied.registered_commands = list(app.registered_commands)
    copied.registered_groups = list(app.registered_groups)
    taken = _taken(app)
    for provider, commands in mount.items():
        if provider in taken:
            continue
        group = typer.Typer(no_args_is_help=True, help=_group_help(provider, commands))
        for each in commands:
            group.command(each.name, help=each.summary, context_settings=_SETTINGS)(
                command_function(provider, each)
            )
        copied.add_typer(group, name=provider)
    return copied


def provisional(app: typer.Typer, argv: Sequence[str]) -> typer.Typer:
    """``app`` plus, when ``argv``'s first word names no command of it, a group of that name with the command of the
    second word, each taking the CLI's own options. It is for reading the command line before the run's project is
    known, which the providers depend on: the parser then finds ``--project``, ``--limit`` and ``--json`` wherever
    they stand. It is never run, so the provider and the command need not exist. A name ``CORE_COMMANDS`` reserves
    gets no group, so the parser reads no command there when the core command isn't registered."""
    if not argv or argv[0].startswith("-") or argv[0] in _taken(app):
        return app
    second = argv[1] if len(argv) > 1 and not argv[1].startswith("-") else None
    return with_providers(app, {argv[0]: [MountedCommand(second, "", READ_TOOL)] if second else []})


def _taken(app: typer.Typer) -> set[str]:
    """The names no provider is mounted under: each command and group of ``app`` and each core command's name."""
    return _names(app) | CORE_COMMANDS


def _names(app: typer.Typer) -> set[str]:
    """The names of the commands and groups registered on ``app``."""
    commands = {
        each.name or (each.callback.__name__ if each.callback else "") for each in app.registered_commands
    }
    return commands | {each.name for each in app.registered_groups if each.name}


def _group_help(provider: str, commands: Sequence[MountedCommand]) -> str:
    listed = "; ".join(f"{each.name}: {each.summary}" if each.summary else each.name for each in commands)
    return f"The {provider} provider's commands. {listed}"


def command_function(provider: str, entry: MountedCommand) -> Callable[..., None]:
    """The command function of ``entry`` of ``provider``: it calls the tool of the entry through the chain and prints
    the envelope, whose exit code is the shared table's."""

    def run(  # noqa: PLR0913 - the CLI's own options of a provider command, each a Typer parameter
        ctx: typer.Context,
        args: Annotated[
            list[str] | None,
            typer.Argument(metavar="[ARGS]...", help="Words for the provider's command, as they are."),
        ] = None,
        project: ProjectOption = None,
        limit: LimitOption = None,
        json_output: JsonOption = False,
        allow_unsupported: AllowUnsupportedOption = False,
    ) -> None:
        del limit  # in force through Edge.limits, which main() read before this command ran
        edge = ctx.find_object(Edge)
        if edge is None:
            raise typer.Exit(2)
        edge.check_project_given(project)
        if allow_unsupported and edge.providers is not None:
            edge.providers.allow_unsupported_freecad()
        arguments = {"provider": provider, "command": entry.name, "args": list(args or [])}
        envelope = edge.call(entry.tool, json.dumps(arguments).encode())
        raise typer.Exit(
            print_envelope(
                envelope,
                command=f"{provider} {entry.name}",
                as_json=json_output,
                home=edge.home,
                show=_output_text,
            )
        )

    run.__doc__ = entry.summary
    return run


def _output_text(envelope: Envelope) -> str:
    """The text of an ``ok`` result's payload: the provider's own ``output``, one JSON document, when it sent any."""
    payload: Any = envelope.payload
    output = payload.get("output") if isinstance(payload, dict) else None
    return "" if output is None else json.dumps(output, indent=2, ensure_ascii=False) + "\n"


__all__ = ["MountedCommand", "provider_mount", "provisional", "with_providers"]
