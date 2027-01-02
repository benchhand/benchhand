# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The checks a project's parts, joints and assembly make applicable that its ``flow.toml`` lists leave out (bead
bhn-fvu9j; design-v8.7 §2, Checks per milestone).

Such a check is still expected, and reads ``unknown`` with ``check.excluded``, so nothing credits it. An init adds
each one to the shipped lists it writes (:func:`seeded_lists`), and a save warns with ``check.unlisted`` for each
one its version's ``flow.toml`` leaves out (:func:`missing_warning`), naming the list to add it to."""

from __future__ import annotations

import tomllib
from collections.abc import Sequence

import tomlkit
from benchhand_contracts import Finding
from benchhand_contracts.models.process.check_result_schema import CheckResultMilestone
from benchhand_contracts.models.project.flow_schema import FlowFile
from benchhand_contracts.models.project.part_schema import PartFile
from pydantic import ValidationError

from benchhand_core.checks.expected import CheckRegistry, Record, expected_set, made_parts
from benchhand_core.process.registry import resolved_materials
from benchhand_core.process.shipped import shipped_processes
from benchhand_core.project.checks.loaded import LoadedProject
from benchhand_core.project.checks.operations import has_operations
from benchhand_core.project.checks.order import ASSEMBLY_ORDER, installing_subjects
from benchhand_core.project.load import FLOW_FILE
from benchhand_core.record.finding import pointer, warning

CHECK_UNLISTED = "check.unlisted"
PROCESS_UNSUPPORTED = "process.unsupported"
UNSUPPORTED = "unsupported"
"""The gap of a part's process pair when no plugin runs it (``checks.expected.CheckRegistry.pairs``)."""
ASSEMBLY_OPERATIONS = "assembly_operations"
_SAVE = CheckResultMilestone.save.value


def applicable_checks(project: LoadedProject, flow: FlowFile | None) -> list[tuple[str, str]]:
    """Each ``(milestone, check)`` the record of ``project`` makes applicable that the lists of ``flow`` leave out,
    in milestone order, then check order: the save's assembly checks when the assembly holds operations, and each
    build or release check whose pair the build's check registry expects, from the shipped process plugins and the
    parts' resolved materials as a build resolves them (review of PR #1819 r1, P1 3), and the list doesn't name. A
    check the registry declares inapplicable to a subject, one a list alone would add, or a part's process that no
    shipped plugin runs (:func:`unavailable_processes`) isn't one."""
    listed = set(_entries(flow, _SAVE))
    missing = []
    if has_operations(project.assembly):
        missing += [(_SAVE, check) for check in (ASSEMBLY_OPERATIONS, ASSEMBLY_ORDER) if check not in listed]
    pairs = expected_set(_registry(project), _record(project), flow).pairs
    found = {
        (pair.milestone.value, pair.check)
        for pair in pairs
        if pair.excluded and pair.inapplicable is None and pair.gap != UNSUPPORTED
    }
    order = [each.value for each in CheckResultMilestone]
    return missing + sorted(found, key=lambda each: (order.index(each[0]), each[1]))


def unavailable_processes(project: LoadedProject) -> list[str]:
    """Each process a made part of ``project`` names that no shipped plugin runs, sorted: its checks can't run, so no
    list entry would credit them, and the seed adds none for it."""
    parts = _parts(project)
    shipped = shipped_processes().plugins
    return sorted(
        {part.process for _, part in made_parts(parts) if part.process and part.process not in shipped}
    )


def _parts(project: LoadedProject) -> dict[str, PartFile]:
    return {pn: each.model for pn, each in project.parts.items() if each.model is not None}


def _record(project: LoadedProject) -> Record:
    interfaces = project.interfaces.model
    return Record(
        _parts(project),
        project.assembly.model,
        interfaces.root if interfaces is not None else None,
        tuple(installing_subjects(project.assembly)),
    )


def _registry(project: LoadedProject) -> CheckRegistry:
    """The check registry a build of ``project`` uses: the shipped plugins, each part's material resolved."""
    registry = shipped_processes()
    materials = project.materials.model
    resolved = resolved_materials(registry, _parts(project), materials.root if materials is not None else {})
    return registry.check_registry(resolved)


def _entries(flow: FlowFile | None, milestone: str) -> list[str]:
    table = getattr(flow, milestone, None)
    return list(getattr(table, "checks", None) or [])


def seeded_lists(lists: bytes, project: LoadedProject) -> bytes:
    """The shipped ``lists`` with each check the record of ``project`` makes applicable added to its milestone's
    list, so a new project's flow lists them all; ``lists`` as they are when they add none or can't be read."""
    try:
        flow = FlowFile.model_validate(tomllib.loads(lists.decode("utf-8")))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError, ValidationError):
        return lists
    missing = applicable_checks(project, flow)
    if not missing:
        return lists
    document = tomlkit.parse(lists.decode("utf-8"))
    for milestone, check in missing:
        table = document.setdefault(milestone, tomlkit.table())
        checks = table.setdefault("checks", tomlkit.array())
        checks.append(check)
    return tomlkit.dumps(document).encode("utf-8")


def missing_warning(project: LoadedProject, flow: FlowFile | None) -> list[Finding]:
    """The ``check.unlisted`` warning of a save whose ``flow.toml`` leaves out checks the record makes applicable,
    naming each with its list, and a ``process.unsupported`` warning naming each part's process that no shipped
    plugin runs, whose checks no list entry would credit; empty when neither holds."""
    found: list[Finding] = []
    missing = applicable_checks(project, flow)
    if missing:
        found.append(
            warning(
                CHECK_UNLISTED,
                FLOW_FILE,
                f"flow.toml leaves out checks this record makes applicable, so each reads unknown with "
                f"check.excluded and nothing credits it: {_named(missing)}",
                pointer=pointer(missing[0][0], "checks"),
                action=f"Add each to its list in flow.toml: {_named(missing)}.",
            )
        )
    unavailable = unavailable_processes(project)
    if unavailable:
        found.append(
            warning(
                PROCESS_UNSUPPORTED,
                FLOW_FILE,
                f"no process plugin of this release runs {', '.join(unavailable)}, so the checks of the parts that "
                "name it read unknown with process.unsupported whatever flow.toml lists",
            )
        )
    return found


def _named(missing: Sequence[tuple[str, str]]) -> str:
    by: dict[str, list[str]] = {}
    for milestone, check in missing:
        by.setdefault(milestone, []).append(check)
    return "; ".join(f"[{milestone}] {', '.join(checks)}" for milestone, checks in by.items())
