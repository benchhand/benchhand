# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The runner routing of ci.yml (bead bhn-h378s): one shared-selector call per routed job, a fallback that never fails the run."""

from __future__ import annotations

import json
import os
import re
import subprocess
import tomllib
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
CI_TEXT = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
CI = yaml.safe_load(CI_TEXT)
JOBS: dict[str, Any] = CI["jobs"]

# The shared selector (srobroek/ci-workflows), pinned by full SHA with its version as a comment.
SELECT_RUNNER = re.compile(r"srobroek/ci-workflows/\.github/workflows/select-runner\.yml@[0-9a-f]{40}")
SELECT_RUNNER_LINE = re.compile(SELECT_RUNNER.pattern + r" # v\d+\.\d+\.\d+$", re.MULTILINE)
SHARD_SELECTORS = [f"select-runner-tests-{group}" for group in range(1, 7)]
# selector job -> class
SELECTORS = {**dict.fromkeys(SHARD_SELECTORS, "heavy"), "select-runner-lint": "light"}
# Pull requests never route the shards, and the other events route them only while POOL_TESTS is 'true'.
TESTS_GATE = "${{ github.event_name != 'pull_request' && vars.POOL_TESTS == 'true' }}"


# An org owns this many heavy runners (gh-runner-pool).
HEAVY_RUNNERS_PER_ORG = 6


def plan_step() -> dict[str, Any]:
    (step,) = (s for s in JOBS["tests-plan"]["steps"] if s["id"] == "plan")
    return step


def run_plan(tmp_path: Path) -> dict[str, str]:
    """Run the shard plan step the way a runner does and return its step outputs."""
    step = plan_step()
    output = tmp_path / "github-output"
    output.write_text("", encoding="utf-8")
    subprocess.run(
        ["bash", "-euo", "pipefail", "-c", step["run"]],
        check=True,
        env={**os.environ, **step["env"], "GITHUB_OUTPUT": str(output)},
    )
    return dict(line.split("=", 1) for line in output.read_text(encoding="utf-8").splitlines())


def test_every_select_runner_job_is_a_routed_jobs_selector() -> None:
    assert {name for name in JOBS if name.startswith("select-runner")} == set(SELECTORS)


@pytest.mark.parametrize("selector", SELECTORS)
def test_a_selector_calls_the_pinned_shared_selector_with_its_class(selector: str) -> None:
    job = JOBS[selector]

    assert SELECT_RUNNER.fullmatch(job["uses"])
    # The queue-trust check reads the merge queue with this grant; nothing more.
    assert job["permissions"] == {"contents": "read", "pull-requests": "read"}
    # min-idle stays at its default of 1 and the fallback is computed; the shared selector never forces a route.
    assert job["with"] == {
        "class": SELECTORS[selector],
        "blacksmith": "${{ vars.BLACKSMITH_ENABLED || 'false' }}",
    }
    assert job["secrets"] == {"app-private-key": "${{ secrets.RUNNER_SELECT_APP_KEY }}"}
    assert "needs" not in job


def test_every_selector_call_is_pinned_with_its_version() -> None:
    uses_lines = [
        line for line in CI_TEXT.splitlines() if "ci-workflows/.github/workflows/select-runner.yml" in line
    ]

    assert len(uses_lines) == len(SELECTORS)
    assert len(SELECT_RUNNER_LINE.findall(CI_TEXT)) == len(SELECTORS)
    assert len({line.strip() for line in uses_lines}) == 1


def test_the_shard_selectors_skip_pull_requests_and_wait_for_pool_tests() -> None:
    for selector in SHARD_SELECTORS:
        assert JOBS[selector]["if"] == TESTS_GATE
    # lint routes on every event.
    assert "if" not in JOBS["select-runner-lint"]


def test_lint_runs_whatever_its_selector_did_and_falls_back_to_hosted() -> None:
    job = JOBS["lint"]

    assert job["needs"] == "select-runner-lint"
    assert job["if"] == "${{ !cancelled() }}"
    assert (
        job["runs-on"] == "${{ fromJSON(needs.select-runner-lint.outputs.runs-on || '\"ubuntu-latest\"') }}"
    )


