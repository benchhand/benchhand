# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The staged-build writer and the record-change refusal (spec 003, FR-019). Oracle:
`reference/skills/cad-model/tests/test_cad_model.py:3504`, a record edit that lands during a build leaves no
record a later run with the same inputs could reuse."""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.record_changes import (
    RECORD_CHANGED,
    RecordChangedError,
    check_record_unchanged,
)
from benchhand_core.storage.staging import BuildResult, write_staged_build

MODEL_SHA = "427c52490f3b99b0279b7fb0a53acf0eae34e80426e309eb97aabf062772b7de"
PRODUCT_SHA = "65ec37f69f1ead3ec1b6daef1b038c362eee49dddb553cfacee619e220767d15"
EDITED_MODEL_SHA = "99279694e68c42b0f9f6bc5ab7dc42e4a66ec0b53aa4c7346f6a900abb87f0bf"
REBUILD = "rebuild the version, so its inputs are the record as it is now"


@pytest.fixture
def layout(tmp_path: Path) -> ProjectLayout:
    design = tmp_path / "project" / "design"
    (design / "parts" / "TST-0001").mkdir(parents=True)
    (design / "product.yaml").write_bytes(b"record_version: 3\n")
    (design / "parts" / "TST-0001" / "model.py").write_bytes(b"PARAMS = {}\n")
    return ProjectLayout(tmp_path / "project")


def _child(code: str, *arguments: Path) -> None:
    """Run `code` in a child process, as a concurrent editor of the record is."""
    done = subprocess.run(
        [sys.executable, "-c", code, *map(str, arguments)], capture_output=True, text=True, check=False
    )
    assert done.returncode == 0, done.stderr


def _editing_build(layout: ProjectLayout, code: str):
    """A build that writes one output, and meanwhile runs `code` as a child process on the record."""

    def build(folder: Path) -> None:
        (folder / "model.step").write_bytes(b"step")
        _child(code, layout.design)

    return build


EDIT = "import sys, pathlib; pathlib.Path(sys.argv[1], 'parts/TST-0001/model.py').write_bytes(b'PARAMS = {1}\\n')"
ADD_AND_REMOVE = (
    "import sys, pathlib; d = pathlib.Path(sys.argv[1]);"
    "(d / 'parts/TST-0001/extra.py').write_bytes(b'x'); (d / 'product.yaml').unlink()"
)


def test_record_changed_by_an_edit_during_a_build_fails_it_with_the_changed_path_and_the_record_root(
    layout: ProjectLayout,
) -> None:
    with pytest.raises(RecordChangedError) as raised:
        write_staged_build(layout, "build-1", _editing_build(layout, EDIT))
    finding = raised.value.finding()
    assert finding.code == RECORD_CHANGED == "version.record_changed"
    assert finding.subject == "design/"
    assert finding.message == (
        "the record under design/ changed since its inputs were recorded (changed: parts/TST-0001/model.py)"
    )
    assert (layout.staged_build("build-1")).is_dir()
    assert not layout.staged_build_manifest("build-1").exists()


def test_record_changed_lists_an_added_and_a_removed_file_too(layout: ProjectLayout) -> None:
    with pytest.raises(RecordChangedError) as raised:
        write_staged_build(layout, "build-1", _editing_build(layout, ADD_AND_REMOVE))
    assert raised.value.finding().message == (
        "the record under design/ changed since its inputs were recorded "
        "(added: parts/TST-0001/extra.py; removed: product.yaml)"
    )
    assert not layout.staged_build_manifest("build-1").exists()


def test_record_changed_has_a_rebuild_as_its_next_action(layout: ProjectLayout) -> None:
    with pytest.raises(RecordChangedError) as raised:
        write_staged_build(layout, "build-1", _editing_build(layout, EDIT))
    assert raised.value.finding().action == REBUILD


def test_record_changed_by_a_sources_edit_leaves_no_record_a_rebuild_could_reuse(
    layout: ProjectLayout,
) -> None:
    """The oracle's case: the racing build fails and its edit stays; a rebuild of the edited record builds, and
    its inputs hold the edited bytes, not the ones the racing build started from."""
    with pytest.raises(RecordChangedError):
        write_staged_build(layout, "build-1", _editing_build(layout, EDIT))
    assert (layout.design / "parts/TST-0001/model.py").read_bytes() == b"PARAMS = {1}\n"

    manifest = write_staged_build(layout, "build-2", _editing_build(layout, "pass"))
    assert layout.staged_build_manifest("build-2").is_file()
    assert manifest.inputs["parts/TST-0001/model.py"] == EDITED_MODEL_SHA
    assert not layout.staged_build_manifest("build-1").exists()


def test_an_unchanged_record_lets_the_build_write_build_json_last(layout: ProjectLayout) -> None:

    def build(folder: Path) -> BuildResult:
        (folder / "model.step").write_bytes(b"step")
        return BuildResult(binaries=("model.step",))

    manifest = write_staged_build(
        layout, "build-1", build, completed_at=datetime(2026, 11, 28, 9, 30, tzinfo=UTC)
    )
    written = json.loads(layout.staged_build_manifest("build-1").read_text(encoding="utf-8"))
    assert written == {
        "job_id": "build-1",
        "completed_at": "2026-11-28T09:30:00Z",
        "inputs": {"parts/TST-0001/model.py": MODEL_SHA, "product.yaml": PRODUCT_SHA},
        "outputs": {"model.step": "3e64cc41cf8e07b43936d7bc4eaf8bdb8e2abcec1f44c7b915ac0a0c27ebc41a"},
        "binaries": ["model.step"],
        "parts": {},
    }
    assert manifest.job_id == "build-1"


def test_record_changed_comparison_names_each_difference_against_the_recorded_inputs() -> None:
    recorded = {"a.yaml": "1" * 64, "b.yaml": "2" * 64, "c.yaml": "3" * 64}
    current = {"a.yaml": "1" * 64, "b.yaml": "9" * 64, "d.yaml": "4" * 64}
    with pytest.raises(RecordChangedError) as raised:
        check_record_unchanged(recorded, current)
    assert str(raised.value) == (
        "the record under design/ changed since its inputs were recorded "
        "(changed: b.yaml; added: d.yaml; removed: c.yaml)"
    )
    check_record_unchanged(recorded, dict(recorded))
