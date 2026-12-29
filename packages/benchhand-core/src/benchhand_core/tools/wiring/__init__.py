# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The body factory of each built tool, by tool name, which ``build_chain`` binds to a run's inputs (spec 011,
FR-060).

Each tool area, the part of a tool's name before the dot, has a module of its own that registers its factories in
its ``BODIES``; ``BODIES`` here merges them. A tool's owner edits that one module, so two changes to different areas
touch different files. A new area is a module and an entry in ``_AREAS``.

``ToolRegistry.load`` refuses a descriptor with no body (011 FR-070), so each shipped tool not yet built binds a
stub (``shared.not_built``) until its owner replaces it with the real body."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType, ModuleType
from typing import Final

from benchhand_core.middleware.build import BodyFactory
from benchhand_core.tools.wiring import (
    analysis,
    config,
    contracts,
    env,
    evidence,
    flow,
    harness,
    jobs,
    machine,
    model,
    project,
    provider,
    recheck,
    record,
    recovered,
    release,
    result,
    rules,
    sdk,
    selection,
    serve,
    version,
    write,
)
from benchhand_core.tools.wiring.shared import built_factory

_AREAS: Final = (
    analysis,
    config,
    contracts,
    env,
    evidence,
    flow,
    harness,
    jobs,
    machine,
    model,
    project,
    provider,
    recheck,
    record,
    recovered,
    release,
    result,
    rules,
    sdk,
    selection,
    serve,
    version,
    write,
)
"""The area modules."""


def _merge(areas: tuple[ModuleType, ...]) -> Mapping[str, BodyFactory]:
    """The factories of every area by tool name, in tool-name order. A tool outside its area, or in two, refuses the
    import, so no area can shadow another's tool."""
    merged: dict[str, BodyFactory] = {}
    for module in areas:
        area = module.__name__.rpartition(".")[2]
        for tool, factory in module.BODIES.items():
            if tool.partition(".")[0] != area:
                raise ValueError(f"{tool} is wired in the {area} area, which holds only {area}.* tools")
            if tool in merged:
                raise ValueError(f"{tool} is wired twice")
            merged[tool] = factory
    return MappingProxyType(dict(sorted(merged.items())))


BODIES: Mapping[str, BodyFactory] = _merge(_AREAS)
"""The body factory of each built tool, by tool name."""

__all__ = ["BODIES", "built_factory"]
