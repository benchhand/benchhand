# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The tools ``benchhand mcp`` lists and the commands the CLI mounts agree with the capability catalogue (bead
bhn-axlq1; spec 017, User Story 2). A tool or command that lands without a catalogue entry, or a built one that
the surface doesn't have, fails here by name. Each tool's and command's cases are parametrized from the registry and the
app (``api/test_server_tools.py``, ``test_cli_wide.py``), so a new one gets cases, or fails their collection."""

from __future__ import annotations

import pytest
from capability_catalogue.catalogue import load_catalogue
from capability_catalogue.cli import CATALOGUE_FILE, REPO_ROOT
from test_cli_wide import LEAVES
from test_server_stdio import v8_view

pytestmark = pytest.mark.eval_smoke


def _command(name: str) -> str:
    """The mounted command a catalogue entry names: an entry like ``doctor --warm`` is an option of ``doctor``."""
    return name.split(" --", 1)[0]


def test_the_listed_tools_and_the_mounted_commands_are_the_catalogues() -> None:
    catalogue = load_catalogue(REPO_ROOT / CATALOGUE_FILE)
    served = set(v8_view())
    mounted = {" ".join(words) for words in LEAVES}
    tools = {tool["name"] for tool in catalogue.tools if tool["status"] != "dropped"}
    commands = {_command(command["name"]) for command in catalogue.cli if command["status"] != "dropped"}
    built_tools = {tool["name"] for tool in catalogue.tools if tool["status"] == "built"}
    built_commands = {_command(command["name"]) for command in catalogue.cli if command["status"] == "built"}

    assert {
        "tools the catalogue lacks": sorted(served - tools),
        "built tools the server doesn't list": sorted(built_tools - served),
        "commands the catalogue lacks": sorted(mounted - commands),
        "built commands the app doesn't mount": sorted(built_commands - mounted),
    } == {
        "tools the catalogue lacks": [],
        "built tools the server doesn't list": [],
        "commands the catalogue lacks": [],
        "built commands the app doesn't mount": [],
    }
