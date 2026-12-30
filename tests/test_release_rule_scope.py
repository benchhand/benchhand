# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The release rules of rules/ scan every workflow file GitHub runs, `.yml` and `.yaml` alike.

`ast-grep test` (rule-tests/) checks what a rule matches in a snippet; which files a rule scans is its `files:` scope
and its `ignores:` exemption. Those are read from the rule files here, so the check runs in CI without ast-grep.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

RULES = Path(__file__).resolve().parents[1] / "rules"
WORKFLOWS = ".github/workflows/"
EVERYWHERE = (
    "release-no-release-write",
    "release-only-release-yml-uploads-to-pypi",
    "release-only-release-yml-publishes",
)
RELEASE_YML_ONLY = ("release-only-release-yml-uploads-to-pypi", "release-only-release-yml-publishes")


def rule(name: str) -> dict[str, Any]:
    return yaml.safe_load((RULES / f"{name}.yml").read_text(encoding="utf-8"))


@pytest.mark.parametrize("name", EVERYWHERE)
def test_every_release_rule_scans_workflows_of_either_extension(name: str) -> None:
    assert set(rule(name)["files"]) == {f"{WORKFLOWS}*.yml", f"{WORKFLOWS}*.yaml"}


@pytest.mark.parametrize("name", RELEASE_YML_ONLY)
def test_release_yml_alone_is_exempt(name: str) -> None:
    assert rule(name)["ignores"] == [f"{WORKFLOWS}release.yml"]


def test_the_checkout_rule_scans_each_of_its_three_workflows_under_either_extension() -> None:
    stems = ("ci", "release", "release-gate")
    expected = {f"{WORKFLOWS}{stem}.{ext}" for stem in stems for ext in ("yml", "yaml")}
    assert set(rule("release-checkout-takes-the-events-commit")["files"]) == expected


@pytest.mark.parametrize("name", ("release-no-release-write", "release-checkout-takes-the-events-commit"))
def test_the_rules_that_bind_release_yml_too_have_no_exemption(name: str) -> None:
    assert "ignores" not in rule(name)
