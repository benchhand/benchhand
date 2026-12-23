# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Editors racing a two-path write plan, at the exact steps the plan pauses at, and the boundary tests WB1 to WB6,
WB2a, WB4a and the branch-switch half of WB6a of design-v8.7 §14's appendix (bead bhn-gp6tx.2) [FI-1, FI-2, FI-4].
A path in conflict stops the run, so no later path is written and a replay that meets the conflict moves nothing.

*Editor save* writes a temporary file and renames it over the path. *In-place* writes through a descriptor opened on
the file before the operation. *Kill* stops the plan's process with ``SIGKILL`` at the boundary; a copy of the
folder is then opened fresh. Each row also asserts that no git lock is left and that ``recovered list`` names every
slot on disk."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from benchhand_contracts.models.store.recovered_schema import RecoveredSlots, SlotReport
from benchhand_core.project.open import Opened, open_project
from benchhand_core.project.plan import ABORT, RESUME, Replayed, replay
from benchhand_core.project.recovered import list_slots
from git_support import git, plain_git, snapshot

from .plan_support import (
    EA,
    EB,
    TA,
    TB,
    A,
    B,
    Child,
    TwoPaths,
    begin,
    blob,
    codes,
    copy,
    editor_save,
    files,
    git_locks,
    head,
    intent_exists,
    killed_at,
    site_at,
    slot_bytes,
    slots,
    two_paths,
)

pytestmark = pytest.mark.usefixtures(plain_git.__name__)

E1, E2 = b'name = "editor 1"\n', b'name = "editor 2"\n'
IN_PLACE = b"# written in place\n"
_CONFLICT_A = [("write.conflict", A)]


def _listed(folder: Path) -> list[SlotReport]:
    found = list_slots(site_at(folder))
    assert isinstance(found, RecoveredSlots), found
    return found.slots


def _row_checks(folder: Path) -> None:
    """The two assertions of every row: no git lock left, and every slot on disk listed."""
    assert git_locks(folder) == []
    on_disk = sorted(
        path.relative_to(folder).as_posix() for path in (folder / ".benchhand/recovered").glob("*/*/*")
    )
    assert sorted(report.slot for report in _listed(folder)) == on_disk


def _a_slots(folder: Path) -> list[bytes]:
    return [data for path, data in slot_bytes(folder) if path == A]


def _same_file(first: Path, second: Path) -> bool:
    return os.stat(first).st_ino == os.stat(second).st_ino


def _race(fixture: TwoPaths, actions: dict[str, object]) -> dict[str, object]:
    """Run the plan in a child, doing each callable of ``actions`` at its pause point, and give the outcome."""
    child = Child(fixture.folder, begin(fixture), list(actions))
    for point, action in actions.items():
        child.wait_for(point)
        assert callable(action)
        action()
        child.release(point)
    return child.finish()


def test_an_editor_save_between_classification_and_rename_is_put_back_and_reported(tmp_path: Path) -> None:
    fixture = two_paths(tmp_path)
    path = fixture.folder / A

    outcome = _race(fixture, {f"classified({A})": lambda: editor_save(path, E1)})

    assert outcome == {"codes": [list(code) for code in _CONFLICT_A], "finished": False}
    (slot,) = [entry for entry in slots(fixture.folder) if entry.record.path == A]
    assert path.read_bytes() == E1 and _same_file(path, slot.file)
    assert slot.check is not None and slot.check.put_back.value == "linked"
    assert (files(fixture.folder)[B], intent_exists(fixture.folder)) == (EB, True)


def test_a_second_save_before_the_put_back_leaves_both_edits_and_a_further_replay_moves_neither(
    tmp_path: Path,
) -> None:
    fixture = two_paths(tmp_path)
    path = fixture.folder / A

    outcome = _race(
        fixture,
        {f"classified({A})": lambda: editor_save(path, E1), f"displaced({A})": lambda: editor_save(path, E2)},
    )

    assert outcome["codes"] == [list(code) for code in _CONFLICT_A]
    assert (path.read_bytes(), _a_slots(fixture.folder)) == (E2, [E1])
    for direction in (RESUME, ABORT):
        assert codes(replay(site_at(fixture.folder), direction))[0] == _CONFLICT_A[0]
        assert (path.read_bytes(), _a_slots(fixture.folder)) == (E2, [E1])
    _row_checks(fixture.folder)


def test_wb1_killed_after_the_intent_with_an_editor_save_on_a_resume_gives_the_conflict_with_its_bytes(
    tmp_path: Path,
) -> None:
    fixture = two_paths(tmp_path)
    killed_at(fixture, "intent.created")
    editor_save(fixture.folder / A, E1)
    opened = open_project(fixture.folder)
    assert isinstance(opened, Opened)
    assert [finding.code for finding in opened.findings] == ["write.interrupted"]
    assert head(fixture.folder) == str(fixture.d)

    resumed = replay(site_at(fixture.folder), RESUME)

    assert codes(resumed) == _CONFLICT_A
    assert files(fixture.folder) == {A: E1, B: EB}
    assert intent_exists(fixture.folder) and head(fixture.folder) == str(fixture.d)
    _row_checks(fixture.folder)


