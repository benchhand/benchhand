# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The CLI's command list (spec 009 FR-001) and help text (FR-012)."""

import inspect

import typer.main
from benchhand.cli import cli_app as app
from benchhand.cli.app import version
from typer.testing import CliRunner

# FR-001's top-level commands built so far; each later bead adds its own to this set.
BUILT = {
    "config",
    "debug",
    "doctor",
    "gc",
    "init",
    "install",
    "mcp",
    "recovered",
    "replay",
    "rules",
    "serve",
    "setup",
    "version",
}


def test_top_level_commands_are_fr001_commands_built_so_far() -> None:
    group = typer.main.get_group(app)
    listed = {name for name, command in group.commands.items() if not command.hidden}
    assert listed == BUILT


def test_record_migrate_is_no_command() -> None:
    """`record migrate` was removed (owner, 2026-12-21, bead bhn-g4zs0): the CLI has no `record` group, so the
    words are a usage error, exit 2."""
    result = CliRunner().invoke(app, ["record", "migrate", "hw"])
    assert result.exit_code == 2
    assert "No such command 'record'" in result.output


def test_top_level_help_says_what_each_command_does() -> None:
    result = CliRunner().invoke(app, ["--help"])
    assert result.exit_code == 0
    summary = inspect.getdoc(version)
    assert summary
    assert any(" version " in line and summary in line for line in result.output.splitlines()), result.output
