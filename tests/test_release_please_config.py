# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""release-please's candidate mode, checked against the release tooling it feeds (ADR-0027).

release-please cuts the candidate tag from release-please-config.json and .release-please-manifest.json, and
release-candidate.yml then builds whatever that tag names. These tests hold the two files to the tag shape
tools/release/release_gate/tags.py parses, the version tools/release/release-gate.toml expects, the 0.0.0
pyproject versions the stamp relies on, and the changelog sections the owner chose. The PR-title check is here too:
release-please reads only Conventional Commit subjects.
"""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path

import pytest
import yaml
from release_gate.tags import RC_TAG, parse_tag

ROOT = Path(__file__).resolve().parents[1]
CONFIG = json.loads((ROOT / "release-please-config.json").read_text(encoding="utf-8"))
MANIFEST = json.loads((ROOT / ".release-please-manifest.json").read_text(encoding="utf-8"))
ROOT_PACKAGE = CONFIG["packages"]["."]
GATE = tomllib.loads((ROOT / "tools" / "release" / "release-gate.toml").read_text(encoding="utf-8"))


def _setting(key: str, default: object = None) -> object:
    """A root-package setting, falling back to the top level as release-please does."""
    return ROOT_PACKAGE.get(key, CONFIG.get(key, default))


def _tag(version: str) -> str:
    """The tag release-please cuts for ``version`` (TagName.toString in release-please 17)."""
    v = "v" if _setting("include-v-in-tag", True) else ""
    component = ROOT_PACKAGE.get("component")
    if component and _setting("include-component-in-tag", True):
        return f"{component}{_setting('tag-separator', '-')}{v}{version}"
    return f"{v}{version}"


def test_one_root_package_releases_everything() -> None:
    assert list(CONFIG["packages"]) == ["."]
    assert list(MANIFEST) == ["."]
    assert ROOT_PACKAGE["release-type"] == "simple"


def test_the_root_package_cuts_rc_prereleases() -> None:
    assert ROOT_PACKAGE["versioning"] == "prerelease"
    assert ROOT_PACKAGE["prerelease"] is True
    assert ROOT_PACKAGE["prerelease-type"] == "rc"
    # Without it a breaking change on 0.x asks the prerelease strategy for 1.0.0-rc.1, not the next rc.
    assert CONFIG["bump-minor-pre-major"] is True


def test_the_candidate_tag_is_the_shape_release_gate_parses() -> None:
    tag = _tag("0.3.0-rc.2")
    assert tag == "rc/v0.3.0-rc.2"
    assert RC_TAG.fullmatch(tag)
    parsed = parse_tag(tag)
    assert (parsed.kind, parsed.base, parsed.candidate) == ("rc", "0.3.0", 2)
    assert parsed.python_version == "0.3.0rc2"


def test_the_manifest_holds_a_candidate_of_the_version_the_gate_expects() -> None:
    # The prerelease strategy bumps X.Y.Z-rc.N to X.Y.Z-rc.N+1, so the manifest's base is the next tag's base, and
    # release_gate fails a tag of any version other than [release] version.
    version = MANIFEST["."]
    assert re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+-rc\.[1-9][0-9]*", version)
    parsed = parse_tag(_tag(version))
    assert parsed.base == GATE["release"]["version"]
    assert parsed.candidate in {candidate["n"] for candidate in GATE["candidate"]}


def test_release_please_bumps_no_version_file() -> None:
    # The tag is the only version source: the pyproject.toml files keep 0.0.0 and the release workflow stamps them.
    assert "extra-files" not in CONFIG
    assert "extra-files" not in ROOT_PACKAGE
    assert not (ROOT / "version.txt").exists()
    for pyproject in [ROOT / "pyproject.toml", *sorted(ROOT.glob("packages/*/pyproject.toml"))]:
        project = tomllib.loads(pyproject.read_text(encoding="utf-8"))["project"]
        assert project["version"] == "0.0.0", pyproject


def test_no_release_as_pins_a_version() -> None:
    # A left-over release-as would cut the same version again after it ships; use a Release-As footer instead.
    assert "release-as" not in CONFIG
    assert "release-as" not in ROOT_PACKAGE


def test_the_changelog_shows_code_changes_and_hides_the_rest() -> None:
    sections = {section["type"]: section.get("hidden", False) for section in CONFIG["changelog-sections"]}
    hidden = {kind for kind, is_hidden in sections.items() if is_hidden}
    assert {kind for kind, is_hidden in sections.items() if not is_hidden} == {
        "feat",
        "fix",
        "perf",
        "refactor",
    }
    assert hidden == {"docs", "chore", "test", "ci", "build", "style"}


# --- the PR title becomes the squash commit's subject, which release-please reads ---


PR_TITLE = yaml.safe_load((ROOT / ".github" / "workflows" / "pr-title.yml").read_text(encoding="utf-8"))
# The shared sjors-agentic/ci-workflows pr-title.yml parses the title (its self-test covers the parser); this repository
# owns the types and the scope pattern it passes.
TITLE_CHECK = PR_TITLE["jobs"]["pr-title"]["with"]


def test_the_title_check_allows_the_conventional_types_and_the_spec_and_design_types() -> None:
    assert set(TITLE_CHECK["types"].split()) == {
        "feat",
        "fix",
        "perf",
        "refactor",
        "docs",
        "chore",
        "test",
        "ci",
        "build",
        "style",
        "revert",
        "spec",
        "design",
    }
    # edited: a retitled PR is checked again. synchronize: every new head gets a verdict of its own.
    assert {"opened", "edited", "reopened", "synchronize"} <= set(PR_TITLE[True]["pull_request"]["types"])


@pytest.mark.parametrize("scope", ["contracts", "011", "spec-017", "contracts_gen", "adr-0020,plan"])
def test_a_scope_without_whitespace_or_parentheses_passes(scope: str) -> None:
    assert re.fullmatch(TITLE_CHECK["scope-pattern"], scope)


@pytest.mark.parametrize("scope", ["a b", "a(b)", "a\tb"])
def test_a_scope_with_whitespace_or_parentheses_fails(scope: str) -> None:
    assert not re.fullmatch(TITLE_CHECK["scope-pattern"], scope)
