# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The runner routing, the heavy tier and the gate of ci.yml (bead bhn-h378s): the route step of `changes`, a fallback
that never fails the run, heavy jobs that run on the shared plan's `heavy` output, and the gate as a step of `check`."""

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

ROUTE = "sjors-agentic/ci-workflows/actions/route@"
CI_GATE = "sjors-agentic/ci-workflows/actions/ci-gate@"
PLAN = "sjors-agentic/ci-workflows/.github/workflows/plan.yml@"
NIGHTLY_SINCE = "sjors-agentic/ci-workflows/.github/workflows/nightly-since.yml@"
SHARED = "sjors-agentic/ci-workflows/"
# The shard keys never take the pool on a pull request, and on other events only while POOL_TESTS is 'true'.
EVENTS_WITH_POOL_SHARDS = {"merge_group", "schedule", "workflow_dispatch", "push"}
# The jobs the gate checks, each with its plan key.
GATED = ("lint", "tests", "shards", "wheels", "provider-conformance", "fuzz")
# Planned only outside pull requests.
FULL_ONLY = {"shards", "wheels"}
# The fast stage: every other gated job needs these directly and starts only when none of them failed or was cancelled.
FAST = {"lint", "wheels", "shards"}
SLOW_STAGE_IF = (
    "!cancelled() && !contains(needs.*.result, 'failure') && !contains(needs.*.result, 'cancelled') "
    "&& needs.changes.result == 'success'"
)
# The tests passed on their first run, or the retry plan asked for a retry and every retried shard passed.
TESTS_PASSED = (
    "needs.test-shard.result == 'success' || "
    "(needs.test-retry-plan.outputs.retry == 'true' && needs.test-retry.result == 'success')"
)
COVERAGE_IF = f"needs.changes.outputs.heavy == 'true' && ({TESTS_PASSED})"
# Planned only when the heavy tier runs (docs/tooling.md); every other gated job runs on every event.
HEAVY_ONLY = {"provider-conformance"}
EVENTS = ("pull_request", "merge_group", "schedule", "workflow_dispatch", "push")

# An org owns this many heavy runners (gh-runner-pool): a `tests` matrix larger than it could never route to the pool.
HEAVY_RUNNERS_PER_ORG = 6


def changes_step(step_id: str) -> dict[str, Any]:
    return next(s for s in JOBS["changes"]["steps"] if s.get("id") == step_id)


def run_plan_step(
    tmp_path: Path, event: str, heavy: str, pool_tests: str = "false"
) -> tuple[subprocess.CompletedProcess[str], Path]:
    """Run the `changes` plan step the way a runner does for `event`, with the shared plan's `heavy` output."""
    step = changes_step("plan")
    output = tmp_path / f"github-output-{event}-{heavy or 'empty'}-{pool_tests}"
    output.write_text("", encoding="utf-8")
    env = {
        **os.environ,
        "SPLITS": step["env"]["SPLITS"],
        "EVENT": event,
        "HEAVY": heavy,
        "HEAVY_REASON": "a test",
        "POOL_TESTS": pool_tests,
        "GITHUB_OUTPUT": str(output),
    }
    completed = subprocess.run(
        ["bash", "-euo", "pipefail", "-c", step["run"]], env=env, capture_output=True, text=True, check=False
    )
    return completed, output


def run_plan(tmp_path: Path, event: str, heavy: str = "false", pool_tests: str = "false") -> dict[str, str]:
    """Run the `changes` plan step and return its step outputs."""
    completed, output = run_plan_step(tmp_path, event, heavy, pool_tests)
    assert completed.returncode == 0, completed.stdout + completed.stderr
    return dict(line.split("=", 1) for line in output.read_text(encoding="utf-8").splitlines())


def splits(tmp_path: Path) -> int:
    return int(run_plan(tmp_path, "merge_group")["splits"])


