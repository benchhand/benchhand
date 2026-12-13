# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The selection confirmation (spec 013 FR-046, FR-049 to FR-051, FR-054, FR-068, FR-069; bead bhn-u4uad).

Each test drives `SelectionRefresh.confirm` over the lamp-arm record copied into tmp_path, edited on disk as a
user's change would be, and publishes the write through the real `WriteBoundary`. A refusal is checked by the
bytes of the whole project tree, but for `.benchhand/`, which holds the lock file. Ported from the prototype:
`test_selection.py` `an_unassessed_use_case_allows_only_a_conditional_report`, whose feasible candidate gets no
write while the use case is unassessed. Every expected value is literal; the decisions of the lamp-arm record
are DR-001 to DR-010, so the decision a confirmation writes is DR-011.
"""

from __future__ import annotations

import datetime
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_contracts.models.record.decision_schema import DesignDecision
from benchhand_core.flow.boundary import WriteBoundary
from benchhand_core.flow.decisions import RecordStoreDecisionWriter, slug_of
from benchhand_core.record.model import Decision
from benchhand_core.record.selection.assess import assess
from benchhand_core.record.selection.digest import is_current
from benchhand_core.record.selection.refresh import Confirmation, SelectionRefresh
from benchhand_core.record.store import load_record

from .support import FIRST_PART, SECOND_PART, write_record
from .test_assess import STIFFNESS, bracket, machined, printed, ready_use_case, set_question

TODAY = datetime.date(2031, 2, 3)
SELECTION = "design/manufacturing/selection.yaml"
DECISION_FILE = "design/decisions/DR-011-confirm-the-machined-bracket.md"
TITLE = "Confirm the machined bracket"
BODY = "# Confirm the machined bracket\n\nThe user reviewed the assessment report and chose it.\n"


def tree(root: Path) -> dict[str, bytes]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file() and ".benchhand" not in path.relative_to(root).parts
    }


def design() -> Decision:
    """A design decision; its id is a placeholder, which the confirmation replaces with the one it will get."""
    fields = {"id": "DR-001", "kind": "design", "title": TITLE, "date": "2031-02-03", "status": "accepted"}
    return Decision(slug_of(TITLE), DesignDecision.model_validate(fields), BODY)


def reviewed(root: Path) -> str:
    """The `report_sha256` of the report the user reviews now."""
    run = assess(root)
    assert run.report is not None
    return run.report.report_sha256


def confirm(root: Path, reviewed_sha256: str | None = None, *, candidate: str = "machined") -> Confirmation:
    digest = reviewed(root) if reviewed_sha256 is None else reviewed_sha256
    return SelectionRefresh(root, lambda: TODAY).confirm(
        design(), digest, part=FIRST_PART, candidate=candidate
    )


def selection_data(root: Path) -> dict[str, Any]:
    return yaml.safe_load((root / SELECTION).read_text(encoding="utf-8"))


def change_input(root: Path) -> None:
    """A requirement's text changes: a selection input."""
    path = root / "design/requirements.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["requirements"][0]["text"] = "TST requirement REQ-001, reworded"
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


@pytest.fixture
def ready(lamp_arm: Path) -> Path:
    """A final machined candidate for the first part, a ready use case and an unrecorded recommendation."""
    write_record(
        lamp_arm,
        bracket(
            machined("machined", FIRST_PART, "pass"),
            printed("printed", FIRST_PART, "pass"),
            machined("elsewhere", SECOND_PART, "pass", crit=STIFFNESS),
        ),
    )
    ready_use_case(lamp_arm)
    return lamp_arm


def publish(root: Path, confirmation: Confirmation) -> Any:
    """The write boundary's one commit of the confirmation, as the design-decision tool makes it."""
    assert confirmation.decision is not None
    with WriteBoundary(root, RecordStoreDecisionWriter()).write([SELECTION]) as session:
        return session.commit(confirmation.decision, confirmation.effects)


# --- the confirmed write ---------------------------------------------------------------------------------------


def test_a_matching_digest_gives_the_confirmed_write(ready: Path) -> None:
    before = tree(ready)
    report = assess(ready).report
    assert report is not None

    confirmation = confirm(ready, report.report_sha256)

    assert confirmation.findings == ()
    assert confirmation.decision is not None
    assert confirmation.decision.id == "DR-011"
    assert tree(ready) == before, "confirm writes nothing itself"
    written = yaml.safe_load(confirmation.effects[SELECTION])
    assert written["status"] == "confirmed"
    assert written["assessment"] == {
        "input_sha256": report.input_sha256,
        "method": "benchhand selection assessment",
        "date": "2031-02-03",
        "decision": "DR-011",
    }
    assert written["recommendation"]["status"] == "final"
    assert written["recommendation"]["primary"] == "machined"
    assert list(confirmation.effects) == [SELECTION]


def test_through_the_write_boundary_the_decision_and_selection_yaml_land_together(ready: Path) -> None:
    confirmation = confirm(ready)

    outcome = publish(ready, confirmation)

    assert (outcome.decision_id, outcome.findings) == ("DR-011", ())
    assert (ready / DECISION_FILE).is_file()
    data = selection_data(ready)
    assert (data["status"], data["assessment"]["decision"]) == ("confirmed", "DR-011")
    assert "id: DR-011" in (ready / DECISION_FILE).read_text(encoding="utf-8")


