# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The save checks over a loaded project (design-v8.7 §2, Checks per milestone). Running them writes nothing: a save
records their results (M2.8), and a failed one blocks release, not the save."""

from __future__ import annotations

from pathlib import Path

from benchhand_contracts.models.process.check_result_schema import CheckResult

from benchhand_core.project.checks.assembly_lint import DEFAULT_MAX_DEPTH, assembly_lint_issues
from benchhand_core.project.checks.loaded import LoadedProject, load_project
from benchhand_core.project.checks.references import references_issues
from benchhand_core.project.checks.schema import schema_issues
from benchhand_core.project.checks.status import Issue, result


def run_save_checks(project: LoadedProject) -> tuple[CheckResult, ...]:
    """One result for each of ``schema``, ``references`` and ``assembly_lint``. A list in ``flow.toml`` can add
    checks and never drops one, so all three always run."""
    return (
        result("schema", schema_issues(project)),
        result("references", references_issues(project)),
        result("assembly_lint", _lint(project)),
    )


def check_project(root: Path) -> tuple[CheckResult, ...]:
    """Load the project folder ``root`` and run its save checks."""
    return run_save_checks(load_project(root))


def _lint(project: LoadedProject) -> list[Issue]:
    config = project.settings.model
    max_depth = config.assembly.max_depth if config and config.assembly else DEFAULT_MAX_DEPTH
    if project.assembly.model is None:
        return []
    return assembly_lint_issues(project.assembly.model, max_depth)
