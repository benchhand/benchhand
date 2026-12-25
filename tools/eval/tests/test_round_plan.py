# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The round reads its frozen plan, flags included, from the candidate's commit (spec 017, Release scope; FR-028): a
later ``--harness`` runs the suites and never narrows what the tag froze."""

from __future__ import annotations

import json
import shutil
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest
from capability_catalogue.catalogue import load_catalogue
from release_eval import round as round_module
from release_eval.install import CHECKOUT, Installation
from release_eval.report import build_report
from release_eval.round import run_round
from round_support import CELLS, FROZEN, SCOPE, Round
from test_round import a_harness

CATALOGUE = CHECKOUT / "docs" / "architecture" / "capabilities"
FOLDER = "docs/architecture/capabilities"
COMMIT = "a" * 40
HARNESS_REVISION = "c" * 40
DOCUMENT = "## Scope\n\n`record-store`, `job-service`\n"
PLAN = {"simple": FROZEN["simple"], "fuzz": FROZEN["fuzz"], "cells": FROZEN["cells"]}


def catalogue_without_jobs_start() -> dict[str, str]:
    """The files of the catalogue as a later revision holds them, with ``jobs.start`` dropped from ``job-service``."""
    files = {path.name: path.read_text(encoding="utf-8") for path in CATALOGUE.iterdir()}
    start = files["jobs.yaml"].index("  - name: jobs.start\n")
    files["jobs.yaml"] = files["jobs.yaml"][:start] + files["jobs.yaml"][start:].replace(
        "    status: planned\n", "    status: dropped\n", 1
    )
    return files


def candidate_tree() -> dict[str, str]:
    """The candidate commit's files: its catalogue, its round document and its plan."""
    tree = {f"{FOLDER}/{path.name}": path.read_text(encoding="utf-8") for path in CATALOGUE.iterdir()}
    tree["docs/phases/rc10-eval-fuzz.md"] = DOCUMENT
    tree["docs/phases/rc10-eval-fuzz.plan.json"] = json.dumps(PLAN)
    return tree


def installed_answer(site: Path) -> dict[str, Any]:
    """What the candidate's interpreter reports: every tool of the scope with its flag, ``jobs-start`` off as
    shipped, and each evidence file of a workspace package in ``site``."""
    catalogue = load_catalogue(CATALOGUE)
    tools = {
        tool["name"]: tool.get("flag") for capability in SCOPE for tool in catalogue.tools_of(capability)
    }
    for item in catalogue.capabilities:
        for pointer in item.get("evidence", []):
            path = pointer.partition("#")[0]
            if path.startswith("packages/") and "/src/" in path:
                target = site / path.partition("/src/")[2]
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text("")
    return {
        "tools": tools,
        "flags": {"jobs-start": {"state": "ENABLED", "on": False}},
        "site": str(site),
    }


class Git:
    """``git`` and the candidate's interpreter, answered from a candidate tree and a later harness's folder."""

    def __init__(self, tmp_path: Path, tree: Mapping[str, str], later: Mapping[str, str]) -> None:
        self.tmp_path, self.tree, self.later = tmp_path, tree, later
        self.answer = installed_answer(tmp_path / "site-packages")

    def __call__(self, argv: Sequence[str | Path], cwd: Path) -> str:
        words = [str(part) for part in argv]
        if words[1:3] == ["worktree", "add"]:
            worktree = Path(words[-2])
            a_harness(worktree, ["A01", "A02"])
            for name, text in self.later.items():
                (worktree / FOLDER / name).parent.mkdir(parents=True, exist_ok=True)
                (worktree / FOLDER / name).write_text(text, encoding="utf-8")
            return ""
        if words[1:3] == ["worktree", "remove"]:
            return ""
        if words[1] == "rev-parse" and "--git-common-dir" in words:
            return str(self.tmp_path / "git")
        if words[1] == "rev-parse":
            return HARNESS_REVISION
        if words[1] == "ls-tree":
            folder = words[words.index("--") + 1] if "--" in words else ""
            return "".join(f"{path}\0" for path in self.tree if path.startswith(folder))
        if words[1] == "show":
            assert words[2].startswith(f"{COMMIT}:"), f"{words[2]} isn't the candidate's commit"
            return self.tree[words[2].partition(":")[2]]
        assert words[1:2] == ["-c"], words
        return json.dumps(self.answer)


def observe_nothing(
    steps: object, round_dir: Path, digest: str, deadline: float, *rest: object
) -> dict[str, str]:
    """The steps, replaced by passing evidence of every case but a flag observation, for the manifest as written."""
    frozen = json.loads((round_dir / "manifest.json").read_text())["frozen"]
    planned = json.loads((round_dir / "prerequisites.json").read_text())["flags_planned"]
    shutil.rmtree(round_dir)
    Round(round_dir.parent, frozen=frozen, flags_planned=planned, flags_seen={}, budget=dict(CELLS)).write()
    return {}


@pytest.fixture
def the_round(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    def install(tag: str, scratch: Path, command: object) -> Installation:
        return Installation(tmp_path / "venv", tmp_path / "suite", Round(tmp_path).manifest())

    monkeypatch.setattr(round_module, "install_candidate", install)
    monkeypatch.setattr(round_module, "run_steps", observe_nothing)
    return tmp_path


def test_a_later_harness_that_drops_a_tool_cannot_drop_its_flag_from_the_frozen_plan(the_round: Path) -> None:
    command = Git(the_round, candidate_tree(), catalogue_without_jobs_start())
    scratch = the_round / "scratch"
    scratch.mkdir()

    run_round(
        "rc/v0.3.0-rc.10",
        harness="later",
        command=command,
        scratch_factory=lambda: scratch,  # type: ignore[arg-type]
    )
    folder = the_round / "git" / "agent-scratch" / "eval" / "rc10"
    report = build_report(folder)

    assert json.loads((folder / "manifest.json").read_text())["frozen"]["flags"] == ["jobs-start"]
    assert {case.id: case.status for case in report.cases}["flag:jobs-start"] == "unrun"
    assert not report.verdict.clean