def shared_uses() -> list[str]:
    """Every `uses` of ci.yml that names ci-workflows: a job's reusable workflow or a step's action."""
    return [
        str(owner.get("uses", ""))
        for job in JOBS.values()
        for owner in [job, *job.get("steps", [])]
        if str(owner.get("uses", "")).startswith(SHARED)
    ]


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
    step = changes_step("plan")

    assert [s["id"] for s in job["steps"]] == ["plan", "route"]
    assert step["env"]["EVENT"] == "${{ github.event_name }}"
    assert step["env"]["HEAVY"] == "${{ needs.tier.outputs.heavy }}"
    assert step["env"]["HEAVY_REASON"] == "${{ needs.tier.outputs.heavy-reason }}"
    # The predicate the old shard selectors kept: exactly `vars.POOL_TESTS == 'true'`.
    assert step["env"]["POOL_TESTS"] == "${{ vars.POOL_TESTS == 'true' }}"
    assert job["outputs"] == {
        "plan": "${{ steps.plan.outputs.plan }}",
        "splits": "${{ steps.plan.outputs.splits }}",
        "matrix": "${{ steps.plan.outputs.matrix }}",
        "heavy": "${{ steps.plan.outputs.heavy }}",
        "stages": "${{ steps.plan.outputs.stages }}",
        "routes": "${{ steps.route.outputs.routes }}",
    }
    assert job["runs-on"] == "ubuntu-latest"
    # The route step reads the merge queue: without `pull-requests: read` a merge group stays hosted.
    assert job["permissions"] == {"contents": "read", "pull-requests": "read"}
    assert job["needs"] == "tier"
    # A failed shared plan leaves `changes` skipped, and the gate in `check` then fails the run.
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
    assert tier["with"]["routing"] == "inline"
    assert "heavy-events" not in tier["with"] and "heavy-tags" not in tier["with"]
    assert since["uses"].startswith(NIGHTLY_SINCE)
    assert since["if"] == "${{ github.event_name == 'schedule' }}"
    assert since["permissions"] == {"contents": "read", "actions": "read"}


def test_the_heavy_jobs_follow_the_heavy_output() -> None:
    shard = next(s for s in JOBS["test-shard"]["steps"] if "test-shard" in s.get("run", ""))
    upload = next(s for s in JOBS["test-shard"]["steps"] if "upload-artifact" in s.get("uses", ""))
    fuzz = next(s for s in JOBS["fuzz"]["steps"] if "test-fuzz" in s.get("run", ""))

    for step in (shard, fuzz):
        assert step["env"]["HEAVY"] == "${{ needs.changes.outputs.heavy }}"
        assert "EVENT" not in step["env"]
    assert upload["if"] == "needs.changes.outputs.heavy == 'true'"
    # A shard with coverage took over 20 minutes on the pool, and one without it hit 20 minutes in the merge queue.
    for job in ("test-shard", "test-retry"):
        assert JOBS[job]["timeout-minutes"] == "${{ needs.changes.outputs.heavy == 'true' && 30 || 35 }}"
    coverage_steps = [
        s for s in JOBS["check"]["steps"] if not s.get("uses", "").startswith(("actions/checkout@", CI_GATE))
    ]
    assert len(coverage_steps) == 3
    for step in coverage_steps:
        assert step["if"] == COVERAGE_IF


@pytest.mark.parametrize(
    ("heavy", "recipes"),
    [("true", ["test-shard 3 6", "test-fuzz"]), ("false", ["test-shard-no-cov 3 6", "test-fuzz-matrix"])],
)
def test_coverage_and_every_fuzz_example_run_on_heavy_runs_only(
    tmp_path: Path, heavy: str, recipes: list[str]
) -> None:
    shard = next(s for s in JOBS["test-shard"]["steps"] if "test-shard" in s.get("run", ""))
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
    assert JOBS["test-shard"]["strategy"]["matrix"] == "${{ fromJSON(needs.changes.outputs.matrix) }}"
    assert count == HEAVY_RUNNERS_PER_ORG


def test_each_shard_has_its_own_route_and_reads_it(tmp_path: Path) -> None:
    # A shard without a route would read an empty value and run hosted without any error.
    count = splits(tmp_path)
    routes = json.loads(run_plan(tmp_path, "merge_group", pool_tests="true")["routes"])

    assert set(routes) == {"light", *(f"tests-{group}" for group in range(1, count + 1))}
    assert JOBS["test-shard"]["needs"] == ["changes", "lint", "shards", "wheels"]
    assert JOBS["test-shard"]["runs-on"] == (
        "${{ fromJSON(fromJSON(needs.changes.outputs.routes || '{}')[format('tests-{0}', matrix.group)]"
        " || '\"ubuntu-latest\"') }}"
    )


