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

SELECT_RUNNER = "sjors-agentic/ci-workflows/.github/workflows/select-runner.yml@"
CI_GATE = "sjors-agentic/ci-workflows/.github/workflows/ci-gate.yml@"
PLAN = "sjors-agentic/ci-workflows/.github/workflows/plan.yml@"
NIGHTLY_SINCE = "sjors-agentic/ci-workflows/.github/workflows/nightly-since.yml@"
# The heavy selectors never run on a pull request or in the merge queue (its shards use no selector), and on other
# events only while POOL_TESTS is 'true'. They start after the fast stage passed (ci-workflows v1.6.0 stages).
TESTS_SELECTOR_IF = (
    "${{ !cancelled() && needs.fast-gate.outputs.verdict == 'pass' "
    "&& github.event_name != 'pull_request' && github.event_name != 'merge_group' && vars.POOL_TESTS == 'true' }}"
)
# The jobs the gate checks, each with its plan key.
GATED = ("lint", "tests", "shards", "wheels", "provider-conformance", "fuzz", "fuzz-mq")
# Planned only outside pull requests.
FULL_ONLY = {"shards", "wheels"}
# The merge queue runs `fuzz-mq`, beside `lint`; every other event runs `fuzz`, after the fast stage.
FUZZ_JOBS = {"fuzz", "fuzz-mq"}
# The fast stage: `fast-gate` checks these, and every other gated job but the merge queue's waits for its verdict.
FAST = {"lint", "wheels", "shards"}
# Jobs that start with the fast stage in the merge queue, so they don't wait for `fast-gate`.
QUEUE_JOBS = {"fuzz-mq"}
FAST_GATE_PASSED = "needs.fast-gate.outputs.verdict == 'pass'"
# Planned only when the heavy tier runs (docs/tooling.md); every other gated job runs on every event.
HEAVY_ONLY = {"provider-conformance"}
EVENTS = ("pull_request", "merge_group", "schedule", "workflow_dispatch", "push")

# An org owns this many heavy runners (gh-runner-pool): a `tests` matrix larger than it could never route to the pool.
HEAVY_RUNNERS_PER_ORG = 6


def plan_step() -> dict[str, Any]:
    return next(s for s in JOBS["changes"]["steps"] if s.get("id") == "plan")


def merge_commit(tmp_path: Path, changed: tuple[str, ...], renamed: tuple[tuple[str, str], ...] = ()) -> Path:
    """A repository whose HEAD is a merge commit that changes `changed` and renames each (old, new) pair of
    `renamed` against its first parent, as a pull request's checkout is."""
    repo = tmp_path / "checkout"
    repo.mkdir(exist_ok=True)
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-C", str(repo)]
    subprocess.run([*git, "init", "-q", "-b", "main"], check=True)
    # A runner's git has these defaults; a developer's config must not hide the cases the plan step guards against.
    subprocess.run([*git, "config", "diff.renames", "true"], check=True)
    subprocess.run([*git, "config", "core.quotePath", "true"], check=True)
    (repo / "README.md").write_text("base\n", encoding="utf-8")
    for old, _ in renamed:
        (repo / old).parent.mkdir(parents=True, exist_ok=True)
        (repo / old).write_text("a file that a rename moves\n", encoding="utf-8")
    subprocess.run([*git, "add", "-A"], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "base"], check=True)
    subprocess.run([*git, "checkout", "-q", "-b", "pr"], check=True)
    for old, new in renamed:
        (repo / new).parent.mkdir(parents=True, exist_ok=True)
        subprocess.run([*git, "mv", old, new], check=True)
    for name in changed or (() if renamed else ("docs/note.md",)):
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text("changed\n", encoding="utf-8")
    subprocess.run([*git, "add", "-A"], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "change"], check=True)
    subprocess.run([*git, "checkout", "-q", "main"], check=True)
    subprocess.run([*git, "merge", "-q", "--no-ff", "-m", "merge", "pr"], check=True)
    return repo


