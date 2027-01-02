# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The runner choice, the heavy tier and the gate of ci.yml (bead bhn-h378s): every job hosted with no runner
selector (ci-workflows v2.0.0), and heavy jobs that run on the shared plan's `heavy` output."""

from __future__ import annotations

import ast
import contextlib
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Any

import coverage
import pytest
import taskfile_support
import yaml
from kernel_env.locks import KERNEL_ROOT, SUITES
from task_support import TaskEnv
from test_release_workflows import Expression

ROOT = Path(__file__).resolve().parents[1]
CI = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))
JOBS: dict[str, Any] = CI["jobs"]
MACOS = yaml.safe_load((ROOT / ".github" / "workflows" / "macos.yml").read_text(encoding="utf-8"))
ORACLES = yaml.safe_load((ROOT / ".github" / "workflows" / "print-oracles.yml").read_text(encoding="utf-8"))
# The jobs of macos.yml that start a macOS runner.
MACOS_JOBS = {"macos", "rc9", "celcheck-wheel"}

# The jobs the gate checks, each with its plan key.
GATED = (
    "lint",
    "hygiene",
    "package-contents",
    "tests",
    "wheels",
    "celcheck-wheel",
    "provider-conformance",
    "provider-dynamics-mujoco-host",
    "provider-unit-tests",
    "fuzz",
    "test-ui",
)
# Planned on a pull request that changes the companion page's inputs (ui/, its toolchain and this workflow), and on every
# other event: the merge queue, the nightly run and a release candidate run the browser tests whatever changed.
UI_INPUTS_ON_PR = {"test-ui"}
# Planned on every event but the nightly one: the merge queue and a release candidate's run have checked it already.
NOT_NIGHTLY = {"package-contents"}
# Planned only when the heavy tier runs (docs/tooling.md); every other gated job runs on every event.
HEAVY_ONLY = {"provider-conformance", "provider-dynamics-mujoco-host"}
# Planned on a pull request that changes a provider's folder or what all of them depend on, and on every merge group unless
# the heavy tier runs (bead bhn-ewa00); the diff-less
# runs here change none.
PROVIDER_UNIT_TESTS = {"provider-unit-tests"}
# The providers with a uv project of their own, in the order the plan lists them.
OWN_PROJECT_PROVIDERS = ["flatmat", "solver-calculix", "topopt-scikit", "dynamics-mujoco"]
EVENTS = ("pull_request", "merge_group", "schedule", "workflow_dispatch", "push")

# The org runs 20 jobs at once (GitHub Free), shared by the merge queue's builds and the pull requests, and each shard is
# one of them (bead grp-tmu.40.1). Six shards keep the longest merge-queue shard within 1.2 times the longest of eight.
SHARDS_PER_RUN = 6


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


def plan_env(tmp_path: Path, event: str, heavy: str) -> tuple[dict[str, str], Path]:
    """The environment a runner gives the `changes` plan step for `event`, and the GITHUB_OUTPUT file it names."""
    step = plan_step()
    output = tmp_path / f"github-output-{event}-{heavy or 'empty'}"
    output.write_text("", encoding="utf-8")
    env = {
        **os.environ,
        "SPLITS": step["env"]["SPLITS"],
        "WHEEL_INPUTS": step["env"]["WHEEL_INPUTS"],
        "PR_CHECKS": step["env"]["PR_CHECKS"],
        "VERAPDF": step["env"]["VERAPDF"],
        "KERNEL_LOCK": step["env"]["KERNEL_LOCK"],
        "PROVIDERS": step["env"]["PROVIDERS"],
        "PROVIDER_DEPS": step["env"]["PROVIDER_DEPS"],
        "UI_TESTS": step["env"]["UI_TESTS"],
        "EVENT": event,
        "HEAVY": heavy,
        "HEAVY_REASON": "a test",
        "GITHUB_OUTPUT": str(output),
        "RUNNER_TEMP": str(tmp_path),
    }
    return env, output


