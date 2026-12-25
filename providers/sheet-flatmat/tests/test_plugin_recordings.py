# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The answers the sheet plugin's tests are given (M3.25): each folded part of the plugin's cases, unfolded with the
request the plugin makes for it, must give the reply that ``packages/benchhand-core/tests/process/sheet_unfolds.json``
holds. The plugin's tests hand the plugin those recorded replies, so this is what holds them to flatmat's own answers.
A flatmat bump that changes one fails here; ``BENCHHAND_RECORD_UNFOLDS=1`` rewrites the replies, to be read in the diff
before they are kept. The same file holds the plugin's copy of flatmat's tool catalogue equal to the installed one.

The ``zigzag`` case's bend-order search runs to flatmat's 2,000 nodes, about 15 s: it is the real search the plugin's
``bend.search_limit`` result rests on, and the suite runs in the heavy tier (``test_kit_cases.py``)."""

from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
from typing import Any

import pytest
from conftest import calls
from flatmat.tooling import DIES, PUNCHES
from parts import JOGGLE, SLOW_SEARCH, Part, folded, write_step
from repo_support import CHECKOUT

REPO = CHECKOUT
RECORDED = REPO / "packages/benchhand-core/tests/process/sheet_unfolds.json"
TOOLING = REPO / "packages/benchhand-core/src/benchhand_core/process/sheet/tooling.py"
FIXTURES = Path(__file__).resolve().parent / "fixtures"
SHARP = Part(t=2.0, width=30.0, flats=(16.0, 32.0, 16.0), bends=((90.0, 0.0), (90.0, 0.0)))
"""The bracket's profile with sharp inner corners, which flatmat unfolds with an assumed radius."""
TOLERANCE = 1e-4


def _step(name: str, folder: Path) -> str:
    if name == "sharp-bracket":
        return str(write_step(folded(SHARP), folder / "sharp-bracket.step"))
    if name == "zigzag":
        return str(write_step(folded(SLOW_SEARCH), folder / "zigzag.step"))
    if name == "joggle":
        return str(write_step(folded(JOGGLE), folder / "joggle.step"))
    return str(FIXTURES / name)


def _kept(reply: dict[str, Any]) -> dict[str, Any]:
    """What the plugin reads of a reply: its coverage and its output."""
    result = reply["result"]
    return {"coverage": result["coverage"], **({"output": result["output"]} if "output" in result else {})}


def _same(found: Any, held: Any, where: str = "reply") -> None:
    """``found`` is ``held``, each number to ``TOLERANCE``, so another platform's last digit isn't a drift."""
    if isinstance(held, dict):
        assert isinstance(found, dict) and found.keys() == held.keys(), where
        for name in held:
            _same(found[name], held[name], f"{where}.{name}")
    elif isinstance(held, list):
        assert isinstance(found, list) and len(found) == len(held), where
        for index, (each, kept) in enumerate(zip(found, held, strict=True)):
            _same(each, kept, f"{where}[{index}]")
    elif isinstance(held, float):
        assert found == pytest.approx(held, abs=TOLERANCE), where
    else:
        assert found == held, where


def _requests(document: dict[str, Any], folder: Path) -> list[tuple[dict[str, Any], dict[str, Any], str]]:
    """Each recorded request with the recorded entry it belongs to, and its name: the probes, then the unfolds."""
    found = []
    for name, held in document["probes"].items():
        found.append((held, {"step": _step(name, folder), **held["input"]}, f"probe {name}"))
    for name, held in document["unfolds"].items():
        found.append((held, {"step": _step(held["step"], folder), **held["input"]}, f"unfold {name}"))
    return found


def test_each_recorded_reply_is_what_the_provider_answers_the_plugins_request(
    module_kit, tmp_path: Path
) -> None:
    document = json.loads(RECORDED.read_text(encoding="utf-8"))
    requests = _requests(document, tmp_path)
    replies = calls(module_kit, [given for _, given, _ in requests], default_k=False)
    assert all("error" not in reply for reply in replies), replies
    if os.environ.get("BENCHHAND_RECORD_UNFOLDS") == "1":
        for (held, _, _), reply in zip(requests, replies, strict=True):
            held["reply"] = _kept(reply)
        RECORDED.write_text(json.dumps(document, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        return
    for (held, _, name), reply in zip(requests, replies, strict=True):
        _same(_kept(reply), held["reply"], name)


def test_the_plugins_tool_catalogue_is_flatmats() -> None:
    spec = importlib.util.spec_from_file_location("sheet_tooling", TOOLING)
    assert spec is not None and spec.loader is not None
    copy = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(copy)
    assert copy.PUNCHES == {
        name: (p.height, p.tip_angle_deg, p.tip_radius, p.throat_depth, p.throat_bottom, p.throat_top)
        for name, p in PUNCHES.items()
    }
    named = {name: (d.v, d.angle_deg, d.shoulder_radius) for name, d in DIES.items()}
    assert {name: named[name] for name in copy.DIES} == copy.DIES
    for name, found in named.items():
        if name not in copy.DIES:
            assert found[1] == 88.0 and found[2] == round(max(0.5, 0.1 * found[0]), 1), name
            assert f"V{found[0]:g}" == name
