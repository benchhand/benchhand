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

from .support import FIRST_PART, SECOND_PART, candidate, confirmed, cpart, evaluation, step, write_record
from .test_assess import STIFFNESS, STRENGTH, bracket, machined, printed, ready_use_case, set_question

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
    with WriteBoundary(root, RecordStoreDecisionWriter()).write([SELECTION]) as session:
        return SelectionRefresh(root, lambda: TODAY).confirm(
            design(), digest, part=FIRST_PART, candidate=candidate, lock=session.lock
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
        return session.commit(confirmation.decision, confirmation.effects, expect_id=confirmation.decision.id)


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


RECHECK = {"from": "layout", "to": "specify", "impact": "ab" * 32}
NOT_APPROVING = {
    "a recheck record": {
        "status": "accepted",
        "decision_makers": ["benchhand flow engine"],
        "recheck": RECHECK,
    },
    "a proposed decision": {"status": "proposed"},
}


@pytest.mark.parametrize("decision", sorted(NOT_APPROVING))
def test_a_decision_that_does_not_approve_confirms_no_selection(ready: Path, decision: str) -> None:
    """The confirmed selection cites its decision as the intent gate's credit (`record.selection.decision`), so a
    recheck record or a decision not accepted is refused before anything is read (spec 013, FR-043)."""
    fields = {"id": "DR-001", "kind": "design", "title": TITLE, "date": "2031-02-03"} | NOT_APPROVING[
        decision
    ]
    citing = Decision(slug_of(TITLE), DesignDecision.model_validate(fields), BODY)
    review = reviewed(ready)
    before = tree(ready)
    with WriteBoundary(ready, RecordStoreDecisionWriter()).write([SELECTION]) as session:
        confirmation = SelectionRefresh(ready, lambda: TODAY).confirm(
            citing, review, part=FIRST_PART, candidate="machined", lock=session.lock
        )

    refused(ready, confirmation, "decision.not_approving", before)
    assert [(f.path, f.pointer) for f in confirmation.findings] == [(SELECTION, "/assessment/decision")]
    assert not (ready / DECISION_FILE).exists()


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


def test_a_deleted_selection_yaml_after_review_gives_confirm_stale_not_record_missing(ready: Path) -> None:
    review = reviewed(ready)
    (ready / SELECTION).unlink()
    before = tree(ready)

    confirmation = confirm(ready, review)

    assert [f.code for f in confirmation.findings] == ["selection.confirm_stale"]
    assert confirmation.decision is None
    assert confirmation.effects == {}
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


# --- every final role is eligible under every part (FR-009) ---------------------------------------------------


def both_parts(ident: str, second: str) -> dict[str, Any]:
    """A candidate for both parts: it passes the strength requirement of the first and `second` the stiffness
    requirement of the second."""
    return candidate(
        ident,
        [
            cpart(FIRST_PART, "tst_metal_h", step("cnc", "tst_mill", "outsourced")),
            cpart(SECOND_PART, "tst_metal_h", step("cnc", "tst_mill", "outsourced")),
        ],
        evaluations=[evaluation("REQ-001", "pass", STRENGTH), evaluation("REQ-002", second, STIFFNESS)],
    )


@pytest.mark.parametrize(
    ("second", "status"),
    [("fail", "eliminated"), ("unknown", "conditional")],
    ids=["eliminated", "conditional"],
)
def test_a_candidate_final_on_one_part_and_not_final_on_another_is_not_a_final_primary(
    ready: Path, second: str, status: str
) -> None:
    write_record(ready, bracket(machined("machined", FIRST_PART, "pass"), both_parts("both", second)))
    ready_use_case(ready)
    before = tree(ready)

    confirmation = confirm(ready, candidate="both")

    refused(ready, confirmation, "selection.confirm_ineligible", before)
    assert confirmation.findings[0].message == (
        f"the final primary both can't be recorded: its status under LMP-0002 is {status}, not final"
    )


def recommended(status: str, **roles: str) -> dict[str, Any]:
    return {
        "status": "assessed",
        "recommendation": {
            "status": status,
            "reasons": ["TST: the old reason"],
            "limits": ["TST: old limits"],
            "what_would_change": ["TST: old change"],
        }
        | roles,
    }


def ends_in(root: Path, end_use: str, status: str = "conditional") -> None:
    write_record(
        root,
        bracket(
            machined("machined", FIRST_PART, "pass"),
            printed("final_alt", FIRST_PART, "pass"),
            printed("unknown_result", FIRST_PART, "unknown"),
            printed("eliminated", FIRST_PART, "fail"),
            **recommended(status, primary="machined", end_use=end_use),
        ),
    )
    ready_use_case(root)


@pytest.mark.parametrize(
    ("end_use", "status"), [("unknown_result", "conditional"), ("eliminated", "eliminated")]
)
def test_a_kept_end_use_that_is_not_final_is_not_promoted_to_a_final_choice(
    ready: Path, end_use: str, status: str
) -> None:
    ends_in(ready, end_use)
    before = tree(ready)

    confirmation = confirm(ready)

    assert [f.code for f in confirmation.findings][0] == "selection.confirm_ineligible"
    assert confirmation.findings[0].message == (
        f"the final end use {end_use} can't be recorded: its status under LMP-0001 is {status}, not final"
    )
    assert confirmation.findings[0].pointer == "/recommendation/end_use"
    assert (confirmation.decision, dict(confirmation.effects)) == (None, {})
    assert tree(ready) == before


def test_a_kept_end_use_that_is_final_stays_in_the_confirmed_recommendation(ready: Path) -> None:
    ends_in(ready, "final_alt")

    confirmation = confirm(ready)

    assert confirmation.confirmed is True
    recommendation = yaml.safe_load(confirmation.effects[SELECTION])["recommendation"]
    assert (recommendation["status"], recommendation["primary"], recommendation["end_use"]) == (
        "final",
        "machined",
        "final_alt",
    )


# --- one lock from the validation through the publication ------------------------------------------------------


def design_files(root: Path) -> list[str]:
    return sorted(p.relative_to(root).as_posix() for p in (root / "design").rglob("*.yaml"))


def test_an_input_that_changes_between_confirm_and_commit_is_refused_by_the_commits_own_recheck(
    ready: Path,
) -> None:
    with WriteBoundary(ready, RecordStoreDecisionWriter()).write(design_files(ready)) as session:
        confirmation = SelectionRefresh(ready, lambda: TODAY).confirm(
            design(), reviewed(ready), part=FIRST_PART, candidate="machined", lock=session.lock
        )
        assert confirmation.confirmed is True
        assert confirmation.decision is not None
        change_input(ready)
        after_edit = tree(ready)

        outcome = session.commit(
            confirmation.decision, confirmation.effects, expect_id=confirmation.decision.id
        )

    assert outcome.decision_id is None
    assert {f.code for f in outcome.findings} == {"flow.write.conflict"}
    assert "design/requirements.yaml" in {f.path for f in outcome.findings}
    assert tree(ready) == after_edit
    assert not (ready / DECISION_FILE).exists()


def test_a_decision_id_other_than_the_one_the_effect_cites_is_refused(ready: Path) -> None:
    with WriteBoundary(ready, RecordStoreDecisionWriter()).write([SELECTION]) as session:
        confirmation = SelectionRefresh(ready, lambda: TODAY).confirm(
            design(), reviewed(ready), part=FIRST_PART, candidate="machined", lock=session.lock
        )
        assert confirmation.decision is not None and confirmation.decision.id == "DR-011"
        taken = ready / "design/decisions/DR-011-added-by-an-editor.md"
        taken.write_text("# added by an editor\n", encoding="utf-8")
        after_edit = tree(ready)

        outcome = session.commit(confirmation.decision, confirmation.effects, expect_id="DR-011")

    assert outcome.decision_id is None
    [finding] = outcome.findings
    assert finding.code == "flow.write.conflict"
    assert (
        finding.message
        == "the decision id the transaction allocated is not the one the effects were made for"
    )
    assert tree(ready) == after_edit
    assert selection_data(ready)["status"] == "assessed"


# --- the eliminated recorded choice is carried -----------------------------------------------------------------


def old_choice_eliminated(root: Path) -> None:
    write_record(
        root,
        bracket(
            machined("machined", FIRST_PART, "pass"),
            printed("old_choice", FIRST_PART, "fail"),
            **confirmed("old_choice"),
        ),
    )
    ready_use_case(root)


def test_the_eliminated_recorded_choice_is_carried_and_does_not_block_its_replacement(ready: Path) -> None:
    old_choice_eliminated(ready)

    confirmation = confirm(ready)

    assert confirmation.confirmed is True
    [finding] = confirmation.findings
    assert (finding.code, finding.pointer, finding.subject) == (
        "selection.choice_eliminated",
        "/recommendation/primary",
        "old_choice",
    )
    assert publish(ready, confirmation).written
    assert selection_data(ready)["recommendation"]["primary"] == "machined"


def test_the_eliminated_recorded_choice_is_carried_on_a_stale_refusal(ready: Path) -> None:
    old_choice_eliminated(ready)
    review = reviewed(ready)
    change_input(ready)

    confirmation = confirm(ready, review)

    assert [f.code for f in confirmation.findings] == [
        "selection.confirm_stale",
        "selection.choice_eliminated",
    ]
    assert (confirmation.decision, dict(confirmation.effects)) == (None, {})


def test_the_eliminated_recorded_choice_is_carried_on_an_ineligible_refusal(ready: Path) -> None:
    old_choice_eliminated(ready)

    confirmation = confirm(ready, candidate="old_choice")

    assert [f.code for f in confirmation.findings] == [
        "selection.confirm_ineligible",
        "selection.choice_eliminated",
    ]
    assert (confirmation.decision, dict(confirmation.effects)) == (None, {})


# --- the rationale belongs to the chosen candidate --------------------------------------------------------------


def reasons_of(confirmation: Confirmation) -> list[str]:
    return yaml.safe_load(confirmation.effects[SELECTION])["recommendation"]["reasons"]


def test_a_candidate_other_than_the_ranked_primary_gets_a_reason_that_cites_the_decision(ready: Path) -> None:
    confirmation = confirm(ready, candidate="printed")

    assert reasons_of(confirmation) == [
        "printed was chosen by the user in DR-011, after reviewing the assessment report"
    ]
    assert reasons_of(confirm(ready)) == ["machined meets every mandatory constraint it was assessed against"]


def test_a_recorded_rationale_is_kept_only_for_the_candidate_it_was_recorded_for(ready: Path) -> None:
    write_record(
        ready,
        bracket(
            machined("machined", FIRST_PART, "pass"),
            printed("printed", FIRST_PART, "pass"),
            **recommended("conditional", primary="machined"),
        ),
    )
    ready_use_case(ready)

    assert reasons_of(confirm(ready)) == ["TST: the old reason"]
    other = confirm(ready, candidate="printed")
    assert reasons_of(other) == [
        "printed was chosen by the user in DR-011, after reviewing the assessment report"
    ]
    written = yaml.safe_load(other.effects[SELECTION])["recommendation"]
    assert written["limits"] == ["not recorded: see the confirming decision"]
