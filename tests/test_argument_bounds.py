# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A tool's schema promises no argument the defaults refuse (bead bhn-04j49; the limits re-measure of bead
bhn-3muc.1, section 1.5).

``chain.max_arguments_bytes`` bounds the whole call in bytes, and ``server.max_request_bytes`` bounds the JSON-RPC
request that carries it. A string whose schema allows more characters than the chain admits is a promise the chain
breaks before the tool runs. The guarantee is for a call sent as UTF-8 JSON that escapes only what JSON requires,
as an MCP client's serialiser sends it: there a character takes at most 6 bytes, a control character's ``\\u``
escape, so each case builds the longest call the schema allows from such characters and puts it through the chain's
parser and the server's request bound, at their defaults. The calls over stdio, with real writes, are
``packages/benchhand/tests/api/test_argument_bounds_stdio.py``."""

from __future__ import annotations

import json
from collections.abc import Iterator
from importlib.resources import files
from typing import Any

import jsonschema
import pytest
from benchhand_core.config.limits import REGISTRY
from benchhand_core.middleware.limits import ENTRIES as CHAIN
from benchhand_core.middleware.parse import ArgumentBounds, parse_arguments

TOOLS = files("benchhand_contracts") / "tools"
CHAIN_BOUND = CHAIN["chain.max_arguments_bytes"].default
REQUEST_BOUND = next(e for e in REGISTRY.entries() if e.name == "server.max_request_bytes").default
ENVELOPE_BYTES = 1024
"""What a JSON-RPC request holds beside the call's arguments: the version, the id, the method and the tool's name."""
WIDEST = "\x01"
"""The character that takes the most bytes as JSON with only the escapes JSON requires: ``\\u0001``, 6 bytes."""
WIDEST_BYTES = 6


def _inputs() -> Iterator[tuple[str, dict[str, Any]]]:
    for entry in sorted(TOOLS.iterdir(), key=lambda item: item.name):
        if entry.name.endswith(".input.schema.json"):
            yield entry.name.removesuffix(".input.schema.json"), json.loads(entry.read_text(encoding="utf-8"))


def _sent(arguments: dict[str, Any]) -> bytes:
    """``arguments`` as an MCP client sends them: UTF-8 JSON with non-ASCII characters unescaped."""
    return json.dumps(arguments, ensure_ascii=False, separators=(",", ":")).encode()


def _held(raw: bytes, arguments: dict[str, Any]) -> None:
    """``raw``, the call ``arguments``, is admitted by the chain's parser and fits the request bound."""
    parsed = parse_arguments(raw, ArgumentBounds(max_bytes=CHAIN_BOUND, max_depth=64))
    assert parsed == arguments
    assert len(raw) + ENVELOPE_BYTES <= REQUEST_BOUND


def _longest(schema: dict[str, Any]) -> dict[str, str]:
    """The widest value of each top-level string property that has a ``maxLength`` and no pattern."""
    properties = schema.get("properties", {})
    return {
        name: WIDEST * spec["maxLength"]
        for name, spec in properties.items()
        if isinstance(spec, dict) and isinstance(spec.get("maxLength"), int) and "pattern" not in spec
    }


TOOL_NAMES = [name for name, schema in _inputs() if _longest(schema)]


@pytest.mark.parametrize("tool", TOOL_NAMES)
def test_the_widest_strings_a_schema_allows_are_within_the_default_bounds(tool: str) -> None:
    arguments = _longest(dict(_inputs())[tool])
    raw = _sent(arguments)

    assert len(raw) >= WIDEST_BYTES * sum(map(len, arguments.values()))
    _held(raw, arguments)


def _valid(tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """``arguments``, checked against ``tool``'s input schema, so the case is a call the schema allows."""
    jsonschema.validate(arguments, dict(_inputs())[tool])
    return arguments


def test_the_longest_record_edit_call_is_within_the_default_bounds() -> None:
    schema = dict(_inputs())["record.edit"]["properties"]
    arguments = _valid(
        "record.edit",
        {
            "path": WIDEST * schema["path"]["maxLength"],
            "start": "0" * 64,
            "text": WIDEST * schema["text"]["maxLength"],
        },
    )

    _held(_sent(arguments), arguments)


def test_the_longest_record_write_decision_call_is_within_the_default_bounds() -> None:
    schema = dict(_inputs())["record.write_decision"]
    properties, defs = schema["properties"], schema["$defs"]
    affects = defs["project.decision.ProjectDecisionAffects"]["maxLength"]
    arguments = _valid(
        "record.write_decision",
        {
            "op_id": "7" + "Z" * 25,
            "decision_id": "DR-999",
            "sha256": "f" * 64,
            "title": WIDEST * properties["title"]["maxLength"],
            "body": WIDEST * properties["body"]["maxLength"],
            "status": "proposed",
            "supersedes": [f"DR-{number:03d}" for number in range(properties["supersedes"]["maxItems"])],
            "affects": [
                f"{number:03d}" + WIDEST * (affects - 3)
                for number in range(properties["affects"]["maxItems"])
            ],
            "slug": "a" * properties["slug"]["maxLength"],
        },
    )

    _held(_sent(arguments), arguments)
