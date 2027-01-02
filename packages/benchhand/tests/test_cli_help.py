# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The CLI's command list (spec 009 FR-001) and help text (FR-012)."""

import inspect

import typer.main
from benchhand.cli import cli_app as app
from benchhand.cli.app import version
from capability_catalogue.catalogue import load_catalogue
from capability_catalogue.cli import CATALOGUE_FILE, REPO_ROOT
from typer.testing import CliRunner


def _catalogued() -> dict[str, set[str]]:
    """Each top-level command the capability catalogue declares, with the status of each of its entries."""
    catalogue = load_catalogue(REPO_ROOT / CATALOGUE_FILE)
    found: dict[str, set[str]] = {}
    for entry in catalogue.cli:
        if entry.get("role") == "provider":
            continue  # a provider's subcommand is mounted under its name for a project, so the static app has none
        found.setdefault(entry["name"].split()[0], set()).add(entry["status"])
    return found


def test_top_level_commands_are_the_catalogue_s_commands() -> None:
    """FR-001, from the capability catalogue rather than a list kept here: every command it marks built is
    registered, and every registered command is one it declares and hasn't dropped."""
    group = typer.main.get_group(app)
    listed = {name for name, command in group.commands.items() if not command.hidden}
    catalogued = _catalogued()
    built = {name for name, statuses in catalogued.items() if "built" in statuses}
    assert built and built <= listed
    assert {name for name in listed if catalogued.get(name, {"dropped"}) <= {"dropped"}} == set()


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
