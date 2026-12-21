# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The selection refresh (spec 013 FR-002 to FR-005, FR-055, FR-069; bead bhn-66wh0).

Each test drives `SelectionRefresh` over the lamp-arm record copied into tmp_path, edited on disk as a user's
change would be. Ported from the prototype's `test_impact.py` class `Selection`:
`a_changed_selection_input_reopens_the_confirmed_choice`, `a_colour_change_keeps_a_confirmed_selection_current`
and `confirming_the_choice_is_no_selection_input`. Every expected value is literal; the file hashes are over
the whole project tree except `.benchhand/`, which holds the lock file the refresh creates.
"""

from __future__ import annotations

import datetime
import fcntl
import hashlib
import os
import threading
import time
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_core.record import store as store_module
from benchhand_core.record.model import Record
from benchhand_core.record.selection import refresh as refresh_module
from benchhand_core.record.selection.digest import input_digest, is_current
from benchhand_core.record.selection.reader import read_typed
from benchhand_core.record.selection.refresh import RefreshKind, RefreshPlan, SelectionRefresh
from benchhand_core.record.store import RecordTransaction, load_record
from benchhand_core.storage import lock as lock_module
from benchhand_core.storage.lock import LOCK_PATH, ProjectLock

from .support import confirmed as confirmed_selection
from .support import write_record
from .test_digest import current_digest, document, edit_yaml, part, record_assessment, selection_yaml
from .test_eligibility import lever

TODAY = datetime.date(2031, 2, 3)
SELECTION = "design/manufacturing/selection.yaml"
PROFILE_REVISION = "manufacturing/materials.yaml"


def make(root: Path) -> SelectionRefresh:
    return SelectionRefresh(root, lambda: TODAY)


def tree(root: Path) -> dict[str, str]:
    return {
        str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(root.rglob("*"))
        if path.is_file() and ".benchhand" not in path.relative_to(root).parts
    }


def change_input(root: Path) -> None:
    """A material profile's revision changes: a selection input (the prototype's `revision = 2`)."""
    document(root, PROFILE_REVISION, lambda data: data["profiles"][0].update(revision=2))


def selection_data(root: Path) -> dict[str, Any]:
    return yaml.safe_load((root / SELECTION).read_text(encoding="utf-8"))


def no_assessment(*_: object) -> None:
    raise AssertionError("the assessment ran")


@pytest.fixture
def assessed(lamp_arm: Path) -> Path:
    record_assessment(lamp_arm)
    return lamp_arm


@pytest.fixture
def confirmed(lamp_arm: Path) -> Path:
    record_assessment(lamp_arm, confirmed=True)
    return lamp_arm


# --- the ported cases ----------------------------------------------------------------------------------------


def test_a_changed_selection_input_reopens_the_confirmed_choice(confirmed: Path) -> None:
    recorded = selection_data(confirmed)["assessment"]["input_sha256"]
    change_input(confirmed)
    before = tree(confirmed)

    result = make(confirmed).refresh()

    assert result.kind is RefreshKind.REOPENED
    assert [finding.code for finding in result.findings] == ["selection.assessment_stale"]
    assert tree(confirmed) == before
    assert selection_data(confirmed)["status"] == "confirmed"
    assert selection_data(confirmed)["assessment"]["input_sha256"] == recorded
    assert is_current(load_record(confirmed)) is False


def test_a_colour_change_keeps_a_confirmed_selection_current(
    confirmed: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(refresh_module, "assess_record", no_assessment)
    part(confirmed, lambda data: data["intent"].update(color="#FF8000"))
    before = tree(confirmed)

    result = make(confirmed).refresh()

    assert (result.kind, result.findings) == (RefreshKind.UNCHANGED, ())
    assert tree(confirmed) == before
    assert is_current(load_record(confirmed)) is True


def test_confirming_the_choice_is_no_selection_input(assessed: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(refresh_module, "assess_record", no_assessment)

    def confirm(data: dict[str, Any]) -> None:
        data["status"] = "confirmed"
        data["assessment"]["decision"] = "DR-001"
        data["recommendation"] = {
            "status": "final",
            "primary": "printed",
            "reasons": ["only candidate"],
            "limits": ["no creep evidence"],
            "what_would_change": ["a stiffer material"],
        }

    selection_yaml(assessed, confirm)

    assert make(assessed).refresh().kind is RefreshKind.UNCHANGED
    assert is_current(load_record(assessed)) is True


# --- the four plans ----------------------------------------------------------------------------------------


def test_a_refresh_with_an_unchanged_digest_writes_nothing_and_runs_no_assessment(
    assessed: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[Record] = []

    def spy(record: Record) -> None:
        calls.append(record)
        no_assessment()

    monkeypatch.setattr(refresh_module, "assess_record", spy)
    before = tree(assessed)

    result = make(assessed).refresh()

    assert result.kind is RefreshKind.UNCHANGED
    assert calls == []
    assert tree(assessed) == before


def test_an_assessed_refresh_writes_only_the_assessment_and_the_status(assessed: Path) -> None:
    change_input(assessed)
    before_tree = tree(assessed)
    before = selection_data(assessed)
    digest = current_digest(assessed)
    assert before["assessment"]["input_sha256"] != digest

    result = make(assessed).refresh()

    after = selection_data(assessed)
    assert result.kind is RefreshKind.ASSESSED
    assert after["status"] == "assessed"
    assert after["assessment"] == {
        "input_sha256": digest,
        "method": "benchhand selection assessment",
        "date": "2031-02-03",
    }
    assert {key: after[key] for key in after if key not in ("assessment", "status")} == {
        key: before[key] for key in before if key not in ("assessment", "status")
    }
    changed = {path for path, sha in tree(assessed).items() if before_tree.get(path) != sha}
    assert changed == {SELECTION}
    assert is_current(load_record(assessed)) is True


def test_an_assessed_refresh_runs_the_assessment_once_on_the_current_record(
    assessed: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    change_input(assessed)
    calls: list[str] = []
    real = refresh_module.assess_record

    def spy(record: Record) -> Any:
        calls.append(input_digest(record))
        return real(record)

    monkeypatch.setattr(refresh_module, "assess_record", spy)

    make(assessed).refresh()

    assert calls == [current_digest(assessed)]


def test_a_reopened_choice_is_never_restamped_by_a_later_refresh(confirmed: Path) -> None:
    change_input(confirmed)
    before = tree(confirmed)

    results = [make(confirmed).refresh().kind for _ in range(2)]

    assert results == [RefreshKind.REOPENED, RefreshKind.REOPENED]
    assert tree(confirmed) == before


def test_with_no_selection_yaml_the_refresh_is_absent_and_writes_no_placeholder(lamp_arm: Path) -> None:
    (lamp_arm / SELECTION).unlink()
    before = tree(lamp_arm)

    result = make(lamp_arm).refresh()

    assert (result.kind, result.findings) == (RefreshKind.ABSENT, ())
    assert tree(lamp_arm) == before
    assert not (lamp_arm / SELECTION).exists()
    assert is_current(load_record(lamp_arm)) is None


def test_a_selection_with_no_candidate_is_absent_and_stays_not_assessed(lamp_arm: Path) -> None:
    """The contract allows `assessed` only with a candidate, so there is nothing to record (fail closed)."""
    assert selection_data(lamp_arm)["candidates"] == []
    before = tree(lamp_arm)

    result = make(lamp_arm).refresh()

    assert result.kind is RefreshKind.ABSENT
    assert tree(lamp_arm) == before
    assert is_current(load_record(lamp_arm)) is None


def test_plan_reads_and_writes_no_file(assessed: Path) -> None:
    change_input(assessed)
    before = tree(assessed)
    record = load_record(assessed)

    plan = make(assessed).plan(record)

    assert plan.kind is RefreshKind.ASSESSED
    assert plan.status == "assessed"
    assert tree(assessed) == before
    assert not (assessed / LOCK_PATH).exists()


# --- the project lock -----------------------------------------------------------------------------------


def lock_is_held_elsewhere(root: Path) -> bool:
    """Whether a second handle on the lock file is refused: the lock is held by this process's first handle."""
    with (root / LOCK_PATH).open("a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        fcntl.flock(handle, fcntl.LOCK_UN)
        return False


def watch_writes(monkeypatch: pytest.MonkeyPatch, root: Path) -> list[bool]:
    """For each record write the refresh stages, whether the project lock was held at that moment."""
    held: list[bool] = []
    real = RecordTransaction.write

    def spy(self: RecordTransaction, path: str, text: str) -> None:
        held.append(lock_is_held_elsewhere(root))
        real(self, path, text)

    monkeypatch.setattr(RecordTransaction, "write", spy)
    return held


def test_the_refresh_writes_only_while_the_project_lock_is_held(
    assessed: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    change_input(assessed)
    held = watch_writes(monkeypatch, assessed)

    make(assessed).refresh()

    assert held == [True]
    assert lock_is_held_elsewhere(assessed) is False  # and it is released afterwards


def test_apply_takes_the_project_lock_for_its_write(assessed: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    change_input(assessed)
    held = watch_writes(monkeypatch, assessed)
    refresher = make(assessed)
    plan = refresher.plan(load_record(assessed))
    (assessed / LOCK_PATH).parent.mkdir(exist_ok=True)
    (assessed / LOCK_PATH).touch()

    result = refresher.apply(plan)

    assert result.kind is RefreshKind.ASSESSED
    assert held == [True]
    assert selection_data(assessed)["assessment"]["input_sha256"] == current_digest(assessed)


def test_apply_inside_a_lock_the_caller_holds_takes_no_second_lock(assessed: Path) -> None:
    change_input(assessed)
    refresher = make(assessed)
    plan = refresher.plan(load_record(assessed))

    with ProjectLock.hold(assessed) as held:
        result = refresher.apply(plan, held)

    assert result.kind is RefreshKind.ASSESSED


def test_apply_refuses_a_plan_whose_selection_changed_since_it_was_planned(assessed: Path) -> None:
    change_input(assessed)
    refresher = make(assessed)
    plan = refresher.plan(load_record(assessed))
    selection_yaml(assessed, lambda data: data["candidates"][0].update(title="Another title"))
    before = tree(assessed)

    result = refresher.apply(plan)

    assert result.kind is RefreshKind.REFUSED
    assert [finding.code for finding in result.findings] == ["selection.refresh_conflict"]
    assert tree(assessed) == before


def test_apply_refuses_an_unchanged_plan_when_only_a_material_input_changed_since(assessed: Path) -> None:
    refresher = make(assessed)
    plan = refresher.plan(load_record(assessed))
    assert plan.kind is RefreshKind.UNCHANGED
    change_input(assessed)
    before = tree(assessed)

    result = refresher.apply(plan)

    assert result.kind is RefreshKind.REFUSED
    assert [finding.code for finding in result.findings] == ["selection.refresh_conflict"]
    assert tree(assessed) == before


def test_apply_refuses_an_assessed_plan_when_only_a_material_input_changed_since(assessed: Path) -> None:
    change_input(assessed)
    refresher = make(assessed)
    plan = refresher.plan(load_record(assessed))
    document(assessed, PROFILE_REVISION, lambda data: data["profiles"][0].update(revision=3))
    before = tree(assessed)

    result = refresher.apply(plan)

    assert result.kind is RefreshKind.REFUSED
    assert tree(assessed) == before


def test_apply_refuses_when_an_editor_saved_selection_yaml_after_the_plan_read_it(assessed: Path) -> None:
    """A save that changes no parsed value (a comment) still changes the bytes the plan read."""
    change_input(assessed)
    refresher = make(assessed)
    plan = refresher.plan(load_record(assessed))
    path = assessed / SELECTION
    path.write_text("# saved by an editor\n" + path.read_text(encoding="utf-8"), encoding="utf-8")
    before = tree(assessed)

    result = refresher.apply(plan)

    assert result.kind is RefreshKind.REFUSED
    assert [finding.code for finding in result.findings] == ["selection.refresh_conflict"]
    assert tree(assessed) == before


def test_a_commit_that_is_installed_but_unconfirmed_is_assessed_with_the_durability_finding(
    assessed: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = store_module._commit

    def unconfirmed(folder: Path, discard: str) -> None:
        real(folder, discard)
        raise store_module.RecordTransactionError(
            store_module.TXN_JOURNAL, "not known to be on disk", code=store_module.COMMIT_UNCONFIRMED
        )

    monkeypatch.setattr(store_module, "_commit", unconfirmed)
    change_input(assessed)

    result = make(assessed).refresh()

    assert result.kind is RefreshKind.ASSESSED
    assert [finding.code for finding in result.findings] == ["record.commit_unconfirmed"]
    assert selection_data(assessed)["assessment"]["input_sha256"] == current_digest(assessed)


# --- an eliminated final choice (FR-054) ---------------------------------------------------------------------


def test_a_confirmed_choice_that_became_eliminated_reopens_with_the_blocking_finding(lamp_arm: Path) -> None:
    fixture = lever()
    fixture.selection = confirmed_selection("cheap_unsafe")
    write_record(lamp_arm, fixture)
    before = tree(lamp_arm)

    result = make(lamp_arm).refresh()

    assert result.kind is RefreshKind.REOPENED
    assert [finding.code for finding in result.findings] == [
        "selection.assessment_stale",
        "selection.choice_eliminated",
    ]
    assert tree(lamp_arm) == before
    assert selection_data(lamp_arm)["status"] == "confirmed"


def test_an_assessed_selection_with_an_eliminated_final_choice_carries_the_blocking_finding(
    lamp_arm: Path,
) -> None:
    fixture = lever()
    fixture.selection = confirmed_selection("cheap_unsafe") | {"status": "assessed"}
    write_record(lamp_arm, fixture)

    result = make(lamp_arm).refresh()

    assert result.kind is RefreshKind.ASSESSED
    assert [finding.code for finding in result.findings] == ["selection.choice_eliminated"]
    assert selection_data(lamp_arm)["assessment"]["input_sha256"] == current_digest(lamp_arm)

    before = tree(lamp_arm)
    again = make(lamp_arm).refresh()

    assert again.kind is RefreshKind.UNCHANGED
    assert [finding.code for finding in again.findings] == ["selection.choice_eliminated"]
    assert tree(lamp_arm) == before


def test_a_refresh_racing_a_second_writer_is_serialised_by_the_lock(assessed: Path) -> None:
    """A second writer holds the project lock and edits a selection input. The refresh waits for it, then
    reads the record as the writer left it, so the digest it records is that of the final state."""
    change_input(assessed)
    results: list[RefreshPlan] = []

    with ProjectLock.hold(assessed):
        worker = threading.Thread(target=lambda: results.append(make(assessed).refresh()))
        worker.start()
        time.sleep(0.3)  # real time: proves the refresh does not finish while the project lock is held
        assert worker.is_alive()
        assert results == []
        selection_yaml(assessed, lambda data: data["candidates"][0].update(title="Second writer's title"))
    worker.join(timeout=10)

    assert [result.kind for result in results] == [RefreshKind.ASSESSED]
    after = selection_data(assessed)
    assert after["candidates"][0]["title"] == "Second writer's title"
    assert after["assessment"]["input_sha256"] == current_digest(assessed)
    assert is_current(load_record(assessed)) is True


# --- a refused refresh (FR-055, FR-069) ----------------------------------------------------------------


def hold_the_lock_past_its_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(lock_module, "LOCK_WAIT_SECONDS", 0.2)


def test_a_refused_refresh_on_a_current_selection_leaves_the_currency_fact_true(
    assessed: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hold_the_lock_past_its_wait(monkeypatch)
    before = tree(assessed)

    with ProjectLock.hold(assessed):
        result = make(assessed).refresh()

    assert result.kind is RefreshKind.REFUSED
    assert [finding.code for finding in result.findings] == ["record.busy"]
    assert tree(assessed) == before
    assert is_current(load_record(assessed)) is True


def test_a_refused_refresh_after_a_changed_input_leaves_the_currency_fact_false_and_a_repeat_assesses(
    assessed: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hold_the_lock_past_its_wait(monkeypatch)
    change_input(assessed)
    advance = tree(assessed)  # the committed advance: the record as it stands when the refresh runs

    with ProjectLock.hold(assessed):
        refused = make(assessed).refresh()

    assert refused.kind is RefreshKind.REFUSED
    assert tree(assessed) == advance
    assert is_current(load_record(assessed)) is False

    repeated = make(assessed).refresh()

    assert repeated.kind is RefreshKind.ASSESSED
    assert is_current(load_record(assessed)) is True


def test_a_refresh_refused_on_a_record_that_fails_its_schema_has_no_currency_fact_and_a_repeat_assesses(
    assessed: Path,
) -> None:
    def break_part(data: dict[str, Any]) -> None:
        data["intent"]["material_profile"] = ["petg", "petg_carbon"]

    original = (assessed / "design/parts/LMP-0001/part.yaml").read_text(encoding="utf-8")
    edit_yaml(assessed / "design/parts/LMP-0001/part.yaml", break_part)
    before = tree(assessed)

    refused = make(assessed).refresh()

    assert refused.kind is RefreshKind.REFUSED
    assert [finding.code for finding in refused.findings] == ["record.schema"]
    assert refused.findings[0].path == "design/parts/LMP-0001/part.yaml"
    assert tree(assessed) == before
    assert read_typed(assessed).record is None  # the current digest can't be computed: the fact is absent

    (assessed / "design/parts/LMP-0001/part.yaml").write_text(original, encoding="utf-8")
    change_input(assessed)

    assert make(assessed).refresh().kind is RefreshKind.ASSESSED


# --- cost -------------------------------------------------------------------------------------------------

# The plan's 500 ms budget for a refresh after a changed input, on a development machine (300 ms measured on the
# lamp-arm record). A shared CI runner measures slower, so CI checks the budget scaled as test_compare does.
REFRESH_BUDGET_SECONDS = 0.5
CI_RUNNER_FACTOR = 6


def test_a_refresh_after_a_changed_input_runs_under_500_ms(assessed: Path, record_property: Any) -> None:
    """Best of three, each after a fresh change, by CPU time as `test_compare` measures its budget: the full
    check runs the suite in parallel, and a wall-clock reading then measures the load."""
    refresher = make(assessed)
    runs: list[tuple[float, float]] = []
    for revision in (2, 3, 4):
        document(
            assessed,
            PROFILE_REVISION,
            lambda data, revision=revision: data["profiles"][0].update(revision=revision),
        )
        wall, cpu = time.perf_counter(), time.process_time()
        result = refresher.refresh()
        runs.append((time.process_time() - cpu, time.perf_counter() - wall))
        assert result.kind is RefreshKind.ASSESSED

    best_cpu, best_wall = min(cpu for cpu, _ in runs), min(wall for _, wall in runs)
    record_property("refresh_after_change_cpu_ms", round(best_cpu * 1000, 1))
    record_property("refresh_after_change_wall_ms", round(best_wall * 1000, 1))
    print(
        f"refresh after a changed input (lamp-arm): best of 3 {best_cpu * 1000:.1f} ms CPU, {best_wall * 1000:.1f} ms wall"
    )
    assert best_cpu < REFRESH_BUDGET_SECONDS * (CI_RUNNER_FACTOR if os.environ.get("CI") else 1)
