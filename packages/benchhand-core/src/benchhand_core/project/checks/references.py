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

from benchhand_contracts import Finding
from benchhand_contracts.models.project.part_schema import PartFile

from benchhand_core.project.checks.existing import existing_issues
from benchhand_core.project.checks.explorations import exploration_references_issues
from benchhand_core.project.checks.links import assembly_reference_issues, interface_end_issues
from benchhand_core.project.checks.loaded import PARTS_DIR, LoadedProject
from benchhand_core.project.checks.requirements import requirement_issues
from benchhand_core.project.checks.sourcing import sourcing_issues
from benchhand_core.project.checks.status import FAIL, UNKNOWN, WARN, Issue, issue
from benchhand_core.project.decisions import status_finding
from benchhand_core.project.load import Loaded, part_file
from benchhand_core.project.model_kernel import DEFAULT_KERNEL, model_kernel_mismatch


def references_issues(project: LoadedProject) -> list[Issue]:
    """What the ``references`` check finds in ``project``."""
    found = [_unread(loaded) for loaded in _used(project) if loaded.model is None]
    parts = {pn: loaded.model for pn, loaded in project.parts.items() if loaded.model is not None}
    inputs = _inputs(project)
    for pn, part in parts.items():
        found.extend(_part_issues(pn, part, project, inputs))
    # A name is judged against every part: with one unread, a part it names would look missing.
    every_part = len(parts) == len(project.parts)
    assembly, interfaces = project.assembly.model, project.interfaces.model
    if assembly is not None and every_part:
        found.extend(assembly_reference_issues(parts, assembly, project.assembly.documents))
    if interfaces is not None and assembly is not None and every_part:
        found.extend(interface_end_issues(parts, interfaces, assembly))
        found.extend(existing_issues(parts, interfaces, assembly))
    if project.requirements.model is not None:
        found.extend(requirement_issues(project.requirements.model, parts, assembly))
    found.extend(_decision_issues(project))
    found.extend(exploration_references_issues(project))
    return found


def _decision_issues(project: LoadedProject) -> Iterator[Issue]:
    """A decision that says ``accepted`` or ``rejected`` without the user's approval of its content and status
    reads as ``proposed``: ``warn``, with ``decision.approval_missing`` or ``decision.approval_stale`` (O18). A
    file that breaks its contract is judged too, from the front matter it holds, so an approval its contract
    refuses never passes."""
    for loaded in project.decisions:
        if loaded.document is None:
            continue
        finding = status_finding(loaded.path, loaded.document, loaded.body or "")
        if finding is not None:
            yield Issue(WARN, finding)


def _inputs(project: LoadedProject) -> dict[str, str] | None:
    """The ``[build.inputs]`` names of a valid ``benchhand.toml``, none when it omits the table, or ``None`` when the
    file wasn't read, so a binding is then not judged."""
    config = project.settings.model
    if config is None:
        return None
    return (config.build.inputs if config.build else None) or {}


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
    mismatch = _kernel_mismatch(pn, part, project)
    if mismatch is not None:
        yield Issue(FAIL, mismatch)


def _kernel_mismatch(pn: str, part: PartFile, project: LoadedProject) -> Finding | None:
    """``part.kernel_mismatch`` for a model whose imports name another kernel than the part builds on (bead
    bhn-l7ke0); a model outside its part's folder, or one that can't be read, is judged by no import."""
    if part.model is None:
        return None
    folder = (project.root / PARTS_DIR / pn).resolve()
    model = (folder / part.model).resolve()
    if not model.is_relative_to(folder):
        return None
    config = project.settings.model
    default = config.build.kernel if config is not None and config.build is not None else None
    kernel = part.kernel or default
    return model_kernel_mismatch(pn, model, kernel or DEFAULT_KERNEL, named=kernel is not None)
