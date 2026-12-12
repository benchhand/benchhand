# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The flow engine's decision writer, `FlowDecisionWriter`, through the write boundary (spec 012, AP-1, FR-005 to
FR-008, FR-012, FR-015, FR-032, FR-044, FR-054; bead `bhn-pu2`).

The numbering, naming, directory, refusal, round-trip and index cases are the prototype's
`reference/skills/cad-record/tests/test_decision_records.py`, by the same names, run against the version 3 shape:
a decision is a typed front matter and a body, and `WriteBoundary` gives it its number and writes it with the
index in one record transaction."""

from __future__ import annotations

import datetime
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts.models.record.decision_schema import CarryForward, DesignDecision, GateDecision
from benchhand_core.flow.boundary import WriteBoundary, WriteOutcome
from benchhand_core.flow.decision_index import INDEX_PATH
from benchhand_core.flow.decision_writer import FlowDecisionWriter
from benchhand_core.flow.decisions import DecisionUpdate, slug_of, update_decision
from benchhand_core.flow.findings import CONFLICT
from benchhand_core.record import documents, store
from benchhand_core.record.errors import RecordError
from benchhand_core.record.formats import join_front_matter
from benchhand_core.record.model import Decision, as_json
from benchhand_core.record.store import RecordTransaction

DECISIONS = documents.DECISIONS_DIR
DIGEST = "ab" * 32
DAY = datetime.date(2026, 10, 26).isoformat()
BODY = "# Press-fit pivot pins\n\n## Context and Problem Statement\n\nEach pin has clearance to every part.\n"
EDGE = {"from": "layout", "to": "parts"}
DECLARED = frozenset(
    {("layout_freeze", "layout", "parts")}
)  # the one edge the writers of this module's flow declare


def design(title: str = "Press-fit pivot pins", **front: Any) -> Decision:
    """A design decision; its id is a placeholder, which the boundary replaces with the number it allocates."""
    fields = {"id": "DR-001", "kind": "design", "title": title, "date": DAY, "status": "accepted"} | front
    return Decision(slug_of(title), DesignDecision.model_validate(fields), BODY)


def gate(**front: Any) -> Decision:
    fields = {
        "id": "DR-001",
        "kind": "gate",
        "title": "Layout freeze of v3",
        "date": DAY,
        "status": "approved",
        "gate": "layout_freeze",
        "stage": "layout",
        "version": "v3",
        "transition": EDGE,
        "evidence_sha256": DIGEST,
        "approval": {"channel": "chat", "by": "the user", "quote": "Yes, freeze the layout."},
    } | front
    fields = {key: value for key, value in fields.items() if value is not None}
    return Decision("layout-freeze-of-v3", GateDecision.model_validate(fields), BODY)


def boundary(root: Path, writer: FlowDecisionWriter | None = None) -> WriteBoundary:
    return WriteBoundary(root, writer or FlowDecisionWriter(DECLARED))


def write(root: Path, decision: Decision, writer: FlowDecisionWriter | None = None) -> WriteOutcome:
    with boundary(root, writer).write([]) as session:
        return session.commit(decision, {})


def tree(root: Path) -> dict[str, bytes]:
    """Every file of the project but its state folder `.benchhand/`, by relative path."""
    found = {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }
    return {path: data for path, data in found.items() if not path.startswith(".benchhand/")}


def names(root: Path) -> list[str]:
    return sorted(path.name for path in (root / DECISIONS).glob("DR-*.md"))


def plant(root: Path, file_name: str, decision: Decision) -> None:
    """A decision file put in place by hand, as an editor or an earlier tool would leave it."""
    path = root / DECISIONS / file_name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(join_front_matter(as_json(decision.front), decision.body), encoding="utf-8")


def index_rows(root: Path) -> list[str]:
    return [
        line
        for line in (root / INDEX_PATH).read_text(encoding="utf-8").splitlines()
        if line.startswith("| [DR-")
    ]


@pytest.fixture
def empty(tmp_path: Path) -> Path:
    """A project folder with no record at all."""
    root = tmp_path / "project"
    root.mkdir()
    return root


# --- numbering and naming (FR-006) ---------------------------------------------------------------------------


def test_the_first_record_is_numbered_one_and_named_after_its_title(empty: Path) -> None:
    outcome = write(empty, design())

    assert outcome.findings == () and outcome.decision_id == "DR-001"
    assert (empty / DECISIONS / "DR-001-press-fit-pivot-pins.md").is_file()


def test_numbers_continue_after_the_highest_existing_record(empty: Path) -> None:
    write(empty, design("Use aluminium"))
    second = write(empty, design("Use steel"))
    assert second.decision_id == "DR-002" and names(empty)[-1] == "DR-002-use-steel.md"

    plant(empty, "DR-010-old.md", design("Old", id="DR-010"))
    assert write(empty, design("Use brass")).decision_id == "DR-011"  # a gap is never reused


@pytest.mark.parametrize(
    ("landing", "code"),
    [("DR-001-press-fit-pivot-pins.md", CONFLICT), ("DR-001-other.md", "decision.duplicate")],
    ids=["the decision's own file name", "another file name with the same id"],
)
def test_a_file_that_lands_on_the_allocated_number_after_the_allocation_is_refused_and_stands(
    empty: Path, landing: str, code: str
) -> None:
    """A race, not a requested number: a file lands after the allocation, at the decision's own file name or at
    another name with the same id. The write is refused and the file that landed stands."""
    landed = empty / DECISIONS / landing
    saved = join_front_matter(as_json(design("Saved by hand").front), BODY)

    class Landing(FlowDecisionWriter):
        def render(self, decision: Decision) -> tuple[str, str]:
            landed.parent.mkdir(parents=True, exist_ok=True)
            landed.write_text(saved, encoding="utf-8")
            return super().render(decision)

    outcome = write(empty, design(), Landing())

    assert not outcome.written and [finding.code for finding in outcome.findings] == [code]
    assert names(empty) == [landing] and landed.read_text("utf-8") == saved


def test_an_explicit_number_that_is_taken_is_refused_and_design_decisions_stays_byte_identical(
    empty: Path,
) -> None:
    """The prototype's taken-number case: number 1 is requested while DR-001 exists, through the transaction's
    claim. The refusal leaves the whole decisions folder, the index included, as it was."""
    write(empty, design())
    write(empty, design("Use aluminium"))
    before = tree(empty)

    with pytest.raises(RecordError) as refused, RecordTransaction(empty) as transaction:
        transaction.claim_decision_id("DR-001")

    assert refused.value.code == "decision.duplicate"
    assert tree(empty) == before
    assert INDEX_PATH in before and names(empty) == [
        "DR-001-press-fit-pivot-pins.md",
        "DR-002-use-aluminium.md",
    ]


def test_writing_creates_a_missing_directory(empty: Path) -> None:
    assert not (empty / DECISIONS).exists()

    assert write(empty, design()).written

    assert names(empty) == ["DR-001-press-fit-pivot-pins.md"]


def test_a_number_above_999_is_refused(empty: Path) -> None:
    write(empty, design())
    plant(empty, "DR-999-last.md", design("Last", id="DR-999"))
    before = tree(empty)

    outcome = write(empty, design("One too many"))

    assert not outcome.written and [finding.code for finding in outcome.findings] == [
        "decision.ids_exhausted"
    ]
    assert tree(empty) == before


# --- refusals leave design/decisions/ as it was (FR-007) -----------------------------------------------------

BAD_FRONT: dict[str, Callable[[Decision], Decision]] = {
    "blank title": lambda d: Decision(d.slug, d.front.model_copy(update={"title": "  "}), d.body),
    "date not a date": lambda d: Decision(d.slug, d.front.model_copy(update={"date": "soon"}), d.body),
    "empty chosen options": lambda d: Decision(
        d.slug, d.front.model_copy(update={"chosen_options": []}), d.body
    ),
    "a chosen option twice": lambda d: Decision(
        d.slug, d.front.model_copy(update={"chosen_options": ["Screw clamp", "Screw clamp"]}), d.body
    ),
    "a blank chosen option": lambda d: Decision(
        d.slug, d.front.model_copy(update={"chosen_options": ["Screw clamp", " "]}), d.body
    ),
    "carry-forward with no evidence": lambda d: Decision(
        d.slug,
        d.front.model_copy(update={"carry_forward": CarryForward.model_construct(version="v4", evidence=[])}),
        d.body,
    ),
    "carry-forward evidence twice": lambda d: Decision(
        d.slug,
        d.front.model_copy(
            update={
                "carry_forward": CarryForward.model_construct(version="v4", evidence=["EV-002", "EV-002"])
            }
        ),
        d.body,
    ),
    "slug with upper case": lambda d: Decision("Upper", d.front, d.body),
    "empty slug": lambda d: Decision("", d.front, d.body),
    "slug ending in a dash": lambda d: Decision("x-", d.front, d.body),
    "slug without ASCII letters": lambda d: Decision("\u4e2d\u6587", d.front, d.body),
}


@pytest.mark.parametrize("label", BAD_FRONT)
def test_invalid_input_is_refused_before_anything_is_written(lamp_arm: Path, label: str) -> None:
    decision = BAD_FRONT[label](design())
    before = tree(lamp_arm)

    outcome = write(lamp_arm, decision)

    assert not outcome.written and outcome.decision_id is None
    assert {finding.code for finding in outcome.findings} <= {"record.schema", "decision.file_name"}
    assert outcome.findings and all(finding.path for finding in outcome.findings)
    assert tree(lamp_arm) == before  # design/decisions/, index included, is byte-identical


def test_a_refusal_names_the_field_with_a_code_the_path_and_an_action(lamp_arm: Path) -> None:
    outcome = write(lamp_arm, gate(transition=None))

    (finding,) = outcome.findings
    assert finding.code == "decision.transition_missing"
    assert (
        finding.path is not None
        and finding.path.startswith(f"{DECISIONS}/DR-011-")
        and finding.pointer == "/transition"
    )
    assert finding.action and "transition" in finding.action


# --- a written decision reads back; the index (FR-008, FR-012) ----------------------------------------------


def test_a_written_record_reads_back_equal_to_its_input(empty: Path) -> None:
    inputs = {
        "design": design(
            "Press-fit pivot pins",
            decision_makers=["Sjors", "Ana"],
            consulted=["Machinist"],
            chosen_options=["Press fit"],
        ),
        "gate": gate(),
    }
    for decision in inputs.values():
        outcome = write(empty, decision)
        assert outcome.decision_id is not None
        read = store.read_decision(empty, f"{outcome.decision_id}-{decision.slug}.md")
        wanted = as_json(decision.front) | {"id": outcome.decision_id}
        assert (read.slug, as_json(read.front), read.body) == (decision.slug, wanted, decision.body)


def test_a_design_decision_records_two_chosen_options_and_a_carry_forward_disposition(lamp_arm: Path) -> None:
    """IR-084, FR-018 and FR-019: both fields survive a write and a read, in the order they were given."""
    chosen = design(
        "Clamp the pivot",
        chosen_options=["Spring clamp", "Screw clamp"],
        carry_forward={"version": "v4", "evidence": ["EV-004", "EV-002"]},
    )

    outcome = write(lamp_arm, chosen)

    assert outcome.written and outcome.decision_id == "DR-011"
    read = store.read_decision(lamp_arm, "DR-011-clamp-the-pivot.md")
    front = as_json(read.front)
    assert front["chosen_options"] == ["Spring clamp", "Screw clamp"]
    assert front["carry_forward"] == {"version": "v4", "evidence": ["EV-004", "EV-002"]}
    assert isinstance(read.front, DesignDecision) and read.front.carry_forward is not None
    assert read.front.carry_forward.version == "v4"
    record = store.read_record(lamp_arm)
    assert record.errors == []
    assert as_json(record.decisions["DR-011"].front) == front


def test_each_decision_reads_back_its_own_options_and_carry_forward(empty: Path) -> None:
    write(
        empty,
        design(
            "Clamp the pivot",
            chosen_options=["Screw clamp", "Spring clamp"],
            carry_forward={"version": "v4", "evidence": ["EV-002", "EV-004"]},
        ),
    )
    write(empty, design("Press the pins", chosen_options=["Press fit"]))
    write(empty, design("Glue the cap", carry_forward={"version": "v5", "evidence": ["EV-007"]}))
    write(empty, design("Plain decision"))

    read = {
        decision_id: as_json(store.read_decision(empty, name).front)
        for decision_id, name in zip(("DR-001", "DR-002", "DR-003", "DR-004"), names(empty), strict=True)
    }

    assert read["DR-001"]["chosen_options"] == ["Screw clamp", "Spring clamp"]
    assert read["DR-001"]["carry_forward"] == {"version": "v4", "evidence": ["EV-002", "EV-004"]}
    assert read["DR-002"]["chosen_options"] == ["Press fit"] and "carry_forward" not in read["DR-002"]
    assert "chosen_options" not in read["DR-003"]
    assert read["DR-003"]["carry_forward"] == {"version": "v5", "evidence": ["EV-007"]}
    assert "chosen_options" not in read["DR-004"] and "carry_forward" not in read["DR-004"]


def test_a_retitle_keeps_the_chosen_options_and_the_carry_forward(empty: Path) -> None:
    write(
        empty,
        design(
            "Clamp the pivot",
            chosen_options=["Screw clamp", "Spring clamp"],
            carry_forward={"version": "v4", "evidence": ["EV-002", "EV-004"]},
        ),
    )

    outcome = update_decision(boundary(empty), DecisionUpdate("DR-001", title="Clamp the pivot pin"))

    assert outcome.findings == () and outcome.decision is not None
    front = as_json(store.read_decision(empty, "DR-001-clamp-the-pivot-pin.md").front)
    assert front["title"] == "Clamp the pivot pin"
    assert front["chosen_options"] == ["Screw clamp", "Spring clamp"]
    assert front["carry_forward"] == {"version": "v4", "evidence": ["EV-002", "EV-004"]}


def test_the_index_is_not_read_as_a_record(lamp_arm: Path) -> None:
    write(lamp_arm, design())

    assert (lamp_arm / INDEX_PATH).is_file()
    record = store.read_record(lamp_arm)
    assert record.errors == [] and "index" not in record.decisions and "DR-011" in record.decisions


def test_writing_regenerates_an_index_listing_every_record_by_number(empty: Path) -> None:
    write(empty, design())
    write(empty, design("Use aluminium", status="proposed", date="2026-11-01"))

    assert index_rows(empty) == [
        "| [DR-001](DR-001-press-fit-pivot-pins.md) | Press-fit pivot pins | accepted | 2026-10-26 |",
        "| [DR-002](DR-002-use-aluminium.md) | Use aluminium | proposed | 2026-11-01 |",
    ]


def test_a_hand_edit_of_the_index_is_overwritten_by_the_next_write(empty: Path) -> None:
    write(empty, design())
    (empty / INDEX_PATH).write_text("hand edited", encoding="utf-8")

    write(empty, design("Second"))

    text = (empty / INDEX_PATH).read_text(encoding="utf-8")
    assert "hand edited" not in text and "DR-002" in text


# --- the gate decision's transition and evidence digest (FR-015, FR-032, FR-054) ---------------------------


@pytest.mark.parametrize("status", ["approved", "provisional"])
def test_every_gate_decision_on_an_edge_carries_its_transition_and_its_evidence_digest(
    empty: Path, status: str
) -> None:
    approval = {"channel": "auto"} if status == "provisional" else None
    complete = gate(status=status, **({"approval": approval} if approval else {}))
    assert write(empty, complete).written
    read = store.read_decision(empty, names(empty)[0])
    assert as_json(read.front)["transition"] == EDGE and as_json(read.front)["evidence_sha256"] == DIGEST

    before = tree(empty)
    for missing, code in (
        ("transition", "decision.transition_missing"),
        ("evidence_sha256", "decision.evidence_digest_missing"),
    ):
        outcome = write(
            empty, gate(status=status, **{missing: None}, **({"approval": approval} if approval else {}))
        )
        assert [finding.code for finding in outcome.findings] == [code] and not outcome.written
        assert tree(empty) == before


def test_the_release_decision_on_no_edge_carries_no_transition_but_a_digest(empty: Path) -> None:
    release = {"gate": "release", "stage": "release", "transition": None}

    assert write(empty, gate(**release)).written
    assert "transition" not in as_json(store.read_decision(empty, names(empty)[0]).front)

    outcome = write(empty, gate(**release, evidence_sha256=None))
    assert [finding.code for finding in outcome.findings] == ["decision.evidence_digest_missing"]


def test_the_release_gate_at_another_stage_needs_a_transition(empty: Path) -> None:
    outcome = write(empty, gate(gate="release", stage="layout", transition=None))

    (finding,) = outcome.findings
    assert not outcome.written and finding.code == "decision.transition_missing"
    assert finding.pointer == "/transition" and finding.action
    assert not (empty / DECISIONS).exists()


def test_the_release_decision_with_a_transition_is_refused_since_it_sits_on_no_edge(empty: Path) -> None:
    outcome = write(empty, gate(gate="release", stage="release"))

    (finding,) = outcome.findings
    assert not outcome.written and finding.code == "decision.transition_undeclared"
    assert finding.pointer == "/transition" and finding.action
    assert not (empty / DECISIONS).exists()


def test_a_design_decision_needs_neither_field(empty: Path) -> None:
    assert write(empty, design()).written


# --- an update may not do what a new write refuses (FR-054) --------------------------------------------------

LEGACY = "DR-011-layout-freeze-of-v3.md"
LEGACY_PATH = f"{DECISIONS}/{LEGACY}"


def update(root: Path, decision: Decision) -> WriteOutcome:
    """The boundary's update of the decision file `LEGACY`, with no link rewritten."""
    with boundary(root).write([LEGACY_PATH]) as session:
        return session.commit_update(LEGACY_PATH, decision, {})


