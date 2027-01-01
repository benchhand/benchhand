# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A flow stage edited by hand, through ``benchhand mcp`` (bead bhn-b6st8).

In the owner's rc.11 walkthrough the agent rewrote ``benchhand.toml`` whole, ``[flow] stage`` included, and no tool
said the stage hadn't come through ``flow.advance``. The move now records the stage it set, and ``flow.guide`` and
``version.save`` name a stage that differs from it with ``project.stage_edited`` and the way back."""

from __future__ import annotations

import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from benchhand.cli.edge import build_edge
from test_server_build import H2D
from test_server_stdio import LAMP_FDM, Client, host

EDITED = "project.stage_edited"


@pytest.fixture
def lamp(tmp_path: Path) -> Path:
    copy = tmp_path / "lamp-fdm"
    shutil.copytree(LAMP_FDM, copy)
    return copy.resolve()


@pytest.fixture
def client(lamp: Path, tmp_path: Path) -> Iterator[Client]:
    served = Client(build_edge(None, host(lamp, tmp_path), server=True))
    for tool, arguments in (
        ("project.open", {"init": True}),
        ("machine.new", {"process": "fdm", "id": "h2d", "fields": H2D}),
    ):
        assert served.call(tool, arguments)["status"] == "ok", tool
    yield served
    served.end_input()


def _edited(envelope: dict[str, Any]) -> list[dict[str, Any]]:
    return [each for each in envelope.get("findings", []) if each["code"] == EDITED]


def test_a_stage_set_by_hand_past_the_last_move_is_named_with_the_way_back(
    client: Client, lamp: Path
) -> None:
    moved = client.call("flow.advance", {"op_id": "01JH0000000000000000000001", "to": "intent"})
    assert (moved["status"], moved["payload"]["stage"]) == ("ok", "intent"), moved
    assert _edited(client.call("flow.guide", {})) == []

    config = lamp / "benchhand.toml"
    text = config.read_text(encoding="utf-8")
    assert 'stage = "intent"' in text
    config.write_text(text.replace('stage = "intent"', 'stage = "parts"'), encoding="utf-8")

    guided = client.call("flow.guide", {})
    (finding,) = _edited(guided)
    assert (finding["severity"], finding["path"], finding["subject"]) == (
        "warning",
        "benchhand.toml",
        "parts",
    )
    assert "the last flow move set intent" in finding["message"]
    assert "back to intent" in finding["action"] and "flow.advance" in finding["action"]
    saved = client.call("version.save", {"message": "The lamp", "op_id": "01JH0000000000000000000002"})
    assert saved["status"] == "ok", saved
    assert [each["subject"] for each in _edited(saved)] == ["parts"]


def test_a_stage_put_back_by_hand_or_moved_by_flow_advance_is_never_named(client: Client, lamp: Path) -> None:
    """A project no move has recorded has no stage to judge an edit against, so nothing is named; once a move
    recorded intent, only a stage that differs from it is, and a later move records its own."""
    config = lamp / "benchhand.toml"
    plain = config.read_text(encoding="utf-8")
    config.write_text(f'{plain}\n[flow]\nstage = "layout"\n', encoding="utf-8")
    assert _edited(client.call("flow.guide", {})) == []  # no move recorded a stage yet
    config.write_text(plain, encoding="utf-8")

    moved = client.call("flow.advance", {"op_id": "01JH0000000000000000000003", "to": "intent"})
    assert moved["status"] == "ok", moved
    moved_text = config.read_text(encoding="utf-8")
    config.write_text(moved_text.replace('stage = "intent"', 'stage = "layout"'), encoding="utf-8")
    assert len(_edited(client.call("flow.guide", {}))) == 1
    config.write_text(moved_text, encoding="utf-8")
    assert _edited(client.call("flow.guide", {})) == []
    again = client.call("flow.advance", {"op_id": "01JH0000000000000000000004", "to": "specify"})
    assert again["status"] == "ok", again
    assert _edited(client.call("flow.guide", {})) == []