def run_step(env: dict[str, str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", "-euo", "pipefail", "-c", plan_step()["run"]],
        env=env,
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
    )


def run_plan_step(
    tmp_path: Path,
    event: str,
    heavy: str,
    changed: tuple[str, ...] = (),
    renamed: tuple[tuple[str, str], ...] = (),
) -> tuple[subprocess.CompletedProcess[str], Path]:
    """Run the `changes` plan step the way a runner does for `event`, with the shared plan's `heavy` output.
    A pull request's checkout is the merge commit of `changed` and `renamed` into the base. A merge group's is the
    same commit; no other event has a checkout, so it runs in an empty directory."""
    env, output = plan_env(tmp_path, event, heavy)
    if event in ("pull_request", "merge_group"):
        cwd = merge_commit(tmp_path, changed, renamed)
    else:
        cwd = tmp_path / f"empty-{event}"
        cwd.mkdir(exist_ok=True)
    return run_step(env, cwd), output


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
        elif job in PROVIDER_UNIT_TESTS:
            expected = event == "merge_group" and not heavy
        elif job in UI_INPUTS_ON_PR:
            expected = event != "pull_request"
        elif job == "wheels":
            # A heavy-tier pull request runs the `heavy` wheel tests, whatever its diff.
            expected = event != "pull_request" or heavy
        else:
            expected = event != "schedule" or job not in NOT_NIGHTLY
        assert plan[job] is expected, (event, heavy, job)
    assert outputs["heavy"] == ("true" if heavy else "false")


@pytest.mark.parametrize(
    ("changed", "wheels"),
    [
        # What the wheels hold: package sources and package data, provider projects, the root manifest and lock.
        (("packages/benchhand-core/src/benchhand_core/record/save.py",), True),
        (("packages/benchhand-core/src/benchhand_core/drawing/sheet.typ",), True),
        (("packages/benchhand-core/src/benchhand_core/viewer/viewer.js", "docs/a.md"), True),
        (("packages/benchhand-sdk/hatch_build.py",), True),
        (("packages/benchhand-core/src/benchhand_core/pyproject.toml",), True),
        (("packages/café/pyproject.toml",), True),
        (("providers/flatmat/src/benchhand_flatmat/__init__.py",), True),
        (("providers/kernel/manifests/kernel-cadquery.toml",), True),
        (("pyproject.toml",), True),
        (("uv.lock",), True),
        ((".python-version",), True),
        (("LICENSE",), True),
        # What the build reads beyond its sources: the ignore file hatchling applies to a wheel's contents, and the
        # tool pins the wheel tests run uv under. Either alone can drop a shipped file or change the build.
        ((".gitignore",), True),
        (("mise.toml",), True),
        # The wheel tests, and what they import and read.
        (("packages/benchhand-contracts/tests/test_wheel.py",), True),
        (("tests/test_acceptance_rc5.py",), True),
        (("tests/test_release_dist.py",), True),
        (("tests/_rc_wheels.py",), True),
        (("tests/taskfile_support.py",), True),
        # The list that decides which wheel tests carry `heavy`, so which ones the job runs.
        (("tests/heavy-tests.txt",), True),
        (("tests/fixtures/lamp-fdm/project.toml",), True),
        (("tools/release/release_gate/gate.py",), True),
        (("tools/ci/freecad_real.py",), True),
        (("reference/examples/lamp-arm/hw/a.step",), True),
        (("site/src/content/docs/guides/writing-a-provider.md",), True),
        # How the job runs.
        ((".github/workflows/ci.yml",), True),
        (("Taskfile.yml",), True),
        ((".github/actions/setup-ci/action.yml",), True),
        # Nothing a wheel holds or a wheel test reads.
        (("docs/a.md",), False),
        (("specs/017-eval/spec.md", "docs/adr/0001-a.md"), False),
        (("tests/test_contracts.py",), False),
        (("tests/.test_durations",), False),
        (("tests/fuzz/test_f02_record.py",), False),
        (("ui/companion/src/main.ts",), False),
        (("site/src/content/docs/guides/other.md",), False),
        ((".github/workflows/macos.yml",), False),
        (("tests/pyproject.toml",), False),
        (("tests/pyproject.toml.md",), False),
        (("docs/.gitignore",), False),
        (("docs/mise.toml",), False),
    ],
)
def test_a_pull_request_plans_wheels_only_when_it_changes_what_the_wheels_build_or_their_tests_read(
    tmp_path: Path, changed: tuple[str, ...], wheels: bool
) -> None:
    plan = json.loads(run_plan(tmp_path, "pull_request", changed=changed)["plan"])

    assert plan["wheels"] is wheels


def pr_checks(outputs: dict[str, str]) -> tuple[bool, bool]:
    """Whether the plan step selects the veraPDF and kernel-lock steps of `lint (contracts)`."""
    values = {"true": True, "false": False}
    return values[outputs["verapdf"]], values[outputs["kernel-lock"]]


VERAPDF_ONLY = (True, False)
KERNEL_LOCK_ONLY = (False, True)
BOTH = (True, True)
NEITHER = (False, False)


@pytest.mark.parametrize(
    ("changed", "planned"),
    [
        # What the golden sheets depend on: veraPDF alone.
        (("packages/benchhand-core/tests/drawing/fixtures/BRK-0002.sheet.json",), VERAPDF_ONLY),
        (("packages/benchhand-core/tests/drawing/test_verapdf.py",), VERAPDF_ONLY),
        (("packages/benchhand-core/src/benchhand_core/drawing/sheet.typ",), VERAPDF_ONLY),
        (("packages/benchhand-core/src/benchhand_core/report/report.typ",), VERAPDF_ONLY),
        (("packages/benchhand-core/src/benchhand_core/drawing/paint.py",), VERAPDF_ONLY),
        (("packages/benchhand-core/src/benchhand_core/paint_worker.py",), VERAPDF_ONLY),
        (("tools/ci/verapdf-pins.toml",), VERAPDF_ONLY),
        (("tools/ci/install_verapdf.py", "docs/a.md"), VERAPDF_ONLY),
        (("tools/ci/verapdf_check.py",), VERAPDF_ONLY),
        # What the kernel locks depend on: kernel-lock alone.
        (("providers/kernel/locks/cadquery/uv.lock",), KERNEL_LOCK_ONLY),
        (("providers/kernel/locks/standalone.test.txt",), KERNEL_LOCK_ONLY),
        (("providers/kernel/manifests/kernel-cadquery.toml",), KERNEL_LOCK_ONLY),
        (("providers/kernel/pyproject.toml",), KERNEL_LOCK_ONLY),
        (("packages/benchhand-sdk/pyproject.toml", "docs/a.md"), KERNEL_LOCK_ONLY),
        (("tools/kernel_env/kernel_env/locks.py",), KERNEL_LOCK_ONLY),
        # The core manifest pins Typst and is a kernel lock input: both.
        (("packages/benchhand-core/pyproject.toml",), BOTH),
        # The files that define how the two jobs run: both.
        ((".github/workflows/ci.yml",), BOTH),
        (("Taskfile.yml",), BOTH),
        ((".github/actions/setup-ci/action.yml",), BOTH),
        (("pyproject.toml",), BOTH),
        (("uv.lock",), BOTH),
        # Neither.
        (("docs/a.md",), NEITHER),
        (("tools/ci/freecad_evidence.py",), NEITHER),
        (("research/drawing-layer/drawing_layer/sheet.typ",), NEITHER),
        (("packages/benchhand-core/src/benchhand_core/drawing/notes.md",), NEITHER),
        (("packages/benchhand-core/tests/drawing/test_paint.py",), NEITHER),
        (("packages/benchhand-core/tests/drawing/fixtures",), NEITHER),
        (("providers/kernel/README.md",), NEITHER),
        (("providers/kernel/src/benchhand_kernel/__init__.py",), NEITHER),
        (("providers/freecad/pyproject.toml",), NEITHER),
        (("packages/benchhand-core/src/benchhand_core/pyproject.toml",), NEITHER),
        ((".github/workflows/macos.yml",), NEITHER),
        (("providers/kernel/uv.lock",), NEITHER),
    ],
)
def test_a_pull_request_plans_verapdf_and_kernel_lock_for_the_files_each_depends_on(
    tmp_path: Path, changed: tuple[str, ...], planned: tuple[bool, bool]
) -> None:
    assert pr_checks(run_plan(tmp_path, "pull_request", changed=changed)) == planned


@pytest.mark.parametrize(
    ("renamed", "planned"),
    [
        # A rename away from an input counts through its old path; the new path lies outside every filter.
        (("providers/kernel/locks/cadquery/uv.lock", "providers/kernel/cadquery.lock.old"), KERNEL_LOCK_ONLY),
        (("tools/ci/verapdf-pins.toml", "tools/ci/pins.toml"), VERAPDF_ONLY),
        (("uv.lock", "uv.lock.old"), BOTH),
    ],
)
def test_a_pull_request_that_renames_an_input_away_plans_the_job_that_depends_on_it(
    tmp_path: Path, renamed: tuple[str, str], planned: tuple[bool, bool]
) -> None:
    assert pr_checks(run_plan(tmp_path, "pull_request", renamed=(renamed,))) == planned


def test_a_merge_group_plans_verapdf_and_kernel_lock_even_for_a_listable_diff_that_changes_neither_input(
    tmp_path: Path,
) -> None:
    assert pr_checks(run_plan(tmp_path, "merge_group", changed=("docs/a.md",))) == BOTH


@pytest.mark.parametrize(
    ("changed", "providers"),
    [
        (("providers/flatmat/src/benchhand_flatmat/__init__.py",), ["flatmat"]),
        (("providers/solver-calculix/tests/test_render.py",), ["solver-calculix"]),
        (("providers/topopt-scikit/uv.lock",), ["topopt-scikit"]),
        # A change to the provider's host test also plans its unit tests: the folder is the unit of change.
        (("providers/dynamics-mujoco/host_tests/test_lamp_motion.py",), ["dynamics-mujoco"]),
        (
            ("providers/topopt-scikit/pyproject.toml", "providers/flatmat/README.md"),
            ["flatmat", "topopt-scikit"],
        ),
        (
            (
                "providers/flatmat/a.py",
                "providers/solver-calculix/a.py",
                "providers/topopt-scikit/a.py",
                "providers/dynamics-mujoco/a.py",
            ),
            OWN_PROJECT_PROVIDERS,
        ),
        # Neither a provider in the root workspace, nor a folder that only starts with a provider's name, nor a
        # mention of one in another path.
        (("providers/kernel/src/benchhand_kernel/__init__.py",), []),
        (("providers/freecad/lock/uv.lock",), []),
        (("providers/flatmat-extra/a.py",), []),
        (("providers/flatmat",), []),
        (("docs/providers/flatmat/README.md",), []),
        (("packages/benchhand-sdk/src/benchhand_sdk/__init__.py",), []),
        (("packages/benchhand-provider-extra/a.py",), []),
        # Every provider project depends by path on benchhand-provider and benchhand-contracts, and the files that
        # define how the job runs: a change to any of them plans all four.
        (("packages/benchhand-provider/src/benchhand_provider/__init__.py",), OWN_PROJECT_PROVIDERS),
        (("packages/benchhand-provider/pyproject.toml",), OWN_PROJECT_PROVIDERS),
        (("packages/benchhand-contracts/src/benchhand_contracts/__init__.py",), OWN_PROJECT_PROVIDERS),
        ((".github/workflows/ci.yml",), OWN_PROJECT_PROVIDERS),
        (("Taskfile.yml",), OWN_PROJECT_PROVIDERS),
        ((".github/actions/setup-ci/action.yml",), OWN_PROJECT_PROVIDERS),
        (("pyproject.toml",), OWN_PROJECT_PROVIDERS),
        (("uv.lock",), OWN_PROJECT_PROVIDERS),
    ],
)
def test_a_pull_request_runs_the_unit_tests_of_the_own_project_providers_whose_folder_it_changes(
    tmp_path: Path, changed: tuple[str, ...], providers: list[str]
) -> None:
    outputs = run_plan(tmp_path, "pull_request", changed=changed)

    assert json.loads(outputs["providers"]) == providers
    assert json.loads(outputs["plan"])["provider-unit-tests"] is bool(providers)


def test_a_pull_request_that_renames_a_provider_file_away_runs_that_providers_unit_tests(
    tmp_path: Path,
) -> None:
    renamed = (("providers/solver-calculix/src/mesh.py", "docs/mesh.py.old"),)
    outputs = run_plan(tmp_path, "pull_request", renamed=renamed)

    assert json.loads(outputs["providers"]) == ["solver-calculix"]
    assert json.loads(outputs["plan"])["provider-unit-tests"] is True


def test_a_merge_group_runs_every_own_project_providers_unit_tests_whatever_the_diff(tmp_path: Path) -> None:
    outputs = run_plan(tmp_path, "merge_group", "false", changed=("docs/a.md",))

    assert json.loads(outputs["providers"]) == OWN_PROJECT_PROVIDERS
    assert json.loads(outputs["plan"])["provider-unit-tests"] is True


@pytest.mark.parametrize("event", ["pull_request", "merge_group"])
def test_a_heavy_tier_run_plans_no_provider_unit_tests_because_provider_conformance_runs_them(
    tmp_path: Path, event: str
) -> None:
    outputs = run_plan(tmp_path, event, "true", changed=("providers/flatmat/a.py", "uv.lock"))
    plan = json.loads(outputs["plan"])

    assert json.loads(outputs["providers"]) == []
    assert plan["provider-unit-tests"] is False
    assert plan["provider-conformance"] is True


@pytest.mark.parametrize("event", ["schedule", "workflow_dispatch", "push"])
def test_no_other_event_plans_the_provider_unit_tests_even_for_a_provider_diff(
    tmp_path: Path, event: str
) -> None:
    outputs = run_plan(tmp_path, event, "true", changed=("providers/flatmat/a.py",))

    assert json.loads(outputs["providers"]) == []
    assert json.loads(outputs["plan"])["provider-unit-tests"] is False


def test_the_plan_lists_every_provider_that_has_a_uv_project_of_its_own() -> None:
    # A provider in the root workspace (kernel) or with its lock under `lock/` (freecad) has no `uv.lock` of its own.
    own = sorted(
        path.parent.name
        for path in (ROOT / "providers").glob("*/uv.lock")
        if (path.parent / "tests").is_dir()
    )

    assert sorted(plan_step()["env"]["PROVIDERS"].split()) == own
    assert plan_step()["env"]["PROVIDERS"].split() == OWN_PROJECT_PROVIDERS


def test_the_provider_unit_tests_job_runs_the_providers_the_plan_lists_and_no_host_tests() -> None:
    job = JOBS["provider-unit-tests"]
    (test_step,) = [step for step in job["steps"] if "pytest" in step.get("run", "")]
    (egl_step,) = [step for step in job["steps"] if "libegl" in step.get("run", "")]

    assert "strategy" not in job
    assert JOBS["changes"]["outputs"]["providers"] == "${{ steps.plan.outputs.providers }}"
    # The step runs the list in its own env, so a hard-coded list there would pass every test of the plan.
    assert test_step["env"] == {"PROVIDERS": "${{ join(fromJSON(needs.changes.outputs.providers), ' ') }}"}
    assert "$PROVIDERS" in test_step["run"]
    assert egl_step["if"] == "${{ contains(fromJSON(needs.changes.outputs.providers), 'solver-calculix') }}"
    assert "host_tests" not in "\n".join(run_scripts(job))


def test_the_provider_unit_tests_job_runs_every_provider_and_fails_at_the_end_if_one_failed(
    tmp_path: Path,
) -> None:
    """Run the job's loop with a stub `uv`: the second of three providers fails, and all three still run."""
    (test_step,) = [step for step in JOBS["provider-unit-tests"]["steps"] if "pytest" in step.get("run", "")]
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "uv.log"
    stub = bin_dir / "uv"
    stub.write_text(
        f'#!/usr/bin/env bash\necho "$3" >> "{log}"\n[ "$3" != providers/solver-calculix ]\n',
        encoding="utf-8",
    )
    stub.chmod(0o755)
    env = {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "PROVIDERS": "flatmat solver-calculix topopt-scikit",
    }

    failed = subprocess.run(
        ["bash", "-e", "-c", test_step["run"]], env=env, capture_output=True, text=True, check=False
    )
    passed = subprocess.run(
        ["bash", "-e", "-c", test_step["run"]],
        env={**env, "PROVIDERS": "flatmat topopt-scikit"},
        capture_output=True,
        text=True,
        check=False,
    )

    assert failed.returncode == 1
    assert "the unit tests failed for: solver-calculix" in failed.stdout
    assert log.read_text(encoding="utf-8").splitlines()[:3] == [
        "providers/flatmat",
        "providers/solver-calculix",
        "providers/topopt-scikit",
    ]
    assert passed.returncode == 0, passed.stdout + passed.stderr


@pytest.mark.parametrize(
    ("changed", "planned"),
    [
        # The companion page's sources, fixtures, tests and toolchain, and the shared ui/ lockfile and lint config.
        (("ui/companion/src/main.ts",), True),
        (("ui/companion/tests/smoke.spec.ts",), True),
        (("ui/companion/fixtures/api/versions.json",), True),
        (("ui/pnpm-lock.yaml",), True),
        (("ui/viewer/src/main.ts", "docs/a.md"), True),
        # The files that define how the job runs.
        ((".github/workflows/ci.yml",), True),
        (("Taskfile.yml",), True),
        ((".github/actions/setup-ci/action.yml",), True),
        # Neither the page nor how its tests run.
        (("docs/a.md",), False),
        (("docs/ui/companion.md",), False),
        (("packages/benchhand-core/src/benchhand_core/viewer/viewer.js",), False),
        (("uv.lock",), False),
    ],
)
def test_a_pull_request_plans_the_browser_tests_only_when_it_changes_their_inputs(
    tmp_path: Path, changed: tuple[str, ...], planned: bool
) -> None:
    plan = json.loads(run_plan(tmp_path, "pull_request", changed=changed)["plan"])

    assert plan["test-ui"] is planned


def test_a_pull_request_that_renames_a_ui_file_away_plans_the_browser_tests(tmp_path: Path) -> None:
    renamed = (("ui/companion/src/zip.ts", "docs/zip.ts.old"),)
    plan = json.loads(run_plan(tmp_path, "pull_request", renamed=renamed)["plan"])

    assert plan["test-ui"] is True


@pytest.mark.parametrize("event", ["merge_group", "schedule", "workflow_dispatch"])
def test_every_other_event_plans_the_browser_tests_whatever_the_diff(tmp_path: Path, event: str) -> None:
    assert json.loads(run_plan(tmp_path, event, changed=("docs/a.md",))["plan"])["test-ui"] is True


def test_the_browser_tests_run_in_a_job_of_their_own_and_chromium_installs_on_every_run() -> None:
    job = JOBS["test-ui"]

    assert "fromJSON(needs.changes.outputs.plan)['test-ui']" in job["if"]
    assert "task test-ui" in run_scripts(job)
    installs = [step for step in job["steps"] if "playwright install" in step.get("run", "")]
    assert installs, "the job installs no browser"
    assert not [step for step in installs if "if" in step]


def test_the_lint_job_lints_the_ui_and_leaves_the_browser_tests_to_their_own_job() -> None:
    runs = run_scripts(JOBS["lint"])

    assert "task lint-ui" in runs
    assert "task test-ui" not in runs
    assert not [run for run in runs if "playwright" in run]


def test_a_nightly_run_plans_neither_verapdf_nor_kernel_lock_even_for_their_inputs(tmp_path: Path) -> None:
    assert pr_checks(run_plan(tmp_path, "schedule", changed=("tools/ci/verapdf-pins.toml",))) == NEITHER


# Under the HEADGREEN merge queue a commit that landed ahead of its group's head entry has no merge_group run, and
# release.yml takes a candidate's dispatch run as its CI evidence instead. So a dispatch run, which is always heavy,
# must run every job and check a merge group gates on, or one that covers the same tests.
@pytest.mark.parametrize("heavy", ["true", "false"])
def test_a_dispatch_plans_verapdf_and_leaves_the_kernel_locks_to_provider_conformance(
    tmp_path: Path, heavy: str
) -> None:
    assert pr_checks(run_plan(tmp_path, "workflow_dispatch", heavy)) == VERAPDF_ONLY


def lint_steps_that_run(outputs: dict[str, str], event: str) -> set[tuple[str, int]]:
    """The (part, step index) of each `lint` step that runs for `event` with the plan's `outputs`, once every earlier
    step passed."""
    ran = set()
    for part in JOBS["lint"]["strategy"]["matrix"]["part"]:
        context = ModeledContext(
            {
                "github.event_name": event,
                "matrix.part": part,
                "steps.toolchain.outcome": "success",
                "steps.kernel-python.outcome": "success",
                "needs.changes.outputs.kernel-lock": outputs["kernel-lock"],
                "needs.changes.outputs.verapdf": outputs["verapdf"],
            }
        )
        for index, step in enumerate(JOBS["lint"]["steps"]):
            condition = step.get("if", "'run' == 'run'")
            if condition.startswith("${{"):
                condition = expression_body(condition)
            # The shared evaluator reads no function but the status ones; an event list is read here.
            condition = re.sub(
                r"contains\(fromJSON\('(\[[^']*\])'\), github\.event_name\)",
                lambda listed: "'in' == 'in'" if event in json.loads(listed[1]) else "'in' == 'out'",
                condition,
            )
            if Expression(condition, context, {"cancelled()": False}).value():
                ran.add((part, index))
    return ran


def lint_step_at(marker: str) -> tuple[str, int]:
    """The part and index of the one `lint` step whose script holds `marker`."""
    (found,) = [
        (part, index)
        for part in JOBS["lint"]["strategy"]["matrix"]["part"]
        for index, step in enumerate(JOBS["lint"]["steps"])
        if marker in step.get("run", "") and f"matrix.part == '{part}'" in step.get("if", "")
    ]
    return found


RECORDER = """\
import json, os, sys
with open(os.environ["CALL_LOG"], "a", encoding="utf-8") as log:
    log.write(json.dumps([os.path.basename(sys.argv[0]), *sys.argv[1:]]) + "\\n")
"""


def run_recorded(tmp_path: Path, scripts: list[str], env: dict[str, str]) -> list[list[str]]:
    """Run each script with bash as a runner does, with `task`, `uv` and `sudo` stubs that record their calls and an
    `ldconfig` that lists Mesa's EGL; return the calls, in order."""
    tmp_path.mkdir(exist_ok=True)
    bin_dir = tmp_path / "bin"
    if not bin_dir.exists():
        bin_dir.mkdir()
        for name in ("task", "uv", "sudo"):
            (bin_dir / name).write_text(f"#!{sys.executable}\n{RECORDER}", encoding="utf-8")
            (bin_dir / name).chmod(0o755)
        (bin_dir / "ldconfig").write_text("#!/bin/sh\necho libEGL.so.1\n", encoding="utf-8")
        (bin_dir / "ldconfig").chmod(0o755)
    log = tmp_path / "calls"
    log.write_text("", encoding="utf-8")
    for script in scripts:
        done = subprocess.run(
            ["bash", "-euo", "pipefail", "-c", script],
            cwd=tmp_path,
            env={**os.environ, **env, "PATH": f"{bin_dir}:{os.environ['PATH']}", "CALL_LOG": str(log)},
            capture_output=True,
            text=True,
            check=False,
        )
        assert done.returncode == 0, script + done.stdout + done.stderr
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]


