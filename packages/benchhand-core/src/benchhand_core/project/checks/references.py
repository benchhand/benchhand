# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``references`` save check: what one file names must exist in another, and the sourcing and requirement
rules built on those names (design-v8.7 §2).

A file that breaks its contract has no model, so what it names can't be read. The ``schema`` check carries the
failure, and here the file is ``unknown`` with ``references.input_invalid``: never a pass over a file that wasn't
read."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from benchhand_contracts.models.project.part_schema import PartFile

from benchhand_core.project.checks.existing import existing_issues
from benchhand_core.project.checks.loaded import LoadedProject
from benchhand_core.project.checks.requirements import requirement_issues
from benchhand_core.project.checks.sourcing import sourcing_issues
from benchhand_core.project.checks.status import FAIL, UNKNOWN, Issue, issue
from benchhand_core.project.load import Loaded, part_file


def references_issues(project: LoadedProject) -> list[Issue]:
    """What the ``references`` check finds in ``project``."""
    found = [_unread(loaded) for loaded in _used(project) if loaded.model is None]
    parts = {pn: loaded.model for pn, loaded in project.parts.items() if loaded.model is not None}
    inputs = (
        project.settings.model.build.inputs
        if project.settings.model and project.settings.model.build
        else None
    )
    for pn, part in parts.items():
        found.extend(_part_issues(pn, part, project, inputs))
    # An interface is judged against every part: with one unread, a part it joins would look missing.
    unread_parts = len(parts) < len(project.parts)
    if project.interfaces.model is not None and project.assembly.model is not None and not unread_parts:
        found.extend(existing_issues(parts, project.interfaces.model, project.assembly.model))
    if project.requirements.model is not None:
        found.extend(requirement_issues(project.requirements.model, parts))
    return found


def _used(project: LoadedProject) -> Iterator[Loaded[Any]]:
    yield project.settings
    yield from project.parts.values()
    yield from (project.requirements, project.materials, project.interfaces, project.assembly)


def _unread(loaded: Loaded[Any]) -> Issue:
    message = f"{loaded.path} breaks its contract, so what it names isn't checked"
    return issue(UNKNOWN, "references.input_invalid", loaded.path, message, subject=loaded.path)


def _part_issues(
    pn: str, part: PartFile, project: LoadedProject, inputs: dict[str, str] | None
) -> Iterator[Issue]:
    """The names one part holds, and how a bought part is sourced."""
    materials = project.materials.model
    if part.material is not None and materials is not None and part.material not in materials.root:
        message = f"{pn} names material {part.material}, which materials.toml doesn't hold"
        yield issue(FAIL, "part.material_unknown", part_file(pn), message, subject=pn)
    if inputs is not None:
        for parameter, name in (part.inputs or {}).items():
            if name not in inputs:
                message = f"{pn} binds {parameter} to input {name}, which [build.inputs] doesn't hold"
                yield issue(FAIL, "part.input_unknown", part_file(pn), message, subject=pn)
    yield from sourcing_issues(pn, part)
