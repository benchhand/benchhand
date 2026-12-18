# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The runner routing of ci.yml (bead bhn-h378s): one selector per job class, a fallback that never fails the run."""

from __future__ import annotations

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
    "tests": ("select-runner-tests", HEAVY, "${{ github.event_name == 'pull_request' && 6 || 8 }}"),
    "lint": ("select-runner-lint", LIGHT, 1),
}


def select_step(selector: str) -> dict[str, Any]:
    (step,) = JOBS[selector]["steps"]
    return step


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
    assert JOBS[selector]["outputs"] == {"runs-on": f"${{{{ steps.{step['id']}.outputs.runs-on }}}}"}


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