def _in_place_at(tmp_path: Path, point: str) -> TwoPaths:
    """Kill the plan at ``point`` after an editor that opened a before the plan wrote to it in place there."""
    fixture = two_paths(tmp_path)
    fd = os.open(fixture.folder / A, os.O_WRONLY | os.O_APPEND)
    try:
        child = Child(fixture.folder, begin(fixture), [point])
        child.wait_for(point)
        os.write(fd, IN_PLACE)
        child.kill()
    finally:
        os.close(fd)
    return fixture


@pytest.mark.parametrize(("point", "a_after_kill"), [(f"checked({A})", None), (f"installed({A})", TA)])
def test_wb2_and_wb3_an_in_place_write_lands_in_the_slot_and_either_replay_finishes_naming_it_recovered(
    tmp_path: Path, point: str, a_after_kill: bytes | None
) -> None:
    fixture = _in_place_at(tmp_path, point)
    assert files(fixture.folder) == {A: a_after_kill, B: EB}
    assert _a_slots(fixture.folder) == [EA + IN_PLACE]
    assert head(fixture.folder) == str(fixture.d)
    resumed, aborted = copy(fixture.folder, "resume"), copy(fixture.folder, "abort")

    for folder, direction, goal in ((resumed, RESUME, {A: TA, B: TB}), (aborted, ABORT, {A: EA, B: EB})):
        outcome = replay(site_at(folder), direction)
        assert isinstance(outcome, Replayed) and outcome.finished
        assert [(finding.code, finding.path) for finding in outcome.findings] == [
            ("write.recovered", slot.slot) for slot in _listed(folder) if slot.equals_start is False
        ]
        assert len(outcome.findings) == 1
        assert files(folder) == goal
        assert EA + IN_PLACE in _a_slots(folder)
        _row_checks(folder)


def test_wb4_a_second_editor_save_after_the_put_back_keeps_both_and_a_replay_moves_nothing(
    tmp_path: Path,
) -> None:
    fixture = two_paths(tmp_path)
    path = fixture.folder / A
    child = Child(fixture.folder, begin(fixture), [f"classified({A})", f"checked({A})"])
    child.wait_for(f"classified({A})")
    editor_save(path, E1)
    child.release(f"classified({A})")
    child.wait_for(f"checked({A})")
    editor_save(path, E2)
    child.kill()
    assert (path.read_bytes(), _a_slots(fixture.folder)) == (E2, [E1])
    resumed, aborted = copy(fixture.folder, "resume"), copy(fixture.folder, "abort")

    for folder, direction in ((resumed, RESUME), (aborted, ABORT)):
        assert codes(replay(site_at(folder), direction)) == _CONFLICT_A
        assert (files(folder), _a_slots(folder), intent_exists(folder)) == ({A: E2, B: EB}, [E1], True)
        assert [path for path, _ in slot_bytes(folder)] == [A]
        _row_checks(folder)


def test_wb5_every_path_at_its_goal_before_the_result_then_resume_moves_head_and_abort_restores(
    tmp_path: Path,
) -> None:
    fixture = two_paths(tmp_path)
    killed_at(fixture, f"installed({B})")
    assert (files(fixture.folder), slot_bytes(fixture.folder)) == ({A: TA, B: TB}, [(A, EA), (B, EB)])
    assert head(fixture.folder) == str(fixture.d)
    resumed, aborted = copy(fixture.folder, "resume"), copy(fixture.folder, "abort")

    replay(site_at(resumed), RESUME)
    replay(site_at(aborted), ABORT)

    assert (files(resumed), head(resumed), intent_exists(resumed)) == ({A: TA, B: TB}, str(fixture.t), False)
    assert (files(aborted), head(aborted), intent_exists(aborted)) == ({A: EA, B: EB}, str(fixture.d), False)
    for folder in (resumed, aborted):
        _row_checks(folder)


def test_wb6_after_head_moved_resume_deletes_the_intent_and_abort_is_refused_and_changes_nothing(
    tmp_path: Path,
) -> None:
    fixture = two_paths(tmp_path)
    killed_at(fixture, "head.moved")
    resumed, aborted = copy(fixture.folder, "resume"), copy(fixture.folder, "abort")
    before = snapshot(aborted)

    resume = replay(site_at(resumed), RESUME)
    abort = replay(site_at(aborted), ABORT)

    assert isinstance(resume, Replayed) and resume.finished and not intent_exists(resumed)
    assert head(resumed) == str(fixture.t)
    assert codes(abort) == [("write.result_recorded", None)]
    assert snapshot(aborted) == before
    for folder in (resumed, aborted):
        _row_checks(folder)


