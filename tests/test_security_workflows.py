# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The parameters ci.yml's neighbours pass to the shared workflows of sjors-agentic/ci-workflows."""

from __future__ import annotations

import fnmatch
import re
from pathlib import Path
from typing import Any

import taskfile_support
import yaml

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"


def call(name: str, job: str) -> dict[str, Any]:
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))["jobs"][job]


def test_the_local_audit_runs_in_ci_over_all_three_product_lockfiles() -> None:
    # The shared audit passes an advisory scored CVSS 0.0; `task audit` fails on every unwaived finding.
    steps = call("ci.yml", "lint")["steps"]
    assert [step.get("run") for step in steps].count("task audit") == 1
    setup = next(step for step in steps if step.get("uses") == "./.github/actions/setup-ci")
    assert "osv-scanner" in setup["with"]["mise-tools"].split()
    assert taskfile_support.commands("audit") == [
        "osv-scanner scan source --lockfile uv.lock --lockfile ui/pnpm-lock.yaml --lockfile contracts/pnpm-lock.yaml"
    ]


def test_the_shared_dependency_audit_fails_on_an_advisory_of_any_severity() -> None:
    # It also covers the inputs the local audit does not, such as the Go dependencies of tools/celcheck.
    assert call("security.yml", "static-checks")["with"]["supply-chain-severity"] == "low"


def test_the_dependency_audit_still_reads_the_product_lockfiles() -> None:
    excluded = call("security.yml", "static-checks")["with"]["supply-chain-exclude-paths"].split()

    for lockfile in ("uv.lock", "ui/pnpm-lock.yaml", "contracts/pnpm-lock.yaml"):
        # The shared workflow matches with fnmatch, where `*` crosses `/`.
        assert not any(fnmatch.fnmatch(lockfile, glob) for glob in excluded)


# The pinned shared workflow, by full SHA (the version is a comment, which the YAML parser drops).
SHARED = re.compile(
    r"^sjors-agentic/ci-workflows/\.github/workflows/(?P<name>[a-z-]+\.yml)@(?P<sha>[0-9a-f]{40})$"
)


def test_one_static_checks_job_replaces_the_supply_chain_and_secrets_scan_jobs() -> None:
    assert list(yaml.safe_load((WORKFLOWS / "security.yml").read_text(encoding="utf-8"))["jobs"]) == [
        "static-checks"
    ]
    assert not (WORKFLOWS / "secrets.yml").exists()

    job = call("security.yml", "static-checks")
    used = SHARED.match(job["uses"])
    assert used is not None
    assert used["name"] == "static-checks.yml"
    # The called workflow declares `actions: read`, which the caller has to grant.
    assert job["permissions"] == {"contents": "read", "actions": "read"}


def test_the_folded_job_keeps_the_parts_the_separate_workflows_ran() -> None:
    with_ = call("security.yml", "static-checks")["with"]

    # The supply-chain audit ran on a pull request; the history scan did not (ci.yml's lint job scans the new commits).
    assert with_["secrets-scan"] == "${{ github.event_name != 'pull_request' }}"
    # The security part (actionlint, pins, trivy, checkov) never ran here; the fold does not switch it on.
    assert with_["security"] is False
    assert with_["supply-chain-report-only"] == "zizmor"


def test_the_flake_report_reads_the_junit_artifacts_ci_uploads_outside_pull_requests() -> None:
    workflow = yaml.safe_load((WORKFLOWS / "flake-report.yml").read_text(encoding="utf-8"))
    job = workflow["jobs"]["flake-report"]
    used = SHARED.match(job["uses"])
    assert used is not None
    assert used["name"] == "flake-report.yml"
    assert job["permissions"] == {"contents": "read", "actions": "read"}
    assert workflow[True]["workflow_dispatch"] is None  # YAML reads the key `on` as true
    assert len(workflow[True]["schedule"]) == 1
    assert job["with"]["workflows"] == "ci.yml"

    upload = next(
        s for s in call("ci.yml", "test-shard")["steps"] if s.get("name") == "JUnit results of this shard"
    )
    assert upload["if"] == "${{ !cancelled() && github.event_name != 'pull_request' }}"
    assert upload["with"]["name"] == "junit-shard-${{ matrix.group }}"
    assert upload["with"]["path"] == "junit-shard-${{ matrix.group }}.xml"
    assert fnmatch.fnmatchcase("junit-shard-3", job["with"]["artifact-glob"])


def test_every_shard_task_writes_the_junit_file_the_upload_step_reads() -> None:
    for task in ("test-shard", "test-shard-no-cov", "test-shard-pr"):
        (command,) = taskfile_support.commands(task)
        assert command.rstrip().endswith('--junitxml="junit-shard-$1.xml"'), task
