# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``recovered list`` and ``recovered clear`` over the slots of finished write plans, and the format dispatch rule on
a write plan's records (design-v8.7 §§3, 5 Write plans, Completion; bead bhn-gp6tx.2) [FI-2, C-40]."""

from __future__ import annotations

import json
from pathlib import Path

import pygit2
import pytest
from benchhand_contracts import Finding
from benchhand_contracts.models.store.intent_schema import PlanKind
from benchhand_contracts.models.store.recovered_schema import RecoveredSlots
from benchhand_core.project.open import Refused, open_project
from benchhand_core.project.plan import ABORT, RESUME, Plan, PlanStep, Replayed, begin_plan, replay
from benchhand_core.project.recovered import clear_slots, list_slots
from benchhand_core.project.refs import create_ref
from benchhand_core.project.store import new_ulid
from git_support import plain_git, snapshot

from .plan_support import EA, EB, MODE, TA, TB, A, B, TwoPaths, blob, killed_at, site_at, two_paths

pytestmark = pytest.mark.usefixtures(plain_git.__name__)


def _finished(fixture: TwoPaths) -> str:
    """Run the plan from D to T to its end and give its plan id."""
    site = site_at(fixture.folder)
    done = begin_plan(site, fixture.plan)
    assert isinstance(done, Replayed) and done.finished, done
    (plan_id,) = {report.plan_id for report in _listed(fixture.folder).slots}
    return plan_id


def _listed(folder: Path) -> RecoveredSlots:
    found = list_slots(site_at(folder))
    assert isinstance(found, RecoveredSlots), found
    return found


def test_recovered_list_names_each_slot_with_its_path_direction_start_and_holder_after_the_intent_is_gone(
    tmp_path: Path,
) -> None:
    fixture = two_paths(tmp_path)
    _finished(fixture)
    site = site_at(fixture.folder)
    assert site.store.repo.references.get(site.state.ref("intent")) is None

    listed = _listed(fixture.folder)

    assert [
        (report.path, report.direction.value, report.start, report.start_held_by, report.equals_start)
        for report in listed.slots
    ] == [
        (A, "resume", str(blob(EA)), str(fixture.d), True),
        (B, "resume", str(blob(EB)), str(fixture.d), True),
    ]
    assert [report.only_copy for report in listed.slots] == [False, False]
    assert listed.total_bytes == len(EA) + len(EB)


def test_recovered_clear_of_one_plan_removes_only_that_plan_s_slots_and_their_records(tmp_path: Path) -> None:
    fixture = two_paths(tmp_path)
    first = _finished(fixture)
    back = Plan(
        PlanKind.restore,
        new_ulid(),
        fixture.t,
        fixture.d,
        [PlanStep(A, blob(TA), blob(EA), MODE, MODE), PlanStep(B, blob(TB), blob(EB), MODE, MODE)],
    )
    assert isinstance(begin_plan(site_at(fixture.folder), back), Replayed)
    kept = [report for report in _listed(fixture.folder).slots if report.plan_id != first]
    recovered = fixture.folder / ".benchhand/recovered"

    cleared = clear_slots(site_at(fixture.folder), first)

    assert isinstance(cleared, RecoveredSlots)
    assert {report.plan_id for report in cleared.slots} == {first}
    assert not (recovered / first).exists()
    assert _listed(fixture.folder).slots == kept
    (second,) = {report.plan_id for report in kept}
    assert sorted(path.name for path in (recovered / second).iterdir()) == sorted(
        name
        for report in kept
        for name in (report.attempt, f"{report.attempt}.json", f"{report.attempt}.check.json")
    )


def test_recovered_clear_is_refused_while_a_plan_is_interrupted_and_deletes_nothing(tmp_path: Path) -> None:
    fixture = two_paths(tmp_path)
    killed_at(fixture, f"installed({A})")
    before = snapshot(fixture.folder)

    refused = clear_slots(site_at(fixture.folder), None)

    assert isinstance(refused, Finding) and refused.code == "write.interrupted"
    assert snapshot(fixture.folder) == before


def _newer_intent(fixture: TwoPaths) -> None:
    """``<W>/intent`` naming a commit whose ``intent.json`` declares a newer format version."""
    site = site_at(fixture.folder)
    repo = site.store.repo
    data = json.dumps({"format": "benchhand.intent/2", "plan": []}).encode()
    builder = repo.TreeBuilder()
    builder.insert("intent.json", repo.create_blob(data), pygit2.enums.FileMode.BLOB)
    signature = pygit2.Signature("Test", "test@example.invalid", 1767225600, 0)
    commit = repo.create_commit(None, signature, signature, "intent", builder.write(), [fixture.d, fixture.t])
    create_ref(site.store, site.state.ref("intent"), commit)


def test_an_intent_with_a_newer_format_version_gives_format_unknown_on_open_and_nothing_moves(
    tmp_path: Path,
) -> None:
    fixture = two_paths(tmp_path)
    _newer_intent(fixture)
    before = snapshot(fixture.folder)

    opened = open_project(fixture.folder)
    replays = [replay(site_at(fixture.folder), direction) for direction in (RESUME, ABORT)]

    assert isinstance(opened, Refused) and opened.finding.code == "store.format_unknown"
    assert "'benchhand.intent/2'" in opened.finding.message
    assert [found.code for found in replays if isinstance(found, Finding)] == ["store.format_unknown"] * 2
    assert snapshot(fixture.folder) == before


def test_a_slot_record_with_a_newer_format_version_stops_the_replay_before_anything_moves(
    tmp_path: Path,
) -> None:
    fixture = two_paths(tmp_path)
    killed_at(fixture, f"checked({A})")
    (record,) = (fixture.folder / ".benchhand/recovered").glob("*/*.check.json")
    record.write_text(json.dumps({"format": "benchhand.slot-check/2"}))
    before = snapshot(fixture.folder)

    found = replay(site_at(fixture.folder), RESUME)

    assert isinstance(found, Finding) and found.code == "store.format_unknown"
    assert snapshot(fixture.folder) == before
