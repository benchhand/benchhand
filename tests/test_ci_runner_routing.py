# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The runner routing, the heavy tier and the gate of ci.yml (bead bhn-h378s): shared selectors, a fallback that never
fails the run, and heavy jobs that run on the shared plan's `heavy` output."""

from __future__ import annotations

import json
import os
import subprocess
import tomllib
from pathlib import Path
from typing import Any

import coverage
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
CI = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))
JOBS: dict[str, Any] = CI["jobs"]

SELECT_RUNNER = "srobroek/ci-workflows/.github/workflows/select-runner.yml@"
CI_GATE = "srobroek/ci-workflows/.github/workflows/ci-gate.yml@"
PLAN = "srobroek/ci-workflows/.github/workflows/plan.yml@"
NIGHTLY_SINCE = "srobroek/ci-workflows/.github/workflows/nightly-since.yml@"
# The heavy selectors never run on a pull request, and on other events only while POOL_TESTS is 'true'.
TESTS_SELECTOR_IF = "${{ github.event_name != 'pull_request' && vars.POOL_TESTS == 'true' }}"
# The jobs the gate checks, each with its plan key.
GATED = ("lint", "tests", "shards", "wheels", "provider-conformance", "fuzz")
# Planned only outside pull requests.
FULL_ONLY = {"shards", "wheels"}
# Planned only when the heavy tier runs (docs/tooling.md); every other gated job runs on every event.
HEAVY_ONLY = {"provider-conformance"}
EVENTS = ("pull_request", "merge_group", "schedule", "workflow_dispatch", "push")

# An org owns this many heavy runners (gh-runner-pool): a `tests` matrix larger than it could never route to the pool.
HEAVY_RUNNERS_PER_ORG = 6


def run_plan_step(tmp_path: Path, event: str, heavy: str) -> tuple[subprocess.CompletedProcess[str], Path]:
    """Run the `changes` plan step the way a runner does for `event`, with the shared plan's `heavy` output."""
    (step,) = JOBS["changes"]["steps"]
    output = tmp_path / f"github-output-{event}-{heavy or 'empty'}"
    output.write_text("", encoding="utf-8")
    env = {
        **os.environ,
        "SPLITS": step["env"]["SPLITS"],
        "EVENT": event,
        "HEAVY": heavy,
        "HEAVY_REASON": "a test",
        "GITHUB_OUTPUT": str(output),
    }
    completed = subprocess.run(
        ["bash", "-euo", "pipefail", "-c", step["run"]], env=env, capture_output=True, text=True, check=False
    )
    return completed, output


def run_plan(tmp_path: Path, event: str, heavy: str = "false") -> dict[str, str]:
    """Run the `changes` plan step and return its step outputs."""
    completed, output = run_plan_step(tmp_path, event, heavy)
    assert completed.returncode == 0, completed.stdout + completed.stderr
    return dict(line.split("=", 1) for line in output.read_text(encoding="utf-8").splitlines())


def splits(tmp_path: Path) -> int:
    return int(run_plan(tmp_path, "merge_group")["splits"])


def selectors() -> set[str]:
    return {name for name, job in JOBS.items() if str(job.get("uses", "")).startswith(SELECT_RUNNER)}


# A candidate's run (push) without the heavy tier fails instead; see the test below.
@pytest.mark.parametrize(
    ("event", "heavy"), [(e, h) for e in EVENTS for h in (True, False) if (e, h) != ("push", False)]
)
def test_the_plan_leaves_the_full_only_jobs_out_of_a_pull_request_and_the_heavy_jobs_out_of_a_light_run(
    tmp_path: Path, event: str, heavy: bool
) -> None:
    outputs = run_plan(tmp_path, event, "true" if heavy else "false")
    plan = json.loads(outputs["plan"])

    assert set(plan) == set(GATED)
    for job in GATED:
        if job in HEAVY_ONLY:
            expected = heavy
        else:
            expected = event != "pull_request" or job not in FULL_ONLY
        assert plan[job] is expected, (event, heavy, job)
    assert outputs["heavy"] == ("true" if heavy else "false")


@pytest.mark.parametrize("heavy", ["false", ""])
def test_a_release_candidates_run_fails_without_the_heavy_tier(tmp_path: Path, heavy: str) -> None:
    # release-candidate.yml is the only caller that runs ci.yml on a push (a tag push, through workflow_call).
    completed, output = run_plan_step(tmp_path, "push", heavy)

    assert completed.returncode == 1
    assert "must run the heavy tier" in completed.stdout
    assert output.read_text(encoding="utf-8") == ""


