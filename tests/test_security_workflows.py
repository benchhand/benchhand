# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The parameters ci.yml's neighbours pass to the shared security workflows of sjors-agentic/ci-workflows."""

from __future__ import annotations

import fnmatch
from pathlib import Path
from typing import Any

import yaml

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"


def call(name: str, job: str) -> dict[str, Any]:
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))["jobs"][job]


def test_the_local_audit_runs_in_ci_over_all_three_product_lockfiles() -> None:
    # The shared audit passes an advisory scored CVSS 0.0; `just audit` fails on every unwaived finding.
    assert [step.get("run") for step in call("security.yml", "audit")["steps"]][-1] == "just audit"
    recipe = next(
        line
        for line in (WORKFLOWS.parents[1] / "justfile").read_text(encoding="utf-8").splitlines()
        if line.strip().startswith("osv-scanner scan source")
    )
    assert {arg for arg in recipe.split() if arg.endswith((".lock", ".yaml"))} == {
        "uv.lock",
        "ui/pnpm-lock.yaml",
        "contracts/pnpm-lock.yaml",
    }


def test_the_shared_dependency_audit_fails_on_an_advisory_of_any_severity() -> None:
    # It also covers the inputs the local audit does not, such as the Go dependencies of tools/celcheck.
    assert call("security.yml", "supply-chain")["with"]["severity"] == "low"


def test_the_dependency_audit_still_reads_the_product_lockfiles() -> None:
    excluded = call("security.yml", "supply-chain")["with"]["exclude-paths"].split()

    for lockfile in ("uv.lock", "ui/pnpm-lock.yaml", "contracts/pnpm-lock.yaml"):
        # The shared workflow matches with fnmatch, where `*` crosses `/`.
        assert not any(fnmatch.fnmatch(lockfile, glob) for glob in excluded)
