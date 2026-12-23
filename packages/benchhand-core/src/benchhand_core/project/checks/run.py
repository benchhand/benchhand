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
from benchhand_core.project.checks.operations import assembly_operations_issues
from benchhand_core.project.checks.references import references_issues
from benchhand_core.project.checks.schema import schema_issues
from benchhand_core.project.checks.status import result

ASSEMBLY_OPERATIONS = "assembly_operations"
"""The save check a project adds by listing it under ``flow.toml``'s ``[save]`` (design-v8.7 §2, M4.8)."""


def run_save_checks(project: LoadedProject) -> tuple[CheckResult, ...]:
    """One result for each of ``schema``, ``references`` and ``assembly_lint``, then ``assembly_operations`` when
    ``flow.toml``'s ``[save]`` lists it. A list in ``flow.toml`` can add checks and never drops one, so the first three
    always run."""
    results = [
        result("schema", schema_issues(project)),
        result("references", references_issues(project)),
        result("assembly_lint", assembly_lint_issues(project.assembly)),
    ]
    if ASSEMBLY_OPERATIONS in _listed(project):
        results.append(result(ASSEMBLY_OPERATIONS, assembly_operations_issues(project)))
    return tuple(results)


def _listed(project: LoadedProject) -> list[object]:
    """The checks ``flow.toml``'s ``[save]`` lists, as the file holds them, valid or not."""
    save = (project.flow.document or {}).get("save")
    checks = save.get("checks") if isinstance(save, Mapping) else None
    return checks if isinstance(checks, list) else []


def check_project(root: Path) -> tuple[CheckResult, ...]:
    """Load the project folder ``root`` and run its save checks."""
    return run_save_checks(load_project(root))
