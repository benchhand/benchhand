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
    UsageFailed,
    build_edge,
    parse_limit_options,
    print_config_findings,
    read_invocation,
    require_known_limits,
    require_readable_settings,
    require_valid_cli_limits,
)
from benchhand.cli.output import print_edge_failure, print_usage_failure
from benchhand.cli.readonly import file_rows, registry_rows, with_read_only


def _mounted(edge: Edge) -> typer.Typer:
    """The app of a built edge: the read-only subcommands of its registry, and the subcommands of the providers its
    host discovered (spec 010, FR-051). The mount module imports this package's edge, so it is imported here, not at
    the top: importing it first would meet this package half built."""
    from benchhand.provider_commands import provider_mount, with_providers  # noqa: PLC0415

    return with_providers(with_read_only(cli_app, registry_rows(edge.registry)), provider_mount(edge))


def _close(edge: Edge) -> None:
    """End the provider processes the run's host still holds, if it has a host."""
    if edge.providers is not None:
        edge.providers.close()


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
        cli_limits = parse_limit_options(invocation.limits)
        edge = build_edge(invocation.project, host, cli_limits)
        require_valid_cli_limits(edge)
        require_readable_settings(edge, argv)
        require_known_limits(edge, argv)
        print_config_findings(edge, argv)
    except UsageFailed as failed:
        # A usage error of the edge, such as a malformed --limit: the finding on stderr, nothing on stdout, exit 2
        # (FR-064).
        raise SystemExit(print_usage_failure(str(failed), failed.findings, home=home)) from None
    except EdgeFailed as failed:
        # An edge failure before dispatch: the finding on stderr, with --json, as the command that runs parsed it,
        # one error envelope on stdout, and exit 2 (FR-064).
        raise SystemExit(
            print_edge_failure(str(failed), failed.findings, as_json=invocation.json, home=home)
        ) from None
    try:
        _mounted(edge)(args=argv, obj=edge, prog_name="benchhand")
    finally:
        _close(edge)


__all__ = ["cli_app", "main"]
