# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A write plan works only below the project folder (design-v8.7 §5 Write plans; bead bhn-gp6tx.2; ADR-0026).

``parts/`` turned into a link to a folder outside the project, as a checkout or a folder change can leave it: an
addition, a replacement whose start bytes match the file out there, and a deletion each give ``write.path_outside``,
and the folder outside is untouched. So is a replay whose put-back would link an editor's save back through the
link. Making ``parts/`` a real folder again lets the same replay go on. A ``parts/`` swapped for a link just before
the rename into a slot moves nothing from outside, since the rename goes through folder descriptors. A
``.benchhand/recovered/`` that is a link is refused the same way, by a plan and by ``recovered list`` and
``clear``."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest
from benchhand_contracts import Finding
from benchhand_contracts.models.store.intent_schema import PlanKind
from benchhand_core.project.plan import ABORT, RESUME, Plan, PlanStep, Replayed, begin_plan, replay
from benchhand_core.project.recovered import clear_slots, list_slots
from benchhand_core.project.store import new_ulid
from git_support import plain_git, snapshot

from .plan_support import (
    EA,
    EB,
    MODE,
    TA,
    TB,
    A,
    B,
    Child,
    TwoPaths,
    begin,
    blob,
    codes,
    editor_save,
    files,
    head,
    intent_exists,
    site_at,
    slot_bytes,
    two_paths,
)

pytestmark = pytest.mark.usefixtures(plain_git.__name__)

ADDED = "parts/new.toml"
_OUTSIDE_A = [("write.path_outside", A)]


def _parts_linked_out(fixture: TwoPaths, outside: Path) -> None:
    """``parts/`` replaced by a link to ``outside``, which holds an ``a.toml`` with the plan's start bytes Ea."""
    outside.mkdir()
    (outside / "a.toml").write_bytes(EA)
    shutil.rmtree(fixture.folder / "parts")
    os.symlink(outside, fixture.folder / "parts")


_STEPS = {
    "addition": [PlanStep(ADDED, None, blob(TA), None, MODE)],
    "replacement": [PlanStep(A, blob(EA), blob(TA), MODE, MODE), PlanStep(B, blob(EB), blob(TB), MODE, MODE)],
    "deletion": [PlanStep(A, blob(EA), None, MODE, None)],
}


@pytest.mark.parametrize("change", list(_STEPS))
def test_a_plan_through_a_linked_folder_gives_path_outside_and_leaves_the_folder_outside_untouched(
    tmp_path: Path, change: str
) -> None:
    fixture = two_paths(tmp_path)
    outside = tmp_path / "outside"
    _parts_linked_out(fixture, outside)
    before = snapshot(outside)
    plan = Plan(PlanKind.restore, new_ulid(), fixture.d, fixture.t, _STEPS[change])

    outcome = begin_plan(site_at(fixture.folder), plan)

    path = _STEPS[change][0].path
    assert isinstance(outcome, Replayed) and not outcome.finished
    assert codes(outcome) == [("write.path_outside", path)]
    assert snapshot(outside) == before
    assert (fixture.folder / B).read_bytes() == EB
    assert slot_bytes(fixture.folder) == []
    assert intent_exists(fixture.folder) and head(fixture.folder) == str(fixture.d)


def test_a_replay_whose_put_back_would_go_through_a_linked_folder_gives_path_outside_and_links_nothing(
    tmp_path: Path,
) -> None:
    fixture = two_paths(tmp_path)
    edited = b'name = "E prime"\n'
    child = Child(fixture.folder, begin(fixture), [f"classified({A})", f"displaced({A})"])
    child.wait_for(f"classified({A})")
    editor_save(fixture.folder / A, edited)
    child.release(f"classified({A})")
    child.wait_for(f"displaced({A})")
    child.kill()
    outside = tmp_path / "outside"
    outside.mkdir()
    (fixture.folder / "parts").rmdir()  # empty: the plan moved a.toml into its slot
    os.symlink(outside, fixture.folder / "parts")

    for direction in (RESUME, ABORT):
        assert codes(replay(site_at(fixture.folder), direction)) == _OUTSIDE_A
        assert list(outside.iterdir()) == []
        assert slot_bytes(fixture.folder) == [(A, edited)]

    (fixture.folder / "parts").unlink()
    (fixture.folder / "parts").mkdir()
    assert codes(replay(site_at(fixture.folder), RESUME)) == [("write.conflict", A)]
    assert files(fixture.folder) == {A: edited, B: EB}


def test_a_folder_swapped_for_a_link_just_before_the_rename_moves_nothing_from_outside(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A checkout that replaces ``parts/`` with a link to a folder outside, after every check and just before the
    rename into the slot: the rename goes through the descriptor of the folder that was checked, so the file
    outside stays, and the install refuses the link (ADR-0026)."""
    fixture = two_paths(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "a.toml").write_bytes(EA)
    before = snapshot(outside)
    real_rename = os.rename
    swapped: list[bool] = []

    def rename(*args: object, **kwargs: object) -> None:
        if not swapped:
            swapped.append(True)
            real_rename(fixture.folder / "parts", fixture.folder / "parts-moved")
            os.symlink(outside, fixture.folder / "parts")
        real_rename(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(os, "rename", rename)

    outcome = begin_plan(site_at(fixture.folder), fixture.plan)

    assert swapped == [True]
    assert codes(outcome) == _OUTSIDE_A
    assert snapshot(outside) == before
    assert slot_bytes(fixture.folder) == [
        (A, EA)
    ]  # the file of the folder that was checked, kept in its slot
    assert intent_exists(fixture.folder) and head(fixture.folder) == str(fixture.d)


def _recovered_linked_out(folder: Path, outside: Path) -> None:
    """``.benchhand/recovered/`` made a link to ``outside`` before any write used it."""
    outside.mkdir()
    recovered = folder / ".benchhand" / "recovered"
    recovered.parent.mkdir(exist_ok=True)
    if recovered.is_dir():
        shutil.rmtree(recovered)
    os.symlink(outside, recovered)


def test_a_linked_recovered_folder_gives_path_outside_and_nothing_is_written_through_it(
    tmp_path: Path,
) -> None:
    fixture = two_paths(tmp_path)
    outside = tmp_path / "outside"
    _recovered_linked_out(fixture.folder, outside)

    outcome = begin_plan(site_at(fixture.folder), fixture.plan)

    assert codes(outcome) == [("write.path_outside", ".benchhand/recovered")]
    assert list(outside.iterdir()) == []
    assert files(fixture.folder) == {A: EA, B: EB}
    assert intent_exists(fixture.folder) and head(fixture.folder) == str(fixture.d)


def test_recovered_list_and_clear_refuse_a_linked_recovered_folder_and_delete_nothing(tmp_path: Path) -> None:
    fixture = two_paths(tmp_path)
    outside = tmp_path / "outside"
    _recovered_linked_out(fixture.folder, outside)
    plan_dir = outside / new_ulid()
    plan_dir.mkdir()
    (plan_dir / "kept.txt").write_bytes(b"not benchhand's\n")
    before = snapshot(outside)
    site = site_at(fixture.folder)

    listed = list_slots(site)
    cleared = clear_slots(site, None)

    assert isinstance(listed, Finding) and isinstance(cleared, Finding)
    assert [(listed.code, listed.path), (cleared.code, cleared.path)] == [
        ("write.path_outside", ".benchhand/recovered"),
        ("write.path_outside", ".benchhand/recovered"),
    ]
    assert snapshot(outside) == before
