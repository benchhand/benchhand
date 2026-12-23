# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The wiring is one module per tool area, merged by ``wiring.BODIES`` (code-health B: two changes to different
areas touch different files). The tests read the area modules from the package folder, so a module nobody
registered fails here."""

from __future__ import annotations

import json
import pkgutil
from collections.abc import Mapping
from importlib import import_module
from types import ModuleType

import pytest
from benchhand_core.middleware import BodyFactory
from benchhand_core.middleware.registry import REGISTRY_FILE, REGISTRY_FOLDER
from benchhand_core.tools import wiring


def _area_modules() -> dict[str, ModuleType]:
    """The area modules found in the package folder, by area name; ``shared`` is no area."""
    return {
        found.name: import_module(f"{wiring.__name__}.{found.name}")
        for found in pkgutil.iter_modules(wiring.__path__)
        if found.name != "shared"
    }


def _factory(_inputs: object) -> object:
    raise AssertionError("no body is built in a wiring test")


def _area(name: str, *tools: str) -> ModuleType:
    module = ModuleType(f"benchhand_core.tools.wiring.{name}")
    module.BODIES = {tool: _factory for tool in tools}  # type: ignore[attr-defined]
    return module


def test_each_tool_area_registers_its_own_factories_and_bodies_merges_them() -> None:
    areas = _area_modules()
    assert areas
    for name, module in areas.items():
        assert module.BODIES, name
        assert {tool.partition(".")[0] for tool in module.BODIES} == {name}
    merged: Mapping[str, BodyFactory] = {
        tool: f for module in areas.values() for tool, f in module.BODIES.items()
    }
    assert dict(wiring.BODIES) == merged


def test_the_merged_wiring_binds_a_body_to_each_shipped_tool_and_to_no_other() -> None:
    shipped = {
        entry["descriptor"]["name"]
        for entry in json.loads((REGISTRY_FOLDER / REGISTRY_FILE).read_bytes())["tools"]
    }
    assert set(wiring.BODIES) == shipped


def test_a_tool_wired_outside_its_area_refuses_the_merge() -> None:
    with pytest.raises(ValueError, match=r"model\.build is wired in the flow area"):
        wiring._merge((_area("flow", "flow.guide", "model.build"),))  # noqa: SLF001


def test_a_tool_wired_twice_refuses_the_merge() -> None:
    with pytest.raises(ValueError, match=r"flow\.guide is wired twice"):
        wiring._merge((_area("flow", "flow.guide"), _area("flow", "flow.guide")))  # noqa: SLF001
