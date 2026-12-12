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
import os
import re
import subprocess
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
[TITLE_STEP] = PR_TITLE["jobs"]["conventional-commit"]["steps"]


def check_title(title: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", "-c", TITLE_STEP["run"]],
        env={**os.environ, "TITLE": title},
        capture_output=True,
        text=True,
        check=False,
    )


def test_the_title_reaches_the_check_through_env_only() -> None:
    assert TITLE_STEP["env"] == {"TITLE": "${{ github.event.pull_request.title }}"}
    assert "${{" not in TITLE_STEP["run"]
    assert "edited" in PR_TITLE[True]["pull_request"]["types"]


@pytest.mark.parametrize(
    "title",
    [
        "feat(contracts): decision approval records a manifest version",
        "fix: a crash on an empty record",
        "refactor(storage)!: drop the folder fences",
        "chore: release 0.3.0-rc.2",
        "revert: feat(config): providers.select",
        "spec(011): the provider CLI",
        "design: the record layout",
    ],
)
def test_a_conventional_commit_title_passes(title: str) -> None:
    done = check_title(title)
    assert done.returncode == 0, done.stdout


@pytest.mark.parametrize(
    "title",
    [
        "[hold: after #164] feat(contracts): decision approval records a manifest version",
        "Feat: capitalised type",
        "feature: an unknown type",
        "feat:no space after the colon",
        "feat(): an empty scope",
        "feat(a b): a scope with a space",
        "feat: ",
        "a plain sentence",
    ],
)
def test_any_other_title_fails_and_names_the_form(title: str) -> None:
    done = check_title(title)
    assert done.returncode == 1
    assert "type(scope)!: subject" in done.stdout
