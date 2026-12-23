# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The save checks over a loaded project (design-v8.7 §2, Checks per milestone). Running them writes nothing: a save
records their results (M2.8), and a failed one blocks release, not the save."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from benchhand_contracts.models.process.check_result_schema import CheckResult

from benchhand_core.project.checks.assembly_lint import assembly_lint_issues
from benchhand_core.project.checks.loaded import LoadedProject, load_project
from benchhand_core.project.checks.operations import assembly_operations_issues, has_operations
from benchhand_core.project.checks.references import references_issues
from benchhand_core.project.checks.schema import schema_issues
from benchhand_core.project.checks.status import UNKNOWN, Issue, issue, result
from benchhand_core.project.load import FLOW_FILE
from benchhand_core.record.finding import pointer

ASSEMBLY_OPERATIONS = "assembly_operations"
"""The save check a project adds by listing it under ``flow.toml``'s ``[save]`` (design-v8.7 §2, M4.8). It applies to
a project whose assembly holds operations, so one that holds them and doesn't list it still gets its result."""


def run_save_checks(project: LoadedProject) -> tuple[CheckResult, ...]:
    """One result for each of ``schema``, ``references`` and ``assembly_lint``, then ``assembly_operations`` when
    ``flow.toml``'s ``[save]`` lists it or the assembly holds operations. A list in ``flow.toml`` can add checks and
    never drops one (design-v8.7 §2 [C-01]): the first three always run, and ``assembly_operations`` left out of an
    older list while the assembly holds operations still runs, and reads ``unknown`` with ``check.excluded`` unless
    it fails, since a known failure stays a failure [C-09]."""
    results = [
        result("schema", schema_issues(project)),
        result("references", references_issues(project)),
        result("assembly_lint", assembly_lint_issues(project.assembly)),
    ]
    if ASSEMBLY_OPERATIONS in _listed(project):
        results.append(result(ASSEMBLY_OPERATIONS, assembly_operations_issues(project)))
    elif has_operations(project.assembly):
        results.append(result(ASSEMBLY_OPERATIONS, [_excluded(), *assembly_operations_issues(project)]))
    return tuple(results)


def _excluded() -> Issue:
    message = (
        f"flow.toml's [save] leaves {ASSEMBLY_OPERATIONS} out though the assembly holds operations, so the check "
        "isn't credited: list it under [save]"
    )
    return issue(UNKNOWN, "check.excluded", FLOW_FILE, message, pointer=pointer("save", "checks"))


def _listed(project: LoadedProject) -> list[object]:
    """The checks ``flow.toml``'s ``[save]`` lists, as the file holds them, valid or not."""
    save = (project.flow.document or {}).get("save")
    checks = save.get("checks") if isinstance(save, Mapping) else None
    return checks if isinstance(checks, list) else []


def check_project(root: Path) -> tuple[CheckResult, ...]:
    """Load the project folder ``root`` and run its save checks."""
    return run_save_checks(load_project(root))
