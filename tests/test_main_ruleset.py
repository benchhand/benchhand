# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The merge queue on `main` (bead bhn-3y5cq): the ruleset file, the CI trigger it needs and the doc that describes it."""

from __future__ import annotations

import json
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def rule(kind: str) -> dict:
    ruleset = json.loads((ROOT / ".github" / "rulesets" / "main.json").read_text(encoding="utf-8"))
    (found,) = [r for r in ruleset["rules"] if r["type"] == kind]
    return found["parameters"]


def test_the_ruleset_targets_only_main_and_is_enforced() -> None:
    ruleset = json.loads((ROOT / ".github" / "rulesets" / "main.json").read_text(encoding="utf-8"))

    assert ruleset["target"] == "branch"
    assert ruleset["enforcement"] == "active"
    assert ruleset["conditions"]["ref_name"] == {"include": ["~DEFAULT_BRANCH"], "exclude": []}
    assert ruleset["bypass_actors"] == []


def test_the_merge_queue_squashes_and_batches_up_to_four_and_needs_only_the_head_entry_green() -> None:
    queue = rule("merge_queue")

    assert queue == {
        "merge_method": "SQUASH",
        "grouping_strategy": "HEADGREEN",
        "max_entries_to_build": 2,
        "max_entries_to_merge": 4,
        "min_entries_to_merge": 1,
        "min_entries_to_merge_wait_minutes": 2,
        "check_response_timeout_minutes": 120,
    }


def test_main_takes_squashed_pull_requests_only_and_keeps_its_history() -> None:
    ruleset = json.loads((ROOT / ".github" / "rulesets" / "main.json").read_text(encoding="utf-8"))
    pull_request = rule("pull_request")

    assert sorted(r["type"] for r in ruleset["rules"]) == [
        "deletion",
        "merge_queue",
        "non_fast_forward",
        "pull_request",
        "required_linear_history",
        "required_status_checks",
    ]
    assert pull_request["required_approving_review_count"] == 0
    assert pull_request["allowed_merge_methods"] == ["squash"]


def test_the_required_checks_are_the_ci_gate_the_cla_and_the_title() -> None:
    checks = rule("required_status_checks")["required_status_checks"]

    assert checks == [
        {"context": "check", "integration_id": 15368},
        {"context": "license/cla"},
        {"context": "pr-title / check", "integration_id": 15368},
    ]


def test_ci_runs_on_a_merge_queue_entry() -> None:
    ci = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))
    triggers = ci[True]  # PyYAML reads the `on:` key as True

    # A path filter would skip a run that the required `check` waits for.
    assert triggers["merge_group"] is None
    assert set(triggers["pull_request"]) == {"types"}
    # Every new head gets a `check`, and ready_for_review runs CI again: the shared gate fails on a draft. `labeled`
    # starts a run when a pull request gets the `ci:heavy` label, which turns the heavy tier on.
    assert set(triggers["pull_request"]["types"]) == {
        "opened",
        "synchronize",
        "reopened",
        "ready_for_review",
        "labeled",
    }
    assert "check" in ci["jobs"]


def test_the_tooling_doc_describes_the_queue() -> None:
    text = (ROOT / "docs" / "tooling.md").read_text(encoding="utf-8")

    assert "## Merge queue" in text
    assert ".github/rulesets/main.json" in text
    assert "`merge_group`" in text