@pytest.mark.parametrize("pool_tests", ["true", "false", ""])
@pytest.mark.parametrize("event", EVENTS)
def test_the_shard_keys_are_hosted_on_a_pull_request_and_take_the_pool_only_while_pool_tests_is_true(
    tmp_path: Path, event: str, pool_tests: str
) -> None:
    # A push run is a candidate's run, which needs the heavy tier.
    routes = json.loads(run_plan(tmp_path, event, "true", pool_tests)["routes"])
    pool = event in EVENTS_WITH_POOL_SHARDS and pool_tests == "true"

    # `lint` routes on every event, the merge queue included.
    assert routes["light"] == "light"
    for group in range(1, splits(tmp_path) + 1):
        assert routes[f"tests-{group}"] == ("heavy" if pool else "hosted-heavy"), (event, pool_tests, group)


def test_the_route_step_is_a_best_effort_call_with_the_pool_variables() -> None:
    step = changes_step("route")

    assert step["uses"].startswith(ROUTE)
    # A failed route step leaves `routes` empty, and every job it serves reads ubuntu-latest.
    assert step["continue-on-error"] is True
    # v1.8.0 ignored the App key and `min-idle`: the step takes neither.
    assert "secrets" not in step
    assert step["with"] == {
        "routes": "${{ steps.plan.outputs.routes }}",
        "pool-off": "${{ vars.POOL_OFF }}",
        "pool-force": "${{ vars.POOL_FORCE }}",
        "pool-share": "${{ vars.POOL_SHARE }}",
        "pool-share-light": "${{ vars.POOL_SHARE_LIGHT }}",
        "blacksmith": "${{ vars.BLACKSMITH_ENABLED || 'false' }}",
    }


def test_no_selector_or_gate_job_is_left() -> None:
    # Each is one more hosted job on the critical path: the route step, the direct `needs` and the gate step of
    # `check` replace them.
    assert not {name for name in JOBS if name.startswith("select-")}
    assert not {"fast-gate", "ci-gate", "tests"} & set(JOBS)
    assert {name for name, job in JOBS.items() if "uses" in job} == {"since", "tier"}


def test_every_shared_call_uses_one_pinned_release() -> None:
    assert {u.split("@", 1)[0] for u in shared_uses()} >= {
        "sjors-agentic/ci-workflows/.github/workflows/nightly-since.yml",
        "sjors-agentic/ci-workflows/.github/workflows/plan.yml",
        "sjors-agentic/ci-workflows/actions/route",
        "sjors-agentic/ci-workflows/actions/ci-gate",
    }

    # Every workflow in the repository, not only ci.yml, calls the same release.
    uses: list[str] = []
    for path in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
        workflow = yaml.safe_load(path.read_text(encoding="utf-8"))
        for job in (workflow["jobs"] or {}).values():
            uses += [str(owner.get("uses", "")) for owner in [job, *job.get("steps", [])]]
    shas = {call.rsplit("@", 1)[1] for call in uses if call.startswith(SHARED)}
    assert len(shas) == 1, shas
    (sha,) = shas
    assert len(sha) == 40


def test_lint_runs_whatever_the_route_step_did_and_falls_back_to_hosted() -> None:
    job = JOBS["lint"]

    assert job["needs"] == "changes"
    assert job["runs-on"] == (
        "${{ fromJSON(fromJSON(needs.changes.outputs.routes || '{}')['light'] || '\"ubuntu-latest\"') }}"
    )


@pytest.mark.parametrize("job", GATED)
def test_a_gated_job_runs_whatever_the_route_step_did_and_follows_the_plan(job: str) -> None:
    # The plan key `tests` is judged on the shards. A fast job runs on `!cancelled()`, so a failed route step never
    # stops it. A slow job needs the fast jobs directly and starts only when none of them failed or was cancelled.
    name = "test-shard" if job == "tests" else job
    key = f"['{job}']" if "-" in job else f".{job}"
    condition = "!cancelled() && needs.changes.result == 'success'" if job in FAST else SLOW_STAGE_IF

    assert JOBS[name]["if"] == f"${{{{ {condition} && fromJSON(needs.changes.outputs.plan){key} }}}}"
    if job not in FAST:
        assert JOBS[name]["needs"] == ["changes", "lint", "shards", "wheels"]


@pytest.mark.parametrize("job", ["shards", "wheels", "provider-conformance", "fuzz"])
def test_the_jobs_that_stay_hosted_have_no_route(job: str) -> None:
    # fuzz runs hosted on purpose: on the pool, test_f02_record_cell[assembly] fails its oracle check in every
    # merge-queue run (#667). provider-conformance with the kernel suites stays hosted (#711).
    assert JOBS[job]["runs-on"] == "ubuntu-latest"
    assert JOBS[job]["needs"] == ("changes" if job in FAST else ["changes", "lint", "shards", "wheels"])


