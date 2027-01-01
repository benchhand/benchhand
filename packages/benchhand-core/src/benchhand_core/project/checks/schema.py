# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``schema`` save check: every project file against its contract, and the rules of a file's own values that a
contract can't state (design-v8.7 §2, Range check [INV-2]; ``mount`` [O28]; a part's load-case ids, §6).

A file that breaks its contract is ``fail`` with the loader's finding. A file the loader couldn't read at all is
``fail`` too. The rules below read the parsed document, which the loader keeps whenever the file parsed, so a
contract failure elsewhere in the file hides none of them."""

from __future__ import annotations

import math
from collections.abc import Iterator, Mapping
from typing import Any

from benchhand_core.checks import fits
from benchhand_core.drawing.cellfit import Problem, materials_problems, part_problems, settings_problems
from benchhand_core.project.checks.explorations import exploration_schema_issues
from benchhand_core.project.checks.loaded import LoadedProject
from benchhand_core.project.checks.status import FAIL, UNKNOWN, Issue, issue
from benchhand_core.project.load import Loaded, part_file
from benchhand_core.project.write_limits import record_overruns
from benchhand_core.record.finding import pointer


def schema_issues(project: LoadedProject) -> list[Issue]:
    """What the ``schema`` check finds in ``project``."""
    found = [Issue(FAIL, each) for loaded in project.files() for each in loaded.findings]
    for pn, part in project.parts.items():
        found.extend(_parameter_issues(pn, part))
        found.extend(_load_case_issues(pn, part))
    found.extend(_mount_issues(project.assembly))
    found.extend(_overrun_issues(project))
    found.extend(exploration_schema_issues(project))
    found.extend(_sheet_issues(project))
    return found


def _sheet_issues(project: LoadedProject) -> Iterator[Issue]:
    """Each value of a part with a ``[drawing]`` table, of ``benchhand.toml``'s ``[drawing]``, or of
    ``materials.toml`` in a project with that table, that no part sheet can hold (``benchhand_core.drawing.cellfit``), a ``fail`` at the value."""
    added = _clearance_counts(project)
    sources: list[tuple[str, str | None, list[Problem]]] = [
        (part_file(pn), pn, part_problems(part.document or {}, added.get(pn, 0)))
        for pn, part in project.parts.items()
    ]
    settings = project.settings.document or {}
    sources.append(
        (project.materials.path, None, materials_problems(project.materials.document or {}, settings))
    )
    sources.append((project.settings.path, None, settings_problems(settings)))
    for path, pn, problems in sources:
        for each in problems:
            at = pointer(*each.at)
            yield issue(FAIL, each.code, path, each.message(path), pointer=at, subject=pn or each.field)


def _clearance_counts(project: LoadedProject) -> dict[str, int]:
    """How many notes of clearance-only fits a build adds to each part's sheet (``fits.clearance_notes``, as
    ``kernel.sheet_stage`` names an end's part): none while ``interfaces.toml`` breaks its contract, which fails."""
    interfaces = project.interfaces.model
    if interfaces is None:
        return {}
    assembly = project.assembly.model
    occurrences = (assembly.occurrence or {}) if assembly is not None else {}

    def part_of(occ: str) -> str | None:
        occurrence = occurrences.get(occ)
        pn = occurrence.pn if occurrence is not None else occ
        return pn if pn in project.parts else None

    return {pn: len(fits.clearance_notes(pn, interfaces.root, part_of)[0]) for pn in project.parts}


def _overrun_issues(project: LoadedProject) -> Iterator[Issue]:
    """A value the record reads that no build output holds: an id, a title, a material or machine id or a part's
    request past its bound (``write_limits``). The record loads it, so the project opens and ``record.edit`` can fix
    it; the check names the field, the limit and the size, and the build refuses it the same way."""
    for each, subject in record_overruns(project):
        yield Issue(FAIL, each.as_finding(subject))