def test_an_update_of_a_legacy_gate_decision_without_a_transition_still_succeeds(lamp_arm: Path) -> None:
    """FR-054: a gate decision in the 2.0.0 shape has no transition or digest; a retitle and a status change take
    it through the writer's update rule, which the new-decision rule doesn't reach."""
    plant(
        lamp_arm,
        LEGACY,
        gate(
            transition=None,
            evidence_sha256=None,
            id="DR-011",
            status="provisional",
            approval={"channel": "auto"},
        ),
    )

    outcome = update_decision(
        boundary(lamp_arm), DecisionUpdate("DR-011", title="Layout freeze of v3 renamed", status="void")
    )

    assert outcome.findings == () and outcome.decision is not None
    front = as_json(store.read_decision(lamp_arm, "DR-011-layout-freeze-of-v3-renamed.md").front)
    assert front["status"] == "void" and "transition" not in front and "evidence_sha256" not in front


def refused_update(root: Path, decision: Decision, code: str, pointer: str) -> None:
    before = tree(root)

    outcome = update(root, decision)

    (finding,) = outcome.findings
    assert not outcome.written and finding.code == code
    assert finding.path == LEGACY_PATH and finding.pointer == pointer and finding.action
    assert tree(root) == before


def test_an_update_may_not_turn_a_design_decision_into_a_gate_decision(lamp_arm: Path) -> None:
    plant(lamp_arm, LEGACY, design("Layout freeze of v3", id="DR-011"))

    refused_update(lamp_arm, gate(id="DR-011"), "flow.write.kind_changed", "/kind")


