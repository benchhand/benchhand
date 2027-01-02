# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The core's run of the process plugins over a build's made parts (design-v8.7 §6 Boundary, §2 Required outputs).

Before dispatch, :func:`planned_outputs` plans the core's roles and each served part's ``required_outputs``, with no
measurement, and refuses a role planned twice, a plugin's claim on a core role among them. A :class:`DispatchPlan`
holds that plan with the build's expected set, built from the same resolved ``materials`` the context holds, and is
the run's sole authority: :func:`run_processes` never asks a plugin for its roles again.
For each made part whose process has a plugin, it runs the operations the plugin asks for, asks it for its check
results, its outputs and its BOM columns, and writes the bytes of each output whose role the plan gives that plugin
for that part into the build tree. An output for any other role, or a second one for a role, is never written: it
is returned as ``unplanned``, which ``outputs_present`` fails with ``output.unplanned``. A planned role the plugin
returns nothing for holds no bytes, so ``outputs_present`` fails it with ``output.missing``. A plugin with a second
round of measurements (:class:`~benchhand_core.process.plugin.MeasuresFurther`) is asked for it once the first has
run: a round's reply counts only when it answers the keys that round asked and no other, so a second round never
replaces the first's result, and a plugin that asks one key twice is refused. An output request that carries its own
``content`` is written as it is. Every output is written contained
below the build tree, create-only and whole: a role, or a folder on its way, that is a link or already taken is
refused with ``build.path_refused`` and not credited. A caller with a writer of its own, such as a build job, which
publishes in its own job directory, passes it as ``publish``. The run keeps the sha256 and size of each output it
published, so its caller can credit those bytes alone.

A plugin's result counts only for an expected pair that plugin owns: the part it was run for and a check of its
family that the expected set holds for that part, of the pair's milestone. Any other result, such as one for a core
check like ``readback`` or for the pair of a process with no plugin, is dropped with ``process.result_unexpected``,
so it can't credit a check the plugin didn't run.

The run records each plugin's ``id`` and ``version`` as the receipt's ``recipe.runtime.processes``. How the core
runs a request, and the machine and materials it resolved from the version's snapshot, are the build's to give, in
:class:`BuildContext`. A part with no resolved material gets the plugin's built-in material of its ``material`` id.
Hints, a machine or a material of another model than the plugin's is refused before the plugin sees it."""

from __future__ import annotations

import hashlib
import os
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import cached_property, partial
from pathlib import Path, PurePosixPath
from typing import Any

from benchhand_contracts.models.process.check_result_schema import CheckResult, CheckResultMilestone
from pydantic import BaseModel

from benchhand_core.checks.expected import ExpectedSet, Parts
from benchhand_core.checks.outputs import PlannedOutput, core_outputs
from benchhand_core.process.plugin import (
    MeasureRequest,
    MeasuresFurther,
    OutputRequest,
    Part,
    PartMeasurements,
    ProcessPlugin,
)
from benchhand_core.process.registry import ProcessRegistry, resolved_material, typed
from benchhand_core.record.finding import Finding, Severity
from benchhand_core.storage.atomic import write_new_at
from benchhand_core.storage.inside import LinkedFolderError, open_folder_below

__all__ = [
    "PROCESS_RESULT_UNEXPECTED",
    "BuildContext",
    "DispatchPlan",
    "ProcessRun",
    "Runner",
    "planned_outputs",
    "plugin_outputs",
    "run_processes",
]

PROCESS_RESULT_UNEXPECTED = "process.result_unexpected"
PATH_REFUSED = "build.path_refused"
_ROOT = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC

Measure = Callable[[Part, Sequence[MeasureRequest]], PartMeasurements]
Produce = Callable[[Part, OutputRequest], bytes | Finding]
Publish = Callable[[str, bytes], Finding | None]
"""How a caller publishes one output's bytes at its role: None once they are published, else the refusal."""
Runner = Callable[[Sequence[Callable[[], None]]], None]
"""How a caller runs the parts' work: every piece, each once, raising the failure of the first one in order that
failed."""


