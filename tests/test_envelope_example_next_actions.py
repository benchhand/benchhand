# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The published envelope examples recommend tools that exist (bead bhn-ygz0f). An example's next action named the
retired ``flow.transition``, so an agent that copied it called a tool the registry doesn't hold."""

from __future__ import annotations

import json
from importlib.resources import files
from typing import Any

import pytest

PACKAGE = files("benchhand_contracts")
TOOLS = PACKAGE / "tools"
ENVELOPE_EXAMPLES = PACKAGE / "examples" / "envelope" / "envelope.examples.json"


def _next_actions() -> list[dict[str, Any]]:
    cases = json.loads(ENVELOPE_EXAMPLES.read_text())["cases"]
    return [
        action for case in cases for example in case["valid"] for action in example.get("next_actions", [])
    ]


def _registered() -> set[str]:
    registry = json.loads((TOOLS / "registry.json").read_text())
    return {entry["descriptor"]["name"] for entry in registry["tools"]}


def test_the_envelope_examples_hold_next_actions() -> None:
    assert _next_actions()


@pytest.mark.parametrize("action", _next_actions(), ids=lambda action: action["tool"])
def test_an_example_next_action_names_a_registered_tool(action: dict[str, Any]) -> None:
    assert action["tool"] in _registered()