def test_an_update_may_not_turn_a_gate_decision_into_a_design_decision(lamp_arm: Path) -> None:
    plant(lamp_arm, LEGACY, gate(id="DR-011"))

    refused_update(lamp_arm, design("Layout freeze of v3", id="DR-011"), "flow.write.kind_changed", "/kind")


@pytest.mark.parametrize(
    ("missing", "code"),
    [
        ("transition", "decision.transition_missing"),
        ("evidence_sha256", "decision.evidence_digest_missing"),
    ],
)
def test_an_update_may_not_remove_a_field_the_gate_decision_has(
    lamp_arm: Path, missing: str, code: str
) -> None:
    plant(lamp_arm, LEGACY, gate(id="DR-011"))

    refused_update(lamp_arm, gate(id="DR-011", **{missing: None}), code, f"/{missing}")


@pytest.mark.parametrize(
    "changed",
    [{"gate": "parts_freeze"}, {"stage": "parts"}, {"version": "v4"}],
    ids=["gate", "stage", "version"],
)
def test_a_legacy_omission_is_not_carried_over_to_another_gate_stage_or_version(
    lamp_arm: Path, changed: dict[str, str]
) -> None:
    plant(lamp_arm, LEGACY, gate(id="DR-011", evidence_sha256=None, transition=None))

    refused_update(
        lamp_arm,
        gate(id="DR-011", evidence_sha256=None, transition=None, **changed),
        "decision.evidence_digest_missing",
        "/evidence_sha256",
    )
    plant(lamp_arm, LEGACY, gate(id="DR-011", transition=None))
    refused_update(
        lamp_arm,
        gate(id="DR-011", transition=None, **changed),
        "decision.transition_missing",
        "/transition",
    )