@dataclass(frozen=True)
class BuildContext:
    """What the build gives the run: ``measure`` runs a part's requests through the kernel provider, or the provider
    each names, and gives the results by key; ``produce`` makes the bytes of one output request, or gives the finding
    that says why it can't, and the role is then left without bytes. ``machines`` holds
    the resolved machine of each process, by process id, one per process per project (ADR-0032 38), and
    ``materials`` each made part's resolved material sub-table, by part number."""

    measure: Measure
    produce: Produce
    machines: Mapping[str, BaseModel] = field(default_factory=dict)
    materials: Mapping[str, BaseModel] = field(default_factory=dict)


@dataclass(frozen=True)
class ProcessRun:
    """What the plugins gave: their check ``results`` the run kept, the planned ``outputs`` written, the
    ``unplanned`` ones not written, each part's ``bom`` columns by part number, each plugin's report section by id,
    the receipt's ``processes``, a ``process.result_unexpected`` finding for each result dropped, and the digest of
    each output ``published``."""

    results: tuple[CheckResult, ...]
    outputs: tuple[PlannedOutput, ...]
    unplanned: tuple[PlannedOutput, ...]
    bom: Mapping[str, Mapping[str, str | float]]
    reports: Mapping[str, Mapping[str, Any]]
    processes: Mapping[str, str]
    findings: tuple[Finding, ...] = ()
    published: Mapping[str, tuple[str, int]] = field(default_factory=dict)
    """The sha256 and size of the bytes the run published at each role it wrote."""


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


def _hints(plugin: ProcessPlugin, part: Part) -> BaseModel | None:
    """The part's ``[hints.<id>]`` table for the plugin, None when it has none."""
    found = getattr(part.file.hints, plugin.id, None) if part.file.hints is not None else None
    return typed(plugin, "hints", found, plugin.hints_model)


def _required(plugin: ProcessPlugin, part: Part) -> list[str]:
    return [_role(plugin, role) for role in plugin.required_outputs(part, _hints(plugin, part))]


def plugin_outputs(registry: ProcessRegistry, parts: Parts) -> tuple[PlannedOutput, ...]:
    """The roles each served part's plugin plans for it, by part number."""
    return tuple(
        PlannedOutput(role, part.pn, process=plugin.id)
        for plugin, part in registry.served(parts)
        for role in _required(plugin, part)
    )


def _refuse_twice(plan: Sequence[PlannedOutput]) -> None:
    """Refuses a plan with a role planned twice, so one file can't stand for two outputs; a plugin's claim on a role
    the core plans is named as one."""
    core = {output.role for output in plan if output.process is None}
    claimed = sorted(
        {f"{each.process} planned {each.role}" for each in plan if each.process and each.role in core}
    )
    if claimed:
        raise ValueError(f"process plugins claim core outputs: {', '.join(claimed)}")
    roles = [output.role for output in plan]
    twice = sorted({role for role in roles if roles.count(role) > 1})
    if twice:
        raise ValueError(f"outputs planned twice: {', '.join(twice)}")


def planned_outputs(
    registry: ProcessRegistry, parts: Parts, *, guide: bool = False
) -> tuple[PlannedOutput, ...]:
    """Every output the build plans before dispatch: the core's, the build guide among them when ``guide`` says the
    project has assembly operations, then the plugins'. A role planned twice is refused, a plugin's claim on a core
    role among them."""
    plan = (*core_outputs(parts, guide=guide), *plugin_outputs(registry, parts))
    _refuse_twice(plan)
    return plan


@dataclass(frozen=True)
class DispatchPlan:
    """The build's plan before dispatch, the run's sole authority: its ``expected`` set, whose pairs are the only
    ones a plugin's results count for, and its planned ``outputs`` from :func:`planned_outputs`, whose roles are the
    only ones written. A plan with a role planned twice is refused."""

    expected: ExpectedSet
    outputs: tuple[PlannedOutput, ...]

    def __post_init__(self) -> None:
        _refuse_twice(self.outputs)

    @cached_property
    def _pairs(self) -> frozenset[tuple[str, str, CheckResultMilestone]]:
        # The pair of a process with no plugin is no plugin's, so nothing may give a result for it.
        return frozenset(
            (pair.check, pair.subject, pair.milestone) for pair in self.expected.pairs if pair.gap is None
        )

    def owns(self, plugin: ProcessPlugin, part: Part, found: CheckResult) -> bool:
        """Whether ``found`` is for an expected pair of ``plugin``'s run for ``part``: the part, a check of the
        plugin's family, and the pair's milestone."""
        family = found.check.startswith(f"{plugin.id}.")
        key = (found.check, found.subject, found.milestone)
        return family and found.subject == part.pn and key in self._pairs

    def roles_of(self, plugin: ProcessPlugin, part: Part) -> set[str]:
        """The roles the plan gives ``plugin`` for ``part``."""
        return {
            output.role
            for output in self.outputs
            if output.process == plugin.id and output.subject == part.pn
        }


