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
    assert ruleset["conditions"]["ref_name"] == {"include": ["refs/heads/main"], "exclude": []}
    assert ruleset["bypass_actors"] == []


def test_the_merge_queue_squashes_and_builds_three_at_a_time() -> None:
    queue = rule("merge_queue")

    assert queue["merge_method"] == "SQUASH"
    assert queue["max_entries_to_build"] == 3


def test_the_only_required_check_is_the_ci_gate() -> None:
    checks = rule("required_status_checks")["required_status_checks"]

    assert checks == [{"context": "check"}]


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