def run_plan_step(
    tmp_path: Path,
    event: str,
    heavy: str,
    changed: tuple[str, ...] = (),
    renamed: tuple[tuple[str, str], ...] = (),
) -> tuple[subprocess.CompletedProcess[str], Path]:
    """Run the `changes` plan step the way a runner does for `event`, with the shared plan's `heavy` output.
    A pull request's checkout is the merge commit of `changed` and `renamed` into the base; no other event has a
    checkout, so it runs in an empty directory."""
    step = plan_step()
    output = tmp_path / f"github-output-{event}-{heavy or 'empty'}"
    output.write_text("", encoding="utf-8")
    env = {
        **os.environ,
        "SPLITS": step["env"]["SPLITS"],
        "PACKAGING": step["env"]["PACKAGING"],
        "EVENT": event,
        "HEAVY": heavy,
        "HEAVY_REASON": "a test",
        "GITHUB_OUTPUT": str(output),
        "RUNNER_TEMP": str(tmp_path),
    }
    if event == "pull_request":
        cwd = merge_commit(tmp_path, changed, renamed)
    else:
        cwd = tmp_path / f"empty-{event}"
        cwd.mkdir(exist_ok=True)
    completed = subprocess.run(
        ["bash", "-euo", "pipefail", "-c", step["run"]],
        env=env,
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
    )
    return completed, output


def run_plan(
    tmp_path: Path,
    event: str,
    heavy: str = "false",
    changed: tuple[str, ...] = (),
    renamed: tuple[tuple[str, str], ...] = (),
) -> dict[str, str]:
    """Run the `changes` plan step and return its step outputs."""
    completed, output = run_plan_step(tmp_path, event, heavy, changed, renamed)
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
        elif job in FUZZ_JOBS:
            expected = (event == "merge_group") is (job == "fuzz-mq")
        else:
            expected = event != "pull_request" or job not in FULL_ONLY
        assert plan[job] is expected, (event, heavy, job)
    assert outputs["heavy"] == ("true" if heavy else "false")


@pytest.mark.parametrize(
    ("changed", "wheels"),
    [
        (("pyproject.toml",), True),
        (("packages/benchhand-core/pyproject.toml", "docs/a.md"), True),
        (("providers/freecad/pyproject.toml",), True),
        (("packages/benchhand-sdk/hatch_build.py",), True),
        (("docs/a.md",), False),
        (("packages/benchhand-core/src/benchhand_core/pyproject.toml",), False),
        (("packages/benchhand-core/src/benchhand_core/hatch_build.py",), False),
        (("packages/café/pyproject.toml",), True),
        (("uv.lock",), False),
        (("tests/pyproject.toml.md",), False),
    ],
)
def test_a_pull_request_plans_wheels_only_when_it_changes_a_packaging_file(
    tmp_path: Path, changed: tuple[str, ...], wheels: bool
) -> None:
    plan = json.loads(run_plan(tmp_path, "pull_request", changed=changed)["plan"])

    assert plan["wheels"] is wheels
    # `shards` stays out of a pull request whatever it changes.
    assert plan["shards"] is False


@pytest.mark.parametrize(
    ("renamed", "wheels"),
    [
        # A rename away from a configured build hook or pyproject.toml breaks the wheel build: the old path counts.
        (("packages/benchhand-sdk/hatch_build.py", "packages/benchhand-sdk/build.py"), True),
        (("packages/benchhand-core/pyproject.toml", "packages/benchhand-core/pyproject.old"), True),
        (("docs/a.md", "docs/b.md"), False),
    ],
)
def test_a_pull_request_that_renames_a_packaging_file_plans_wheels(
    tmp_path: Path, renamed: tuple[str, str], wheels: bool
) -> None:
    plan = json.loads(run_plan(tmp_path, "pull_request", renamed=(renamed,))["plan"])

    assert plan["wheels"] is wheels


