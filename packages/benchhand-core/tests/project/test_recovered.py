# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``recovered list`` and ``recovered clear`` over the slots of finished write plans, and the format dispatch rule on
a write plan's records (design-v8.7 §§3, 5 Write plans, Completion; bead bhn-gp6tx.2) [FI-2, C-40]."""

from __future__ import annotations

import json
import threading
from pathlib import Path

import pygit2
import pytest
from benchhand_contracts import Finding
from benchhand_contracts.models.store.intent_schema import PlanKind
from benchhand_contracts.models.store.recovered_schema import RecoveredSlots
from benchhand_core.project.open import Refused, open_project
from benchhand_core.project.pause import PAUSE_AT, PAUSE_DIR, signal_file
from benchhand_core.project.plan import ABORT, RESUME, Plan, PlanStep, Replayed, begin_plan, replay
from benchhand_core.project.recovered import Recovered, clear_slots, list_slots
from benchhand_core.project.refs import create_ref
from benchhand_core.project.store import new_ulid
from git_support import git, plain_git, snapshot

from .plan_support import EA, EB, MODE, TA, TB, A, B, TwoPaths, blob, killed_at, sha256, site_at, two_paths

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
    assert isinstance(found, Recovered), found
    return found.slots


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
        (A, "resume", sha256(EA), str(fixture.d), True),
        (B, "resume", sha256(EB), str(fixture.d), True),
    ]
    assert [report.only_copy for report in listed.slots] == [False, False]
    assert listed.total_bytes == len(EA) + len(EB)


def test_a_slot_whose_holding_commit_was_pruned_is_listed_as_the_only_copy(tmp_path: Path) -> None:
    fixture = two_paths(tmp_path)
    _finished(fixture)
    assert [report.only_copy for report in _listed(fixture.folder).slots] == [False, False]
    git(fixture.folder, "reflog", "expire", "--expire=now", "--all")
    git(fixture.folder, "gc", "-q", "--prune=now")
    assert site_at(fixture.folder).store.repo.get(fixture.d) is None

    listed = _listed(fixture.folder)

    assert [(report.start_held_by, report.equals_start, report.only_copy) for report in listed.slots] == [
        (str(fixture.d), True, True),
        (str(fixture.d), True, True),
    ]


@pytest.mark.parametrize("point", ["plans.listed", "slots.listed"], ids=["plans", "slots"])
def test_recovered_list_while_clear_deletes_the_slots_it_named_gives_the_slots_that_are_left(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, point: str
) -> None:
    """The clear runs after the list read the plans' names, or a plan's record names."""
    fixture = two_paths(tmp_path)
    plan_id = _finished(fixture)
    pauses = tmp_path / "pauses"
    pauses.mkdir()
    monkeypatch.setenv(PAUSE_DIR, str(pauses))
    monkeypatch.setenv(PAUSE_AT, point)
    site = site_at(fixture.folder)
    outcome: list[object] = []
    lister = threading.Thread(target=lambda: outcome.append(list_slots(site)))
    lister.start()
    ready = signal_file(pauses, point, "ready")
    lister.join(timeout=0)
    while not ready.exists():
        assert lister.is_alive(), outcome
        lister.join(timeout=0.01)
    monkeypatch.delenv(PAUSE_AT)  # the clear below runs unpaused

    cleared = clear_slots(site_at(fixture.folder), plan_id)
    signal_file(pauses, point, "go").write_bytes(b"")
    lister.join()

    assert isinstance(cleared, Recovered) and len(cleared.slots.slots) == 2
    assert outcome == [Recovered(RecoveredSlots(slots=[], total_bytes=0, goals_kept=[]), [])]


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

    assert isinstance(cleared, Recovered)
    assert {report.plan_id for report in cleared.slots.slots} == {first}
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
    data = json.dumps({"format": "benchhand.intent/3", "plan": []}).encode()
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
    assert "'benchhand.intent/3'" in opened.finding.message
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
