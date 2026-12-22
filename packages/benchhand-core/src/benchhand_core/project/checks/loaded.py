# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A project folder loaded for the save checks: every project file through its loader, with the optional ones that
are absent read as empty. Nothing here writes (design-v8.7 §2, Representable or not)."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from benchhand_contracts.models.config.benchhand_schema import BenchhandConfig
from benchhand_contracts.models.project.assembly_schema import AssemblyFile
from benchhand_contracts.models.project.decision_schema import DecisionFile
from benchhand_contracts.models.project.flow_schema import FlowFile
from benchhand_contracts.models.project.interfaces_schema import InterfacesFile
from benchhand_contracts.models.project.machines_schema import ProjectMachines
from benchhand_contracts.models.project.materials_schema import MaterialsFile
from benchhand_contracts.models.project.part_schema import PartFile
from benchhand_contracts.models.project.requirements_schema import RequirementsFile
from pydantic import BaseModel, ValidationError

from benchhand_core.project.assembly import load_assembly
from benchhand_core.project.load import (
    DECISIONS_DIR,
    Loaded,
    load_decision,
    load_flow,
    load_interfaces,
    load_machines,
    load_materials,
    load_part,
    load_requirements,
)
from benchhand_core.project.settings import load_project_settings

RECORD_MISSING = "record.missing"
PARTS_DIR = "parts"


@dataclass(frozen=True)
class LoadedProject:
    """Every file of a project as its loader gave it. A file that is optional and absent is empty, with no finding."""

    root: Path
    settings: Loaded[BenchhandConfig]
    parts: dict[str, Loaded[PartFile]]
    requirements: Loaded[RequirementsFile]
    materials: Loaded[MaterialsFile]
    interfaces: Loaded[InterfacesFile]
    machines: Loaded[ProjectMachines]
    flow: Loaded[FlowFile]
    assembly: Loaded[AssemblyFile]
    decisions: tuple[Loaded[DecisionFile], ...]

    def files(self) -> Iterator[Loaded[Any]]:
        """Every loaded file, in a fixed order."""
        yield self.settings
        yield from self.parts.values()
        yield from (
            self.requirements,
            self.materials,
            self.interfaces,
            self.machines,
            self.flow,
            self.assembly,
        )
        yield from self.decisions


def load_project(root: Path) -> LoadedProject:
    """The project folder ``root``, loaded. It never raises and never writes."""
    return LoadedProject(
        root=root,
        settings=load_project_settings(root),
        parts={pn: load_part(root, pn) for pn in _part_numbers(root)},
        requirements=_optional(load_requirements(root), RequirementsFile),
        materials=_optional(load_materials(root), MaterialsFile),
        interfaces=_optional(load_interfaces(root), InterfacesFile),
        machines=_optional(load_machines(root), ProjectMachines),
        flow=_optional(load_flow(root), FlowFile),
        assembly=_optional(load_assembly(root), AssemblyFile),
        decisions=tuple(load_decision(root, relative) for relative in _decision_files(root)),
    )


def _part_numbers(root: Path) -> list[str]:
    return _names(root / PARTS_DIR, lambda entry: entry.is_dir())


def _decision_files(root: Path) -> list[str]:
    names = _names(root / DECISIONS_DIR, lambda entry: entry.is_file() and entry.suffix == ".md")
    return [f"{DECISIONS_DIR}/{name}" for name in names]


def _names(folder: Path, wanted: Callable[[Path], bool]) -> list[str]:
    try:
        return sorted(entry.name for entry in folder.iterdir() if wanted(entry))
    except OSError:
        return []


def _optional[T: BaseModel](loaded: Loaded[T], model: type[T]) -> Loaded[T]:
    """``loaded``, or an empty file when its one finding is that the file is absent. A kind that can't be empty
    keeps no model."""
    if len(loaded.findings) != 1 or loaded.findings[0].code != RECORD_MISSING:
        return loaded
    try:
        empty = model.model_validate({})
    except ValidationError:
        empty = None
    return Loaded(loaded.path, {}, empty, ())