def test_each_shard_reads_its_own_selector_and_falls_back_to_hosted(tmp_path: Path) -> None:
    job = JOBS["tests"]
    groups = json.loads(run_plan(tmp_path)["matrix"])["group"]

    assert job["needs"] == ["tests-plan", *SHARD_SELECTORS]
    assert job["if"] == "${{ !cancelled() }}"
    branches = [
        f"matrix.group == {group} && (needs.select-runner-tests-{group}.outputs.runs-on || '\"ubuntu-latest\"')"
        for group in groups
    ]
    runs_on = " ".join(job["runs-on"].split())
    assert runs_on == "${{ fromJSON( " + " || ".join(branches) + " || '\"ubuntu-latest\"') }}"


def test_the_gate_needs_each_routed_job_and_no_selector() -> None:
    needs = JOBS["check"]["needs"]

    assert {"tests", "lint"} <= set(needs)
    assert not any(name.startswith("select-runner") for name in needs)


def test_the_shard_count_has_one_source_and_one_selector_per_shard(tmp_path: Path) -> None:
    outputs = run_plan(tmp_path)
    matrix = json.loads(outputs["matrix"])
    splits = int(outputs["splits"])
    plan = JOBS["tests-plan"]

    # `tests` takes its whole matrix from the plan, on every event.
    assert matrix == {"splits": [splits], "group": list(range(1, splits + 1))}
    assert plan["outputs"] == {
        "splits": "${{ steps.plan.outputs.splits }}",
        "matrix": "${{ steps.plan.outputs.matrix }}",
    }
    assert plan["permissions"] == {}
    # A plan job that fails before its step publishes leaves the outputs empty; the defaults keep the shards running.
    default_matrix = json.dumps(matrix, separators=(",", ":"))
    assert (
        JOBS["tests"]["strategy"]["matrix"]
        == f"${{{{ fromJSON(needs.tests-plan.outputs.matrix || '{default_matrix}') }}}}"
    )
    # Every shard has a selector call, and an org's heavy runners can take every shard at once.
    assert len(SHARD_SELECTORS) == splits == HEAVY_RUNNERS_PER_ORG


def test_every_other_shard_count_reads_the_plan(tmp_path: Path) -> None:
    shards_job = JOBS["shards"]
    shards_step = next(s for s in shards_job["steps"] if "test-shards-complete" in s.get("run", ""))
    coverage_step = next(s for s in JOBS["check"]["steps"] if "coverage combine" in s.get("run", ""))

    assert shards_job["needs"] == "tests-plan"
    default_splits = int(run_plan(tmp_path)["splits"])
    from_plan = f"${{{{ needs.tests-plan.outputs.splits || '{default_splits}' }}}}"
    assert shards_job["outputs"] == {"splits": from_plan}
    assert shards_step["env"] == {"SPLITS": from_plan}
    assert shards_step["run"] == 'just test-shards-complete "$SPLITS"'
    assert coverage_step["env"] == {"SPLITS": "${{ needs.shards.outputs.splits }}"}
    # No literal shard count is left to drift: the matrix, `just` calls and loops hold none.
    for job in ("tests", "shards", "check"):
        for step in JOBS[job]["steps"]:
            assert "1 2 3 4 5 6" not in step.get("run", "")
            assert "test-shards-complete 6" not in step.get("run", "")
            assert "test-shards-complete 8" not in step.get("run", "")


GATE_JOBS = ("lint", "tests", "shards", "wheels", "provider-conformance", "fuzz")


def gate_step() -> dict[str, Any]:
    return next(s for s in JOBS["check"]["steps"] if s.get("name") == "Every job this event runs passed")


def run_gate(event: str, **results: str) -> subprocess.CompletedProcess[str]:
    step = gate_step()
    full = {job: "success" for job in GATE_JOBS} | results
    env = {
        **os.environ,
        "RESULTS": " ".join(f"{job}={full[job]}" for job in GATE_JOBS),
        "SKIPPED_ON_PR": step["env"]["SKIPPED_ON_PR"],
        "EVENT": event,
    }
    return subprocess.run(["bash", "-c", step["run"]], env=env, capture_output=True, text=True, check=False)


