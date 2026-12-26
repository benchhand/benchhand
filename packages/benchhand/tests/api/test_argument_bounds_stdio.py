# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The longest ``record.edit`` and ``record.write_decision`` calls their schemas allow reach the tool over stdio at
the default bounds, and the longest text and body are written (bead bhn-04j49; ``tests/test_argument_bounds.py``
holds every tool's widest strings to the bounds). The client sends UTF-8 JSON with only the escapes JSON requires,
the encoding the schemas' bounds are for. Each case asserts the envelope's status and codes, never a message."""

from __future__ import annotations

import hashlib
import json
import shutil
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
from benchhand.cli.edge import build_edge
from test_server_stdio import LAMP_FDM, Client, host

pytestmark = pytest.mark.filterwarnings("ignore:This process .* is multi-threaded:DeprecationWarning")

PART = "parts/LMP-0001/part.toml"
TOO_LARGE = "chain.validation.arguments_too_large"
TOOLS = files("benchhand_contracts") / "tools"
WIDEST = "\x01"
"""Six bytes as JSON, the most a character takes with only the escapes JSON requires."""
FOUR_BYTES = "\U0001f600"
"""Four bytes as UTF-8, unescaped: the most a character a Markdown or TOML text holds takes."""


class Sender(Client):
    """A client whose requests are UTF-8 JSON with non-ASCII characters unescaped, as an MCP SDK's serialiser
    writes them."""

    def send(self, message: dict[str, Any]) -> None:
        self._to_server.write(json.dumps(message, ensure_ascii=False).encode() + b"\n")
        self._to_server.flush()


def _schema(tool: str) -> dict[str, Any]:
    return json.loads((TOOLS / f"{tool}.input.schema.json").read_text(encoding="utf-8"))


def _client(tmp_path: Path) -> tuple[Client, Path]:
    lamp = tmp_path / "lamp-fdm"
    shutil.copytree(LAMP_FDM, lamp)
    client = Sender(build_edge(lamp.resolve(), host(tmp_path, tmp_path), server=True))
    opened = client.call("project.open", {"init": True})
    assert opened["status"] == "ok", opened
    return client, lamp.resolve()


def _codes(envelope: dict[str, Any]) -> list[str]:
    return [finding["code"] for finding in envelope.get("findings", [])]


def test_the_widest_record_edit_call_reaches_the_tool(tmp_path: Path) -> None:
    schema = _schema("record.edit")["properties"]
    client, _lamp = _client(tmp_path)
    arguments = {
        "path": WIDEST * schema["path"]["maxLength"],
        "start": "0" * 64,
        "text": WIDEST * schema["text"]["maxLength"],
    }

    edit = client.call("record.edit", arguments)
    client.end_input()

    assert TOO_LARGE not in _codes(edit)
    assert not any(code.startswith("chain.validation") for code in _codes(edit)), _codes(edit)


def test_the_longest_record_edit_text_of_four_byte_characters_is_written(tmp_path: Path) -> None:
    limit = _schema("record.edit")["properties"]["text"]["maxLength"]
    client, lamp = _client(tmp_path)
    before = (lamp / PART).read_bytes()
    text = before.decode("utf-8") + "# "
    text += FOUR_BYTES * (limit - len(text) - 1) + "\n"

    edit = client.call(
        "record.edit", {"path": PART, "start": hashlib.sha256(before).hexdigest(), "text": text}
    )
    client.end_input()

    assert len(text) == limit
    assert edit["status"] == "ok", _codes(edit)
    assert (lamp / PART).read_text(encoding="utf-8") == text


def test_the_widest_record_write_decision_call_reaches_the_tool(tmp_path: Path) -> None:
    schema = _schema("record.write_decision")
    properties = schema["properties"]
    affects = schema["$defs"]["project.decision.ProjectDecisionAffects"]["maxLength"]
    client, _lamp = _client(tmp_path)
    arguments = {
        "op_id": "7" + "Z" * 25,
        "decision_id": "DR-999",
        "sha256": "f" * 64,
        "title": WIDEST * properties["title"]["maxLength"],
        "body": WIDEST * properties["body"]["maxLength"],
        "status": "proposed",
        "supersedes": [f"DR-{number:03d}" for number in range(properties["supersedes"]["maxItems"])],
        "affects": [
            f"{number:03d}" + WIDEST * (affects - 3) for number in range(properties["affects"]["maxItems"])
        ],
        "slug": "a" * properties["slug"]["maxLength"],
    }

    written = client.call("record.write_decision", arguments)
    client.end_input()

    assert not any(code.startswith("chain.validation") for code in _codes(written)), _codes(written)


def test_the_longest_decision_body_of_four_byte_characters_is_written(tmp_path: Path) -> None:
    limit = _schema("record.write_decision")["properties"]["body"]["maxLength"]
    client, lamp = _client(tmp_path)
    body = FOUR_BYTES * limit

    written = client.call(
        "record.write_decision", {"op_id": "01JFZ8Q4K2M7N3P5R6S8T9V0WX", "title": "Bounds", "body": body}
    )
    client.end_input()

    assert written["status"] == "ok", _codes(written)
    files = [path for path in (lamp / "decisions").rglob("*.md") if body in path.read_text(encoding="utf-8")]
    assert len(files) == 1
