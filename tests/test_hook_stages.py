# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Which git hook stage runs which hook (.pre-commit-config.yaml), as prek resolves it: a push must not rewrite
files, and the push hook must report a finding in any package (it ran one vulture over all of them, and a name one
package used hid an unused argument in another)."""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
from pathlib import Path

import taskfile_support
import yaml
from task_support import TaskEnv

ROOT = taskfile_support.ROOT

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


def _tool(name: str) -> str:
    """A tool the tests need, failing (not skipping) when it is missing: CI installs prek (ci.yml `test-shard`), Task
    and uv, and a skipped module would let the hooks drift unseen."""
    found = shutil.which(name)
    assert found is not None, (
        f"{name} is not on PATH: run `mise install` (CI installs it for the test shards)"
    )
    return found


def _hooks_at(stage: str) -> set[str]:
    done = subprocess.run(
        [_tool("prek"), "list", "--hook-stage", stage, "--output-format", "json"],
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


def _push_hook_argv() -> list[str]:
    """The command the pre-push dead-code hook runs, as the hook file gives it."""
    config = yaml.safe_load((ROOT / ".pre-commit-config.yaml").read_text(encoding="utf-8"))
    (hook,) = (h for repo in config["repos"] for h in repo["hooks"] if h["id"] == "hygiene-deps")
    return shlex.split(hook["entry"])


def _commit(repo: Path, message: str) -> None:
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True, capture_output=True)
    subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", message],
        check=True,
        capture_output=True,
    )


def test_the_push_hook_reports_an_unused_argument_that_another_package_names(
    tmp_path: Path, task_env: TaskEnv
) -> None:
    """Two packages of this repository's layout: `packages/benchhand-sdk` reads an attribute `shared`, and a change in
    `providers/solver-calculix` adds an argument `shared` nothing uses. One vulture run over both would count the
    attribute as a use and report nothing; CI's run, one per package, reports it, and so must the hook."""
    task = _tool("task")
    _tool("uvx")  # the shared vulture check runs through it
    sdk, solver = "packages/benchhand-sdk", "providers/solver-calculix"
    repo = tmp_path / "repo"
    (repo / ".ciwf").mkdir(parents=True)
    for name in ("Taskfile.yml", ".taskrc.yml"):
        shutil.copy(ROOT / name, repo / name)
    shutil.copy(ROOT / ".ciwf" / "vulture-whitelist.py", repo / ".ciwf")
    if (ROOT / ".task").is_dir():  # the remote include, so a warm cache needs no network
        shutil.copytree(ROOT / ".task", repo / ".task")
    for name in ("pyproject.toml", f"{sdk}/pyproject.toml", f"{solver}/pyproject.toml"):
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text('[project]\nname = "p"\nversion = "0"\n', encoding="utf-8")
    uses, solves = repo / sdk / "src" / "sdk" / "m.py", repo / solver / "src" / "solver" / "m.py"
    for path, text in (
        (uses, "def use(obj):\n    return obj.shared\n"),
        (solves, "def solve():\n    return 1\n"),
    ):
        path.parent.mkdir(parents=True)
        path.write_text(text, encoding="utf-8")
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True, capture_output=True)
    _commit(repo, "base")
    subprocess.run(["git", "-C", str(repo), "update-ref", "refs/remotes/origin/main", "HEAD"], check=True)
    solves.write_text("def solve(shared):\n    return 1\n", encoding="utf-8")
    _commit(repo, "change")

    argv = _push_hook_argv()
    assert argv[0] == "task"
    report = tmp_path / "report.json"
    done = subprocess.run(
        [task, *argv[1:], "--report", str(report)],
        cwd=repo,
        env=task_env(),
        capture_output=True,
        text=True,
        check=False,
        timeout=600,
    )
    assert done.returncode == 0, done.stderr
    findings = json.loads(report.read_text(encoding="utf-8"))["findings"]["vulture"]
    assert [(f["file"], f["line"]) for f in findings] == [(f"{solver}/src/solver/m.py", 1)]


def _hook(hook_id: str) -> dict[str, object]:
    config = yaml.safe_load((ROOT / ".pre-commit-config.yaml").read_text(encoding="utf-8"))
    (hook,) = (h for repo in config["repos"] for h in repo["hooks"] if h["id"] == hook_id)
    return hook


def test_the_prose_hook_runs_slopvac_on_the_staged_markdown_only(tmp_path: Path, task_env: TaskEnv) -> None:
    """Bead bhn-7mv3k: the prose gate ran only in CI. The pre-commit hook `prose` runs the task CI's gate calls, over
    the Markdown the commit adds or changes, the generated CHANGELOG.md left out as CI leaves it out; a Markdown file
    changed but not staged, and one the commit doesn't touch, aren't read. A stand-in `uvx` records its arguments."""
    task = _tool("task")
    assert "prose" in _hooks_at("pre-commit")
    argv = shlex.split(str(_hook("prose")["entry"]))
    assert argv[0] == "task"
    workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    # CI's gate runs the same task against the pull request's base.
    assert "task prose -- FETCH_HEAD" in workflow
    repo = tmp_path / "repo"
    repo.mkdir()
    for name in ("Taskfile.yml", ".taskrc.yml"):
        shutil.copy(ROOT / name, repo / name)
    if (ROOT / ".task").is_dir():  # the remote include, so a warm cache needs no network
        shutil.copytree(ROOT / ".task", repo / ".task")
    for name in ("kept.md", "edited.md"):
        (repo / name).write_text("# Kept\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True, capture_output=True)
    _commit(repo, "base")
    (repo / "docs").mkdir()
    (repo / "docs" / "new.md").write_text("# New\n", encoding="utf-8")
    (repo / "CHANGELOG.md").write_text("# Changelog\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "docs/new.md", "CHANGELOG.md"], check=True)
    (repo / "edited.md").write_text("# Edited, not staged\n", encoding="utf-8")
    bin_dir, recorded = tmp_path / "bin", tmp_path / "uvx-args"
    bin_dir.mkdir()
    stand_in = bin_dir / "uvx"
    stand_in.write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" > {shlex.quote(str(recorded))}\n', encoding="utf-8")
    stand_in.chmod(0o755)
    env = task_env()
    env["PATH"] = f"{bin_dir}{os.pathsep}{env['PATH']}"

    done = subprocess.run(
        [task, *argv[1:]], cwd=repo, env=env, capture_output=True, text=True, check=False, timeout=600
    )

    assert done.returncode == 0, done.stderr
    assert recorded.read_text(encoding="utf-8").split() == ["slopvac", "docs/new.md"]
