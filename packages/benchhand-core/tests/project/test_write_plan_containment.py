# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A write plan works only below the project folder (design-v8.7 §5 Write plans; bead bhn-gp6tx.2; ADR-0026).

``parts/`` turned into a link to a folder outside the project, as a checkout or a folder change can leave it: an
addition, a replacement whose start bytes match the file out there, and a deletion each give ``write.path_outside``,
and the folder outside is untouched. So is a replay whose put-back would link an editor's save back through the
link. Making ``parts/`` a real folder again lets the same replay go on."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest
from benchhand_contracts.models.store.intent_schema import PlanKind
from benchhand_core.project.plan import ABORT, RESUME, Plan, PlanStep, Replayed, begin_plan, replay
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
