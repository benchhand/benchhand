# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The tools ``benchhand mcp`` lists and the commands the CLI mounts agree with the capability catalogue, and each has
its cases (bead bhn-axlq1; spec 017, User Story 2). A tool or command that lands without a catalogue entry, or a
tool without its two stdio cases (``api/test_server_tools.py``), or a command without its result case
(``test_cli_wide.py``), fails here by name."""

from __future__ import annotations

from capability_catalogue.catalogue import load_catalogue
from capability_catalogue.cli import CATALOGUE_FILE, REPO_ROOT
from test_cli_wide import JSON_RESULTS, LEAVES
from test_server_stdio import v8_view
from test_server_tools import CASES


def test_the_listed_tools_and_the_mounted_commands_are_the_catalogues_and_each_has_its_cases() -> None:
    catalogue = load_catalogue(REPO_ROOT / CATALOGUE_FILE)
    served = set(v8_view())
    mounted = {" ".join(words) for words in LEAVES}
    tools = {tool["name"] for tool in catalogue.tools if tool["status"] != "dropped"}
    commands = {command["name"] for command in catalogue.cli if command["status"] != "dropped"}
    built_tools = {tool["name"] for tool in catalogue.tools if tool["status"] == "built"}
    built_commands = {command["name"] for command in catalogue.cli if command["status"] == "built"}

    assert {
        "tools the catalogue lacks": sorted(served - tools),
        "built tools the server doesn't list": sorted(built_tools - served),
        "tools with no cases": sorted(served - set(CASES)),
        "cases of no listed tool": sorted(set(CASES) - served),
        "commands the catalogue lacks": sorted(mounted - commands),
        "built commands the app doesn't mount": sorted(built_commands - mounted),
        "commands with no result case": sorted(mounted - {" ".join(words) for words in JSON_RESULTS}),
        "result cases of no mounted command": sorted({" ".join(words) for words in JSON_RESULTS} - mounted),
    } == {
        "tools the catalogue lacks": [],
        "built tools the server doesn't list": [],
        "tools with no cases": [],
        "cases of no listed tool": [],
        "commands the catalogue lacks": [],
        "built commands the app doesn't mount": [],
        "commands with no result case": [],
        "result cases of no mounted command": [],
    }