def test_the_gate_needs_the_test_shards_and_reads_their_result() -> None:
    # `tests` is the matrix: it is `success` only when every shard it holds succeeded, so a failed, cancelled or
    # skipped shard fails the gate through it.
    assert "tests" in JOBS["check"]["needs"]
    assert "tests=${{ needs.tests.result }}" in gate_step()["env"]["RESULTS"]
    assert "tests" not in gate_step()["env"]["SKIPPED_ON_PR"].split()
    assert JOBS["check"]["if"] == "${{ always() }}"


@pytest.mark.parametrize(
    "event", ["pull_request", "merge_group", "schedule", "workflow_dispatch", "workflow_call"]
)
@pytest.mark.parametrize("result", ["failure", "cancelled", "skipped"])
def test_the_gate_fails_when_the_tests_do_not_all_pass_on_any_event(event: str, result: str) -> None:
    completed = run_gate(event, tests=result)

    assert completed.returncode == 1
    assert f"tests did not pass: {result}" in completed.stdout


@pytest.mark.parametrize("job", ["lint", "fuzz"])
def test_the_gate_fails_when_a_required_job_is_skipped_even_on_a_pull_request(job: str) -> None:
    assert run_gate("pull_request", **{job: "skipped"}).returncode == 1


def test_the_gate_passes_when_every_job_passes_and_accepts_the_pull_request_skips() -> None:
    assert run_gate("merge_group").returncode == 0
    skipped = {"shards": "skipped", "wheels": "skipped", "provider-conformance": "skipped"}
    assert run_gate("pull_request", **skipped).returncode == 0
    assert run_gate("merge_group", **skipped).returncode == 1


def run_coverage_step(tmp_path: Path, splits: str, present: list[int]) -> subprocess.CompletedProcess[str]:
    """Run `check`'s coverage step in a scratch directory with a stub `uv`, with the shard files of `present`."""
    step = next(s for s in JOBS["check"]["steps"] if "coverage combine" in s.get("run", ""))
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    uv = bin_dir / "uv"
    uv.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    uv.chmod(0o755)
    for group in present:
        (tmp_path / f"coverage-shard-{group}.data").write_text("data", encoding="utf-8")
    env = {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "SPLITS": splits,
        "GITHUB_STEP_SUMMARY": str(tmp_path / "summary"),
    }
    return subprocess.run(
        ["bash", "-c", step["run"]], cwd=tmp_path, env=env, capture_output=True, text=True, check=False
    )


@pytest.mark.parametrize("missing", range(1, 7))
def test_the_coverage_step_fails_when_any_one_shard_file_is_missing(tmp_path: Path, missing: int) -> None:
    completed = run_coverage_step(tmp_path, "6", [group for group in range(1, 7) if group != missing])

    assert completed.returncode == 1
    assert f"coverage-shard-{missing}.data is missing" in completed.stdout


def test_the_coverage_step_passes_with_every_shard_file_and_fails_without_a_shard_count(
    tmp_path: Path,
) -> None:
    assert run_coverage_step(tmp_path, "6", list(range(1, 7))).returncode == 0
    other = tmp_path / "other"
    other.mkdir()
    unknown = run_coverage_step(other, "", list(range(1, 7)))

    assert unknown.returncode == 1
    assert "shard count is unknown" in unknown.stdout


def test_fuzz_runs_hosted_and_the_gate_still_needs_it() -> None:
    # fuzz runs on a hosted runner on purpose: on the pool, test_f02_record_cell[assembly] fails its
    # oracle check in every merge-queue run (#667). The gate must still require it.
    job = JOBS["fuzz"]

    assert job["runs-on"] == "ubuntu-latest"
    assert "needs" not in job
    assert "fuzz" in JOBS["check"]["needs"]


def test_reuse_is_not_a_mise_tool_because_the_pipx_backend_failed_on_the_pool() -> None:
    mise_tools = [
        tool for step in JOBS["lint"]["steps"] for tool in step.get("with", {}).get("mise-tools", "").split()
    ]
    mise_toml = tomllib.loads((ROOT / "mise.toml").read_text(encoding="utf-8"))

    assert "pipx:reuse" not in mise_tools
    assert "pipx:reuse" not in mise_toml["tools"]