def test_wb2a_a_kill_between_the_rename_and_the_hash_is_settled_first_with_the_uninterrupted_conflict(
    tmp_path: Path,
) -> None:
    fixture = two_paths(tmp_path)
    uninterrupted = copy(fixture.folder, "uninterrupted")
    edited = b'name = "E prime"\n'
    child = Child(fixture.folder, begin(fixture), [f"classified({A})", f"displaced({A})"])
    child.wait_for(f"classified({A})")
    editor_save(fixture.folder / A, edited)
    child.release(f"classified({A})")
    child.wait_for(f"displaced({A})")
    child.kill()
    resumed, aborted = copy(fixture.folder, "resume"), copy(fixture.folder, "abort")
    clean = TwoPaths(uninterrupted, fixture.d, fixture.t, fixture.plan)

    resume = replay(site_at(resumed), RESUME)
    abort = replay(site_at(aborted), ABORT)
    third = _race(clean, {f"classified({A})": lambda: editor_save(uninterrupted / A, edited)})

    assert codes(resume) == codes(abort) == _CONFLICT_A
    assert third["codes"] == [list(code) for code in _CONFLICT_A]
    assert files(resumed) == files(uninterrupted) == files(aborted) == {A: edited, B: EB}
    for folder in (resumed, aborted, uninterrupted):
        (slot,) = [entry for entry in slots(folder) if entry.record.path == A]
        assert slot.file.read_bytes() == edited and _same_file(folder / A, slot.file)
        assert intent_exists(folder) and head(folder) == str(fixture.d)
    os.rename(resumed / A, tmp_path / "moved-aside")
    finished = replay(site_at(resumed), ABORT)
    assert isinstance(finished, Replayed) and finished.finished and not intent_exists(resumed)
    (listed,) = [report for report in _listed(resumed) if report.path == A and report.equals_start is False]
    assert (listed.direction.value, listed.start, listed.start_held_by) == (
        "resume",
        str(blob(EA)),
        str(fixture.d),
    )
    _row_checks(resumed)


def test_wb4a_a_second_save_after_the_put_back_link_leaves_the_first_edit_in_a_named_slot_its_descriptor_reaches(
    tmp_path: Path,
) -> None:
    fixture = two_paths(tmp_path)
    path = fixture.folder / A
    child = Child(fixture.folder, begin(fixture), [f"classified({A})", f"putback.linked({A})"])
    child.wait_for(f"classified({A})")
    editor_save(path, E1)
    fd1 = os.open(path, os.O_WRONLY | os.O_APPEND)
    try:
        child.release(f"classified({A})")
        child.wait_for(f"putback.linked({A})")
        editor_save(path, E2)
        child.kill()
        (slot,) = [entry for entry in slots(fixture.folder) if entry.record.path == A]
        assert path.read_bytes() == E2 and os.fstat(fd1).st_ino == os.stat(slot.file).st_ino
        (listed,) = [report for report in _listed(fixture.folder) if report.path == A]
        assert (listed.equals_start, listed.only_copy) == (False, True)
        os.write(fd1, b"# appended\n")
    finally:
        os.close(fd1)
    assert _a_slots(fixture.folder) == [E1 + b"# appended\n"]
    resumed, aborted = copy(fixture.folder, "resume"), copy(fixture.folder, "abort")

    for folder, direction in ((resumed, RESUME), (aborted, ABORT)):
        assert codes(replay(site_at(folder), direction)) == _CONFLICT_A
        assert (files(folder), _a_slots(folder)) == ({A: E2, B: EB}, [E1 + b"# appended\n"])
        assert [path for path, _ in slot_bytes(folder)] == [A]
        _row_checks(folder)


@pytest.mark.parametrize("point", ["result.created", "head.moved"])
def test_wb6a_after_the_result_a_branch_switch_makes_resume_refuse_and_abort_is_refused_and_nothing_changes(
    tmp_path: Path, point: str
) -> None:
    fixture = two_paths(tmp_path)
    killed_at(fixture, point)
    git(fixture.folder, "switch", "-q", "-c", "other")
    before = snapshot(fixture.folder)

    resume = replay(site_at(fixture.folder), RESUME)
    abort = replay(site_at(fixture.folder), ABORT)

    assert codes(resume) == [("write.checkout_changed", None)]
    assert codes(abort) == [("write.result_recorded", None)]
    assert snapshot(fixture.folder) == before
    git(fixture.folder, "switch", "-q", "main")
    finished = replay(site_at(fixture.folder), RESUME)
    assert isinstance(finished, Replayed) and finished.finished
    assert (files(fixture.folder), head(fixture.folder)) == ({A: TA, B: TB}, str(fixture.t))
    _row_checks(fixture.folder)
