# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Which git hook stage runs which hook (.pre-commit-config.yaml), as prek resolves it, and the hygiene wiring of the
ci-workflows v3.7.0 sweep: a push must not rewrite files, and the push hook must scan every package's `src`."""

from __future__ import annotations

import json
import shlex
import shutil
import subprocess

import pytest
import taskfile_support
import yaml

ROOT = taskfile_support.ROOT
PREK = shutil.which("prek")

pytestmark = pytest.mark.skipif(PREK is None, reason="needs prek")

# What a push runs (the checks, none of them a fixer), as prek resolves the stages of each hook.
PRE_PUSH = {
    "check-added-large-files",
    "pyright",
    "dead-code",
    "complexity",
    "import-lint",
    "tests",
    "contracts-drift",
    "hygiene-deps",
}


def _hooks_at(stage: str) -> set[str]:
    assert PREK is not None
    done = subprocess.run(
        [PREK, "list", "--hook-stage", stage, "--output-format", "json"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    return {hook["id"] for hook in json.loads(done.stdout)}


def test_a_push_runs_the_pre_push_checks_and_no_fixer() -> None:
    """A fixer at pre-push rewrote files in the middle of a push (the built-ins declare every stage themselves, so
    `default_stages` alone didn't stop them)."""
    assert _hooks_at("pre-push") == PRE_PUSH


def test_the_fixers_and_the_complexity_hook_run_at_pre_commit() -> None:
    at_commit = _hooks_at("pre-commit")
    assert {"trailing-whitespace", "end-of-file-fixer", "typos", "hygiene-staged"} <= at_commit
    assert not at_commit & {"hygiene-deps", "pyright", "tests"}


def _local_hook(hook_id: str) -> dict[str, object]:
    config = yaml.safe_load((ROOT / ".pre-commit-config.yaml").read_text(encoding="utf-8"))
    found = [hook for repo in config["repos"] for hook in repo["hooks"] if hook["id"] == hook_id]
    assert len(found) == 1, hook_id
    return found[0]


def test_the_push_hook_scans_the_src_of_every_package_with_a_pyproject() -> None:
    """The shared vulture reads `src` beside each pyproject.toml, but a local run takes the roots given."""
    words = shlex.split(str(_local_hook("hygiene-deps")["entry"]))
    roots = set(words[words.index("--vulture-paths") + 1].split())
    packages = {
        str(path.parent.relative_to(ROOT) / "src")
        for pattern in ("packages/*/pyproject.toml", "providers/*/pyproject.toml")
        for path in ROOT.glob(pattern)
        if (path.parent / "src").is_dir()
    }
    assert roots == packages
    assert "HYGIENE_CHECKS=shear vulture" in words
    assert "--vulture-whitelist" in words


def test_the_taskfile_only_warns_and_leaves_the_checks_to_the_hook() -> None:
    """Under Task 3.55 a root HYGIENE_CHECKS overrides the one the pre-push hook passes; `none` makes a local run
    report and exit 0, as CI's warn-only checks do."""
    variables = taskfile_support.taskfile()["vars"]
    assert variables["HYGIENE_ENFORCE"] == "none"
    assert "HYGIENE_CHECKS" not in variables
    include = taskfile_support.taskfile()["includes"]["hygiene"]
    assert include["taskfile"].endswith("/taskfiles/hygiene.yml?ref=v3.7.0")
    assert include["flatten"] is True
