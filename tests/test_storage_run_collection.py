# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The storage run's `--collect` gate (tools/storage_run, spec 003 Phase 4 review gate, bead bhn-mol-9jv.6): a seal,
garbage collection, a second seal and a second collection on a record, each step judged by which objects the
collection kept and removed, the link-count guard among them. Each test runs a whole project through the tool, so
the module is outside the PR tier: `pytest -m gate_run`."""

from __future__ import annotations

import os
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import Finding
from benchhand_core.storage import collection as storage_collection
from benchhand_core.storage import seal as seal_module
from benchhand_core.storage.collection import CollectionResult
from benchhand_core.storage.layout import ProjectLayout
from storage_run import collection
from storage_run.cli import main
from storage_run.collection import run_collection
from test_storage_run import LAMP_ARM_HW, make_record

pytestmark = pytest.mark.gate_run

STEPS = [
    "copy",
    "repository",
    "setup",
    "build",
    "result-1",
    "result-2",
    "seal",
    "plant",
    "collect",
    "seal-again",
    "release",
    "collect-again",
]


@pytest.fixture(autouse=True)
def _no_outer_git(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE"):
        monkeypatch.delenv(name, raising=False)


def test_the_run_collects_what_nothing_names_and_spares_what_a_manifest_or_a_link_holds(
    tmp_path: Path,
) -> None:
    result = run_collection(make_record(tmp_path), tmp_path / "work", convert_record=False)
    found = {step.name: step.outcome for step in result.steps}

    assert [step.name for step in result.steps] == STEPS
    assert result.stopped_at is None
    assert "link counts cited/old/young/linked 1/1/1/2" in found["plant"]
    assert found["collect"].startswith("removed 1 of 4 objects, findings none; kept cited by manifest: True")
    assert "linked elsewhere: True; old and named by nothing kept: False; 3 stored" in found["collect"]
    assert found["seal-again"].startswith("v2, 1 new object, the shared binary stored once with 2 links")
    assert found["collect-again"].startswith("removed 2 of 4 objects, findings none")
    assert found["collect-again"].endswith(" 2 stored; 4 bundles verified, findings none")


def _stops_at(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, replacement: Callable[[ProjectLayout], CollectionResult]
) -> str | None:
    monkeypatch.setattr(collection, "collect", replacement)
    return run_collection(make_record(tmp_path), tmp_path / "work", convert_record=False).stopped_at


def _removing(names: Callable[[ProjectLayout], list[str]]) -> Callable[[ProjectLayout], CollectionResult]:
    def remove(layout: ProjectLayout) -> CollectionResult:
        gone = names(layout)
        for sha256 in gone:
            layout.object_file(sha256).unlink()
        return CollectionResult(tuple(sorted(gone)), ())

    return remove


def _all_objects(layout: ProjectLayout) -> list[str]:
    return sorted(entry.name for entry in os.scandir(layout.object_files))


def _old_objects(layout: ProjectLayout) -> list[str]:
    return [sha256 for sha256 in _all_objects(layout) if os.lstat(layout.object_file(sha256)).st_nlink == 1]


def test_a_collection_that_removes_nothing_stops_the_run_at_the_collect_step(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    assert _stops_at(monkeypatch, tmp_path, lambda _layout: CollectionResult((), ())) == "collect"


def test_a_collection_that_removes_a_cited_object_stops_the_run_at_the_collect_step(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    assert _stops_at(monkeypatch, tmp_path, _removing(_old_objects)) == "collect"


def test_a_collection_that_ignores_the_link_count_stops_the_run_at_the_collect_step(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    assert _stops_at(monkeypatch, tmp_path, _removing(_all_objects)) == "collect"


def test_a_collection_that_keeps_an_object_whose_link_is_gone_stops_the_run_at_the_second_collect(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls: list[int] = []

    def once(layout: ProjectLayout) -> CollectionResult:
        calls.append(1)
        return storage_collection.collect(layout) if len(calls) == 1 else CollectionResult((), ())

    assert _stops_at(monkeypatch, tmp_path, once) == "collect-again"


def test_a_seal_that_skips_its_collection_stops_the_run_at_the_second_seal(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls: list[int] = []

    def once(layout: ProjectLayout, lock: Any) -> tuple[Finding, ...]:
        calls.append(1)
        return seal_module.collect_garbage(layout, lock) if len(calls) == 1 else ()

    monkeypatch.setattr(seal_module, "collect_garbage", once)

    stopped = run_collection(make_record(tmp_path), tmp_path / "work", convert_record=False).stopped_at

    assert stopped == "seal-again"


def test_the_cli_prints_each_step_and_the_missing_borrowed_part_roots_and_exits_0(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = main(["--record-copy", str(make_record(tmp_path)), "--work", str(tmp_path / "work"), "--collect"])

    printed = capsys.readouterr().out.splitlines()
    assert code == 0
    assert [line.split(":")[0] for line in printed[1 : 1 + len(STEPS)]] == STEPS
    assert f"all {len(STEPS)} steps gave the expected outcome" in printed
    assert printed[-1] == "no borrowed-part roots: part sourcing isn't built (bhn-t5xe)"


def test_a_prototype_record_runs_the_collection_gate_through_convert(tmp_path: Path) -> None:
    shutil.copytree(LAMP_ARM_HW, tmp_path / "hw")

    result = run_collection(tmp_path / "hw", tmp_path / "work", convert_record=True)

    assert [step.name for step in result.steps] == ["convert", *STEPS[1:]]
    assert result.stopped_at is None
