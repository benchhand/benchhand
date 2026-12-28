# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The drift check of the read-only subcommands (spec 009, FR-049, FR-051; research R3; SC-009): the table of
``benchhand.cli.readonly`` against the capability catalogue's ``role: read-only-adapter`` entries and against the
shipped ``registry.json``."""

from __future__ import annotations

import json

from benchhand.cli.readonly import READ_ONLY_COMMANDS, RETIRED_ON_V8, V8_READ_ONLY_COMMANDS
from benchhand_core.middleware.registry import REGISTRY_FILE, REGISTRY_FOLDER
from capability_catalogue.catalogue import load_catalogue
from capability_catalogue.cli import CATALOGUE_FILE, REPO_ROOT

FR_049 = {
    "inspect",
    "measure",
    "parts list",
    "parts show",
    "diff",
    "view",
    "docs",
    "standards search",
    "standards show",
    "docset list",
    "docset show",
    "docset unknowns",
    "docset preview",
}
"""The thirteen commands FR-049 lists, written out so that a change of the table or of the catalogue fails here."""


def _adapters() -> dict[str, dict[str, object]]:
    """The catalogue's read-only adapters, by command name."""
    catalogue = load_catalogue(REPO_ROOT / CATALOGUE_FILE)
    return {
        command["name"]: command for command in catalogue.cli if command.get("role") == "read-only-adapter"
    }


def test_the_table_lists_each_command_of_fr_049() -> None:
    assert {" ".join(words) for words in READ_ONLY_COMMANDS} == FR_049


V8_KEPT = {"diff", "versions", "verify", "machine list", "machine show"}
"""The read-only commands design-v8.7 §13 keeps on a v8 project, written out (``verify`` arrives with M4.7)."""


def test_the_tables_match_the_catalogues_read_only_adapters() -> None:
    """Each adapter of the catalogue is a command of one table or both, and names the tool of each, in the order
    FR-049's table, then the v8 table: ``diff`` names model.diff and version.diff."""
    adapters = _adapters()
    assert set(adapters) == FR_049 | V8_KEPT
    for words in {*READ_ONLY_COMMANDS, *V8_READ_ONLY_COMMANDS}:
        adapter = adapters[" ".join(words)]
        assert adapter["access"] == "read", words
        tools = [tool for tool in (READ_ONLY_COMMANDS.get(words), V8_READ_ONLY_COMMANDS.get(words)) if tool]
        if not tools:
            # unavailable until its writer exists: the catalogue must not yet name a tool for it
            assert "mcp" not in adapter, words
        else:
            assert adapter["mcp"] == tools, words


def test_the_v8_table_keeps_what_design_v8_7_keeps_and_retires_the_rest_of_fr_049() -> None:
    assert {" ".join(words) for words in V8_READ_ONLY_COMMANDS} == V8_KEPT
    assert {" ".join(words) for words in RETIRED_ON_V8} == FR_049 - V8_KEPT


def test_every_v8_tool_is_a_read_tool_the_v8_registry_serves() -> None:
    registry = json.loads((REGISTRY_FOLDER / REGISTRY_FILE).read_bytes())
    descriptors = {entry["descriptor"]["name"]: entry["descriptor"] for entry in registry["tools"]}
    for tool in V8_READ_ONLY_COMMANDS.values():
        assert (descriptors[tool]["access"], descriptors[tool].get("v8_layout")) == ("read", True), tool


def test_the_only_unavailable_command_is_docset_preview() -> None:
    assert {" ".join(words) for words, tool in READ_ONLY_COMMANDS.items() if tool is None} == {
        "docset preview"
    }


def test_every_listed_tool_the_registry_holds_is_read() -> None:
    registry = json.loads((REGISTRY_FOLDER / REGISTRY_FILE).read_bytes())
    access = {entry["descriptor"]["name"]: entry["descriptor"]["access"] for entry in registry["tools"]}
    tools = {tool for tool in READ_ONLY_COMMANDS.values() if tool is not None}
    held = {name: access[name] for name in sorted(tools & set(access))}
    assert held
    assert set(held.values()) == {"read"}
