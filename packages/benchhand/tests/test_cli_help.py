# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The CLI's command list (spec 009 FR-001) and help text (FR-012)."""

import re

import typer.main
from benchhand.cli import cli_app as app
from benchhand.flags import RECORD_MIGRATION
from typer.testing import CliRunner

# FR-001's top-level commands built so far; each later bead adds its own to this set.
BUILT = {"config", "debug", "doctor", "record", "rules", "setup", "version"}


def test_top_level_commands_are_fr001_commands_built_so_far() -> None:
    group = typer.main.get_group(app)
    listed = {name for name, command in group.commands.items() if not command.hidden}
    assert listed == BUILT


def test_record_migrate_help_says_experimental_and_names_its_flag() -> None:
    result = CliRunner().invoke(app, ["record", "migrate", "--help"])
    text = re.sub(r"\s+", " ", result.output)
    assert result.exit_code == 0
    assert "experimental" in text.lower()
    assert RECORD_MIGRATION.key in text


def test_top_level_help_says_what_each_command_does() -> None:
    result = CliRunner().invoke(app, ["--help"])
    assert result.exit_code == 0
    assert "Print the benchhand version" in result.output
    assert "Work on a project's design/ record" in result.output