@pytest.mark.parametrize("heavy", ["", "False", "1"])
def test_only_the_plans_true_turns_the_heavy_tier_on(tmp_path: Path, heavy: str) -> None:
    outputs = run_plan(tmp_path, "workflow_dispatch", heavy)

    assert outputs["heavy"] == "false"
    assert json.loads(outputs["plan"])["provider-conformance"] is False


def test_the_plan_step_reads_the_event_and_writes_the_outputs_the_job_publishes() -> None:
    job = JOBS["changes"]
    (step,) = job["steps"]

    assert step["env"]["EVENT"] == "${{ github.event_name }}"
    assert step["env"]["HEAVY"] == "${{ needs.tier.outputs.heavy }}"
    assert step["env"]["HEAVY_REASON"] == "${{ needs.tier.outputs.heavy-reason }}"
    assert job["outputs"] == {
        "plan": "${{ steps.plan.outputs.plan }}",
        "splits": "${{ steps.plan.outputs.splits }}",
        "matrix": "${{ steps.plan.outputs.matrix }}",
        "heavy": "${{ steps.plan.outputs.heavy }}",
    }
    assert job["runs-on"] == "ubuntu-latest"
    assert job["permissions"] == {}
    assert job["needs"] == "tier"
    # A failed shared plan leaves `changes` skipped, and ci-gate then fails the run.
    assert job["if"] == "${{ !cancelled() && needs.tier.result == 'success' }}"


def test_the_shared_plan_decides_the_heavy_tier_and_starts_no_selector() -> None:
    tier, since = JOBS["tier"], JOBS["since"]

    assert tier["uses"].startswith(PLAN)
    assert tier["needs"] == "since"
    assert tier["if"] == "${{ !cancelled() }}"
    assert tier["permissions"] == {"contents": "read"}
    assert "secrets" not in tier
    # One hosted lane: the plan counts no pool job, so neither of its selectors runs.
    assert json.loads(tier["with"]["lanes"]) == {"lanes": {"heavy": {"tier": "heavy", "class": "hosted"}}}
    assert tier["with"]["nightly-changed"] == "${{ needs.since.outputs.changed }}"
    # The candidate's run carries the heavy tier, so a release-please PR doesn't.
    assert tier["with"]["release-pr-heavy"] is False
    assert tier["with"]["merge-queue"] == "true"
    assert "heavy-events" not in tier["with"] and "heavy-tags" not in tier["with"]
    assert since["uses"].startswith(NIGHTLY_SINCE)
    assert since["if"] == "${{ github.event_name == 'schedule' }}"
    assert since["permissions"] == {"contents": "read", "actions": "read"}


def test_the_heavy_jobs_follow_the_heavy_output() -> None:
    shard = next(s for s in JOBS["tests"]["steps"] if "test-shard" in s.get("run", ""))
    upload = next(s for s in JOBS["tests"]["steps"] if "upload-artifact" in s.get("uses", ""))
    fuzz = next(s for s in JOBS["fuzz"]["steps"] if "test-fuzz" in s.get("run", ""))

    for step in (shard, fuzz):
        assert step["env"]["HEAVY"] == "${{ needs.changes.outputs.heavy }}"
        assert "EVENT" not in step["env"]
    assert upload["if"] == "needs.changes.outputs.heavy == 'true'"
    # A shard with coverage took over 20 minutes on the pool.
    assert JOBS["tests"]["timeout-minutes"] == "${{ needs.changes.outputs.heavy == 'true' && 30 || 20 }}"
    coverage_steps = [
        s
        for s in JOBS["check"]["steps"]
        if not s.get("uses", "").startswith("actions/checkout@")
        and s.get("name") != "The shared ci-gate passed"
    ]
    assert len(coverage_steps) == 3
    for step in coverage_steps:
        assert step["if"] == "needs.tests.result == 'success' && needs.changes.outputs.heavy == 'true'"


@pytest.mark.parametrize(
    ("heavy", "recipes"),
    [("true", ["test-shard 3 6", "test-fuzz"]), ("false", ["test-shard-no-cov 3 6", "test-fuzz-matrix"])],
)
def test_coverage_and_every_fuzz_example_run_on_heavy_runs_only(
    tmp_path: Path, heavy: str, recipes: list[str]
) -> None:
    shard = next(s for s in JOBS["tests"]["steps"] if "test-shard" in s.get("run", ""))
    fuzz = next(s for s in JOBS["fuzz"]["steps"] if "test-fuzz" in s.get("run", ""))
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "just.log"
    just = bin_dir / "just"
    just.write_text('#!/bin/sh\necho "$*" >> "$JUST_LOG"\n', encoding="utf-8")
    just.chmod(0o755)
    env = {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "JUST_LOG": str(log),
        "HEAVY": heavy,
        "GROUP": "3",
        "SPLITS": "6",
    }
    for step in (shard, fuzz):
        subprocess.run(["bash", "-euo", "pipefail", "-c", step["run"]], env=env, check=True)

    assert log.read_text(encoding="utf-8").splitlines() == recipes


