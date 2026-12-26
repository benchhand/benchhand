# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A tool's schema promises no argument the defaults refuse (bead bhn-04j49; the limits re-measure of bead
bhn-3muc.1, section 1.5).

``chain.max_arguments_bytes`` bounds the whole call in bytes, and ``server.max_request_bytes`` bounds the JSON-RPC
request that carries it. A string whose schema allows more characters than the chain admits is a promise the chain
breaks before the tool runs. Each case builds the longest call the schema allows from ASCII text, the least a
character takes, and puts it through the chain's parser and the server's request bound, at their defaults."""

from __future__ import annotations

import json
from collections.abc import Iterator
from importlib.resources import files
from typing import Any

import pytest
from benchhand_core.config.limits import REGISTRY
from benchhand_core.middleware.limits import ENTRIES as CHAIN
from benchhand_core.middleware.parse import ArgumentBounds, parse_arguments

TOOLS = files("benchhand_contracts") / "tools"
CHAIN_BOUND = CHAIN["chain.max_arguments_bytes"].default
REQUEST_BOUND = next(e for e in REGISTRY.entries() if e.name == "server.max_request_bytes").default
ENVELOPE_BYTES = 1024
"""What a JSON-RPC request holds beside the call's arguments: the version, the id, the method and the tool's name."""


def _inputs() -> Iterator[tuple[str, dict[str, Any]]]:
    for entry in sorted(TOOLS.iterdir(), key=lambda item: item.name):
        if entry.name.endswith(".input.schema.json"):
            yield entry.name.removesuffix(".input.schema.json"), json.loads(entry.read_text(encoding="utf-8"))


def _longest(schema: dict[str, Any]) -> dict[str, str]:
    """The longest ASCII value of each top-level string property that has a ``maxLength``."""
    properties = schema.get("properties", {})
    return {
        name: "a" * spec["maxLength"]
        for name, spec in properties.items()
        if isinstance(spec, dict) and isinstance(spec.get("maxLength"), int)
    }


TOOL_NAMES = [name for name, schema in _inputs() if _longest(schema)]


@pytest.mark.parametrize("tool", TOOL_NAMES)
def test_the_longest_call_a_schema_allows_is_within_the_default_bounds(tool: str) -> None:
    schema = dict(_inputs())[tool]
    arguments = _longest(schema)

    raw = json.dumps(arguments).encode()
    parsed = parse_arguments(raw, ArgumentBounds(max_bytes=CHAIN_BOUND, max_depth=64))

    assert parsed == arguments
    assert len(raw) + ENVELOPE_BYTES <= REQUEST_BOUND


def test_a_text_the_schema_of_record_edit_allows_is_written_not_refused_for_its_size() -> None:
    schema = dict(_inputs())["record.edit"]
    limit = schema["properties"]["text"]["maxLength"]

    assert len(json.dumps({"path": "a" * 4096, "start": "0" * 64, "text": "a" * limit})) <= CHAIN_BOUND
