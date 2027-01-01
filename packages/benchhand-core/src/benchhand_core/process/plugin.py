# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The process plugin contract (design-v8.7 §6 Contract; ADR-0032 37).

A plugin is a Python object the core calls in-process. It gets typed measurements the core ran for it and never an
OCCT shape, so the core still imports no kernel (constitution III). Its machine, material sub-table and hints models
are the generated models of ``contracts/process/``, and its results are ``contracts/process/check-result.tsp``'s.

The order of the calls is the core's (:mod:`benchhand_core.process.run`): ``expected``, ``inapplicable`` and
``required_outputs`` before dispatch, with no measurement; then ``measurements``, which the core runs through the kernel provider, or the
provider a request names; then ``check``, ``outputs`` and ``bom_columns`` over what was measured, and
``report_section`` once over the plugin's parts."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

from benchhand_contracts.models.process.check_result_schema import CheckResult
from benchhand_contracts.models.project.part_schema import PartFile
from benchhand_contracts.models.record.common_schema import PrimaryProcess
from pydantic import BaseModel

__all__ = [
    "MeasureRequest",
    "MeasuresFurther",
    "OutputRequest",
    "Part",
    "PartMeasurements",
    "ProcessPlugin",
    "primary_process",
]

PLUGIN_LABELS: Mapping[str, PrimaryProcess] = {"sheet": PrimaryProcess.sheet_forming}
"""The process plugins whose id differs from their record label (bhn-dsmwi). A part's ``process`` in part.toml is a
plugin id (design-v8.7 §2, §6), the name machines.toml and flow.toml use too; the record's ``primary_process`` is a
closed scalar label for BOM, drawings and outputs. The two agree for ``fdm`` and ``cnc`` alike; the sheet plugin's
``sheet`` is the label ``sheet_forming``."""


def primary_process(plugin_id: str) -> PrimaryProcess:
    """The record's ``primary_process`` label of the process plugin id a part names in part.toml. An id with no
    label of its own, a plugin the core doesn't know included, is ``other``: a part's process checks are then
    unknown."""
    if plugin_id in PLUGIN_LABELS:
        return PLUGIN_LABELS[plugin_id]
    try:
        return PrimaryProcess(plugin_id)
    except ValueError:
        return PrimaryProcess.other


@dataclass(frozen=True)
class Part:
    """A made part the plugin is asked about: its part number ``pn``, the subject of its results, and its loaded
    ``part.toml``."""

    pn: str
    file: PartFile


@dataclass(frozen=True)
class MeasureRequest:
    """One operation the core runs for a part: a kernel ``operation``, such as ``wall_thickness``, with its
    ``arguments``, or a hook of the provider ``provider`` names, such as ``sheet-flatmat``. ``key`` names its result in
    the part's measurements."""

    key: str
    operation: str
    arguments: Mapping[str, Any] = field(default_factory=dict)
    provider: str | None = None


@dataclass(frozen=True)
class OutputRequest:
    """One file the plugin asks for, for a role it planned: the kernel ``operation`` that makes the bytes, such as a
    mesh in print orientation, with its ``arguments``, or a hook of ``provider``. The core writes the bytes at
    ``role`` in the build tree. ``content``, when given, is the file's bytes themselves, a document the plugin
    writes from what it measured, and the core writes it as it is: ``operation`` and ``provider`` then name only what
    the content was read from."""

    role: str
    operation: str
    arguments: Mapping[str, Any] = field(default_factory=dict)
    provider: str | None = None
    content: bytes | None = None


# Each measurement's result, by its request's key.
PartMeasurements = Mapping[str, Any]


class ProcessPlugin(Protocol):
    """One manufacturing process, such as ``fdm``. ``id`` is the ``process`` a part names, and every check id the
    plugin expects or declares is of its family, ``<id>.<name>``. ``establishes`` gives the quantities each of its
    checks measures (§2 Requirements). ``hints`` is the part's ``[hints.<id>]`` table, None when it has none."""

    id: str
    version: str
    machine_model: type[BaseModel]
    material_model: type[BaseModel]
    hints_model: type[BaseModel]
    builtin_materials: Mapping[str, BaseModel]
    establishes: Mapping[str, Sequence[str]]

    def expected(self, part: Part) -> Sequence[str]:
        """The check ids that apply to ``part``, before dispatch."""
        ...

    def inapplicable(self, part: Part, material: BaseModel | None) -> Mapping[str, str]:
        """The checks of ``expected`` that don't apply to ``part`` of its resolved ``material``, each with its reason
        code, before dispatch. The check registry declares them, so a ``not_applicable`` with that reason is the only
        one matching accepts for them (C-09); a material that isn't resolved gives no exemption."""
        ...

    def required_outputs(self, part: Part, hints: BaseModel | None) -> Sequence[str]:
        """The roles the build must hold for ``part``, before dispatch and with no measurement."""
        ...

    def measurements(self, part: Part, hints: BaseModel | None) -> Sequence[MeasureRequest]:
        """The operations the core runs for ``part`` before ``check``."""
        ...

    def check(
        self, part: Part, material: BaseModel | None, machine: BaseModel | None, measured: PartMeasurements
    ) -> Sequence[CheckResult]:
        """One result per expected check of ``part``."""
        ...

    def outputs(
        self, part: Part, material: BaseModel | None, machine: BaseModel | None, measured: PartMeasurements
    ) -> Sequence[OutputRequest]:
        """One request per role ``required_outputs`` planned for ``part``."""
        ...

    def bom_columns(
        self, part: Part, material: BaseModel | None, machine: BaseModel | None, measured: PartMeasurements
    ) -> Mapping[str, str | float]:
        """The plugin's BOM columns for ``part``."""
        ...

    def report_section(
        self, parts: Sequence[Part], machine: BaseModel | None, results: Sequence[CheckResult]
    ) -> Mapping[str, Any]:
        """The plugin's section of the report, over its ``parts`` and their ``results``."""
        ...


@runtime_checkable
class MeasuresFurther(Protocol):
    """A plugin with a second round of measurements, whose requests depend on what the first gave: the sheet plugin
    reads a part's thickness from a first unfold, to pick the bend table's row for it. The core asks for the further
    requests after it has run ``measurements``, with the resolved ``material`` and ``machine``, and runs them with
    the same ``measure``; their results join the first round's under their own keys."""

    def measurements_after(
        self,
        part: Part,
        hints: BaseModel | None,
        material: BaseModel | None,
        machine: BaseModel | None,
        measured: PartMeasurements,
    ) -> Sequence[MeasureRequest]:
        """The further operations to run for ``part``, none when the first round settles it."""
        ...