def _parameter_issues(pn: str, part: Loaded[Any]) -> Iterator[Issue]:
    """The range check of the long form ``{value, min, max}``, parameter by parameter: a bad one hides no other."""
    table = (part.document or {}).get("parameters")
    if not isinstance(table, Mapping):
        return
    for name, entry in table.items():
        if isinstance(entry, Mapping) and "value" in entry:
            found = _range_issue(pn, str(name), entry)
            if found is not None:
                yield found


def _load_case_issues(pn: str, part: Loaded[Any]) -> Iterator[Issue]:
    """A load case's id names it in ``<PN>/<id>``, the subject of its two checks, so a part holds each id once. Each
    repeat is a ``fail`` at its own entry; the first of an id is the one the repeats are measured against."""
    table = (part.document or {}).get("load_case")
    seen: set[str] = set()
    for index, entry in enumerate(table if isinstance(table, list) else ()):
        case = entry.get("id") if isinstance(entry, Mapping) else None
        if not isinstance(case, str):
            continue
        if case in seen:
            message = f"{pn} has more than one load case {case}, so its results can't be told apart"
            at = pointer("load_case", index, "id")
            yield issue(FAIL, "part.load_case_duplicate", part_file(pn), message, pointer=at, subject=pn)
        seen.add(case)


def _number(entry: Mapping[str, Any], key: str) -> float | None:
    """The number ``entry[key]`` holds, or ``None`` when it holds none. An integer past the float range is ``inf``."""
    value = entry.get(key)
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    try:
        return float(value)
    except OverflowError:
        return math.inf


def _range_issue(pn: str, name: str, entry: Mapping[str, Any]) -> Issue | None:
    path, at = part_file(pn), pointer("parameters", name)
    value, low, high = _number(entry, "value"), _number(entry, "min"), _number(entry, "max")
    if any(each is not None and not math.isfinite(each) for each in (value, low, high)):
        message = f"{pn} parameter {name} has a number that no float holds, so its range isn't checked"
        return issue(UNKNOWN, "parameters.unrepresentable", path, message, pointer=at, subject=pn)
    if value is None:
        return None
    if low is not None and high is not None and low > high:
        message = f"{pn} parameter {name} has min {low:g} above its max {high:g}"
        return issue(FAIL, "parameters.bad_range", path, message, pointer=at, subject=pn)
    if high is not None and value > high:
        message = f"{pn} parameter {name} = {value:g} is above its max {high:g}"
        return issue(FAIL, "parameters.out_of_range", path, message, pointer=at, subject=pn)
    if low is not None and value < low:
        message = f"{pn} parameter {name} = {value:g} is below its min {low:g}"
        return issue(FAIL, "parameters.out_of_range", path, message, pointer=at, subject=pn)
    return None


def _mount_issues(assembly: Loaded[Any]) -> Iterator[Issue]:
    """A ``mount`` belongs to a fixed joint and holds the point it is mounted at."""
    for path, document in (assembly.documents or {assembly.path: assembly.document or {}}).items():
        joints = document.get("joint")
        for joint_id, joint in joints.items() if isinstance(joints, Mapping) else ():
            mount = joint.get("mount") if isinstance(joint, Mapping) else None
            if isinstance(mount, Mapping):
                yield from _mount_findings(path, str(joint_id), joint, mount)


def _mount_findings(
    path: str, joint_id: str, joint: Mapping[str, Any], mount: Mapping[str, Any]
) -> Iterator[Issue]:
    at = pointer("joint", joint_id, "mount")
    if joint.get("type") != "fixed":
        message = f"joint {joint_id} is {joint.get('type')}, and only a fixed joint takes a mount"
        yield issue(FAIL, "joint.mount_not_fixed", path, message, pointer=at, subject=joint_id)
    if "point" not in mount:
        message = f"the mount of joint {joint_id} has no point"
        yield issue(FAIL, "joint.mount_point_missing", path, message, pointer=at, subject=joint_id)