def test_the_gate_step_of_check_needs_the_plan_and_every_gated_job() -> None:
    check = JOBS["check"]
    gate = next(s for s in check["steps"] if s.get("uses", "").startswith(CI_GATE))

    assert check["if"] == "${{ always() }}"
    assert check["needs"] == [
        "changes",
        "lint",
        "shards",
        "wheels",
        "test-shard",
        "test-retry-plan",
        "test-retry",
        "provider-conformance",
        "fuzz",
    ]
    # The gate is the last step, so a failed coverage step skips it and fails the job as well.
    assert check["steps"][-1] is gate
    # No fast-gate job: the slow jobs need the fast jobs, so the gate takes `stages` and no `stage-gate`.
    assert gate["with"] == {
        "needs": "${{ toJSON(needs) }}",
        "plan": "${{ needs.changes.outputs.plan }}",
        "planner": "changes",
        "stages": "${{ needs.changes.outputs.stages }}",
        "retries": '{"tests":{"job":"test-shard","plan":"test-retry-plan","retry":"test-retry"}}',
    }


def test_the_stages_cover_every_plan_key(tmp_path: Path) -> None:
    outputs = run_plan(tmp_path, "merge_group")
    stages = json.loads(outputs["stages"])

    assert set(stages) == set(json.loads(outputs["plan"])) == set(GATED)
    assert {job for job, stage in stages.items() if stage == "fast"} == FAST
    assert {job for job, stage in stages.items() if stage == "slow"} == set(GATED) - FAST


def test_no_shard_cancels_the_others_so_a_lost_runner_leaves_them_to_finish() -> None:
    # Fail-fast would cancel the other shards during their tests, and the retry plan never retries those.
    assert JOBS["test-shard"]["strategy"]["fail-fast"] is False
    assert JOBS["test-retry"]["strategy"]["fail-fast"] is False


def test_the_required_check_runs_hosted_and_keeps_its_name() -> None:
    check = JOBS["check"]

    # The ruleset requires the context `check`: the job has no `name`, and the gate reports under it.
    assert "name" not in check
    assert check["runs-on"] == "ubuntu-latest"


def test_every_other_shard_count_reads_the_plan() -> None:
    shards_step = next(s for s in JOBS["shards"]["steps"] if "test-shards-complete" in s.get("run", ""))
    coverage_step = next(s for s in JOBS["check"]["steps"] if "coverage combine" in s.get("run", ""))

    assert shards_step["env"] == {"SPLITS": "${{ needs.changes.outputs.splits }}"}
    assert shards_step["run"] == 'just test-shards-complete "$SPLITS"'
    assert coverage_step["env"] == {"SPLITS": "${{ needs.changes.outputs.splits }}"}
    assert {"changes", "test-shard"} <= set(JOBS["check"]["needs"])
    # No literal shard count is left to drift: the matrix, `just` calls and loops hold none.
    for job in ("test-shard", "test-retry-plan", "shards", "check"):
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
    # Each shard has its own route, so one run can mix hosted and pool shards, whose checkouts differ.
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


# The merge queue's one retry of a shard an infrastructure failure stopped before its tests started (bead grp-tmu.7).
# The job records below have the shape of the Actions jobs API, with the signatures seen in this repository's runs:
# a shard at its time limit is `cancelled` with the running step `cancelled` (run 50582595564), a lost runner
# leaves a `failure` with steps never completed (run 50577916650), and a failed test fails its step. `Shard` is the
# test step; once it has started, a stop can hide a failed test, so it is never retried.
def shard_job(
    group: int,
    conclusion: str | None = "success",
    steps: str = "ok",
    runner: str = "pool-1",
    status: str = "completed",
) -> dict[str, Any]:
    def step(name: str, status: str, conclusion: str | None) -> dict[str, Any]:
        return {"name": name, "status": status, "conclusion": conclusion}

    done, skipped = ("completed", "success"), ("completed", "skipped")
    step_sets: dict[str, list[dict[str, Any]]] = {
        "ok": [step("Set up", *done), step("Shard 1 of 6", *done)],
        "failed": [step("Set up", *done), step("Shard 1 of 6", "completed", "failure")],
        "setup-failed": [step("Set up", "completed", "failure"), step("Shard 1 of 6", *skipped)],
        # Stopped before the test step.
        "setup-cancelled": [step("Set up", "completed", "cancelled"), step("Shard 1 of 6", *skipped)],
        "setup-unfinished": [
            step("Set up", "in_progress", None),
            step("Shard 1 of 6", "pending", None),
            step("Complete job", "pending", None),
        ],
        # Stopped during or after the test step.
        "test-cancelled": [step("Set up", *done), step("Shard 1 of 6", "completed", "cancelled")],
        "cleanup-cancelled": [
            step("Shard 1 of 6", *done),
            step("Coverage data of this shard", "completed", "cancelled"),
        ],
        "test-unfinished": [
            step("Set up", *done),
            step("Shard 1 of 6", "in_progress", None),
            step("Complete job", "pending", None),
        ],
        # A test step whose record names no status proves nothing.
        "test-unknown": [
            step("Set up", "completed", "cancelled"),
            {"name": "Shard 1 of 6", "conclusion": None},
        ],
        "none": [],
    }
    return {
        "name": f"tests ({group}/6)",
        "status": status,
        "conclusion": conclusion,
        "runner_name": runner,
        "steps": step_sets[steps],
    }