def test_the_shard_count_has_one_source_and_fits_the_heavy_runners_of_an_org(tmp_path: Path) -> None:
    outputs = run_plan(tmp_path, "merge_group")
    count = int(outputs["splits"])

    assert json.loads(outputs["matrix"]) == {"splits": [count], "group": list(range(1, count + 1))}
    assert JOBS["tests"]["strategy"]["matrix"] == "${{ fromJSON(needs.changes.outputs.matrix) }}"
    assert count == HEAVY_RUNNERS_PER_ORG


def test_each_shard_has_exactly_one_heavy_selector(tmp_path: Path) -> None:
    # A shard whose selector job is missing would read an empty output and run hosted without any error.
    heavy = {f"select-tests-{group}" for group in range(1, splits(tmp_path) + 1)}

    assert selectors() == heavy | {"select-light"}
    assert set(JOBS["tests"]["needs"]) == heavy | {"changes"}
    assert JOBS["tests"]["runs-on"] == (
        "${{ fromJSON(needs[format('select-tests-{0}', matrix.group)].outputs.runs-on || '\"ubuntu-latest\"') }}"
    )


@pytest.mark.parametrize("selector", sorted({f"select-tests-{g}" for g in range(1, 7)} | {"select-light"}))
def test_a_selector_is_a_best_effort_call_that_may_read_the_queue(selector: str) -> None:
    job = JOBS[selector]
    heavy = selector.startswith("select-tests-")

    assert job["uses"].startswith(SELECT_RUNNER)
    # The selector reads the merge queue with the caller's token, to keep a merge group with a fork PR off the pool.
    assert job["permissions"] == {"contents": "read", "pull-requests": "read"}
    assert "needs" not in job
    assert job["secrets"] == {"app-private-key": "${{ secrets.RUNNER_SELECT_APP_KEY }}"}
    # One idle runner per job: each heavy selector serves one shard, and the light class is `lint` alone.
    assert job["with"] == {"class": "heavy" if heavy else "light", "min-idle": 1}
    if heavy:
        assert job["if"] == TESTS_SELECTOR_IF
    else:
        # `lint` routes on every event, the merge queue included.
        assert "if" not in job


def test_every_shared_workflow_call_uses_one_pinned_release() -> None:
    calls = {
        name: job["uses"]
        for name, job in JOBS.items()
        if str(job.get("uses", "")).startswith("srobroek/ci-workflows/")
    }
    assert set(calls) == selectors() | {"ci-gate", "tier", "since"}

    # Every workflow in the repository, not only ci.yml, calls the same release.
    uses = [
        str(job.get("uses", ""))
        for path in sorted((ROOT / ".github" / "workflows").glob("*.yml"))
        for job in (yaml.safe_load(path.read_text(encoding="utf-8"))["jobs"] or {}).values()
    ]
    shas = {call.rsplit("@", 1)[1] for call in uses if call.startswith("srobroek/ci-workflows/")}
    assert len(shas) == 1, shas
    (sha,) = shas
    assert len(sha) == 40


def test_lint_runs_whatever_the_light_selector_did_and_falls_back_to_hosted() -> None:
    job = JOBS["lint"]

    assert job["needs"] == ["changes", "select-light"]
    assert job["runs-on"] == "${{ fromJSON(needs.select-light.outputs.runs-on || '\"ubuntu-latest\"') }}"


@pytest.mark.parametrize("job", GATED)
def test_a_gated_job_runs_whatever_its_selector_did_and_follows_the_plan(job: str) -> None:
    key = f"['{job}']" if "-" in job else f".{job}"

    # `!cancelled()` keeps a job running when its selector was skipped or failed.
    assert JOBS[job]["if"] == (
        f"${{{{ !cancelled() && needs.changes.result == 'success' && fromJSON(needs.changes.outputs.plan){key} }}}}"
    )


@pytest.mark.parametrize("job", ["shards", "wheels", "provider-conformance", "fuzz"])
def test_the_jobs_that_stay_hosted_have_no_selector(job: str) -> None:
    # fuzz runs hosted on purpose: on the pool, test_f02_record_cell[assembly] fails its oracle check in every
    # merge-queue run (#667). provider-conformance with the kernel suites stays hosted (#711).
    assert JOBS[job]["runs-on"] == "ubuntu-latest"
    assert JOBS[job]["needs"] == "changes"


