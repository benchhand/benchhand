# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The drift check of the read-only subcommands (spec 009, FR-049, FR-051; research R3; SC-009): the table of
``benchhand.cli.readonly`` against the capability catalogue's ``role: read-only-adapter`` entries and against the
shipped ``registry.json``."""

from __future__ import annotations

import json

from benchhand.cli.readonly import READ_ONLY_COMMANDS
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


def test_the_table_matches_the_catalogues_read_only_adapters() -> None:
    adapters = _adapters()
    assert set(adapters) == FR_049
    for words, tool in READ_ONLY_COMMANDS.items():
        adapter = adapters[" ".join(words)]
        assert adapter["access"] == "read", words
        if tool is None:
            # unavailable until its writer exists: the catalogue must not yet name a tool for it
            assert "mcp" not in adapter, words
        else:
            assert adapter["mcp"] == [tool], words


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
