# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A prototype record under hw/ with no design/ is read through the evidence reader with each design/ path at its
place under hw/ (bead bhn-kcveq): the sources walk, the guideline layers, the model sources and the path rules'
git tracking. Only with the record-migration flag; with it off nothing under hw/ is opened.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from benchhand_core.record.evidence.paths import PathQuery, Verdict
from benchhand_core.record.evidence.reader import read_built_version
from benchhand_core.record.evidence.source import SealedNotReadError, WorkingTree
from benchhand_core.record.store import read_record
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.legacy import legacy_tree

from .digest_case import write_case

SHIPPED = Path(__file__).parents[5] / "reference/skills/cad-record/assets/manufacturing/guidelines"
SOURCES = "design/manufacturing/sources"


@pytest.fixture
def hw_only(lamp_arm: Path, tmp_path: Path) -> Path:
    """The lamp-arm record under hw/ and no design/, with the case's sealed v1 beside it."""
    root = tmp_path / "legacy"
    shutil.copytree(lamp_arm / "design", root / "hw")
    write_case(root, "hw", built_as=3)
    return root


def test_the_sources_walk_names_the_hw_entries_by_their_design_paths(hw_only: Path) -> None:
    with legacy_tree(ProjectLayout(hw_only, legacy_record=True)) as tree:
        walked = list(WorkingTree(hw_only, tree, from_legacy=True).walk(SOURCES, lambda path: None))
    assert walked == [
        (SOURCES, ["curves"], ["datasheet.txt"]),
        (f"{SOURCES}/curves", [], ["creep.csv"]),
    ]


def test_the_sources_walk_below_hw_opens_nothing_without_the_legacy_tree(hw_only: Path) -> None:
    with pytest.raises(SealedNotReadError):
        list(WorkingTree(hw_only, None, from_legacy=True).walk(SOURCES, lambda path: None))


def test_the_guideline_layer_reads_the_sets_under_hw(hw_only: Path) -> None:
    folder = hw_only / "hw/manufacturing/guidelines"
    folder.mkdir(parents=True)
    shutil.copyfile(SHIPPED / "fdm.generic.yaml", folder / "fdm.generic.yaml")
    read = read_record(hw_only, from_legacy=True)
    built = read_built_version(
        hw_only, read.record(), "v1", shipped_guidelines=None, legacy_record=True, from_legacy=True
    )
    assert sorted(built.guidelines.sets) == ["fdm.generic"]
    assert built.guidelines.refused == ()


def test_the_model_sources_are_read_under_hw(hw_only: Path) -> None:
    read = read_record(hw_only, from_legacy=True)
    built = read_built_version(
        hw_only, read.record(), "v1", shipped_guidelines=None, legacy_record=True, from_legacy=True
    )
    assert len(built.current_geometry) == 11
    assert built.current_geometry["LMP-0001"] == (
        "3a835e20d2d8b05e11bdd6a43f05253d38f257f3f86b158d61b4e47c821e4cca"
    )


def test_the_path_rules_check_git_tracking_at_the_hw_place_of_a_design_path(hw_only: Path) -> None:
    """A prose path and a structured design/ path both name the file at hw/docs/, which git tracks there; an
    untracked file there is refused."""
    (hw_only / "hw/docs/untracked.txt").write_text("not added\n", encoding="utf-8")
    git = ["git", "-C", str(hw_only)]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "add", "--", "hw/docs/readback.txt"], check=True)
    queries = [
        PathQuery("docs/readback.txt", False),
        PathQuery("design/docs/readback.txt", True),
        PathQuery("docs/untracked.txt", False),
    ]
    with legacy_tree(ProjectLayout(hw_only, legacy_record=True)) as tree:
        verdicts = WorkingTree(hw_only, tree, from_legacy=True).verdicts(queries)
    assert verdicts == {
        queries[0]: Verdict("hw/docs/readback.txt", None, False),
        queries[1]: Verdict("hw/docs/readback.txt", None, False),
        queries[2]: Verdict("hw/docs/untracked.txt", "is not tracked by git and not a record result", False),
    }
