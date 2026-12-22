# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The core's run of the process plugins over a build's made parts (design-v8.7 §6 Boundary, §2 Required outputs).

Before dispatch, :func:`planned_outputs` plans the core's roles and each served part's ``required_outputs``, with no
measurement. :func:`run_processes` then, for each made part whose process has a plugin, runs the operations the
plugin asks for, asks it for its check results, its outputs and its BOM columns, and writes the bytes of each output
whose role the plugin planned for that part into the build tree. An output for any other role, or a second one for a
role, is never written: it is returned as ``unplanned``, which ``outputs_present`` fails with ``output.unplanned``.
A planned role the plugin returns nothing for holds no bytes, so ``outputs_present`` fails it with ``output.missing``.

The run records each plugin's ``id`` and ``version`` as the receipt's ``recipe.runtime.processes``. How the core
runs a request, and the machine and materials it resolved from the version's snapshot, are the build's to give, in
:class:`BuildContext`. A part with no resolved material gets the plugin's built-in material of its ``material`` id.
Hints, a machine or a material of another model than the plugin's is refused before the plugin sees it."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from benchhand_contracts.models.process.check_result_schema import CheckResult
from pydantic import BaseModel

from benchhand_core.checks.expected import Parts
from benchhand_core.checks.outputs import PlannedOutput, core_outputs
from benchhand_core.process.plugin import MeasureRequest, OutputRequest, Part, PartMeasurements, ProcessPlugin
from benchhand_core.process.registry import ProcessRegistry

__all__ = ["BuildContext", "ProcessRun", "planned_outputs", "plugin_outputs", "run_processes"]

Measure = Callable[[Part, Sequence[MeasureRequest]], PartMeasurements]
Produce = Callable[[Part, OutputRequest], bytes]


@dataclass(frozen=True)
class BuildContext:
    """What the build gives the run: ``measure`` runs a part's requests through the kernel provider, or the provider
    each names, and gives the results by key; ``produce`` makes the bytes of one output request. ``machines`` holds
    the resolved machine of each process, by process id, one per process per project (ADR-0032 38), and
    ``materials`` each made part's resolved material sub-table, by part number."""

    measure: Measure
    produce: Produce
    machines: Mapping[str, BaseModel] = field(default_factory=dict)
    materials: Mapping[str, BaseModel] = field(default_factory=dict)


@dataclass(frozen=True)
class ProcessRun:
    """What the plugins gave: their check ``results``, the planned ``outputs`` written, the ``unplanned`` ones not
    written, each part's ``bom`` columns by part number, each plugin's report section by id, and the receipt's
    ``processes``."""

    results: tuple[CheckResult, ...]
    outputs: tuple[PlannedOutput, ...]
    unplanned: tuple[PlannedOutput, ...]
    bom: Mapping[str, Mapping[str, str | float]]
    reports: Mapping[str, Mapping[str, Any]]
    processes: Mapping[str, str]


def _role(plugin: ProcessPlugin, role: str) -> str:
    """``role``, when it is a relative path inside the build tree; a plugin that plans another is refused."""
    path = PurePosixPath(role)
    if (
        not role
        or "\\" in role
        or path.is_absolute()
        or any(part in {"", ".", ".."} for part in role.split("/"))
    ):
        raise ValueError(
            f"process plugin {plugin.id} planned {role!r}, which isn't a path inside the build tree"
        )
    return str(path)


def _typed(plugin: ProcessPlugin, what: str, found: object, model: type[BaseModel]) -> BaseModel | None:
    """``found``, when it is None or of the plugin's ``model``; one of another model is refused."""
    if found is not None and not isinstance(found, model):
        raise ValueError(
            f"process plugin {plugin.id} takes its {what} as {model.__name__}, not {type(found).__name__}"
        )
    return found


def _hints(plugin: ProcessPlugin, part: Part) -> BaseModel | None:
    """The part's ``[hints.<id>]`` table for the plugin, None when it has none."""
    found = getattr(part.file.hints, plugin.id, None) if part.file.hints is not None else None
    return _typed(plugin, "hints", found, plugin.hints_model)


def _material(plugin: ProcessPlugin, part: Part, context: BuildContext) -> BaseModel | None:
    """The part's resolved material sub-table, else the plugin's built-in material of the part's ``material``, else
    None."""
    found = context.materials.get(part.pn)
    if found is None:
        found = plugin.builtin_materials.get(part.file.material or "")
    return _typed(plugin, "material", found, plugin.material_model)


def _required(plugin: ProcessPlugin, part: Part) -> list[str]:
    return [_role(plugin, role) for role in plugin.required_outputs(part, _hints(plugin, part))]


def plugin_outputs(registry: ProcessRegistry, parts: Parts) -> tuple[PlannedOutput, ...]:
    """The roles each served part's plugin plans for it, by part number."""
    return tuple(
        PlannedOutput(role, part.pn)
        for plugin, part in registry.served(parts)
        for role in _required(plugin, part)
    )


def planned_outputs(registry: ProcessRegistry, parts: Parts) -> tuple[PlannedOutput, ...]:
    """Every output the build plans before dispatch: the core's, then the plugins'. A role planned twice is refused,
    so one file can't stand for two outputs."""
    plan = (*core_outputs(parts), *plugin_outputs(registry, parts))
    roles = [output.role for output in plan]
    twice = sorted({role for role in roles if roles.count(role) > 1})
    if twice:
        raise ValueError(f"outputs planned twice: {', '.join(twice)}")
    return plan


@dataclass
class _Collected:
    results: list[CheckResult] = field(default_factory=list)
    outputs: list[PlannedOutput] = field(default_factory=list)
    unplanned: list[PlannedOutput] = field(default_factory=list)
    bom: dict[str, Mapping[str, str | float]] = field(default_factory=dict)
    parts: defaultdict[str, list[Part]] = field(default_factory=lambda: defaultdict(list))
    checked: defaultdict[str, list[CheckResult]] = field(default_factory=lambda: defaultdict(list))


def _write(root: Path, role: str, data: bytes) -> None:
    target = root / role
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)


def _run_part(plugin: ProcessPlugin, part: Part, context: BuildContext, root: Path, into: _Collected) -> None:
    pending = set(_required(plugin, part))
    measured = context.measure(part, plugin.measurements(part, _hints(plugin, part)))
    material = _material(plugin, part, context)
    machine = _typed(plugin, "machine", context.machines.get(plugin.id), plugin.machine_model)
    checked = list(plugin.check(part, material, machine, measured))
    into.results.extend(checked)
    into.checked[plugin.id].extend(checked)
    for request in plugin.outputs(part, material, machine, measured):
        output = PlannedOutput(request.role, part.pn)
        if request.role not in pending:
            into.unplanned.append(output)
            continue
        pending.discard(request.role)
        _write(root, request.role, context.produce(part, request))
        into.outputs.append(output)
    into.bom[part.pn] = dict(plugin.bom_columns(part, material, machine, measured))
    into.parts[plugin.id].append(part)


def run_processes(registry: ProcessRegistry, parts: Parts, context: BuildContext, root: Path) -> ProcessRun:
    """Each served made part of ``parts`` through its plugin, with the planned outputs written under ``root``."""
    into = _Collected()
    for plugin, part in registry.served(parts):
        _run_part(plugin, part, context, root, into)
    reports = {
        key: dict(registry.plugins[key].report_section(served, context.machines.get(key), into.checked[key]))
        for key, served in into.parts.items()
    }
    return ProcessRun(
        tuple(into.results),
        tuple(into.outputs),
        tuple(into.unplanned),
        into.bom,
        reports,
        registry.versions(parts),
    )