def pytest_suites(calls: list[list[str]]) -> set[tuple[str, str]]:
    """The (uv project, test path) of each `uv run --project P ... pytest PATH` call."""
    return {
        (call[call.index("--project") + 1], call[call.index("pytest") + 1])
        for call in calls
        if call[:2] == ["uv", "run"] and "--project" in call and "pytest" in call
    }


def provider_conformance_calls(tmp_path: Path) -> list[list[str]]:
    """Run, for each leg of `provider-conformance`'s matrix, the steps its values select, with `run_recorded`'s stubs;
    return the calls of all legs."""
    job = JOBS["provider-conformance"]
    calls = []
    for leg in job["strategy"]["matrix"]["include"]:
        matrix = {f"matrix.{key}": leg.get(key, "") for key in ("leg", "suite", "tests", "conformance")}
        for step in job["steps"]:
            if "run" not in step or not Expression(step.get("if", "'run' == 'run'"), matrix, {}).value():
                continue
            env = {name: matrix[expression_body(value)] for name, value in step.get("env", {}).items()}
            calls += run_recorded(tmp_path / leg["leg"], [step["run"]], env)
    return calls


def kernel_test_files(path: Path) -> list[Path]:
    """The test modules pytest collects from `path`, a file or a folder, by the `python_files` of the kernel suites'
    pytest config, or pytest's default patterns: each module once, however many patterns match it."""
    if not path.is_dir():
        return [path]
    config = tomllib.loads((KERNEL_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    patterns = config["tool"]["pytest"]["ini_options"].get("python_files", ["test_*.py", "*_test.py"])
    if isinstance(patterns, str):
        patterns = patterns.split()
    return [module for module in path.rglob("*.py") if any(module.match(pattern) for pattern in patterns)]


def check_kernel_test_files_run_once(calls: list[list[str]], root: Path) -> None:
    """Fail unless the `task kernel-test -- SUITE -- PYTEST_ARGS` calls run every suite, and each test module of its
    folder under `root` once."""
    ran: dict[str, list[Path]] = {}
    for call in calls:
        if call[:2] == ["task", "kernel-test"]:
            suite, paths = call[3], [root / argument for argument in call[5:] if not argument.startswith("-")]
            assert paths, f"{suite}: without a path, `kernel_env test` leaves pytest to choose what to run"
            for path in paths:
                ran.setdefault(suite, []).extend(kernel_test_files(path))
    assert set(ran) == set(SUITES)
    for name, suite in SUITES.items():
        assert sorted(ran[name]) == sorted(kernel_test_files(root / suite.tests)), name


@pytest.mark.parametrize(("listed", "passes"), [(0, False), (1, True), (2, False)])
def test_the_kernel_shard_guard_needs_a_nested_suffix_test_module_listed_once(
    tmp_path: Path, listed: int, passes: bool
) -> None:
    # The first module's name matches both of pytest's patterns, `test_*.py` and `*_test.py`.
    for suite in SUITES.values():
        (tmp_path / suite.tests).mkdir(parents=True, exist_ok=True)
        (tmp_path / suite.tests / "test_first_test.py").touch()
    nested = f"{SUITES['build123d'].tests}/nested/geometry_test.py"
    (tmp_path / nested).parent.mkdir()
    (tmp_path / nested).touch()
    paths = {name: [suite.tests] for name, suite in SUITES.items()}
    paths["build123d"] = [f"{SUITES['build123d'].tests}/test_first_test.py", *[nested] * listed]
    calls = [["task", "kernel-test", "--", name, "--", *listing] for name, listing in paths.items()]

    with contextlib.nullcontext() if passes else pytest.raises(AssertionError):
        check_kernel_test_files_run_once(calls, tmp_path)


def test_the_provider_conformance_legs_run_every_kernel_test_file_once(tmp_path: Path) -> None:
    calls = provider_conformance_calls(tmp_path)

    check_kernel_test_files_run_once(calls, ROOT)

    conformance = [call[3] for call in calls if call[:2] == ["task", "kernel-conformance"]]
    assert sorted(conformance) == sorted(name for name, suite in SUITES.items() if suite.manifest)
    assert calls.count(["task", "kernel-lock", "--", "--check"]) == 1
    assert calls.count(["task", "provider-conformance"]) == 1


def wheels_leg_pytest_calls(tmp_path: Path, heavy: str) -> dict[str, tuple[list[str], list[str]]]:
    """Run, for each leg of `wheels`' matrix, its wheel-test step and then the task it calls with the Taskfile's own
    commands, with `run_recorded`'s stubs; return each leg's one `uv run pytest` call and the arguments the step gave
    the task."""
    job = JOBS["wheels"]
    step = next(step for step in job["steps"] if step.get("name") == "Built wheels run outside the checkout")
    found = {}
    for leg in job["strategy"]["matrix"]["include"]:
        context = {
            "needs.changes.outputs.heavy": heavy,
            "matrix.leg": leg["leg"],
            "matrix.tests": leg["tests"],
        }
        # BENCHHAND_BUILD_SPEED, a path under `runner.temp`, is no whole expression and left out: the step only passes it on.
        env = {
            name: context[expression_body(value)]
            for name, value in step["env"].items()
            if re.fullmatch(r"\$\{\{ [^}]+ \}\}", value)
        }
        [task] = run_recorded(tmp_path / leg["leg"], [step["run"]], env)
        assert task[:3] == ["task", "test-wheel" if heavy == "true" else "test-wheel-no-heavy", "--"], task
        arguments = " ".join(shlex.quote(argument) for argument in task[3:])
        commands = [
            command.replace("{{.CLI_ARGS}}", arguments) for command in taskfile_support.commands(task[1])
        ]
        [pytest_call] = run_recorded(tmp_path / f"{leg['leg']}-task", commands, {})
        found[leg["leg"]] = pytest_call, task[3:]
    return found


@pytest.mark.parametrize("heavy", ["true", "false"])
def test_the_wheels_legs_together_run_every_wheel_test_once(tmp_path: Path, heavy: str) -> None:
    """`wheels` runs as matrix legs (bhn-nightly run 53277680985). Each leg's pytest call takes the tier's marker, the
    legs that name test paths name each once, and the one leg that names none ignores exactly those: every wheel test
    runs in one leg and no test list is kept by hand."""
    calls = wheels_leg_pytest_calls(tmp_path, heavy)

    marker = "wheel" if heavy == "true" else "wheel and not heavy"
    named: dict[str, list[str]] = {}
    ignored: dict[str, list[str]] = {}
    for leg, (call, given) in calls.items():
        assert call[:3] == ["uv", "run", "pytest"] and call[call.index("-m") + 1] == marker, (leg, call)
        assert call[call.index("--dist") + 1] == "loadgroup", (leg, call)
        assert given and call[-len(given) :] == given, (leg, call, given)
        named[leg] = [argument for argument in given if not argument.startswith("-")]
        ignored[leg] = [
            argument.removeprefix("--ignore=") for argument in given if argument.startswith("--ignore=")
        ]
        assert len(named[leg]) + len(ignored[leg]) == len(given), (leg, given)
    [rest] = [leg for leg, paths in named.items() if not paths]
    paths = [path for leg, listed in named.items() if leg != rest for path in listed]
    assert len(calls) >= 2
    assert sorted(ignored[rest]) == sorted(paths) and len(set(paths)) == len(paths)
    assert all(not ignored[leg] for leg in calls if leg != rest)
    assert all((ROOT / path).is_file() for path in paths), paths


def test_a_dispatch_run_runs_every_job_and_check_a_merge_group_gates_on(tmp_path: Path) -> None:
    group = run_plan(tmp_path, "merge_group", "false", changed=("docs/a.md",))
    dispatch = run_plan(tmp_path, "workflow_dispatch", "true")
    group_plan, dispatch_plan = json.loads(group["plan"]), json.loads(dispatch["plan"])

    # The one gated job a heavy run plans out is `provider-unit-tests`; `provider-conformance` takes its place.
    assert {job for job in GATED if group_plan[job] and not dispatch_plan[job]} == {"provider-unit-tests"}
    assert dispatch_plan["provider-conformance"] is True

    # What the merge group's `provider-unit-tests` runs, with the providers its plan names.
    unit = run_recorded(
        tmp_path / "unit",
        [step["run"] for step in JOBS["provider-unit-tests"]["steps"] if "run" in step],
        {"PROVIDERS": " ".join(json.loads(group["providers"]))},
    )
    unit_suites = pytest_suites(unit)
    assert {project for project, _ in unit_suites} == {
        f"providers/{provider}" for provider in plan_step()["env"]["PROVIDERS"].split()
    }

    # What the dispatch run's `provider-conformance` runs: the steps of every leg, then each task they call without
    # arguments, with the Taskfile's own commands.
    conformance = provider_conformance_calls(tmp_path)
    tasks = [call[1] for call in conformance if call[0] == "task" and len(call) == 2]
    expanded = run_recorded(
        tmp_path / "tasks",
        [
            command.replace("{{.CLI_ARGS}}", "")
            for name in tasks
            for command in taskfile_support.commands(name)
        ],
        {},
    )
    assert unit_suites <= pytest_suites(expanded), unit_suites - pytest_suites(expanded)

    # Of `lint`'s checks, a dispatch run leaves out the kernel-lock check alone, which `provider-conformance` runs.
    # It scans its commit for secrets as a merge group scans its range (see the tests of that step below).
    left_out = lint_steps_that_run(group, "merge_group") - lint_steps_that_run(dispatch, "workflow_dispatch")
    kernel_python = ("contracts", [step.get("id") for step in JOBS["lint"]["steps"]].index("kernel-python"))
    assert left_out == {kernel_python, lint_step_at("task kernel-lock")}
    lint_kernel_lock = run_recorded(tmp_path / "lint", [lint_step("task kernel-lock")["run"]], {})
    assert lint_kernel_lock == [["task", "kernel-lock", "--", "--check"]]
    assert lint_kernel_lock[0] in conformance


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


@pytest.mark.parametrize(
    "changed",
    [
        # A docs-only group, and the single files a wheel build or a wheel test depends on: the queue builds the wheels
        # of every group, so no diff leaves `wheels` out.
        ("docs/a.md",),
        (".gitignore",),
        ("uv.lock",),
        ("mise.toml",),
        ("packages/benchhand-core/src/benchhand_core/record/save.py",),
    ],
)
def test_a_merge_group_plans_wheels_whatever_it_changes(tmp_path: Path, changed: tuple[str, ...]) -> None:
    plan = json.loads(run_plan(tmp_path, "merge_group", changed=changed)["plan"])

    assert plan["wheels"] is True
    # The rest of the queue's checks stay planned whatever the group changes.
    assert plan["tests"] is True


def test_a_pull_request_that_renames_a_wheel_input_away_plans_wheels(tmp_path: Path) -> None:
    renamed = (("packages/benchhand-core/src/benchhand_core/data/units.toml", "docs/units.toml.old"),)

    assert json.loads(run_plan(tmp_path, "pull_request", renamed=renamed)["plan"])["wheels"] is True


WHEEL_MARKER = re.compile(r"\bpytest\.mark\.(wheel|hold_cost)\b")


def wheel_test_files() -> list[Path]:
    """The test modules that carry the `wheel` marker (or `hold_cost`, which is also a wheel test)."""
    listed = subprocess.run(
        ["git", "-C", str(ROOT), "ls-files", "-z", "--", "packages", "providers", "tests", "tools"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split("\0")
    return [
        ROOT / name
        for name in listed
        if name.endswith(".py")
        and (ROOT / name).is_file()
        and WHEEL_MARKER.search((ROOT / name).read_text(encoding="utf-8"))
    ]


def sibling_imports(path: Path) -> list[Path]:
    """The modules beside `path` that it imports by name, as pytest's rootdir-relative sys.path finds them."""
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names.add(node.module.split(".")[0])
    return [path.parent / f"{name}.py" for name in sorted(names) if (path.parent / f"{name}.py").is_file()]


def test_every_wheel_test_and_the_test_modules_it_imports_are_inputs_a_pull_request_plans_wheels_for() -> (
    None
):
    inputs = re.compile(plan_step()["env"]["WHEEL_INPUTS"])
    tests = wheel_test_files()
    imported = {module for test in tests for module in sibling_imports(test)}

    assert len(tests) > 20, "no wheel tests found: the marker search is broken"
    assert any(module.name == "_rc_wheels.py" for module in imported), "no sibling import found"
    outside = sorted(
        str(path.relative_to(ROOT))
        for path in {*tests, *imported}
        if not inputs.search(str(path.relative_to(ROOT)))
    )
    assert outside == [], "a pull request that changes only these files would skip `wheels`"


@pytest.mark.parametrize(
    "changed",
    [
        ("docs/a.md",),
        ("packages/benchhand/src/benchhand/cli/edge.py",),
        ("tools/celcheck/main.go",),
    ],
)
def test_every_pull_request_plans_the_celcheck_wheel_whatever_it_changes(
    tmp_path: Path, changed: tuple[str, ...]
) -> None:
    assert json.loads(run_plan(tmp_path, "pull_request", changed=changed)["plan"])["celcheck-wheel"] is True


@pytest.mark.parametrize("name", ["ci", "macos"])
def test_the_celcheck_wheel_job_runs_its_task_and_publishes_nothing(name: str) -> None:
    job, runner = {
        "ci": (JOBS["celcheck-wheel"], "ubuntu-latest"),
        "macos": (MACOS["jobs"]["celcheck-wheel"], "macos-latest"),
    }[name]

    assert job["runs-on"] == runner
    assert "strategy" not in job
    assert run_scripts(job) == ["task celcheck-wheel"]
    # Once the job runs, every step runs and a failure fails the job.
    assert [step for step in job["steps"] if "if" in step or "continue-on-error" in step] == []
    assert "continue-on-error" not in job
    # Nothing is uploaded, released or published from it, and the job needs no write permission.
    assert not [step for step in job["steps"] if "upload" in step.get("uses", "") or "publish" in str(step)]
    assert "permissions" not in job


@pytest.mark.parametrize("heavy", ["false", "true"])
@pytest.mark.parametrize("event", EVENTS)
def test_no_run_of_ci_starts_a_macos_runner(tmp_path: Path, event: str, heavy: str) -> None:
    # A dispatch of ci.yml is the release gate's evidence, and `check` is the required check: neither may wait on
    # or fail with macOS, on any event, with or without the heavy tier (the `ci:heavy` label included).
    if (event, heavy) != ("push", "false"):
        assert "macos" not in json.dumps(run_plan(tmp_path, event, heavy, changed=("docs/a.md",)))
    for name, job in JOBS.items():
        runners = json.dumps([job.get("runs-on"), job.get("strategy")])
        assert "macos" not in runners, name
        # A called local workflow would bring its own runners into this run.
        assert not job.get("uses", "").startswith("./"), name


def macos_jobs_started(event: str, changed: str) -> set[str]:
    """The jobs of macos.yml a run of `event` starts, with `changed` as `since-macos` reports it (empty when the
    job is skipped or read nothing)."""
    if event not in MACOS[True]:
        return set()
    context = {"needs.since-macos.outputs.changed": changed}
    return {
        name
        for name, job in MACOS["jobs"].items()
        if name != "since-macos"
        and Expression(expression_body(job["if"]), ModeledContext(context), {"cancelled()": False}).value()
    }


@pytest.mark.parametrize(
    ("event", "changed", "started"),
    [
        ("pull_request", "", set()),
        ("merge_group", "", set()),
        ("push", "", set()),
        ("schedule", "true", MACOS_JOBS),
        # A read that reports nothing runs macOS.
        ("schedule", "", MACOS_JOBS),
        ("schedule", "false", set()),
        # A dispatch of macos.yml by hand skips `since-macos`.
        ("workflow_dispatch", "", MACOS_JOBS),
    ],
)
def test_macos_runs_on_a_nightly_of_a_changed_main_and_a_dispatch_of_its_own_workflow_only(
    event: str, changed: str, started: set[str]
) -> None:
    assert macos_jobs_started(event, changed) == started


def test_a_failed_macos_job_turns_its_run_red() -> None:
    # The red run is the report: nothing else reads these jobs.
    assert set(MACOS["jobs"]) == MACOS_JOBS | {"since-macos"}
    for name in MACOS_JOBS:
        job = MACOS["jobs"][name]
        assert job["runs-on"] == "macos-latest", name
        assert job["needs"] == "since-macos", name
        assert "continue-on-error" not in job, name
        assert not [step for step in job["steps"] if "continue-on-error" in step], name


@pytest.mark.parametrize("workflow", [MACOS, ORACLES], ids=["macos", "print-oracles"])
def test_the_macos_change_check_runs_on_the_nightly_alone_and_skips_any_unchanged_main(
    workflow: dict[str, Any],
) -> None:
    job = workflow["jobs"]["since-macos"]
    runs = [event for event in EVENTS if raw_value(job["if"], {"github.event_name": event})]

    assert runs == ["schedule"]
    # The shared default reruns an unchanged head after some hours; 0 never does.
    assert job["with"] == {"max-age-hours": 0}


@pytest.mark.parametrize(
    ("changed", "platforms"),
    [
        # A dispatch skips the change check, and a failed read reports nothing: both run every platform.
        ("", ["linux-aarch64", "macos-arm64"]),
        ("true", ["linux-aarch64", "macos-arm64"]),
        ("false", ["linux-aarch64"]),
    ],
)
def test_the_print_oracles_leave_macos_out_of_a_nightly_of_an_unchanged_main(
    changed: str, platforms: list[str]
) -> None:
    job = ORACLES["jobs"]["oracles"]
    listed = (
        expression_body(job["strategy"]["matrix"]["platform"]).removeprefix("fromJSON(").removesuffix(")")
    )
    matrix = json.loads(
        str(raw_value("${{ " + listed + " }}", {"needs.since-macos.outputs.changed": changed}))
    )

    assert matrix == platforms
    assert [raw_value(job["runs-on"], {"matrix.platform": platform}) for platform in matrix] == [
        {"linux-aarch64": "ubuntu-24.04-arm", "macos-arm64": "macos-latest"}[platform]
        for platform in platforms
    ]
    assert job["needs"] == "since-macos"
    assert job["if"] == "${{ !cancelled() }}"


@pytest.mark.parametrize("heavy", ["false", ""])
def test_a_release_candidates_run_fails_without_the_heavy_tier(tmp_path: Path, heavy: str) -> None:
    # Only a workflow_call caller runs ci.yml on a push, and none does since #1458; the plan still refuses one
    # without the heavy tier.
    completed, output = run_plan_step(tmp_path, "push", heavy)

    assert completed.returncode == 1
    assert "must run the heavy tier" in completed.stdout
    assert output.read_text(encoding="utf-8") == ""


@pytest.mark.parametrize("heavy", ["", "False", "1"])
def test_only_the_plans_true_turns_the_heavy_tier_on(tmp_path: Path, heavy: str) -> None:
    outputs = run_plan(tmp_path, "workflow_dispatch", heavy)

    assert outputs["heavy"] == "false"
    assert json.loads(outputs["plan"])["provider-conformance"] is False


@pytest.mark.parametrize(
    ("heavy", "event", "mode_and_splits", "recipes"),
    [
        ("true", "pull_request", ("pr", "8"), ["test-shard -- 3 8", "test-fuzz"]),
        ("false", "pull_request", ("pr", "8"), ["test-shard-pr -- 3 8", "test-fuzz-replay"]),
        ("false", "pull_request", ("full", "8"), ["test-shard-no-cov -- 3 8", "test-fuzz-replay"]),
        ("false", "merge_group", ("full", "8"), ["test-shard-no-cov -- 3 8", "test-fuzz-matrix"]),
    ],
)
def test_coverage_and_every_fuzz_example_run_on_heavy_runs_only(
    tmp_path: Path, heavy: str, event: str, mode_and_splits: tuple[str, str], recipes: list[str]
) -> None:
    shard = next(s for s in JOBS["test-shard"]["steps"] if "test-shard" in s.get("run", ""))
    fuzz = next(s for s in JOBS["fuzz"]["steps"] if "test-fuzz" in s.get("run", ""))
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "task.log"
    task = bin_dir / "task"
    task.write_text('#!/bin/sh\necho "$*" >> "$TASK_LOG"\n', encoding="utf-8")
    task.chmod(0o755)
    mode, splits = mode_and_splits
    env = {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "TASK_LOG": str(log),
        "HEAVY": heavy,
        "MODE": mode,
        "EVENT": event,
        "GROUP": "3",
        "SPLITS": splits,
    }
    for step in (shard, fuzz):
        subprocess.run(["bash", "-euo", "pipefail", "-c", step["run"]], env=env, check=True)

    assert log.read_text(encoding="utf-8").splitlines() == recipes


@pytest.mark.parametrize(
    ("heavy", "event", "expected"),
    [
        ("true", "schedule", "heavy 0"),
        ("false", "merge_group", "ci -"),
        ("false", "pull_request", "ci -"),
    ],
)
def test_only_a_heavy_run_takes_the_heavy_fuzz_profile_with_a_pinned_seed(
    tmp_path: Path, heavy: str, event: str, expected: str
) -> None:
    fuzz = next(s for s in JOBS["fuzz"]["steps"] if "test-fuzz" in s.get("run", ""))
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "task.log"
    task = bin_dir / "task"
    task.write_text(
        '#!/bin/sh\necho "${HYPOTHESIS_PROFILE:-ci} ${BENCHHAND_FUZZ_SEED:--}" >> "$TASK_LOG"\n',
        encoding="utf-8",
    )
    task.chmod(0o755)
    env = {
        key: value
        for key, value in os.environ.items()
        if key not in {"HYPOTHESIS_PROFILE", "BENCHHAND_FUZZ_SEED"}
    } | {
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "TASK_LOG": str(log),
        "HEAVY": heavy,
        "EVENT": event,
    }

    subprocess.run(["bash", "-euo", "pipefail", "-c", fuzz["run"]], env=env, check=True)

    assert log.read_text(encoding="utf-8").splitlines() == [expected]


@pytest.mark.parametrize(
    ("event", "expected"),
    [
        # A pull request runs the default tests without the heavy ones, in the same six shards.
        ("pull_request", ("pr", "6")),
        ("merge_group", ("full", "6")),
        ("schedule", ("full", "6")),
    ],
)
def test_a_pull_request_leaves_out_the_heavy_tests_and_every_other_event_runs_them_all(
    tmp_path: Path, event: str, expected: tuple[str, str]
) -> None:
    outputs = run_plan(tmp_path, event, "false", ("docs/a.md",))

    assert (outputs["mode"], outputs["splits"]) == expected


def test_a_pull_request_with_the_heavy_label_runs_every_test(tmp_path: Path) -> None:
    outputs = run_plan(tmp_path, "pull_request", "true", ("docs/a.md",))

    assert outputs["splits"] == "6"


def test_the_shard_count_has_one_source_and_fits_the_jobs_an_org_runs_at_once(tmp_path: Path) -> None:
    outputs = run_plan(tmp_path, "merge_group")
    count = int(outputs["splits"])

    assert json.loads(outputs["matrix"]) == {"splits": [count], "group": list(range(1, count + 1))}
    assert count == SHARDS_PER_RUN


def run_scripts(job: dict[str, Any]) -> list[str]:
    return [step["run"] for step in job["steps"] if "run" in step]


STUB_PYTEST = """#!/usr/bin/env bash
# A `uv run pytest --collect-only` stand-in: four tests in all, two to each of two shards.
group=""
while [ $# -gt 0 ]; do [ "$1" = --group ] && group=$2; shift; done
case "$group" in
  "") printf 'a.py::t1\\na.py::t2\\na.py::t3\\na.py::t4\\n' ;;
  1) printf 'a.py::t1\\na.py::t2\\n' ;;
  2) printf 'a.py::t3\\n'; [ "$STUB" = drops ] || printf 'a.py::t4\\n' ;;
esac
[ "$STUB" != "fails-$group" ]
"""


@pytest.mark.parametrize(
    ("stub", "code", "message"),
    [
        ("complete", 0, "2 shards collect the 4 tests of the full run, each once"),
        # A shard that drops a test, and a collection that fails after printing every id, each fail the check.
        ("drops", 1, "2 shards collect 3 test ids"),
        ("fails-2", 1, "a collection failed"),
        ("fails-", 1, "a collection failed"),
    ],
)
def test_the_shards_check_fails_on_a_missing_test_or_any_failed_collection_though_they_run_side_by_side(
    tmp_path: Path, stub: str, code: int, message: str
) -> None:
    (script,) = taskfile_support.commands("test-shards-complete")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "uv").write_text(STUB_PYTEST, encoding="utf-8")
    (bin_dir / "uv").chmod(0o755)
    env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "STUB": stub, "TMPDIR": str(tmp_path)}

    done = subprocess.run(
        ["bash", "-c", script.replace("{{.CLI_ARGS}}", "2")],
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )

    assert done.returncode == code, done.stdout + done.stderr
    assert message in done.stdout + done.stderr


def test_the_shards_check_fails_on_a_test_only_the_shard_runs_deselect(tmp_path: Path) -> None:
    # The check must run each shard's own collection: splitting the full run's list again would hide such a test.
    (script,) = taskfile_support.commands("test-shards-complete")
    project = tmp_path / "project"
    (project / "tests").mkdir(parents=True)
    (project / "pyproject.toml").write_text('[tool.pytest.ini_options]\naddopts = "-q"\n', encoding="utf-8")
    (project / "tests" / "test_scratch.py").write_text(
        "".join(f"def test_{name}():\n    pass\n\n\n" for name in "abcd"), encoding="utf-8"
    )
    (project / "conftest.py").write_text(
        "def pytest_collection_modifyitems(config, items):\n"
        '    if config.getoption("--group") is not None:\n'
        '        items[:] = [item for item in items if item.name != "test_c"]\n',
        encoding="utf-8",
    )
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    # `uv run pytest ...` is the pytest of this interpreter.
    (bin_dir / "uv").write_text(
        f'#!/bin/sh\nshift 2\nexec "{sys.executable}" -m pytest "$@"\n', encoding="utf-8"
    )
    (bin_dir / "uv").chmod(0o755)
    env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "TMPDIR": str(tmp_path)}

    done = subprocess.run(
        ["bash", "-c", script.replace("{{.CLI_ARGS}}", "2")],
        cwd=project,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )

    assert done.returncode == 1, done.stdout + done.stderr
    assert "< tests/test_scratch.py::test_c" in done.stderr


def expression_body(value: str) -> str:
    """The expression inside `${{ ... }}`."""
    matched = re.fullmatch(r"\$\{\{ (.+) \}\}", value)
    assert matched is not None, value
    return matched[1]


class ModeledContext(dict[str, str]):
    """A context that fails on a name the test does not model, where the shared evaluator reads it as empty."""

    def get(self, name: str, default: object = None) -> str:
        assert name in self, f"the test does not model the context name {name!r}"
        return self[name]


def raw_value(expression: str, context: dict[str, str]) -> object:
    """The evaluator's own result for `${{ expression }}`, not its truthiness, over a context it must fully know."""
    return Expression(expression_body(expression), ModeledContext(context), {}).value()


def input_text(value: object) -> str:
    """What Actions hands an action input: a string stays as it is, a boolean becomes `true` or `false`."""
    return str(value).lower() if isinstance(value, bool) else str(value)


def saving_matrix_entries(
    action: dict[str, Any], savers: list[tuple[str, str]], ref: str, base_ref: str
) -> list[str]:
    """The matrix entries of the jobs passing `save-uv-cache` whose setup-uv step would save the cache on `ref`, with
    the action's `save-cache` and each job's input evaluated by the Actions expression evaluator."""
    (setup_uv,) = [
        step for step in action["runs"]["steps"] if step.get("uses", "").startswith("astral-sh/setup-uv@")
    ]
    saving = []
    for name, passed in savers:
        matrix = JOBS[name]["strategy"]["matrix"]
        assert set(matrix) == {"part"}, "an include or exclude would change the entries this expands"
        for part in matrix["part"]:
            given = input_text(raw_value(passed, {"matrix.part": part}))
            context = {"inputs.save-uv-cache": given, "github.ref": ref, "github.base_ref": base_ref}
            if raw_value(setup_uv["with"]["save-cache"], context):
                saving.append(f"{name} ({part})")
    return saving


def test_the_uv_cache_keys_on_the_root_lock_and_one_job_saves_it_on_main_only() -> None:
    action = yaml.safe_load(
        (ROOT / ".github" / "actions" / "setup-ci" / "action.yml").read_text(encoding="utf-8")
    )
    (setup_uv,) = [
        step for step in action["runs"]["steps"] if step.get("uses", "").startswith("astral-sh/setup-uv@")
    ]
    savers = [
        (name, step["with"]["save-uv-cache"])
        for name, job in JOBS.items()
        for step in job.get("steps", [])
        if step.get("uses") == "./.github/actions/setup-ci" and "save-uv-cache" in step.get("with", {})
    ]

    # A glob that hashes every pyproject.toml changes the key with most merges, so `main`'s entry never matched.
    assert setup_uv["with"]["cache-dependency-glob"] == "uv.lock"
    assert action["inputs"]["save-uv-cache"]["default"] == "false"
    # The saver syncs every workspace package and runs on the nightly run, which tests `main`.
    assert "uv sync --all-packages --locked" in run_scripts(JOBS["lint"])
    assert saving_matrix_entries(action, savers, "refs/heads/main", "") == ["lint (contracts)"]
    # A pull request into `main` has a base ref of `main`, which the action must not mistake for a push to it.
    assert saving_matrix_entries(action, savers, "refs/pull/1/merge", "main") == []
    assert saving_matrix_entries(action, savers, "refs/heads/gh-readonly-queue/main/pr-1", "") == []


def test_the_shard_matrix_and_every_shard_count_are_the_plans() -> None:
    # The planner test above checks what the plan emits; this checks what the jobs consume of it. A matrix that is not
    # the plan's runs fewer shards than `lint` and `check` expect, and the gate cannot tell which entries ran.
    plan = "${{ steps.plan.outputs.%s }}"
    assert JOBS["changes"]["outputs"]["matrix"] == plan % "matrix"
    assert JOBS["changes"]["outputs"]["splits"] == plan % "splits"
    assert JOBS["test-shard"]["strategy"]["matrix"] == "${{ fromJSON(needs.changes.outputs.matrix) }}"
    assert {"changes", "test-shard"} <= set(JOBS["check"]["needs"])
    # The jobs that count the shards read the count from the plan, and pass it on as a variable, not a literal.
    for job, marker in (
        ("lint", "test-shards-complete"),
        ("check", "coverage combine"),
        ("test-retry-plan", "SPLITS"),
    ):
        (step,) = [s for s in JOBS[job]["steps"] if marker in s.get("run", "") and "env" in s]
        assert step["env"]["SPLITS"] == "${{ needs.changes.outputs.splits }}", job
        assert '"$SPLITS"' in step["run"], job


def test_the_gate_judges_every_job() -> None:
    # `since` only feeds `changes`. A job missing from `check`'s needs would never fail the required check.
    assert set(JOBS) - {"since", "check"} <= set(JOBS["check"]["needs"])
    # Each gated job but the shards (the plan's `tests`, judged with their retry) is a job of the same name.
    assert set(GATED) - {"tests"} <= set(JOBS)


def lint_step(marker: str) -> dict[str, Any]:
    (step,) = [step for step in JOBS["lint"]["steps"] if marker in step.get("run", "")]
    return step


def test_every_step_outcome_a_lint_step_reads_is_of_an_earlier_step() -> None:
    # An outcome of a step that isn't there is empty, which would skip the check and leave the job green.
    steps = JOBS["lint"]["steps"]
    ids = [step.get("id") for step in steps]
    reads = [
        (index, needed)
        for index, step in enumerate(steps)
        for needed in re.findall(r"steps\.([\w-]+)\.outcome", step.get("if", ""))
    ]

    assert reads
    for index, needed in reads:
        assert needed in ids[:index], (steps[index]["name"], needed)


def queue_checkout(tmp_path: Path) -> tuple[Path, str, str]:
    """A merge group's checkout: `main` at its fork point, then the queue entry ahead, then this entry. `main` has
    moved on since. Returns the checkout, the fork point and the entry ahead (`merge_group.base_sha`)."""
    origin = tmp_path / "origin"
    origin.mkdir()
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-C", str(origin)]

    def commit(name: str) -> str:
        (origin / name).write_text(name, encoding="utf-8")
        subprocess.run([*git, "add", "-A"], check=True)
        subprocess.run([*git, "commit", "-q", "-m", name], check=True)
        return subprocess.run(
            [*git, "rev-parse", "HEAD"], capture_output=True, text=True, check=True
        ).stdout.strip()

    subprocess.run([*git, "init", "-q", "-b", "main"], check=True)
    fork = commit("base")
    subprocess.run([*git, "checkout", "-q", "-b", "queue"], check=True)
    ahead = commit("ahead")
    commit("entry")
    subprocess.run([*git, "checkout", "-q", "main"], check=True)
    commit("landed-since")
    checkout = tmp_path / "checkout"
    subprocess.run(["git", "clone", "-q", "--branch", "queue", str(origin), str(checkout)], check=True)
    return checkout, fork, ahead


def run_secrets_step(
    tmp_path: Path, checkout: Path, **values: str
) -> tuple[subprocess.CompletedProcess[str], list[list[str]]]:
    """Run `lint`'s secret scan step in `checkout` with a stub `task`, and return the argv of each call it made."""
    step = lint_step("task secrets-range")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "task.log"
    log.write_text("", encoding="utf-8")
    task = bin_dir / "task"
    task.write_text(
        f"#!{sys.executable}\nimport json, sys\nopen({str(log)!r}, 'a').write(json.dumps(sys.argv[1:]) + '\\n')\n",
        encoding="utf-8",
    )
    task.chmod(0o755)
    env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", **values}
    completed = subprocess.run(
        ["bash", "-e", "-c", step["run"]], cwd=checkout, env=env, capture_output=True, text=True, check=False
    )
    return completed, [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]


def test_a_merge_group_scans_for_secrets_from_the_merge_base_not_from_the_entry_ahead(tmp_path: Path) -> None:
    checkout, fork, ahead = queue_checkout(tmp_path)

    completed, calls = run_secrets_step(
        tmp_path, checkout, EVENT="merge_group", BASE_SHA="", MERGE_GROUP_BASE_REF="refs/heads/main"
    )

    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert calls == [["secrets-range", "--", fork]]
    assert fork != ahead


def test_a_dispatch_run_scans_the_dispatched_commits_whole_ancestry_for_secrets(tmp_path: Path) -> None:
    completed, calls = run_secrets_step(
        tmp_path, tmp_path, EVENT="workflow_dispatch", BASE_SHA="", MERGE_GROUP_BASE_REF=""
    )

    assert completed.returncode == 0, completed.stdout + completed.stderr
    # HEAD only: a candidate's evidence must not depend on what other branches hold.
    assert calls == [["secrets-history", "--", "HEAD"]]


@pytest.mark.parametrize("base_ref", ["refs/heads/gone", ""])
def test_a_merge_group_whose_merge_base_cannot_be_resolved_fails(tmp_path: Path, base_ref: str) -> None:
    checkout, _, _ = queue_checkout(tmp_path)

    completed, calls = run_secrets_step(
        tmp_path, checkout, EVENT="merge_group", BASE_SHA="", MERGE_GROUP_BASE_REF=base_ref
    )

    assert completed.returncode != 0
    assert calls == []


def test_a_pull_request_scans_for_secrets_from_its_base(tmp_path: Path) -> None:
    checkout, _, ahead = queue_checkout(tmp_path)

    completed, calls = run_secrets_step(
        tmp_path, checkout, EVENT="pull_request", BASE_SHA=ahead, MERGE_GROUP_BASE_REF=""
    )

    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert calls == [["secrets-range", "--", ahead]]


# Built at run time, so the repository's own secret scan finds nothing in this file.
PLANTED_SECRET = "ghp_" + hashlib.sha256(b"planted").hexdigest()[:36]
# The test shards install no gitleaks, so the stand-in always runs: the same `git log`, with one fixed pattern. The real
# gitleaks case skips there and runs in `lint`'s hooks part (`-m gitleaks`), which sets REQUIRE_GITLEAKS so that a
# missing tool fails the case instead of skipping it.
REQUIRE_GITLEAKS = "BENCHHAND_REQUIRE_GITLEAKS"
MAY_SKIP = not os.environ.get(REQUIRE_GITLEAKS)
STAND_IN_GITLEAKS = """#!/bin/sh
printf '%s\\n' "$@" > "$GITLEAKS_ARGV"
for arg; do case $arg in --log-opts=*) opts=${arg#--log-opts=} ;; esac; done
if git log -p -U0 ${opts:---all} | grep -qE '^\\+.*ghp_[0-9a-f]{36}'; then echo 'leaks found: 1' >&2; exit 1; fi
"""
SCANNERS = [
    "stand-in",
    pytest.param(
        "gitleaks",
        marks=[
            pytest.mark.gitleaks,
            pytest.mark.skipif(MAY_SKIP and shutil.which("gitleaks") is None, reason="needs gitleaks"),
        ],
    ),
]
needs_task = pytest.mark.skipif(MAY_SKIP and shutil.which("task") is None, reason="needs task")


def merged_checkout(tmp_path: Path, branches: dict[str, str], resolution: str | None = None) -> Path:
    """A repository whose HEAD merges `branches` (name to the line it writes) into `main`. With a `resolution`, the one
    branch conflicts with `main` and the merge commits that line, which neither parent has."""
    checkout = tmp_path / "merged"
    checkout.mkdir()
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-C", str(checkout)]

    def commit(name: str, line: str) -> None:
        (checkout / name).write_text(f"{line}\n", encoding="utf-8")
        subprocess.run([*git, "add", name], check=True)
        subprocess.run([*git, "commit", "-q", "-m", line], check=True)

    subprocess.run([*git, "init", "-q", "-b", "main"], check=True)
    commit("shared", "base")
    for branch, line in branches.items():
        subprocess.run([*git, "checkout", "-q", "-b", branch, "main"], check=True)
        commit("shared" if resolution else branch, line)
    subprocess.run([*git, "checkout", "-q", "main"], check=True)
    commit("shared" if resolution else "main-only", "main")
    merge = subprocess.run([*git, "merge", "-q", "--no-edit", *branches], capture_output=True, check=False)
    if resolution:
        assert merge.returncode != 0, "the merge was expected to conflict"
        commit("shared", resolution)
    parents = subprocess.run(
        [*git, "rev-list", "--parents", "-1", "HEAD"], capture_output=True, text=True, check=True
    )
    assert len(parents.stdout.split()) == len(branches) + 2
    return checkout


def run_dispatch_scan(
    tmp_path: Path, checkout: Path, scanner: str, task_env: TaskEnv
) -> subprocess.CompletedProcess[str]:
    """Run `lint`'s secret scan step for a dispatch in `checkout`, with the real `task` and the Taskfile's own secret
    scan tasks. Only those, so that Task fetches no remote include (bhn-9pdp4)."""
    tasks = {
        name: body
        for name, body in taskfile_support.taskfile()["tasks"].items()
        if name == "_need" or name.startswith(("secrets-", "_secrets-"))
    }
    (checkout / "Taskfile.yml").write_text(yaml.safe_dump({"version": "3", "tasks": tasks}), encoding="utf-8")
    env = task_env() | {"EVENT": "workflow_dispatch", "GITLEAKS_ARGV": str(tmp_path / "gitleaks-argv")}
    if scanner == "stand-in":
        stand_in = tmp_path / "bin" / "gitleaks"
        stand_in.parent.mkdir()
        stand_in.write_text(STAND_IN_GITLEAKS, encoding="utf-8")
        stand_in.chmod(0o755)
        env["PATH"] = f"{stand_in.parent}:{env['PATH']}"
    return subprocess.run(
        ["bash", "-e", "-c", lint_step("task secrets-range")["run"]],
        cwd=checkout,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )


@needs_task
@pytest.mark.parametrize("scanner", SCANNERS)
def test_a_dispatch_run_fails_on_a_secret_only_a_merge_resolution_adds(
    tmp_path: Path, task_env: TaskEnv, scanner: str
) -> None:
    checkout = merged_checkout(tmp_path, {"side": "side"}, resolution=PLANTED_SECRET)

    completed = run_dispatch_scan(tmp_path, checkout, scanner, task_env)

    assert completed.returncode != 0, completed.stdout + completed.stderr
    assert "leaks found: 1" in completed.stdout + completed.stderr


@needs_task
def test_a_dispatch_run_passes_a_merge_resolution_without_a_secret(tmp_path: Path, task_env: TaskEnv) -> None:
    checkout = merged_checkout(tmp_path, {"side": "side"}, resolution="resolved")

    completed = run_dispatch_scan(tmp_path, checkout, "stand-in", task_env)

    assert completed.returncode == 0, completed.stdout + completed.stderr
    argv = (tmp_path / "gitleaks-argv").read_text(encoding="utf-8").splitlines()
    assert "--log-opts=--diff-merges=remerge HEAD" in argv


@needs_task
def test_a_dispatch_run_refuses_an_octopus_merge_in_the_ancestry(tmp_path: Path, task_env: TaskEnv) -> None:
    checkout = merged_checkout(tmp_path, {"one": "one", "two": "two"})

    completed = run_dispatch_scan(tmp_path, checkout, "stand-in", task_env)

    assert completed.returncode != 0, completed.stdout + completed.stderr
    assert "octopus merge" in completed.stderr
    assert not (tmp_path / "gitleaks-argv").exists()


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


@pytest.mark.parametrize("name", ["benchhand", "benchhand-next"])
@pytest.mark.parametrize("tree", ["packages", "tools"])
def test_combining_shards_from_hosted_and_pool_checkouts_reports_each_file_once(
    name: str, tree: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A pool runner's checkout has another root than a hosted one; a shard may still have run on the pool.
    # The checkout folder carries the repository name, so both the current and the pre-swap name must map.
    roots = [
        f"/home/runner/work/{name}/{name}",
        f"/actions-runner/_work/{name}/{name}",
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