def test_after_a_confirm_the_selection_is_current(ready: Path) -> None:
    assert publish(ready, confirm(ready)).written

    assert is_current(load_record(ready)) is True


def test_the_report_digest_assess_gives_is_the_one_confirm_recomputes(ready: Path) -> None:
    digest = reviewed(ready)

    assert confirm(ready, digest).confirmed is True
    assert confirm(ready, digest[:-1] + ("0" if digest[-1] != "0" else "1")).confirmed is False


def test_a_candidate_other_than_the_recommended_primary_can_be_confirmed(ready: Path) -> None:
    confirmation = confirm(ready, candidate="printed")

    assert confirmation.confirmed is True
    assert yaml.safe_load(confirmation.effects[SELECTION])["recommendation"]["primary"] == "printed"


# --- the refusals ----------------------------------------------------------------------------------------------


def refused(root: Path, confirmation: Confirmation, code: str, before: dict[str, bytes]) -> None:
    assert [f.code for f in confirmation.findings] == [code]
    assert (confirmation.decision, dict(confirmation.effects)) == (None, {})
    assert tree(root) == before


def test_a_changed_input_gives_confirm_stale_and_leaves_the_tree_as_it_was(ready: Path) -> None:
    review = reviewed(ready)
    change_input(ready)
    before = tree(ready)

    refused(ready, confirm(ready, review), "selection.confirm_stale", before)


def test_an_eliminated_chosen_candidate_gives_confirm_ineligible(ready: Path) -> None:
    write_record(
        ready, bracket(machined("machined", FIRST_PART, "fail"), printed("printed", FIRST_PART, "pass"))
    )
    ready_use_case(ready)
    before = tree(ready)

    refused(ready, confirm(ready), "selection.confirm_ineligible", before)


@pytest.mark.parametrize(
    ("candidate", "why"),
    [
        ("unknown_result", "its status is conditional, not final"),
        ("eliminated", "its status is eliminated, not final"),
        ("not_listed", "the report doesn't list it under that part"),
        ("elsewhere", "the report doesn't list it under that part"),
    ],
    ids=["conditional", "eliminated", "unlisted", "another part's"],
)
def test_a_candidate_that_is_not_final_under_the_part_is_ineligible(
    ready: Path, candidate: str, why: str
) -> None:
    write_record(
        ready,
        bracket(
            machined("machined", FIRST_PART, "pass"),
            printed("unknown_result", FIRST_PART, "unknown"),
            printed("eliminated", FIRST_PART, "fail"),
            machined("elsewhere", SECOND_PART, "pass", crit=STIFFNESS),
        ),
    )
    ready_use_case(ready)
    before = tree(ready)

    confirmation = confirm(ready, candidate=candidate)

    refused(ready, confirmation, "selection.confirm_ineligible", before)
    assert confirmation.findings[0].message == f"{candidate} can't be confirmed for LMP-0001: {why}"


def test_an_unassessed_use_case_allows_only_a_conditional_report_so_no_confirmation(lamp_arm: Path) -> None:
    """`test_selection.py` lines 126 to 139: the feasible print under an unassessed use case, with the matching
    reviewed digest, gets no write."""
    write_record(lamp_arm, bracket(printed("convenient_print", FIRST_PART, "pass")))
    before = tree(lamp_arm)

    confirmation = confirm(lamp_arm, candidate="convenient_print")

    refused(lamp_arm, confirmation, "selection.confirm_ineligible", before)
    assert "conditional" in confirmation.findings[0].message


@pytest.mark.parametrize("flag", ["material_to_choice", "safety_relevant"])
def test_an_open_question_material_to_the_choice_or_safety_refuses_the_confirmation(
    ready: Path, flag: str
) -> None:
    set_question(ready, "Q-003", **{flag: True})
    before = tree(ready)

    refused(ready, confirm(ready), "selection.confirm_ineligible", before)


def test_a_refused_confirmation_leaves_the_boundary_with_neither_write(ready: Path) -> None:
    review = reviewed(ready)
    change_input(ready)
    before = tree(ready)
    with WriteBoundary(ready, RecordStoreDecisionWriter()).write([SELECTION]) as session:
        confirmation = SelectionRefresh(ready, lambda: TODAY).confirm(
            design(), review, part=FIRST_PART, candidate="machined", lock=session.lock
        )
        assert [f.code for f in confirmation.findings] == ["selection.confirm_stale"]
    assert tree(ready) == before
    assert not (ready / DECISION_FILE).exists()


# --- a reopened selection --------------------------------------------------------------------------------------


def test_a_reopened_selection_is_confirmed_only_on_a_freshly_reviewed_report(ready: Path) -> None:
    assert publish(ready, confirm(ready)).written
    old_review = reviewed(ready)
    change_input(ready)
    assert is_current(load_record(ready)) is False
    before = tree(ready)

    refused(ready, confirm(ready, old_review), "selection.confirm_stale", before)

    fresh = confirm(ready, reviewed(ready))
    assert fresh.confirmed is True
    assert fresh.decision is not None and fresh.decision.id == "DR-012"
    assert publish(ready, fresh).decision_id == "DR-012"
    assert is_current(load_record(ready)) is True
    assert selection_data(ready)["assessment"]["decision"] == "DR-012"