TIMEOUT = {"conclusion": "cancelled", "steps": "setup-cancelled"}
TIMED_OUT = {"conclusion": "timed_out", "steps": "setup-cancelled"}
LOST = {"conclusion": "failure", "steps": "setup-unfinished"}
NO_RUNNER = {"conclusion": "failure", "steps": "none", "runner": ""}
FAILED_TEST = {"conclusion": "failure", "steps": "failed"}


def run_retry_plan(
    tmp_path: Path, jobs: list[dict[str, Any]]
) -> tuple[subprocess.CompletedProcess[str], dict[str, str]]:
    step = next(s for s in JOBS["test-retry-plan"]["steps"] if s.get("id") == "classify")
    assert step["env"] == {
        "JOBS_FILE": "${{ runner.temp }}/jobs.jsonl",
        "SPLITS": "${{ needs.changes.outputs.splits }}",
    }
    jobs_file = tmp_path / "jobs.jsonl"
    jobs_file.write_text("".join(json.dumps(job) + "\n" for job in jobs), encoding="utf-8")
    output = tmp_path / "github-output"
    output.write_text("", encoding="utf-8")
    env = {**os.environ, "JOBS_FILE": str(jobs_file), "SPLITS": "6", "GITHUB_OUTPUT": str(output)}
    completed = subprocess.run(
        ["bash", "-c", step["run"]], env=env, capture_output=True, text=True, check=False
    )
    outputs = dict(line.split("=", 1) for line in output.read_text(encoding="utf-8").splitlines())
    return completed, outputs


def first_run(**stopped: dict[str, Any]) -> list[dict[str, Any]]:
    """Six shards that passed, except those named `g<k>`, plus jobs the plan must ignore."""
    jobs = [shard_job(g, **stopped.get(f"g{g}", {})) for g in range(1, 7)]
    return [
        *jobs,
        {"name": "lint", "conclusion": "failure", "runner_name": "x", "steps": []},
        {"name": "tests retry (3/6)", "conclusion": "failure", "runner_name": "", "steps": []},
        {"name": "tests (3/7)", "conclusion": "failure", "runner_name": "", "steps": []},
    ]


@pytest.mark.parametrize(
    ("jobs", "groups"),
    [
        (first_run(g4=TIMEOUT), [4]),
        (first_run(g2=LOST), [2]),
        (first_run(g6=NO_RUNNER), [6]),
        (first_run(g6={**NO_RUNNER, "conclusion": "cancelled"}), [6]),
        (first_run(g1=TIMEOUT, g3=LOST, g5=NO_RUNNER), [1, 3, 5]),
        (first_run(g5=TIMED_OUT), [5]),
        (first_run(g5={"conclusion": "timed_out", "steps": "none", "runner": ""}), [5]),
    ],
)
def test_the_merge_queue_retries_every_shard_its_runner_or_time_limit_stopped(
    tmp_path: Path, jobs: list[dict[str, Any]], groups: list[int]
) -> None:
    completed, outputs = run_retry_plan(tmp_path, jobs)

    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert outputs["retry"] == "true"
    assert json.loads(outputs["matrix"]) == {"splits": [6], "group": groups}


