# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What ci.yml's shared-workflow parameters must agree with elsewhere: the project inventory, the Taskfile, release.yml
and the scanner pin of tools/celcheck; what the flake report reads of ci.yml; and what the nightly and smoke jobs may
reach (read access, no secret, the artifacts they upload). Pins of a single value in one file are left to actionlint
and zizmor."""

from __future__ import annotations

import fnmatch
import importlib.util
import re
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Any

import pytest
import taskfile_support
import yaml
from release_gate.pypi import BUILD_ONLY, OWN, inventory

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"


def _workflow(name: str) -> dict[str, Any]:
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))


def triggers(workflow: dict[Any, Any]) -> dict[str, Any]:
    """The `on:` map; YAML 1.1 reads the key `on` as the boolean True."""
    return workflow[True]


def call(name: str, job: str) -> dict[str, Any]:
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))["jobs"][job]


# The pinned shared workflow, by full SHA (the version is a comment, which the YAML parser drops).
SHARED = re.compile(
    r"^sjors-agentic/ci-workflows/\.github/workflows/(?P<name>[a-z-]+\.yml)@(?P<sha>[0-9a-f]{40})$"
)


def test_the_local_audit_runs_in_ci_over_all_three_product_lockfiles() -> None:
    # The shared audit passes an advisory scored CVSS 0.0; `task audit` fails on every unwaived finding.
    steps = call("ci.yml", "lint")["steps"]
    assert [step.get("run") for step in steps].count("task audit") == 1
    setup = next(step for step in steps if step.get("uses") == "./.github/actions/setup-ci")
    assert "osv-scanner" in setup["with"]["mise-tools"].split()
    [command] = taskfile_support.commands("audit")
    assert set(re.findall(r"--lockfile\s+(\S+)", command)) == {
        "uv.lock",
        "ui/pnpm-lock.yaml",
        "contracts/pnpm-lock.yaml",
    }


def test_the_shared_dependency_audit_fails_on_any_severity_and_still_reads_the_product_lockfiles() -> None:
    with_ = call("security.yml", "static-checks")["with"]
    excluded = with_["supply-chain-exclude-paths"].split()

    # It also covers the inputs the local audit does not, such as the Go dependencies of tools/celcheck.
    assert with_["supply-chain-severity"] == "low"
    for lockfile in ("uv.lock", "ui/pnpm-lock.yaml", "contracts/pnpm-lock.yaml"):
        # The shared workflow matches with fnmatch, where `*` crosses `/`.
        assert not any(fnmatch.fnmatch(lockfile, glob) for glob in excluded), lockfile


def test_the_package_check_blocks_in_ci_yml_alone() -> None:
    # In ci.yml, so the required `check` judges it on a pull request and in the merge queue (security.yml has no
    # `merge_group` trigger); security.yml leaves the part off.
    job = call("ci.yml", "package-contents")
    with_ = job["with"]
    used = SHARED.match(job["uses"])
    assert used is not None
    assert used["name"] == "static-checks.yml"
    assert "package-contents" in call("ci.yml", "check")["needs"]
    assert with_["package-contents"] == "block"
    assert {name: with_[name] for name in ("supply-chain", "security", "secrets-scan")} == dict.fromkeys(
        ("supply-chain", "security", "secrets-scan"), False
    )
    assert "package-contents" not in call("security.yml", "static-checks")["with"]


def test_the_package_check_lists_the_inventorys_own_projects_and_the_taskfile_the_same() -> None:
    paths = call("ci.yml", "package-contents")["with"]["package-contents-paths"].split()
    # The root is the uv workspace, whose members the check finds itself; the own projects are listed.
    own = {str(source.folder) for source in inventory(ROOT) if source.kind == OWN}
    assert own
    assert paths[0] == "."
    assert set(paths[1:]) == own
    # `task package:contents` reads the same directories, so a local run checks what CI checks.
    assert taskfile_support.taskfile()["vars"]["PACKAGE_CONTENTS_PATHS"].split() == paths


def load_wheel_smoke(monkeypatch: pytest.MonkeyPatch) -> Any:
    """tools/celcheck/wheel_smoke.py, a script outside every package, as a module."""
    spec = importlib.util.spec_from_file_location(
        "wheel_smoke", ROOT / "tools" / "celcheck" / "wheel_smoke.py"
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, module)  # its dataclasses look their module up there
    spec.loader.exec_module(module)
    return module


def test_the_build_only_celcheck_archives_are_scanned_at_the_commit_and_date_release_yml_and_ci_yml_pin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # No tag build builds tools/celcheck (kind build-only, not own), so neither the package-contents job nor the
    # release's check before PyPI reads its archives: `task celcheck-wheel` scans them with the scanner that
    # wheel_smoke.py pins, which must be the commit and resolution date release.yml and ci.yml's package check use.
    [celcheck] = [source for source in inventory(ROOT) if source.project == "benchhand-celcheck"]
    assert celcheck.kind == BUILD_ONLY
    assert (
        str(celcheck.folder)
        not in call("ci.yml", "package-contents")["with"]["package-contents-paths"].split()
    )
    smoke = load_wheel_smoke(monkeypatch)
    release = next(
        step for step in call("release.yml", "pypi")["steps"] if step.get("id") == "package-contents"
    )
    assert f"ci-workflows@{smoke.SCANNER_REF}" in release["run"]
    assert f'--exclude-newer "{smoke.SCANNER_RESOLUTION}"' in release["run"]
    used = SHARED.match(call("ci.yml", "package-contents")["uses"])
    assert used is not None
    assert used["sha"] == smoke.SCANNER_REF


def planned_groups() -> list[str]:
    """The shard groups ci.yml plans: 1 to SPLITS, the one count the `plan` step sets."""
    plan = next(step for step in call("ci.yml", "changes")["steps"] if step.get("id") == "plan")
    return [str(group) for group in range(1, int(plan["env"]["SPLITS"]) + 1)]


def test_the_flake_report_globs_the_junit_artifact_of_every_planned_shard_and_no_other_upload() -> None:
    job = call("flake-report.yml", "flake-report")
    steps = call("ci.yml", "test-shard")["steps"]
    upload = next(s for s in steps if s.get("name") == "JUnit results of this shard")
    coverage = next(s for s in steps if s.get("name") == "Coverage data of this shard")
    glob = job["with"]["artifact-glob"]

    groups = planned_groups()
    assert groups[0] == "1"
    assert len(groups) > 1
    for group in groups:
        assert fnmatch.fnmatchcase(upload["with"]["name"].replace("${{ matrix.group }}", group), glob), group
    # The coverage data of a shard is not evidence of a flaky test.
    assert not fnmatch.fnmatchcase(coverage["with"]["name"].replace("${{ matrix.group }}", groups[0]), glob)


SHARD_TASKS = ("test-shard", "test-shard-no-cov", "test-shard-pr")


def test_only_the_junit_upload_is_best_effort_and_it_reads_the_file_the_shard_writes() -> None:
    steps = call("ci.yml", "test-shard")["steps"]
    upload = next(s for s in steps if s.get("name") == "JUnit results of this shard")
    (shard,) = [s for s in steps if "JUNIT_XML" in s.get("env", {})]

    # The upload never fails a shard whose tests passed; every other step, the tests above all, keeps its exit status.
    assert upload["continue-on-error"] is True
    assert [s for s in steps if s.get("continue-on-error") and s is not upload] == []
    # Under the name the upload reads: a path the shard never writes would leave the flake report without evidence, as
    # a missing file is ignored.
    expression = shard["env"]["JUNIT_XML"]
    name = upload["with"]["path"].replace("${{ matrix.group }}", "{0}")
    assert f"format('{name}', matrix.group)" in expression


EVENT_TERM = re.compile(r"github\.event_name (?P<op>==|!=) '(?P<event>[a-z_]+)'")


def holds_on(terms: list[str], event: str) -> bool:
    """Whether every `&&` term is true on `event`. The terms are `!cancelled()`, a `github.event_name` comparison or a
    `format(...)` call; any other term fails, so an expression this reader doesn't know is not read as true."""
    results = []
    for term in terms:
        match = EVENT_TERM.fullmatch(term)
        if match:
            results.append((match["event"] == event) == (match["op"] == "=="))
        else:
            assert term == "!cancelled()" or term.startswith("format("), term
            results.append(True)
    return all(results)


