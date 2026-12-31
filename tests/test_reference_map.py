# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The function map from prototype to benchhand: its file, its check against a copy, its diagrams."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from mermaid_render import mermaid_blocks, needs_mermaid, render_markdown
from reference_map.cli import OUTPUT_FILE, REFERENCE_ENV, REPO_ROOT, run
from reference_map.coverage import check_coverage, required_files
from reference_map.entries import MapError, load_map

MAP = """\
reference_commit: abc1234
entries:
  - path: skills/cad-x/SKILL.md
    home: flow/guides/
    phase: 2
    status: planned
  - path: skills/cad-x/scripts/build.py
    home:
      - packages/benchhand-core/src/benchhand_core/jobs/process.py
      - providers/kernel-cadquery/
    phase: 4
    status: ported
  - path: skills/cad-x/scripts/legacy.py
    status: dropped
    reason: replaced by the kernel hook
  - path: skills/cad-x/schemas/
    home: contracts/record/
    phase: 1
    status: in-progress
    basis: inferred
"""


def _write_map(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "reference-map.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def _tree(root: Path, *files: str) -> Path:
    for name in files:
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text("", encoding="utf-8")
    return root


def test_a_prototype_file_without_an_entry_fails_and_tests_are_not_asked_for(tmp_path: Path) -> None:
    reference = load_map(_write_map(tmp_path, MAP))
    prototype = _tree(
        tmp_path / "proto",
        "skills/cad-x/SKILL.md",
        "skills/cad-x/scripts/build.py",
        "skills/cad-x/scripts/legacy.py",
        "skills/cad-x/scripts/new_script.py",
        "skills/cad-x/schemas/a.json",
        "skills/cad-x/tests/test_build.py",
        "harness/test_generate.py",
        "harness/generate.py",
        "agents/cad-a.md",
    )
    with pytest.raises(MapError) as raised:
        check_coverage(reference, [prototype])
    assert raised.value.problems == [
        "agents/cad-a.md: a prototype file with no entry",
        "harness/generate.py: a prototype file with no entry",
        "skills/cad-x/scripts/new_script.py: a prototype file with no entry",
    ]
    assert required_files({"skills/cad-x/tests/test_a.py", "harness/test_x.py", "harness/install.py"}) == [
        "harness/install.py"
    ]


def test_the_committed_map_is_valid_and_its_diagrams_are_current(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without a reference copy this checks the file, ported homes and the committed diagrams."""
    monkeypatch.delenv("CI", raising=False)
    report = run(REPO_ROOT, None, write=False)
    assert "coverage not checked" in report


def test_every_prototype_script_and_skill_has_an_entry() -> None:
    """Mandatory in CI, which fetches the pinned copy; skipped locally without one."""
    if REFERENCE_ENV not in os.environ:
        if os.environ.get("CI") == "true":
            pytest.fail(f"CI=true needs a prototype copy in ${REFERENCE_ENV}")
        pytest.skip(f"needs a prototype copy in ${REFERENCE_ENV}")
    assert f"coverage checked against {os.environ[REFERENCE_ENV]}" in run(
        REPO_ROOT, Path(os.environ[REFERENCE_ENV]), write=False
    )


@needs_mermaid
def test_every_flowchart_of_the_function_map_renders(tmp_path: Path) -> None:
    text = (REPO_ROOT / OUTPUT_FILE).read_text(encoding="utf-8")
    assert mermaid_blocks(text) > 10
    assert len(render_markdown(text, tmp_path)) == mermaid_blocks(text)
