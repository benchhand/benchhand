# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Code-health B: two changes that each add a tool, a capability and an inventory row in different areas merge
without a conflict, in the three registries that used to be single files (the tool wiring, the capability catalogue
and the behaviour inventory).

The test copies the three shipped registries into a scratch Git repository, makes the change on two branches the way a
contributor does (a line in the area's own file) and merges them with Git. PR-justified: a registry that drifts back
into one shared file only shows as a conflict between two lanes' pull requests, which no single-branch check sees."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from capability_catalogue.catalogue import load_catalogue
from capability_catalogue.cli import CATALOGUE_FILE, REPO_ROOT
from release_gate.inventory import load_shards, merge_shards

WIRING = "packages/benchhand-core/src/benchhand_core/tools/wiring"
INVENTORY = "docs/migration/behaviour-inventory"
REGISTRIES = (WIRING, CATALOGUE_FILE, INVENTORY)
GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@example.test", "-c", "commit.gpgsign=false"]

CAPABILITY = """  - id: added-in-{area}
    title: New {area}
    purpose: A capability one change adds.
    layer: core
    container: containers.md:jobService
    phase: 1
    status: built
    scope: baseline
    evidence:
      - packages/benchhand-core/src/benchhand_core/jobs/service.py
    owner:
      - packages/benchhand-core
    adrs:
      - 1
    no_tool_reason: A test entry.
"""
TOOL = """  - name: added.{area}
    capability: added-in-{area}
    access: read
    input: not yet defined
    output: not yet defined
    envelope: sync
    gate: none
    phase: 1
    status: planned
    source:
      kind: plan
      ref: docs/design-plan.md#12-build-api-d7
"""
ROW = """[[module]]
path = "{path}"
disposition = "keep"
reason = "a test row"

"""


def _git(repo: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([*GIT, *arguments], cwd=repo, capture_output=True, text=True, check=False)  # noqa: S603


def _insert_after(file: Path, anchor: str, text: str) -> None:
    content = file.read_text(encoding="utf-8")
    end = content.index(anchor) + len(anchor)
    file.write_text(content[:end] + text + content[end:], encoding="utf-8")


def _add_tool_capability_and_row(
    repo: Path, wiring_area: str, catalogue_area: str, inventory_area: str
) -> None:
    """What a change in one area edits: a line of the area's wiring module, an entry of its catalogue file and a row
    of its inventory file."""
    _insert_after(
        repo / WIRING / f"{wiring_area}.py",
        "MappingProxyType(\n    {\n",
        f'        "{wiring_area}.added": not_built("{wiring_area}.added"),\n',
    )
    area = repo / CATALOGUE_FILE / f"{catalogue_area}.yaml"
    _insert_after(area, "capabilities:\n", CAPABILITY.format(area=catalogue_area))
    _insert_after(area, "tools:\n", TOOL.format(area=catalogue_area))
    path = f"packages/benchhand-core/tests/{inventory_area}/test_added.py"
    inventory = repo / INVENTORY / f"benchhand-core-{inventory_area}.toml"
    inventory.write_text(
        inventory.read_text(encoding="utf-8") + "\n" + ROW.format(path=path), encoding="utf-8"
    )


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    for registry in REGISTRIES:
        shutil.copytree(
            REPO_ROOT / registry, tmp_path / registry, ignore=shutil.ignore_patterns("__pycache__")
        )
    assert _git(tmp_path, "init", "-q", "-b", "main").returncode == 0
    assert _git(tmp_path, "add", "-A").returncode == 0
    assert _git(tmp_path, "commit", "-q", "-m", "base").returncode == 0
    return tmp_path


def test_two_changes_that_add_a_tool_a_capability_and_an_inventory_row_in_different_areas_merge_cleanly(
    repository: Path,
) -> None:
    changes = {"first": ("flow", "providers", "flow"), "second": ("jobs", "selection", "record")}
    for branch, areas in changes.items():
        assert _git(repository, "switch", "-q", "-c", branch, "main").returncode == 0
        _add_tool_capability_and_row(repository, *areas)
        assert _git(repository, "commit", "-q", "-a", "-m", branch).returncode == 0

    merged = _git(repository, "merge", "--no-edit", "first")

    assert merged.returncode == 0, merged.stdout
    assert (repository / WIRING / "flow.py").read_text(encoding="utf-8").count(".added") == 2
    assert (repository / WIRING / "jobs.py").read_text(encoding="utf-8").count(".added") == 2
    catalogue = load_catalogue(repository / CATALOGUE_FILE)
    assert {"added-in-providers", "added-in-selection"} <= {item["id"] for item in catalogue.capabilities}
    assert {"added.providers", "added.selection"} <= {item["name"] for item in catalogue.tools}
    paths = {row["path"] for row in merge_shards(load_shards(repository / INVENTORY))["module"]}
    assert {
        "packages/benchhand-core/tests/flow/test_added.py",
        "packages/benchhand-core/tests/record/test_added.py",
    } <= paths