@pytest.mark.parametrize("event", ["merge_group", "schedule", "workflow_dispatch"])
def test_every_other_event_plans_wheels_whatever_the_diff(tmp_path: Path, event: str) -> None:
    assert json.loads(run_plan(tmp_path, event, changed=("docs/a.md",))["plan"])["wheels"] is True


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
    checkout, step = job["steps"]

    # Only a pull request reads the diff of its merge commit, two commits deep and with no credentials left behind.
    assert checkout["if"] == "github.event_name == 'pull_request'"
    assert checkout["with"] == {"fetch-depth": 2, "persist-credentials": False}

    assert step["env"]["EVENT"] == "${{ github.event_name }}"
    assert step["env"]["HEAVY"] == "${{ needs.tier.outputs.heavy }}"
    assert step["env"]["HEAVY_REASON"] == "${{ needs.tier.outputs.heavy-reason }}"
    assert job["outputs"] == {
        "plan": "${{ steps.plan.outputs.plan }}",
        "splits": "${{ steps.plan.outputs.splits }}",
        "matrix": "${{ steps.plan.outputs.matrix }}",
        "heavy": "${{ steps.plan.outputs.heavy }}",
        "stages": "${{ steps.plan.outputs.stages }}",
    }
    assert job["runs-on"] == "ubuntu-latest"
    assert job["permissions"] == {"contents": "read"}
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
    shard = next(s for s in JOBS["test-shard"]["steps"] if "test-shard" in s.get("run", ""))
    upload = next(s for s in JOBS["test-shard"]["steps"] if "upload-artifact" in s.get("uses", ""))
    fuzz = next(s for s in JOBS["fuzz"]["steps"] if "test-fuzz" in s.get("run", ""))

    for step in (shard, fuzz):
        assert step["env"]["HEAVY"] == "${{ needs.changes.outputs.heavy }}"
    assert "EVENT" not in shard["env"]
    assert fuzz["env"]["EVENT"] == "${{ github.event_name }}"
    assert upload["if"] == "needs.changes.outputs.heavy == 'true'"
    # A shard with coverage took over 20 minutes on the pool, and one without it hit 20 minutes in the merge queue.
    for job in ("test-shard", "test-shard-mq", "test-retry"):
        assert JOBS[job]["timeout-minutes"] == "${{ needs.changes.outputs.heavy == 'true' && 30 || 35 }}"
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
    ("heavy", "event", "recipes"),
    [
        ("true", "pull_request", ["test-shard 3 6", "test-fuzz"]),
        ("false", "pull_request", ["test-shard-no-cov 3 6", "test-fuzz-replay"]),
        ("false", "merge_group", ["test-shard-no-cov 3 6", "test-fuzz-matrix"]),
    ],
)
def test_coverage_and_every_fuzz_example_run_on_heavy_runs_only(
    tmp_path: Path, heavy: str, event: str, recipes: list[str]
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
        "EVENT": event,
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
    for job in ("test-shard", "test-shard-mq"):
        assert JOBS[job]["strategy"]["matrix"] == "${{ fromJSON(needs.changes.outputs.matrix) }}"
    assert count == HEAVY_RUNNERS_PER_ORG


def test_each_shard_has_exactly_one_heavy_selector(tmp_path: Path) -> None:
    # A shard whose selector job is missing would read an empty output and run hosted without any error.
    heavy = {f"select-tests-{group}" for group in range(1, splits(tmp_path) + 1)}

    assert selectors() == heavy | {"select-light"}
    assert set(JOBS["test-shard"]["needs"]) == heavy | {"changes", "fast-gate"}
    assert JOBS["test-shard"]["runs-on"] == (
        "${{ fromJSON(needs[format('select-tests-{0}', matrix.group)].outputs.runs-on || '\"ubuntu-latest\"') }}"
    )


@pytest.mark.parametrize("selector", sorted({f"select-tests-{g}" for g in range(1, 7)} | {"select-light"}))
def test_a_selector_is_a_best_effort_call_that_may_read_the_queue(selector: str) -> None:
    job = JOBS[selector]
    heavy = selector.startswith("select-tests-")

    assert job["uses"].startswith(SELECT_RUNNER)
    # The selector reads the merge queue with the caller's token, to keep a merge group with a fork PR off the pool.
    assert job["permissions"] == {"contents": "read", "pull-requests": "read"}
    assert job.get("needs") == ("fast-gate" if heavy else None)
    # v1.8.0 ignores the App key and `min-idle`: the selectors pass neither.
    assert "secrets" not in job
    # A fixed split by job key: each heavy selector serves one shard with its own bucket, and the light class is `lint` alone.
    assert job["with"] == {
        "class": "heavy" if heavy else "light",
        "job-key": selector.removeprefix("select-"),
    }
    if heavy:
        assert job["if"] == TESTS_SELECTOR_IF
    else:
        # `lint` routes on every event, the merge queue included.
        assert "if" not in job


def test_every_shared_workflow_call_uses_one_pinned_release() -> None:
    calls = {
        name: job["uses"]
        for name, job in JOBS.items()
        if str(job.get("uses", "")).startswith("sjors-agentic/ci-workflows/")
    }
    assert set(calls) == selectors() | {"ci-gate", "fast-gate", "tier", "since"}

    # Every workflow in the repository, not only ci.yml, calls the same release.
    uses = [
        str(job.get("uses", ""))
        for path in sorted((ROOT / ".github" / "workflows").glob("*.yml"))
        for job in (yaml.safe_load(path.read_text(encoding="utf-8"))["jobs"] or {}).values()
    ]
    shas = {call.rsplit("@", 1)[1] for call in uses if call.startswith("sjors-agentic/ci-workflows/")}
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

    stage = "" if job in FAST | QUEUE_JOBS else f"{FAST_GATE_PASSED} && "
    if job == "tests":
        # The verdict waits for `fast-gate`, but a merge group's shards ran without it.
        stage = f"(github.event_name == 'merge_group' || {FAST_GATE_PASSED}) && "
    # `!cancelled()` keeps a job running when its selector was skipped or failed. A slow job also waits for the
    # fast stage's verdict.
    assert JOBS[job]["if"] == (
        f"${{{{ !cancelled() && {stage}needs.changes.result == 'success' "
        f"&& fromJSON(needs.changes.outputs.plan){key} }}}}"
    )


@pytest.mark.parametrize("job", ["shards", "wheels", "provider-conformance", "fuzz", "fuzz-mq"])
def test_the_jobs_that_stay_hosted_have_no_selector(job: str) -> None:
    # fuzz runs hosted on purpose: on the pool, test_f02_record_cell[assembly] fails its oracle check in every
    # merge-queue run (#667). provider-conformance with the kernel suites stays hosted (#711).
    assert JOBS[job]["runs-on"] == "ubuntu-latest"
    assert JOBS[job]["needs"] == ("changes" if job in FAST | QUEUE_JOBS else ["changes", "fast-gate"])


def test_the_shared_gate_needs_the_plan_and_every_gated_job_and_no_selector() -> None:
    gate = JOBS["ci-gate"]

    assert gate["uses"].startswith(CI_GATE)
    assert gate["if"] == "${{ always() }}"
    assert gate["needs"] == ["changes", "fast-gate", *GATED]
    assert gate["permissions"] == {}
    assert gate["with"] == {
        "needs": "${{ toJSON(needs) }}",
        "plan": "${{ needs.changes.outputs.plan }}",
        "planner": "changes",
        "stages": "${{ needs.changes.outputs.stages }}",
        "stage-gate": "fast-gate",
    }


def test_the_fast_gate_checks_the_fast_jobs_only_and_the_stages_cover_every_plan_key(tmp_path: Path) -> None:
    fast_gate = JOBS["fast-gate"]
    outputs = run_plan(tmp_path, "merge_group")
    stages = json.loads(outputs["stages"])

    assert fast_gate["uses"].startswith(CI_GATE)
    assert fast_gate["if"] == "${{ always() }}"
    assert set(fast_gate["needs"]) == FAST | {"changes"}
    assert fast_gate["permissions"] == {}
    assert fast_gate["with"] == {
        "needs": "${{ toJSON(needs) }}",
        "plan": "${{ needs.changes.outputs.plan }}",
        "planner": "changes",
        "stage": "fast",
        "stages": "${{ needs.changes.outputs.stages }}",
    }
    assert set(stages) == set(json.loads(outputs["plan"])) == set(GATED)
    assert {job for job, stage in stages.items() if stage == "fast"} == FAST
    assert {job for job, stage in stages.items() if stage == "slow"} == set(GATED) - FAST


def test_no_shard_cancels_the_others_so_a_lost_runner_leaves_them_to_finish() -> None:
    # Fail-fast would cancel the other shards during their tests, and the retry plan never retries those.
    for job in ("test-shard", "test-shard-mq", "test-retry"):
        assert JOBS[job]["strategy"]["fail-fast"] is False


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
    for job in ("test-shard", "test-retry-plan", "tests", "shards", "check"):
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
        '&& contains(fromJSON(\'["failure", "cancelled"]\'), needs.test-shard-mq.result) }}'
    )
    assert job["needs"] == ["changes", "test-shard-mq"]
    assert job["permissions"] == {"actions": "read"}
    assert job["runs-on"] == "ubuntu-latest"
    assert "filter=latest" in fetch["run"] and "--paginate" in fetch["run"]
    assert fetch["env"]["RUN_ID"] == "${{ github.run_id }}"