@dataclass
class _Run:
    context: BuildContext
    publish: Publish
    plan: DispatchPlan
    results: list[CheckResult] = field(default_factory=list)
    outputs: list[PlannedOutput] = field(default_factory=list)
    unplanned: list[PlannedOutput] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    published: dict[str, tuple[str, int]] = field(default_factory=dict)
    bom: dict[str, Mapping[str, str | float]] = field(default_factory=dict)
    parts: defaultdict[str, list[Part]] = field(default_factory=lambda: defaultdict(list))
    checked: defaultdict[str, list[CheckResult]] = field(default_factory=lambda: defaultdict(list))


def _unexpected(plugin: ProcessPlugin, part: Part, found: CheckResult) -> Finding:
    message = (
        f"process plugin {plugin.id} gave a {found.milestone.value} result for {found.check} on {found.subject} "
        f"when run for {part.pn}, which isn't an expected pair of its own, so it is dropped"
    )
    fields = {
        "code": PROCESS_RESULT_UNEXPECTED,
        "severity": Severity.error,
        "subject": part.pn,
        "message": message,
    }
    return Finding.model_validate(fields)


def _folder_of(root: Path, folders: Sequence[str]) -> int | None:
    """A descriptor of ``folders`` below the build tree ``root``, which is itself opened with no link followed, so a
    root swapped for a link leads nowhere: the caller closes it. None when a folder on the way is gone."""
    top = os.open(root, _ROOT)
    try:
        return open_folder_below(top, folders, create=True)
    finally:
        os.close(top)


def _write(root: Path, role: str, data: bytes) -> Finding | None:
    """Publish ``data`` at ``role`` below the build tree ``root``, contained, whole or not at all: ``root`` opened with
    no link followed, each folder on the way opened from the one above it with no link followed and made when
    missing, and the file created by a synced temporary renamed with no replace
    (:func:`~benchhand_core.storage.atomic.write_new_at`). ``build.path_refused`` when ``root`` or a folder on the
    way is a link or no folder, or anything stands at ``role`` already, a link included: nothing is written through
    it and the role isn't credited."""
    *folders, name = role.split("/")
    try:
        fd = _folder_of(root, folders)
    except (LinkedFolderError, OSError):
        return _refused(role, "has a root or a folder on its way that is a link, gone or no folder")
    if fd is None:  # made when missing, so only a folder removed meanwhile
        return _refused(role, "has a folder on its way that is gone")
    try:
        write_new_at(fd, Path(role), data)
    except FileExistsError:
        return _refused(role, f"already holds something at {name}")
    finally:
        os.close(fd)
    return None


def _writer(root: Path) -> Publish:
    def write(role: str, data: bytes) -> Finding | None:
        return _write(root, role, data)

    return write


def _refused(role: str, why: str) -> Finding:
    fields = {
        "code": PATH_REFUSED,
        "severity": Severity.error,
        "subject": role,
        "message": f"the build output {role} {why}, so nothing is written through it",
    }
    return Finding.model_validate(fields)


def _bytes(context: BuildContext, part: Part, request: OutputRequest) -> bytes | Finding:
    """The bytes of one planned output: the plugin's own ``content``, else what the build makes for the request, or
    the finding of a request the build couldn't make."""
    return request.content if request.content is not None else context.produce(part, request)


def _asked(
    plugin: ProcessPlugin, requests: Sequence[MeasureRequest], measured: Mapping[str, Any]
) -> set[str]:
    """The keys of one round's ``requests``; a plugin that asks a key twice, or one an earlier round measured, is
    refused, since one result can't answer two requests."""
    keys = [request.key for request in requests]
    twice = sorted({key for key in keys if keys.count(key) > 1 or key in measured})
    if twice:
        raise ValueError(
            f"process plugin {plugin.id} asked for the measurement keys {', '.join(twice)} twice"
        )
    return set(keys)


