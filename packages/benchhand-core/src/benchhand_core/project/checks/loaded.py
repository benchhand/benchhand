# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A project folder loaded for the save checks: every project file through its loader, with the optional ones that
are absent read as empty. Nothing here writes (design-v8.7 §2, Representable or not). An optional folder that is
absent holds nothing; one that exists and can't be listed is empty too, and :attr:`LoadedProject.unlisted` names it,
so a reader that mustn't take that for an empty folder can tell the two apart."""

from __future__ import annotations

import errno
import os
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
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
from benchhand_core.project.explorations import (
    EXPLORATIONS_DIR,
    LoadedExploration,
    SketchJudge,
    load_exploration,
)
from benchhand_core.project.load import (
    DECISIONS_DIR,
    FLOW_FILE,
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
    explorations: tuple[LoadedExploration, ...] = ()
    """The folders of ``explorations/``, loaded only for a reader that asks for them, as the save checks do."""
    linked: tuple[str, ...] = ()
    """``explorations`` or each folder of it that is a link, which is never listed through, so what it holds isn't
    known."""
    unlisted: Mapping[str, str] = field(default_factory=dict)
    """Each optional folder, ``parts``, ``decisions``, ``explorations`` or one of its folders, that exists and
    couldn't be listed, with the error's name, such as ``EACCES``: what it holds isn't known, and it reads as empty
    above."""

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
        for exploration in self.explorations:
            yield exploration.file
            yield from (loaded for _, loaded in exploration.rounds)


def load_project(root: Path, sketches: SketchJudge | None = None, *, flow: bool = True) -> LoadedProject:
    """The project folder ``root``, loaded. Its explorations are loaded only with ``sketches``, the judge of the
    sketches their rounds name, so a build or a machine view reads none of them. Without ``flow``, ``flow.toml``
    isn't read and reads as absent, as for an init that is about to write it. It never raises and never writes."""
    unlisted: dict[str, str] = {}
    parts = _names(root, PARTS_DIR, lambda entry: entry.is_dir(), unlisted)
    decisions = _names(root, DECISIONS_DIR, lambda entry: entry.is_file() and entry.suffix == ".md", unlisted)
    explored = ((), ()) if sketches is None else _explorations(root, sketches, unlisted)
    return LoadedProject(
        root=root,
        settings=load_project_settings(root),
        parts={pn: load_part(root, pn) for pn in parts},
        requirements=_optional(load_requirements(root), RequirementsFile),
        materials=_optional(load_materials(root), MaterialsFile),
        interfaces=_optional(load_interfaces(root), InterfacesFile),
        machines=_optional(load_machines(root), ProjectMachines),
        flow=_optional(load_flow(root), FlowFile) if flow else absent_file(FLOW_FILE, FlowFile),
        assembly=_optional(load_assembly(root), AssemblyFile),
        decisions=tuple(load_decision(root, f"{DECISIONS_DIR}/{name}") for name in decisions),
        explorations=explored[0],
        linked=explored[1],
        unlisted=unlisted,
    )


def _explorations(
    root: Path, judge: SketchJudge, unlisted: dict[str, str]
) -> tuple[tuple[LoadedExploration, ...], tuple[str, ...]]:
    """Each folder of ``explorations/``, with the files it lists, and each of ``explorations`` and its folders that is
    a link, which is never listed through. A file of a folder that is a link is listed, so its loader refuses it."""
    if (root / EXPLORATIONS_DIR).is_symlink():
        return (), (EXPLORATIONS_DIR,)
    entries = _names(root, EXPLORATIONS_DIR, lambda entry: entry.is_symlink() or entry.is_dir(), unlisted)
    found: list[LoadedExploration] = []
    linked: list[str] = []
    for folder in entries:
        relative = f"{EXPLORATIONS_DIR}/{folder}"
        if (root / relative).is_symlink():
            linked.append(relative)
            continue
        names = _names(root, relative, lambda entry: entry.is_symlink() or not entry.is_dir(), unlisted)
        found.append(load_exploration(root, folder, names, judge))
    return tuple(found), tuple(linked)


def _names(root: Path, folder: str, wanted: Callable[[Path], bool], unlisted: dict[str, str]) -> list[str]:
    """The names of the entries of ``root/folder`` that ``wanted`` keeps, sorted; none for a folder that doesn't
    exist, and none for one that can't be listed, which ``unlisted`` then names with the error."""
    try:
        return sorted(entry.name for entry in (root / folder).iterdir() if wanted(entry))
    except OSError as failed:
        # Only a folder that isn't there holds nothing; a link to nowhere is there, and can't be listed.
        if isinstance(failed, FileNotFoundError) and not os.path.lexists(root / folder):
            return []
        unlisted[folder] = errno.errorcode.get(failed.errno or 0, type(failed).__name__)
        return []


def _optional[T: BaseModel](loaded: Loaded[T], model: type[T]) -> Loaded[T]:
    """``loaded``, or an empty file when its one finding is that the file is absent. A kind that can't be empty
    keeps no model."""
    if len(loaded.findings) != 1 or loaded.findings[0].code != RECORD_MISSING:
        return loaded
    return absent_file(loaded.path, model)


def absent_file[T: BaseModel](path: str, model: type[T]) -> Loaded[T]:
    """The optional file ``path`` that is absent, as an empty file with no finding. A kind that can't be empty keeps
    no model."""
    try:
        empty = model.model_validate({})
    except ValidationError:
        empty = None
    return Loaded(path, {}, empty, ())