def test_a_retried_shard_runs_the_same_steps_on_a_hosted_runner() -> None:
    retry = JOBS["test-retry"]

    assert retry["steps"] == JOBS["test-shard"]["steps"] == JOBS["test-shard-mq"]["steps"]
    assert retry["runs-on"] == "ubuntu-latest"
    assert retry["needs"] == ["changes", "test-retry-plan"]
    assert retry["if"] == "${{ !cancelled() && needs.test-retry-plan.outputs.retry == 'true' }}"
    assert retry["strategy"] == {
        "fail-fast": False,
        "matrix": "${{ fromJSON(needs.test-retry-plan.outputs.matrix) }}",
    }
    assert not set(retry["needs"]) & selectors()


def run_tests_verdict(first: str, planned: str, retry: str) -> subprocess.CompletedProcess[str]:
    (step,) = JOBS["tests"]["steps"]
    assert step["env"] == {
        "FIRST": "${{ github.event_name == 'merge_group' && needs.test-shard-mq.result || needs.test-shard.result }}",
        "RETRY_PLANNED": "${{ needs.test-retry-plan.outputs.retry }}",
        "RETRY": "${{ needs.test-retry.result }}",
    }
    env = {**os.environ, "FIRST": first, "RETRY_PLANNED": planned, "RETRY": retry}
    return subprocess.run(["bash", "-c", step["run"]], env=env, capture_output=True, text=True, check=False)