def _round(
    plugin: ProcessPlugin,
    part: Part,
    requests: Sequence[MeasureRequest],
    context: BuildContext,
    measured: dict[str, Any],
) -> None:
    """Run one round of ``requests`` into ``measured``. A reply that holds a key the round didn't ask for is no reply
    to it, so none of its results are kept and an earlier round's result is never replaced."""
    asked = _asked(plugin, requests, measured)
    replied = dict(context.measure(part, requests))
    if set(replied) <= asked:
        measured.update(replied)


def _measured(
    plugin: ProcessPlugin,
    part: Part,
    material: BaseModel | None,
    machine: BaseModel | None,
    context: BuildContext,
) -> PartMeasurements:
    """The part's measurements: the plugin's first round, and a further one when it has one that depends on it."""
    hints = _hints(plugin, part)
    found: dict[str, Any] = {}
    _round(plugin, part, plugin.measurements(part, hints), context, found)
    if isinstance(plugin, MeasuresFurther):
        further = plugin.measurements_after(part, hints, material, machine, found)
        if further:
            _round(plugin, part, further, context, found)
    return found


def _keep(plugin: ProcessPlugin, part: Part, checked: Sequence[CheckResult], into: _Run) -> None:
    for found in checked:
        if not into.plan.owns(plugin, part, found):
            into.findings.append(_unexpected(plugin, part, found))
            continue
        into.results.append(found)
        into.checked[plugin.id].append(found)


def _run_part(plugin: ProcessPlugin, part: Part, into: _Run) -> None:
    context = into.context
    pending = into.plan.roles_of(plugin, part)
    material = resolved_material(plugin, part, context.materials)
    machine = typed(plugin, "machine", context.machines.get(plugin.id), plugin.machine_model)
    measured = _measured(plugin, part, material, machine, context)
    _keep(plugin, part, plugin.check(part, material, machine, measured), into)
    for request in plugin.outputs(part, material, machine, measured):
        output = PlannedOutput(request.role, part.pn, process=plugin.id)
        if request.role not in pending:
            into.unplanned.append(output)
            continue
        pending.discard(request.role)
        data = _bytes(context, part, request)
        refused = data if isinstance(data, Finding) else into.publish(request.role, data)
        if refused is not None:
            into.findings.append(refused)
            continue
        assert isinstance(data, bytes)  # a refusal is the finding, so only published bytes get here
        into.outputs.append(output)
        into.published[request.role] = (hashlib.sha256(data).hexdigest(), len(data))
    into.bom[part.pn] = dict(plugin.bom_columns(part, material, machine, measured))
    into.parts[plugin.id].append(part)


def _in_turn(works: Sequence[Callable[[], None]]) -> None:
    for work in works:
        work()


def _merge(into: _Run, part: _Run) -> None:
    """Add one part's run to ``into``, as the run of that part in turn would have."""
    into.results.extend(part.results)
    into.outputs.extend(part.outputs)
    into.unplanned.extend(part.unplanned)
    into.findings.extend(part.findings)
    into.published.update(part.published)
    into.bom.update(part.bom)
    for key, served in part.parts.items():
        into.parts[key].extend(served)
    for key, checked in part.checked.items():
        into.checked[key].extend(checked)


def run_processes(  # noqa: PLR0913 - the run's five inputs, then the ways to publish and to run by keyword
    registry: ProcessRegistry,
    parts: Parts,
    context: BuildContext,
    root: Path,
    plan: DispatchPlan,
    *,
    publish: Publish | None = None,
    runner: Runner = _in_turn,
) -> ProcessRun:
    """Each served made part of ``parts`` through its plugin, with the outputs ``plan`` gives it written under
    ``root``, or published through ``publish`` when one is given, as a build job publishes into its own directory:
    a result outside the plugin's own expected pairs is dropped, and an output outside its planned roles isn't
    written. ``runner`` runs the parts' work, one piece for each part, in turn unless it is given another way, such
    as a build's, which sends the parts' requests at once (bead bhn-qtk93): each part's results are kept apart and
    then joined in the parts' order, so the run gives what a run in turn gives."""
    into = _Run(context, publish or _writer(root), plan)
    served = list(registry.served(parts))
    each = [_Run(into.context, into.publish, plan) for _ in served]
    runner([partial(_run_part, plugin, part, run) for (plugin, part), run in zip(served, each, strict=True)])
    for run in each:
        _merge(into, run)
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
        tuple(into.findings),
        dict(into.published),
    )