def test_the_shared_gate_needs_the_plan_and_every_gated_job_and_no_selector() -> None:
    gate = JOBS["ci-gate"]

    assert gate["uses"].startswith(CI_GATE)
    assert gate["if"] == "${{ always() }}"
    assert gate["needs"] == ["changes", *GATED]
    assert gate["permissions"] == {}
    assert gate["with"] == {
        "needs": "${{ toJSON(needs) }}",
        "plan": "${{ needs.changes.outputs.plan }}",
        "planner": "changes",
    }


def test_the_required_check_needs_the_gate_and_no_selector() -> None:
    check = JOBS["check"]

    assert check["if"] == "${{ always() }}"
    assert "ci-gate" in check["needs"]
    assert not set(check["needs"]) & selectors()
    assert check["runs-on"] == "ubuntu-latest"


def run_check_gate(gate: str) -> subprocess.CompletedProcess[str]:
    step = next(s for s in JOBS["check"]["steps"] if s.get("name") == "The shared ci-gate passed")
    assert step["env"] == {"GATE": "${{ needs.ci-gate.result }}"}
    env = {**os.environ, "GATE": gate}
    return subprocess.run(["bash", "-c", step["run"]], env=env, capture_output=True, text=True, check=False)


@pytest.mark.parametrize("gate", ["failure", "cancelled", "skipped", ""])
def test_check_fails_unless_the_shared_gate_passed(gate: str) -> None:
    completed = run_check_gate(gate)

    assert completed.returncode == 1
    assert "ci-gate did not pass" in completed.stdout


def test_check_passes_when_the_shared_gate_passed() -> None:
    assert run_check_gate("success").returncode == 0


def test_every_other_shard_count_reads_the_plan() -> None:
    shards_step = next(s for s in JOBS["shards"]["steps"] if "test-shards-complete" in s.get("run", ""))
    coverage_step = next(s for s in JOBS["check"]["steps"] if "coverage combine" in s.get("run", ""))

    assert shards_step["env"] == {"SPLITS": "${{ needs.changes.outputs.splits }}"}
    assert shards_step["run"] == 'just test-shards-complete "$SPLITS"'
    assert coverage_step["env"] == {"SPLITS": "${{ needs.changes.outputs.splits }}"}
    assert {"changes", "tests"} <= set(JOBS["check"]["needs"])
    # No literal shard count is left to drift: the matrix, `just` calls and loops hold none.
    for job in ("tests", "shards", "check"):
        for step in JOBS[job]["steps"]:
            assert "1 2 3 4 5 6" not in step.get("run", "")
            assert "test-shards-complete 6" not in step.get("run", "")


def run_coverage_step(tmp_path: Path, count: str, present: list[int]) -> subprocess.CompletedProcess[str]:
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
        "SPLITS": count,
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


@pytest.mark.parametrize("tree", ["packages", "tools"])
def test_combining_shards_from_hosted_and_pool_checkouts_reports_each_file_once(
    tree: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Each shard reads its own selector, so one run can mix hosted and pool shards, whose checkouts differ.
    roots = [
        "/home/runner/work/benchhand-next/benchhand-next",
        "/actions-runner/_work/benchhand-next/benchhand-next",
    ]
    source = tmp_path / tree / "module.py"
    source.parent.mkdir()
    source.write_text("a = 1\nb = 2\n", encoding="utf-8")
    shards = []
    for line, root in enumerate(roots, start=1):
        shard = coverage.CoverageData(basename=str(tmp_path / f"coverage-shard-{line}.data"))
        shard.add_lines({f"{root}/{tree}/module.py": [line]})
        shard.write()
        shards.append(shard.base_filename())
    monkeypatch.chdir(tmp_path)

    combined = coverage.Coverage(
        data_file=str(tmp_path / ".coverage"), config_file=str(ROOT / "pyproject.toml")
    )
    combined.combine(shards)
    data = combined.get_data()

    (measured,) = data.measured_files()
    assert Path(measured).resolve() == source.resolve()
    assert sorted(data.lines(measured) or []) == [1, 2]


def test_reuse_is_not_a_mise_tool_because_the_pipx_backend_failed_on_the_pool() -> None:
    mise_tools = [
        tool for step in JOBS["lint"]["steps"] for tool in step.get("with", {}).get("mise-tools", "").split()
    ]
    mise_toml = tomllib.loads((ROOT / "mise.toml").read_text(encoding="utf-8"))

    assert "pipx:reuse" not in mise_tools
    assert "pipx:reuse" not in mise_toml["tools"]
