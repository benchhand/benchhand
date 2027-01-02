# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The stage record a flow move leaves, ``.benchhand/flow-stage.json`` (bead bhn-b6st8)."""

from __future__ import annotations

from pathlib import Path

from benchhand_core.project.stage_record import RECORD, edited_stage, read_stage, record_stage


def test_a_recorded_stage_reads_back_and_only_another_stage_is_named_as_edited(tmp_path: Path) -> None:
    assert record_stage(tmp_path, "layout") is None

    recorded = read_stage(tmp_path)
    assert recorded is not None and (recorded.stage, recorded.moving_to) == ("layout", None)
    assert edited_stage(tmp_path, "layout") is None
    found = edited_stage(tmp_path, "parts")
    assert found is not None
    assert (found.code, found.severity.value, found.pointer) == (
        "project.stage_edited",
        "warning",
        "/flow/stage",
    )


def test_a_record_that_is_absent_or_not_one_the_contract_holds_judges_nothing(tmp_path: Path) -> None:
    assert edited_stage(tmp_path, "parts") is None
    (tmp_path / ".benchhand").mkdir()
    for text in ("{not json", '{"format": "benchhand.flow-stage/1", "stage": "Parts!"}', "[]"):
        (tmp_path / RECORD).write_text(text)
        assert (read_stage(tmp_path), edited_stage(tmp_path, "parts")) == (None, None)


def test_a_linked_state_folder_is_never_written_through(tmp_path: Path) -> None:
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    project = tmp_path / "project"
    project.mkdir()
    (project / ".benchhand").symlink_to(elsewhere)

    found = record_stage(project, "layout")

    assert found is not None and found.code == "project.stage_unrecorded"
    assert list(elsewhere.iterdir()) == []
    assert read_stage(project) is None


def test_the_stage_a_move_began_to_set_is_the_moves_and_any_other_is_named(tmp_path: Path) -> None:
    assert record_stage(tmp_path, "intent", moving_to="specify") is None

    assert (edited_stage(tmp_path, "intent"), edited_stage(tmp_path, "specify")) == (None, None)
    found = edited_stage(tmp_path, "parts")
    assert found is not None and "the last flow move set intent" in found.message