def conjuncts(expression: str) -> list[str]:
    body = expression.removeprefix("${{").removesuffix("}}").strip()
    return [term.strip() for term in body.split(" || ")[0].split(" && ")]


@pytest.mark.parametrize("event", ["pull_request", "merge_group", "schedule", "workflow_dispatch", "push"])
def test_the_shard_writes_its_junit_file_and_uploads_it_on_the_same_events_and_after_a_failed_test(
    event: str,
) -> None:
    # `push` is a workflow_call caller's event: the called run reads the caller's.
    steps = call("ci.yml", "test-shard")["steps"]
    upload = next(s for s in steps if s.get("name") == "JUnit results of this shard")
    (shard,) = [s for s in steps if "JUNIT_XML" in s.get("env", {})]

    writes = holds_on(conjuncts(shard["env"]["JUNIT_XML"]), event)
    uploads = holds_on(conjuncts(upload["if"]), event)

    # The flake report reads the merge queue, the nightly run and a dispatch; a pull request's run stays out of it.
    assert writes == uploads == (event != "pull_request")
    # Without `!cancelled()` a shard whose tests failed uploads nothing, and the failures are the report's evidence.
    assert "!cancelled()" in conjuncts(upload["if"])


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


def test_the_flake_report_reads_the_workflow_that_uploads_the_junit_files_on_every_event_that_uploads_them() -> (
    None
):
    report = _workflow("flake-report.yml")
    job = report["jobs"]["flake-report"]
    used = SHARED.match(job["uses"])

    # The nightly report: a schedule and a dispatch, reading with the access the shared workflow declares.
    assert set(triggers(report)) == {"schedule", "workflow_dispatch"}
    assert report["permissions"] == {"contents": "read"}
    assert used is not None
    assert used["name"] == "flake-report.yml"
    assert job["permissions"] == {"contents": "read", "actions": "read"}
    # It reads the runs of the workflow that uploads, on the events that upload (the shard's JUNIT_XML is set outside
    # pull requests), and the artifact of each shard has a name of its own.
    uploader = call("ci.yml", "test-shard")["steps"]
    assert job["with"]["workflows"].split() == ["ci.yml"]
    assert {"merge_group", "schedule", "workflow_dispatch"} <= set(triggers(_workflow("ci.yml")))
    upload = next(s for s in uploader if s.get("name") == "JUnit results of this shard")
    assert "${{ matrix.group }}" in upload["with"]["name"]


