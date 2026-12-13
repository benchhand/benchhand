# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The record-change refusal of the staged-build writer (spec 003, FR-019). Oracle:
`reference/skills/cad-model/tests/test_cad_model.py:3504`, a record edit that lands during a build leaves no
record a later run with the same inputs could reuse."""

from __future__ import annotations

from pathlib import Path

import pytest
from benchhand_core.storage.hashing import snapshot
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.record_changes import (
    RECORD_CHANGED,
    RecordChangedError,
    check_record_unchanged,
)
from benchhand_core.storage.staging import BuildWriter

EDITED_MODEL_SHA = "99279694e68c42b0f9f6bc5ab7dc42e4a66ec0b53aa4c7346f6a900abb87f0bf"
REBUILD = "rebuild the version, so its inputs are the record as it is now"
MODEL = "parts/TST-0001/model.py"


@pytest.fixture
def layout(tmp_path: Path) -> ProjectLayout:
    design = tmp_path / "design"
    (design / "parts" / "TST-0001").mkdir(parents=True)
    (design / "product.yaml").write_bytes(b"record_version: 3\n")
    (design / MODEL).write_bytes(b"PARAMS = {}\n")
    return ProjectLayout(tmp_path)


def _complete(layout: ProjectLayout, writer: BuildWriter) -> None:
    writer.complete(snapshot(layout.root))


def _refused(layout: ProjectLayout, job_id: str = "build-1") -> RecordChangedError:
    """Complete a build whose record was edited after `start`; the refusal it raises."""
    writer = BuildWriter.start(layout, job_id)
    writer.write_output("model.step", b"step")
    (layout.design / MODEL).write_bytes(b"PARAMS = {1}\n")
    with pytest.raises(RecordChangedError) as raised:
        _complete(layout, writer)
    return raised.value


def test_an_edit_during_a_build_fails_it_with_the_changed_path_and_the_record_root(
    layout: ProjectLayout,
) -> None:
    error = _refused(layout)
    finding = error.finding()
    assert finding.code == RECORD_CHANGED == "version.record_changed"
    assert finding.subject == "design/"
    assert finding.message == (
        "the record under design/ changed since its inputs were recorded (changed: parts/TST-0001/model.py)"
    )
    assert layout.staged_build("build-1").is_dir()
    assert not layout.staged_build_manifest("build-1").exists()


def test_an_added_and_a_removed_file_are_listed_too(layout: ProjectLayout) -> None:
    writer = BuildWriter.start(layout, "build-1")
    (layout.design / "parts/TST-0001/extra.py").write_bytes(b"x")
    (layout.design / "product.yaml").unlink()
    with pytest.raises(RecordChangedError) as raised:
        _complete(layout, writer)
    assert raised.value.finding().message == (
        "the record under design/ changed since its inputs were recorded "
        "(added: parts/TST-0001/extra.py; removed: product.yaml)"
    )
    assert not layout.staged_build_manifest("build-1").exists()


def test_the_next_action_is_a_rebuild(layout: ProjectLayout) -> None:
    assert _refused(layout).finding().action == REBUILD


def test_an_edit_during_a_build_leaves_no_record_a_rebuild_could_reuse(layout: ProjectLayout) -> None:
    """The oracle's case: the racing build fails and its edit stays; a rebuild of the edited record completes
    and its inputs hold the edited bytes, not the ones the racing build started from."""
    _refused(layout)
    assert (layout.design / MODEL).read_bytes() == b"PARAMS = {1}\n"

    writer = BuildWriter.start(layout, "build-2")
    _complete(layout, writer)
    assert layout.staged_build_manifest("build-2").is_file()
    assert f'"{MODEL}":"{EDITED_MODEL_SHA}"' in layout.staged_build_manifest("build-2").read_text("utf-8")
    assert not layout.staged_build_manifest("build-1").exists()


def test_an_unchanged_record_lets_the_build_complete(layout: ProjectLayout) -> None:
    writer = BuildWriter.start(layout, "build-1")
    _complete(layout, writer)
    assert layout.staged_build_manifest("build-1").is_file()


def test_the_comparison_names_each_difference_against_the_recorded_inputs() -> None:
    recorded = {"a.yaml": "1" * 64, "b.yaml": "2" * 64, "c.yaml": "3" * 64}
    current = {"a.yaml": "1" * 64, "b.yaml": "9" * 64, "d.yaml": "4" * 64}
    with pytest.raises(RecordChangedError) as raised:
        check_record_unchanged(recorded, current)
    assert str(raised.value) == (
        "the record under design/ changed since its inputs were recorded "
        "(changed: b.yaml; added: d.yaml; removed: c.yaml)"
    )
    check_record_unchanged(recorded, dict(recorded))
