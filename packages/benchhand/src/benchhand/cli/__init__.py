# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The benchhand CLI package: `main` is the console script, `app` the Typer app (spec 009)."""

import sys
from collections.abc import Sequence

import typer

from benchhand.cli.app import app as cli_app
from benchhand.cli.edge import (
    EdgeFailed,
    Host,
    build_edge,
    failure_envelope,
    parse_limit_options,
    print_config_findings,
    read_invocation,
    require_known_limits,
    require_readable_settings,
    require_valid_cli_limits,
)


def main(args: Sequence[str] | None = None) -> None:
    """Run the CLI on ``args``, the command line without the program name (default: ``sys.argv``). The edge is
    built once here, before any command runs, and every command gets it as the context object (FR-013). Help
    runs no command, so it builds no edge and prints what Typer prints, with no edge diagnostics."""
    argv = list(sys.argv[1:] if args is None else args)
    invocation = read_invocation(cli_app, argv)
    if invocation.help:
        cli_app(args=argv, prog_name="benchhand")
        return
    try:
        cli_limits = parse_limit_options(invocation.limits)
        edge = build_edge(invocation.project, Host.current(), cli_limits)
        require_valid_cli_limits(edge)
        require_readable_settings(edge, argv)
        require_known_limits(edge, argv)
        print_config_findings(edge, argv)
    except EdgeFailed as failed:
        # An edge failure before dispatch (FR-064): with --json one error envelope on stdout and the finding on
        # stderr, exit 2. A usage error prints nothing on stdout in either mode.
        if invocation.json and not failed.usage:
            typer.echo(failure_envelope(failed).model_dump_json(by_alias=True, exclude_none=True))
        typer.echo(f"error {failed}", err=True)
        for finding in failed.findings:
            typer.echo(f"  {finding.code}: {finding.message}", err=True)
            if finding.action is not None:
                typer.echo(f"  fix: {finding.action}", err=True)
        raise SystemExit(2) from None
    cli_app(args=argv, obj=edge, prog_name="benchhand")


__all__ = ["cli_app", "main"]