def test_reuse_is_run_with_uvx_at_the_version_the_hook_pins_and_is_no_mise_tool() -> None:
    # mise's pipx backend failed on the self-hosted pool, so neither CI's lint job nor mise.toml installs reuse.
    mise_tools = [
        tool
        for step in call("ci.yml", "lint")["steps"]
        for tool in step.get("with", {}).get("mise-tools", "").split()
    ]
    mise_toml = tomllib.loads((ROOT / "mise.toml").read_text(encoding="utf-8"))
    assert not [tool for tool in mise_tools if "reuse" in tool]
    assert not [tool for tool in mise_toml["tools"] if "reuse" in tool]

    # The task and the pre-commit hook pin the same release.
    [command] = taskfile_support.commands("reuse")
    task_pin = re.search(r"reuse\[[^\]]*\]==(\S+)'", command)
    assert task_pin is not None
    assert command.startswith("uvx ")
    hooks = yaml.safe_load((ROOT / ".pre-commit-config.yaml").read_text(encoding="utf-8"))["repos"]
    [hook_rev] = [repo["rev"] for repo in hooks if repo["repo"].endswith("/reuse-tool")]
    assert hook_rev == f"v{task_pin[1]}"


def _eval_jobs() -> dict[str, dict[str, Any]]:
    """The jobs of the nightly run (every job of ci.yml's schedule run) and the release smoke job."""
    jobs = {f"ci.yml:{name}": job for name, job in _workflow("ci.yml")["jobs"].items()}
    return {**jobs, "release.yml:smoke": call("release.yml", "smoke")}


def _steps(job: dict[str, Any], action: str) -> list[dict[str, Any]]:
    return [step for step in job.get("steps", []) if str(step.get("uses", "")).startswith(f"{action}@")]


def test_the_nightly_and_smoke_jobs_have_read_access_only() -> None:
    # FR-047. A job grants itself more than the workflow does, so each job's map is read as well. zizmor doesn't flag a
    # job-level `contents: write`, so this is the check of ci.yml's jobs.
    assert _workflow("ci.yml")["permissions"] == {"contents": "read"}
    assert call("release.yml", "smoke")["permissions"] == {"contents": "read"}
    for name, job in _eval_jobs().items():
        assert "write" not in job.get("permissions", {}).values(), name
    assert "write" not in _workflow("release.yml").get("permissions", {}).values()


def test_the_nightly_and_smoke_jobs_upload_only_junit_and_coverage_files() -> None:
    uploaded = {
        name: [step["with"]["path"] for step in _steps(job, "actions/upload-artifact")]
        for name, job in _eval_jobs().items()
    }
    assert uploaded["release.yml:smoke"] == []
    assert {path for paths in uploaded.values() for path in paths} <= {
        "junit-shard-${{ matrix.group }}.xml",
        "coverage-shard-${{ matrix.group }}.data",
    }


def test_one_static_checks_job_runs_the_shared_workflow_with_the_parts_the_separate_workflows_ran() -> None:
    assert list(_workflow("security.yml")["jobs"]) == ["static-checks"]
    assert not (WORKFLOWS / "secrets.yml").exists()

    job = call("security.yml", "static-checks")
    used = SHARED.match(job["uses"])
    assert used is not None
    assert used["name"] == "static-checks.yml"
    # The called workflow declares `actions: read`, which the caller has to grant.
    assert job["permissions"] == {"contents": "read", "actions": "read"}
    # The history scan runs outside pull requests (ci.yml's lint job scans the new commits); the security part is off;
    # zizmor reports without failing.
    assert job["with"]["secrets-scan"] == "${{ github.event_name != 'pull_request' }}"
    assert job["with"]["security"] is False
    assert job["with"]["supply-chain-report-only"] == "zizmor"


def test_the_celcheck_wheel_job_runs_the_task_that_scans_the_archives_with_the_releases_scanner(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    job = call("ci.yml", "celcheck-wheel")
    assert [step["run"] for step in job["steps"] if "run" in step] == ["task celcheck-wheel"]
    assert any(
        "tools/celcheck/wheel_smoke.py" in command for command in taskfile_support.commands("celcheck-wheel")
    )
    assert load_wheel_smoke(monkeypatch).SCANNER[-3:] == ("-m", "ciwf.package_contents", "dists")
    # The release blocks on the scanner's findings, as the package check in ci.yml does.
    release = next(
        step for step in call("release.yml", "pypi")["steps"] if step.get("id") == "package-contents"
    )
    assert release["env"]["CIWF_MODE"] == "block"