@pytest.mark.parametrize(
    ("jobs", "reason"),
    [
        # A failed test is never retried, and it fails the group whatever the other shards did.
        (first_run(g3=FAILED_TEST), "failed a step"),
        (first_run(g3=FAILED_TEST, g4=TIMEOUT), "failed a step"),
        (first_run(g3={"conclusion": "failure", "steps": "setup-failed"}), "failed a step"),
        # Once the test step started, a stop can hide a failed test: a time limit during or after the tests, and a
        # runner lost during them, are never retried. A sibling cancelled beside a failed shard isn't either.
        (first_run(g4={"conclusion": "cancelled", "steps": "test-cancelled"}), "failed a step"),
        (first_run(g4={"conclusion": "timed_out", "steps": "test-cancelled"}), "failed a step"),
        (first_run(g4={"conclusion": "cancelled", "steps": "cleanup-cancelled"}), "failed a step"),
        (first_run(g4={"conclusion": "failure", "steps": "test-unfinished"}), "failed a step"),
        (
            first_run(g3=FAILED_TEST, g4={"conclusion": "cancelled", "steps": "test-cancelled"}),
            "failed a step",
        ),
        # A failure that matches no infrastructure signature counts as a failed step.
        (first_run(g2={"conclusion": "failure", "steps": "ok"}), "failed a step"),
        (first_run(g2={"conclusion": "timed_out", "steps": "none"}), "failed a step"),
        (first_run(g2={"conclusion": "timed_out", "steps": "test-unknown"}), "failed a step"),
        (first_run(g2={"conclusion": "cancelled", "steps": "test-unknown"}), "failed a step"),
        (first_run(g2={"conclusion": "failure", "steps": "none"}), "failed a step"),
        (first_run(g2={"conclusion": "cancelled", "steps": "ok"}), "failed a step"),
        # A record that never completed, or a skipped one, is no evidence of a runner wait.
        (first_run(g2={"conclusion": "skipped", "steps": "none", "runner": ""}), "failed a step"),
        (first_run(g2={"conclusion": None, "steps": "none", "runner": ""}), "failed a step"),
        (first_run(g2={**TIMEOUT, "status": "in_progress"}), "failed a step"),
        # The plan must see each shard exactly once.
        (first_run(g4=TIMEOUT)[1:], "one job for each"),
        ([*first_run(g4=TIMEOUT), shard_job(4)], "one job for each"),
        (first_run(), "every shard passed"),
    ],
)
def test_the_merge_queue_retries_nothing_unless_every_stopped_shard_was_an_infrastructure_failure(
    tmp_path: Path, jobs: list[dict[str, Any]], reason: str
) -> None:
    completed, outputs = run_retry_plan(tmp_path, jobs)

    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert outputs["retry"] == "false"
    assert reason in completed.stdout


def test_the_retry_plan_runs_in_the_merge_queue_only_and_reads_the_latest_attempt_of_each_job() -> None:
    job = JOBS["test-retry-plan"]
    fetch = job["steps"][0]

    assert job["if"] == (
        "${{ !cancelled() && github.event_name == 'merge_group' "
        '&& contains(fromJSON(\'["failure", "cancelled"]\'), needs.test-shard.result) }}'
    )
    assert job["needs"] == ["changes", "test-shard"]
    assert job["permissions"] == {"actions": "read"}
    assert job["runs-on"] == "ubuntu-latest"
    assert "filter=latest" in fetch["run"] and "--paginate" in fetch["run"]
    assert fetch["env"]["RUN_ID"] == "${{ github.run_id }}"


def test_a_retried_shard_runs_the_same_steps_on_a_hosted_runner() -> None:
    retry = JOBS["test-retry"]

    assert retry["steps"] == JOBS["test-shard"]["steps"]
    assert retry["runs-on"] == "ubuntu-latest"
    assert retry["needs"] == ["changes", "test-retry-plan"]
    assert retry["if"] == "${{ !cancelled() && needs.test-retry-plan.outputs.retry == 'true' }}"
    assert retry["strategy"] == {
        "fail-fast": False,
        "matrix": "${{ fromJSON(needs.test-retry-plan.outputs.matrix) }}",
    }


def test_the_gate_checks_the_tests_through_the_retries_not_an_aggregator_job() -> None:
    assert "tests" not in JOBS
    for job in ("test-shard", "test-retry-plan", "test-retry"):
        assert job in JOBS["check"]["needs"]


def test_the_shards_start_after_the_fast_stage_and_follow_the_plan() -> None:
    # The plan key `tests` is the gate's, and the fast jobs are the shards' direct `needs`.
    assert (
        JOBS["test-shard"]["if"]
        == f"${{{{ {SLOW_STAGE_IF} && fromJSON(needs.changes.outputs.plan).tests }}}}"
    )
