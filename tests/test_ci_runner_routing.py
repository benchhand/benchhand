# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The runner routing of ci.yml (bead bhn-h378s): one selector per job class, a fallback that never fails the run."""

from __future__ import annotations

import json
import os
import subprocess
import tomllib
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
CI = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))
JOBS: dict[str, Any] = CI["jobs"]

HEAVY = "self-hosted, linux, x64, pool-x86-large"
LIGHT = "self-hosted, linux, x64, pool-x86"
SELECT_RUNNER = "meabed/select-runner@3ca913ac6067da12e02b01cf4b522178f258bf29"
# consumer job -> (selector job, labels, min-idle: one idle runner per job of the class)
ROUTED = {
    "tests": ("select-runner-tests", HEAVY, "${{ steps.plan.outputs.splits }}"),
    "lint": ("select-runner-lint", LIGHT, 1),
}


# An org owns this many heavy runners (gh-runner-pool): a `tests` matrix larger than it could never route to the pool.
HEAVY_RUNNERS_PER_ORG = 6
LIGHT_RUNNERS_PER_ORG = 4


def select_step(selector: str) -> dict[str, Any]:
    (step,) = (s for s in JOBS[selector]["steps"] if s["id"] == "select")
    return step


def plan_step() -> dict[str, Any]:
    (step,) = (s for s in JOBS["select-runner-tests"]["steps"] if s["id"] == "plan")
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
    selectors = {name for name in JOBS if name.startswith("select-runner")}

    assert selectors == {selector for selector, _, _ in ROUTED.values()}


@pytest.mark.parametrize("consumer", ROUTED)
def test_a_selector_is_a_short_unprivileged_job_on_a_hosted_runner(consumer: str) -> None:
    job = JOBS[ROUTED[consumer][0]]

    assert job["runs-on"] == "ubuntu-latest"
    assert job["timeout-minutes"] == 5
    assert job["permissions"] == {}
    assert "needs" not in job


@pytest.mark.parametrize("consumer", ROUTED)
def test_a_selector_step_is_best_effort_and_never_forces_a_route(consumer: str) -> None:
    selector, labels, min_idle = ROUTED[consumer]
    step = select_step(selector)

    assert step["uses"] == SELECT_RUNNER
    assert step["continue-on-error"] is True
    assert step["with"]["app-client-id"] == "Iv23liL0O77mmlrJuQgw"
    assert step["with"]["app-private-key"] == "${{ secrets.RUNNER_SELECT_APP_KEY }}"
    assert step["with"]["labels"] == labels
    # A nonempty selector output would bypass the consumer's default, so the selector's own fallback is hosted too.
    assert step["with"]["fallback"] == "ubuntu-latest"
    assert step["with"]["min-idle"] == min_idle
    # The merge queue routes too, and the default `untrusted: fallback` keeps forks and Dependabot hosted.
    assert "force" not in step["with"]
    assert "untrusted" not in step["with"]
    assert JOBS[selector]["outputs"]["runs-on"] == f"${{{{ steps.{step['id']}.outputs.runs-on }}}}"


@pytest.mark.parametrize("consumer", ROUTED)
def test_a_routed_job_runs_whatever_the_selector_did_and_falls_back_to_hosted(consumer: str) -> None:
    selector = ROUTED[consumer][0]
    job = JOBS[consumer]

    assert job["needs"] == selector
    assert job["if"] == "${{ !cancelled() }}"
    assert job["runs-on"] == f"${{{{ fromJSON(needs.{selector}.outputs.runs-on || '\"ubuntu-latest\"') }}}}"


def test_the_gate_needs_each_routed_job_and_no_selector() -> None:
    needs = JOBS["check"]["needs"]

    assert set(ROUTED) <= set(needs)
    assert not any(name.startswith("select-runner") for name in needs)


def test_the_shard_count_has_one_source_and_fits_the_heavy_runners_of_an_org(tmp_path: Path) -> None:
    outputs = run_plan(tmp_path)
    matrix = json.loads(outputs["matrix"])
    splits = int(outputs["splits"])
    selector = JOBS["select-runner-tests"]

    # `tests` takes its whole matrix from the plan, on every event, and the selector asks for as many idle runners.
    assert matrix == {"splits": [splits], "group": list(range(1, splits + 1))}
    assert selector["outputs"]["matrix"] == "${{ steps.plan.outputs.matrix }}"
    assert selector["outputs"]["splits"] == "${{ steps.plan.outputs.splits }}"
    # A selector that fails before its plan step publishes leaves the outputs empty; the defaults keep the shards running.
    default_matrix = json.dumps(matrix, separators=(",", ":"))
    assert JOBS["tests"]["strategy"]["matrix"] == (
        f"${{{{ fromJSON(needs.select-runner-tests.outputs.matrix || '{default_matrix}') }}}}"
    )
    assert select_step("select-runner-tests")["with"]["min-idle"] == "${{ steps.plan.outputs.splits }}"
    # All the shards fit the pool at once, so a heavy class that finds six idle runners can take every one of them.
    assert splits == HEAVY_RUNNERS_PER_ORG


def test_every_other_shard_count_reads_the_plan(tmp_path: Path) -> None:
    shards_job = JOBS["shards"]
    shards_step = next(s for s in shards_job["steps"] if "test-shards-complete" in s.get("run", ""))
    coverage_step = next(s for s in JOBS["check"]["steps"] if "coverage combine" in s.get("run", ""))

    assert shards_job["needs"] == "select-runner-tests"
    default_splits = int(run_plan(tmp_path)["splits"])
    from_plan = f"${{{{ needs.select-runner-tests.outputs.splits || '{default_splits}' }}}}"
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


def test_the_other_classes_fit_the_runners_of_an_org() -> None:
    # lint is one light job; fuzz runs hosted, so the six shards are the only heavy class.
    assert select_step("select-runner-lint")["with"]["min-idle"] == 1 <= LIGHT_RUNNERS_PER_ORG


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