@pytest.mark.parametrize(
    ("first", "planned", "retry", "passes"),
    [
        ("success", "", "skipped", True),
        ("failure", "true", "success", True),
        ("cancelled", "true", "success", True),
        ("failure", "true", "failure", False),
        ("failure", "false", "skipped", False),
        # The plan failed or never ran (not a merge group): no retry, so the first run decides.
        ("failure", "", "skipped", False),
        ("skipped", "", "skipped", False),
        ("failure", "", "success", False),
    ],
)
def test_the_tests_verdict_passes_only_on_a_clean_first_run_or_a_planned_retry_that_passed(
    first: str, planned: str, retry: str, passes: bool
) -> None:
    completed = run_tests_verdict(first, planned, retry)

    assert (completed.returncode == 0) is passes, completed.stdout


def test_the_gate_checks_the_tests_verdict_not_the_shards() -> None:
    verdict = JOBS["tests"]

    assert verdict["needs"] == [
        "changes",
        "fast-gate",
        "test-shard",
        "test-shard-mq",
        "test-retry-plan",
        "test-retry",
    ]
    assert verdict["permissions"] == {}
    assert verdict["runs-on"] == "ubuntu-latest"
    assert "test-shard" not in JOBS["ci-gate"]["needs"]
    assert "test-retry" not in JOBS["ci-gate"]["needs"]


def test_the_shards_run_whatever_their_selectors_did_and_follow_the_plan() -> None:
    # `!cancelled()` keeps a shard running when its selector was skipped or failed; the plan key is the verdict's.
    assert JOBS["test-shard"]["if"] == (
        f"${{{{ !cancelled() && github.event_name != 'merge_group' && {FAST_GATE_PASSED} "
        "&& needs.changes.result == 'success' && fromJSON(needs.changes.outputs.plan).tests }}"
    )


def test_the_merge_queues_shards_start_beside_the_fast_stage_and_use_no_selector() -> None:
    shard = JOBS["test-shard-mq"]

    # A job that `needs` `fast-gate` waits for it even when its `if` skips it, so the queue has jobs of its own.
    assert shard["needs"] == "changes"
    assert shard["if"] == (
        "${{ !cancelled() && github.event_name == 'merge_group' && needs.changes.result == 'success' "
        "&& fromJSON(needs.changes.outputs.plan).tests }}"
    )
    assert shard["runs-on"] == "ubuntu-latest"
    assert shard["name"] == JOBS["test-shard"]["name"]
    assert shard["steps"] == JOBS["test-shard"]["steps"]
    assert shard["timeout-minutes"] == JOBS["test-shard"]["timeout-minutes"]
    assert JOBS["fuzz-mq"]["steps"] == JOBS["fuzz"]["steps"]
    assert JOBS["fuzz-mq"]["timeout-minutes"] == JOBS["fuzz"]["timeout-minutes"]


@pytest.mark.parametrize(("job", "slow"), [("fuzz-mq", True), ("fuzz", True)])
def test_both_fuzz_jobs_are_slow_stage_plan_keys(tmp_path: Path, job: str, slow: bool) -> None:
    assert json.loads(run_plan(tmp_path, "merge_group")["stages"])[job] == ("slow" if slow else "fast")
