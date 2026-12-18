# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The benchhand CLI package: `main` is the console script, `app` the Typer app (spec 009)."""

import sys
from collections.abc import Sequence

from benchhand.cli.app import app as cli_app
from benchhand.cli.edge import (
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


def main(args: Sequence[str] | None = None) -> None:
    """Run the CLI on ``args``, the command line without the program name (default: ``sys.argv``). The edge is
    built once here, before any command runs, and every command gets it as the context object (FR-013). Help
    runs no command, so it builds no edge and prints what Typer prints, with no edge diagnostics."""
    argv = list(sys.argv[1:] if args is None else args)
    invocation = read_invocation(cli_app, argv)
    if invocation.help:
        cli_app(args=argv, prog_name="benchhand")
        return
    host = Host.current()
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
    cli_app(args=argv, obj=edge, prog_name="benchhand")


__all__ = ["cli_app", "main"]
