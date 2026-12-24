# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The parameters ci.yml's neighbours pass to the shared workflows of sjors-agentic/ci-workflows."""

from __future__ import annotations

import fnmatch
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import taskfile_support
import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"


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


def test_every_shared_workflow_and_include_is_pinned_to_the_one_ci_workflows_release() -> None:
    # The tag commit of v3.8.0 (immutable); docs/package-contents.md at it names the check below.
    sha = "63a8cb9af0ad46cc45a2ea78c8176a1be8b8cbdf"
    pinned = set()
    for path in sorted(WORKFLOWS.glob("*.yml")):
        text = path.read_text(encoding="utf-8")
        pinned |= set(re.findall(r"sjors-agentic/ci-workflows/\S+@([0-9a-f]{40}) # (v\d+\.\d+\.\d+)", text))
        assert not re.search(r"sjors-agentic/ci-workflows/\S+@(?![0-9a-f]{40}\b)", text), path.name
    assert pinned == {(sha, "v3.8.0")}

    includes = taskfile_support.taskfile()["includes"]
    assert {name: include["taskfile"].rsplit("?ref=", 1)[1] for name, include in includes.items()} == {
        "hygiene": "v3.8.0",
        "package": "v3.8.0",
    }
    # Flattened, so the shared task is `task package:contents`, not `task package:package:contents`.
    assert includes["package"]["flatten"] is True
    assert includes["package"]["taskfile"].startswith(
        "https://github.com/sjors-agentic/ci-workflows.git//taskfiles/"
    )


def own_project_folders() -> set[str]:
    """The folders release.yml builds as uv projects of their own (kind `own`), from the release gate."""
    env = {**os.environ, "PYTHONPATH": str(ROOT / "tools" / "release")}
    done = subprocess.run(  # noqa: S603
        [sys.executable, "-m", "release_gate", "pypi-inventory"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    rows = [line.split() for line in done.stdout.splitlines()]
    return {folder for _, kind, folder in rows if kind == "own"}


def test_the_static_checks_build_every_project_the_release_builds_and_block_on_a_denied_path() -> None:
    with_ = call("security.yml", "static-checks")["with"]
    paths = with_["package-contents-paths"].split()

    assert with_["package-contents"] == "block"
    # The root is the uv workspace, whose members the check finds itself; the own projects are listed.
    assert paths[0] == "."
    assert set(paths[1:]) == own_project_folders()
    assert own_project_folders() == {
        "providers/sheet-flatmat",
        "providers/solver-calculix",
        "providers/topopt-scikit",
    }
    # `task package:contents` reads the same directories, so a local run checks what CI checks.
    assert taskfile_support.taskfile()["vars"]["PACKAGE_CONTENTS_PATHS"].split() == paths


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


SHARD_TASKS = ("test-shard", "test-shard-no-cov", "test-shard-pr")


def shard_step() -> dict[str, Any]:
    return next(s for s in call("ci.yml", "test-shard")["steps"] if s.get("name", "").startswith("Shard "))


def test_the_junit_upload_never_fails_the_shard_and_the_test_step_does_not_hide_a_failure() -> None:
    steps = call("ci.yml", "test-shard")["steps"]
    upload = next(s for s in steps if s.get("name") == "JUnit results of this shard")
    assert upload["continue-on-error"] is True
    # Only the upload is non-blocking: the test step (and every other) keeps its exit status.
    assert [s["name"] for s in steps if s.get("continue-on-error")] == ["JUnit results of this shard"]
    assert "continue-on-error" not in shard_step()


def test_every_shard_task_writes_a_junit_file_only_when_junit_xml_names_one() -> None:
    for task in SHARD_TASKS:
        (command,) = taskfile_support.commands(task)
        assert '${JUNIT_XML:+--junitxml="$JUNIT_XML"}' in command, task
        assert command.count("--junitxml") == 1, task


def test_ci_names_the_junit_file_outside_pull_requests_only() -> None:
    # The shared step runs `test-shard-pr` and `test-shard` on a pull request, and `test-shard-no-cov` and
    # `test-shard` elsewhere. A pull request's run is never read, so on none of those paths is a file written.
    step = shard_step()
    expression = step["env"]["JUNIT_XML"]
    assert expression == (
        "${{ github.event_name != 'pull_request' && format('junit-shard-{0}.xml', matrix.group) || '' }}"
    )
    # The upload reads the same name.
    upload = next(
        s for s in call("ci.yml", "test-shard")["steps"] if s.get("name") == "JUnit results of this shard"
    )
    assert upload["with"]["path"] == "junit-shard-${{ matrix.group }}.xml"
    for task in ("test-shard", "test-shard-pr", "test-shard-no-cov"):
        assert f"task {task} -- " in step["run"]
    assert "--junitxml" not in step["run"]


@pytest.mark.parametrize("task", SHARD_TASKS)
def test_a_shard_task_passes_junitxml_to_pytest_only_with_junit_xml_set(task: str, tmp_path: Path) -> None:
    # Run the task's real command with a stand-in `uv` that records its arguments.
    (tmp_path / "uv").write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$ARGS_FILE"\n', encoding="utf-8")
    (tmp_path / "uv").chmod(0o755)
    (command,) = taskfile_support.commands(task)
    script = command.replace("{{.CLI_ARGS}}", "3 8")
    base = {"PATH": f"{tmp_path}:/usr/bin:/bin", "ARGS_FILE": str(tmp_path / "args")}

    for junit, expected in (("", []), ("junit-shard-3.xml", ["--junitxml=junit-shard-3.xml"])):
        subprocess.run(["sh", "-c", script], check=True, env={**base, "JUNIT_XML": junit})  # noqa: S603, S607
        args = (tmp_path / "args").read_text(encoding="utf-8").split()
        assert [a for a in args if a.startswith("--junitxml")] == expected
        assert args[args.index("--group") + 1 : args.index("--group") + 2] == ["3"]
