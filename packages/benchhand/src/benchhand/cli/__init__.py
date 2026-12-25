# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The benchhand CLI package: `main` is the console script, `app` the Typer app (spec 009)."""

import sys
from collections.abc import Sequence
from pathlib import Path

import typer

from benchhand.cli.app import app as cli_app
from benchhand.cli.edge import (
    Edge,
    EdgeFailed,
    Host,
    Invocation,
    UsageFailed,
    build_edge,
    parse_limit_options,
    print_config_findings,
    read_invocation,
    require_known_limits,
    require_readable_settings,
    require_valid_cli_limits,
)
from benchhand.cli.output import print_edge_failure, print_envelope, print_usage_failure
from benchhand.cli.readonly import edge_rows, file_rows, retired_refusal, with_read_only

SERVER_COMMAND = ("mcp",)
"""The command whose edge is the MCP server's (``build_edge(server=True)``)."""


def _mounted(edge: Edge) -> typer.Typer:
    """The app of a built edge: the read-only subcommands of its registry, and the subcommands of the providers its
    host discovered (spec 010, FR-051). The mount module imports this package's edge, so it is imported here, not at
    the top: importing it first would meet this package half built."""
    from benchhand.provider_commands import provider_mount, with_providers  # noqa: PLC0415

    return with_providers(with_read_only(cli_app, edge_rows(edge)), provider_mount(edge))


def _close(edge: Edge) -> None:
    """End what the run still holds: a server's job thread, and the provider processes of its hosts."""
    edge.close()


def _help_app(project: Path | None, host: Host) -> typer.Typer:
    """The app that help is printed for: the read-only and provider subcommands of a registry the edge could build,
    none when it can't be built. The edge's own diagnostics aren't printed."""
    try:
        edge = build_edge(project, host)
    except EdgeFailed:
        return cli_app
    try:
        return _mounted(edge)
    finally:
        _close(edge)


def main(args: Sequence[str] | None = None) -> None:
    """Run the CLI on ``args``, the command line without the program name (default: ``sys.argv``). The edge is
    built once here, before any command runs, and every command gets it as the context object (FR-013). Help
    runs no command, so it prints what Typer prints, with no edge diagnostics. The read-only subcommands (FR-049)
    are added for each run: the command line is read with the ones the registry file names, and run, or shown in
    help, with the ones the built registry holds, so a tool that isn't built gives no subcommand."""
    argv = list(sys.argv[1:] if args is None else args)
    host = Host.current()
    from benchhand.provider_commands import provisional  # noqa: PLC0415  (see _mounted)

    named = provisional(with_read_only(cli_app, file_rows(host.registry_folder)), argv)
    invocation = read_invocation(named, argv)
    if invocation.help:
        _help_app(invocation.project, host)(args=argv, prog_name="benchhand")
        return
    home = host.resolved_home()
    try:
        edge = build_edge(
            invocation.project,
            host,
            parse_limit_options(invocation.limits),
            server=invocation.command == SERVER_COMMAND,
            command=invocation.command,
        )
    except EdgeFailed as failed:
        raise SystemExit(_failure_exit(failed, invocation, home)) from None
    # From here on the host is the run's: every exit, a refused setting's included, closes it.
    try:
        _require_settings(edge, invocation, home)
        _refuse_retired(edge, invocation)
        _mounted(edge)(args=argv, obj=edge, prog_name="benchhand")
    finally:
        _close(edge)


def _require_settings(edge: Edge, invocation: Invocation, home: Path | None) -> None:
    """The edge's checks before dispatch, for the command the parser resolved (``Invocation.command``): each
    ``--limit`` names a limit in its range, and every setting that exists can be read and applied, unless the command
    reports the settings itself; then each other configuration finding on stderr. A refusal exits as
    ``_failure_exit`` says."""
    try:
        require_valid_cli_limits(edge)
        require_readable_settings(edge, invocation.command)
        require_known_limits(edge, invocation.command)
    except EdgeFailed as failed:
        raise SystemExit(_failure_exit(failed, invocation, home)) from None
    print_config_findings(edge, invocation.command)


def _refuse_retired(edge: Edge, invocation: Invocation) -> None:
    """Refuse, before dispatch, an FR-049 command that 0.3.0 doesn't keep, run on a v8 project: its ``refused``
    envelope, and exit 1. Any other command goes on (``readonly.retired_refusal``)."""
    refusal = retired_refusal(edge, invocation.command)
    if refusal is not None:
        command = " ".join(invocation.command)
        raise SystemExit(print_envelope(refusal, command=command, as_json=invocation.json, home=edge.home))


def _failure_exit(failed: EdgeFailed, invocation: Invocation, home: Path | None) -> int:
    """Print an edge failure before dispatch and give its exit code, 2 (FR-064). A usage error of the edge, such as a
    malformed ``--limit``, prints its finding on stderr and nothing on stdout. Any other prints its finding on stderr
    and, with ``--json`` as the command that runs parsed it, one error envelope on stdout."""
    if isinstance(failed, UsageFailed):
        return print_usage_failure(str(failed), failed.findings, home=home)
    return print_edge_failure(str(failed), failed.findings, as_json=invocation.json, home=home)


__all__ = ["cli_app", "main"]
