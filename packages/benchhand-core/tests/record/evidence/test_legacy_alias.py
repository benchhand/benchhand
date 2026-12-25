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
from datetime import date
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_core.record.evidence import fingerprints as fp
from benchhand_core.record.evidence.assess import assess
from benchhand_core.record.evidence.built import BuiltVersion
from benchhand_core.record.evidence.guidelines import with_guideline_digests
from benchhand_core.record.evidence.paths import PathQuery, Verdict
from benchhand_core.record.evidence.reader import read_legacy_built_version
from benchhand_core.record.evidence.source import SealedNotReadError, WorkingTree
from benchhand_core.record.evidence.view import view
from benchhand_core.record.rules.assembly import inventory
from benchhand_core.record.store import read_record
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.legacy import legacy_tree
from repo_support import CHECKOUT

from .conftest import sha256
from .digest_case import write_case

SHIPPED = CHECKOUT / "reference/skills/cad-record/assets/manufacturing/guidelines"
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
    built = read_legacy_built_version(hw_only, read.record(), "v1", shipped_guidelines=None)
    assert sorted(built.guidelines.sets) == ["fdm.generic"]
    assert built.guidelines.refused == ()


def test_the_model_sources_are_read_under_hw(hw_only: Path) -> None:
    read = read_record(hw_only, from_legacy=True)
    built = read_legacy_built_version(hw_only, read.record(), "v1", shipped_guidelines=None)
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


def assessed(root: Path) -> tuple[Any, BuiltVersion, dict[str, Any]]:
    """The legacy record at `root`, its built v1 and their assessment."""
    record = read_record(root, from_legacy=True).record()
    built = read_legacy_built_version(root, record, "v1", shipped_guidelines=None)
    return record, built, assess(record, built, date(2026, 6, 1)).model_dump(mode="json", exclude_none=True)


def cite_check(root: Path, path: str, cited: Path) -> dict[str, Any]:
    """Make EV-001 of the legacy record a qualified pass of the built v1 citing the file `cited` by `path`, and
    assess it."""
    record, built, _ = assessed(root)
    ledger = root / "hw/manufacturing/evidence.yaml"
    data = yaml.safe_load(ledger.read_text(encoding="utf-8"))
    [entry] = data["entries"]
    entry["configuration"]["manifest_sha256"] = sha256(root / "hw/versions/v1/manifest.json")
    placed, _ = inventory(record.assembly, record.parts)
    catalog = with_guideline_digests(view(record), built.guidelines)
    entry["fingerprints"] = fp.fingerprints(catalog, placed, entry["subject"], built.current_geometry)
    entry["artifacts"] = [{"path": path, "sha256": sha256(cited)}]
    ledger.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    return assessed(root)[2]


def test_a_design_checks_citation_of_a_stale_check_read_under_hw_credits_nothing(hw_only: Path) -> None:
    """Review delta3 of #562, P1: design/checks/v1/cad/result.json is read at hw/checks/v1/cad/result.json, so the
    ledger judges it there: the check was edited under its seal, and the row citing it is refused (#553)."""
    result_json = hw_only / "hw/checks/v1/cad/result.json"
    result_json.write_text(result_json.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    result = cite_check(hw_only, "design/checks/v1/cad/result.json", result_json)
    refused = [f["message"] for f in result["findings"] if f["code"] == "evidence.hash_mismatch"]
    assert refused == ["EV-001 cites hw/checks/v1/cad, whose sealed content can't be confirmed"]


def test_a_design_checks_citation_of_another_versions_check_read_under_hw_credits_nothing(
    hw_only: Path,
) -> None:
    """Review delta3 of #562, P1: design/checks/v2/... is read at hw/checks/v2/..., a check bundle of another
    version, which is never re-hashed against its seal (#574)."""
    other = hw_only / "hw/checks/v2/cad/result.json"
    other.parent.mkdir(parents=True)
    shutil.copyfile(hw_only / "hw/checks/v1/cad/result.json", other)
    result = cite_check(hw_only, "design/checks/v2/cad/result.json", other)
    refused = [f["message"] for f in result["findings"] if f["code"] == "evidence.hash_mismatch"]
    assert refused == [
        "EV-001 cites hw/checks/v2/cad/result.json, a check bundle of v2: only the built v1's check bundles are "
        "re-hashed against their seal"
    ]
