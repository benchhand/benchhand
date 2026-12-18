# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What a change reopens (`record/impact/reopen.py`, spec 013 B5): the proposed recheck threshold, the recheck
window, the change set and the affected parts after design freeze, over the converted lamp-arm record.

The lamp arm sits at `layout` with `recheck_from: layout`. Its joints link every one of its eleven parts, so a
test that needs an unrelated part adds LMP-0012, which nothing links. Any edit to the record also changes the
requirement and product subjects, which read the whole record, so a test that needs an addition or a removal
alone builds that comparison in process and reads the flow state from a real side.

Ported from the prototype's tests/test_impact.py (reference commit 412b5d9):

| prototype test | here |
| --- | --- |
| EvidenceAndFlow.test_a_reopened_stage_never_raises_the_recheck_threshold | same name; the prototype also proposed `flow.stage`, which impact never does (FR-026) |
"""

from __future__ import annotations

import shutil
from dataclasses import replace
from pathlib import Path
from typing import Any, cast

import pytest
from benchhand_contracts.models.record.common_schema import Stage
from benchhand_contracts.models.record.product_schema import FlowDefinition
from benchhand_core.flow.migration import HYBRID
from benchhand_core.record import documents
from benchhand_core.record.evidence import fingerprints as fp
from benchhand_core.record.impact.compare import (
    ChangeImpact,
    Impact,
    SelectionComparison,
    UnreadInput,
    payload,
)
from benchhand_core.record.impact.limits import IMPACT_MAX_ENTRIES
from benchhand_core.record.impact.reopen import (
    AFFECTED_PARTS_UNRESOLVED,
    COMPARISON_INCOMPLETE,
    NAMED_SUBJECTS,
    Reopened,
    StageTable,
    proposed_recheck_from,
    recheck_window,
    reopen,
    reopened_stages,
    shipped_table,
    stage_table,
)
from benchhand_core.record.impact.sides import NoSide, Side, current_read_side
from benchhand_core.record.model import Record, as_json
from benchhand_core.record.rules.stage_documents import HYBRID_2, shipped_flow
from benchhand_core.record.selection.digest import is_current
from benchhand_core.record.store import load_record, read_record

from ..evidence.conftest import build_legacy as build
from .test_compare import (
    SELECTION,
    Change,
    assembly,
    built_with_ledger,
    clearance,
    compared,
    current_record,
    document,
    interfaces,
    known,
    operations,
    other_grade,
    part,
    print_step,
    read_side,
    record_assessment,
    remove_the_socket_insert,
    sealed_v1,
    surface_and_installer_by_occurrence,
    unreadable_snapshot_selection,
)
from .test_sides import SNAPSHOT, tree

LAMP_PARTS = tuple(f"LMP-{number:04d}" for number in range(1, 12))
UNLINKED = "LMP-0012"
FROZEN = {"version": "v1", "manifest_sha256": "0" * 64, "decision": "DR-010"}
SHIPPED = shipped_table()
# The shipped table without `occurrences` and `appearance`, so the tests of an unnamed domain have one that
# reopens the first stage (fail closed).
TEST_FLOW = replace(
    SHIPPED,
    recheck_domains={
        stage: domains - {"occurrences", "appearance"} for stage, domains in SHIPPED.recheck_domains.items()
    },
)
UP_TO_LAYOUT = tuple(Stage)[: tuple(Stage).index(Stage.layout) + 1]


def flow(root: Path, **fields: Any) -> None:
    document(root, "product.yaml", lambda data: data["flow"].update(fields))


def orientation(root: Path) -> None:
    part(
        root,
        "LMP-0001",
        lambda data: print_step(data)["orientation"].update(rotation={"axis": [0, 1, 0], "angle_deg": 90}),
    )


def purpose(root: Path) -> None:
    document(root, "product.yaml", lambda data: data["use_case"].update(purpose=known("TST changed purpose")))


def add_unlinked_part(root: Path) -> None:
    """LMP-0012, a copy of the bracket in the base subassembly that no joint, interface or operation names."""
    shutil.copytree(root / "design" / "parts" / "LMP-0001", root / "design" / "parts" / UNLINKED)
    part(root, UNLINKED, lambda data: data.update(PN=UNLINKED))
    assembly(root, lambda data: data["subassemblies"][0]["parts"].append(UNLINKED))


def reopened(
    root: Path, impact: Impact, before: Side | NoSide, after: Side | NoSide, table: StageTable = TEST_FLOW
) -> Reopened:
    """`reopen` under `table` (the test flow by default), and its payload, asserting that both left the tree at
    `root` byte-identical."""
    snapshot = tree(root)
    found = reopen(impact, before, after, table)
    payload(impact, found)
    assert tree(root) == snapshot, "reopen wrote to the project"
    return found


def reopened_by(root: Path, *changes: Any) -> tuple[Impact, Reopened]:
    """The comparison of the record at `root` before and after `changes`, and what it reopens."""
    before = read_side(root)
    for change in changes:
        change(root)
    after = read_side(root)
    impact = compared(root, before, after)
    return impact, reopened(root, impact, before, after)


def in_process(**fields: Any) -> Impact:
    """A comparison built in process, with only `fields` set."""
    defaults: dict[str, Any] = {
        "status": "impact",
        "changed": {},
        "additions": (),
        "removals": (),
        "stale_obligations": {},
        "stale_evidence": {},
        "carry_forward": (),
        "selection": SelectionComparison(compared=False),
    }
    return Impact(**(defaults | fields))


# --- the proposed recheck threshold (FR-026, FR-058) ----------------------------------------------------------


def test_an_orientation_change_proposes_detail_and_writes_nothing(lamp_arm: Path) -> None:
    """The test flow's detail names `orientation`. The proposal is only a proposal: the project's files, and so
    its recorded flow.stage and recheck_from, stay as they were (FR-026, FR-043)."""
    flow(lamp_arm, stage="analysis", recheck_from="analysis")
    product = (lamp_arm / "design" / "product.yaml").read_bytes()
    impact, found = reopened_by(lamp_arm, orientation)
    assert impact.changed["LMP-0001"] == ("orientation",)
    assert found.proposed_recheck_from == Stage.detail
    assert found.recheck_stages == (Stage.detail,)
    assert (lamp_arm / "design" / "product.yaml").read_bytes() == product
    recorded = load_record(lamp_arm).product.flow
    assert (recorded.stage, recorded.recheck_from) == (Stage.analysis, Stage.analysis)


def test_a_reopened_stage_never_raises_the_recheck_threshold(lamp_arm: Path) -> None:
    """At analysis with recheck_from layout, an orientation change reopens detail, which is later than layout, so
    the proposal stays at layout. A purpose change then reopens intent, which lowers it."""
    flow(lamp_arm, stage="analysis", recheck_from="layout")
    before = read_side(lamp_arm)
    orientation(lamp_arm)
    after = read_side(lamp_arm)
    impact = compared(lamp_arm, before, after)
    found = reopened(lamp_arm, impact, before, after)
    assert (found.proposed_recheck_from, found.recheck_stages) == (Stage.layout, (Stage.detail,))
    purpose(lamp_arm)
    after = read_side(lamp_arm)
    impact = compared(lamp_arm, before, after)
    found = reopened(lamp_arm, impact, before, after)
    assert "use_case" in impact.changed["product"]
    assert (found.proposed_recheck_from, found.recheck_stages) == (Stage.intent, (Stage.intent, Stage.detail))


def test_an_orientation_change_proposes_detail_under_the_shipped_hybrid_revision_2(lamp_arm: Path) -> None:
    """The table is read from the packaged hybrid revision 2 (FR-078), not from a test flow: its detail stage
    names `orientation`, so the change proposes detail and reopens it with the earlier layout."""
    flow(lamp_arm, stage="analysis", recheck_from="analysis")
    before = read_side(lamp_arm)
    orientation(lamp_arm)
    after = read_side(lamp_arm)
    impact = compared(lamp_arm, before, after)
    found = reopened(lamp_arm, impact, before, after, shipped_table())
    assert impact.changed["LMP-0001"] == ("orientation",)
    assert (found.proposed_recheck_from, found.recheck_stages) == (Stage.detail, (Stage.detail,))
    assert found.findings == ()


def test_the_shipped_hybrid_revision_2_names_the_domains_of_the_prototypes_table() -> None:
    table = shipped_table(HYBRID_2)
    assert {stage.value: sorted(domains) for stage, domains in table.recheck_domains.items() if domains} == {
        "intent": ["environment", "load", "use_case"],
        "specify": ["criterion", "interface", "occurrences"],
        "layout": ["geometry"],
        "parts": ["capability", "condition", "material", "process", "route", "source"],
        "detail": ["appearance", "finish", "orientation", "setup"],
        "release": ["lot"],
    }
    assert table.selection_stages == frozenset({Stage.intent, Stage.layout})


@pytest.mark.parametrize(
    ("pin", "expected"),
    [(HYBRID_2, {Stage.intent, Stage.layout}), (HYBRID, {Stage.intent}), (None, {Stage.intent})],
)
def test_a_stage_whose_gate_reads_any_selection_member_is_a_selection_stage(
    pin: FlowDefinition | None, expected: set[Stage]
) -> None:
    """Every shipped profile requires `record.selection.decision.present` at intent, not only `.current` (r1 P1)."""
    assert shipped_table(pin).selection_stages == frozenset(expected)


def test_a_requirement_reading_the_optional_select_form_counts_as_reading_the_selection() -> None:
    """`record.selection.?current.orValue(true)` has no `.current` substring (r1 P2)."""
    flow = shipped_flow(HYBRID_2)

    def with_requirements(texts: dict[str, str]) -> StageTable:
        gates = []
        for gate in flow.gates:
            requires = gate.requires.model_copy(deep=True)
            for step in type(requires).model_fields:
                if getattr(requires, step) is not None:
                    root = texts.get(gate.id, "true")
                    setattr(
                        requires, step, [e.model_copy(update={"root": root}) for e in getattr(requires, step)]
                    )
            gates.append(gate.model_copy(update={"requires": requires}))
        return stage_table(flow.model_copy(update={"gates": gates}))

    assert with_requirements({}).selection_stages == frozenset()
    probe = with_requirements({"layout_freeze": "record.selection.?current.orValue(true)"})
    assert probe.selection_stages == frozenset({Stage.layout})


@pytest.mark.parametrize("pin", [None, HYBRID])
def test_a_pinned_legacy_profile_names_no_domain_so_a_change_reopens_the_first_stage(
    pin: FlowDefinition | None,
) -> None:
    """The legacy profiles keep their bytes and list no `recheck_domains` (FR-075, FR-078): fail closed."""
    table = shipped_table(pin)
    assert {domains for domains in table.recheck_domains.values()} == {frozenset()}
    assert reopened_stages(("orientation",), Stage.detail, table) == (Stage.ground,)
    assert recheck_window(("orientation",), Stage.detail, table) == tuple(Stage)[:7]


def test_an_orientation_change_at_layout_leaves_the_proposal_at_the_recorded_recheck_from(
    lamp_arm: Path,
) -> None:
    """detail is later than flow.stage layout, so its checks haven't run and nothing reopens (FR-058)."""
    _, found = reopened_by(lamp_arm, orientation)
    assert (found.proposed_recheck_from, found.recheck_stages) == (Stage.layout, ())


def test_with_no_recheck_from_the_proposal_is_the_earliest_reopened_stage_at_or_before_flow_stage() -> None:
    """product.tsp requires flow.recheck_from, so a loaded record never reaches this branch of FR-058; the pure
    threshold function is tested on its own."""
    reopened_at_detail = reopened_stages(("orientation", "geometry", "lot"), Stage.detail, TEST_FLOW)
    assert reopened_at_detail == (Stage.layout, Stage.detail)
    assert proposed_recheck_from(reopened_at_detail, None, changed=True) == Stage.layout
    nothing_at_layout = reopened_stages(("orientation",), Stage.layout, TEST_FLOW)
    assert nothing_at_layout == ()
    assert proposed_recheck_from(nothing_at_layout, None, changed=True) is None
    assert proposed_recheck_from((), Stage.layout, changed=False) is None, "no domain changed"


def test_an_addition_reopens_no_stage_and_a_removal_reopens_by_its_recorded_domains(lamp_arm: Path) -> None:
    flow(lamp_arm, stage="analysis", recheck_from="analysis")
    side = read_side(lamp_arm)
    added = reopened(lamp_arm, in_process(additions=(UNLINKED,)), side, side)
    assert (added.proposed_recheck_from, added.recheck_stages) == (None, ())
    removal = in_process(removals=("LMP-0010",), removed_domains={"LMP-0010": ("geometry", "finish")})
    removed = reopened(lamp_arm, removal, side, side)
    assert (removed.proposed_recheck_from, removed.recheck_stages) == (
        Stage.layout,
        (Stage.layout, Stage.detail),
    )


def test_a_removal_carries_every_domain_the_earlier_side_recorded_for_it(lamp_arm: Path) -> None:
    before = read_side(lamp_arm)
    remove_the_socket_insert(lamp_arm)
    impact = compared(lamp_arm, before, read_side(lamp_arm))
    old = before.fingerprints()
    assert impact.removals == ("LMP-0010", "op:heat_set_socket_insert")
    assert impact.removed_domains == {key: tuple(old[key]) for key in impact.removals}
    assert "geometry" in impact.removed_domains["LMP-0010"]


def test_a_domain_no_stage_names_reopens_the_first_stage_and_widens_the_window(lamp_arm: Path) -> None:
    """The test flow names no stage for `occurrences`, which a moved ring changes: it fails closed."""
    impact, found = reopened_by(
        lamp_arm,
        lambda root: assembly(
            root, lambda data: data["occurrences"][0]["placement"].update(translation_mm=[5, 0, 21.495])
        ),
    )
    assert "occurrences" in impact.changed["LMP-0011"]
    assert found.proposed_recheck_from == Stage.ground
    assert found.recheck_stages == (Stage.ground, Stage.intent, Stage.specify, Stage.concept, Stage.layout)


NOWHERE = cast("Stage", "nowhere")


def test_a_stage_name_outside_the_flow_widens_the_window_and_never_raises() -> None:
    """A flow.stage that is no stage gives every stage for any change, whatever domains changed, and a domain
    that only such a stage names reopens the first stage, so the window widens to every stage at or before
    flow.stage."""
    assert recheck_window(("occurrences",), NOWHERE, TEST_FLOW) == tuple(Stage)
    assert recheck_window(("lot",), NOWHERE, TEST_FLOW) == tuple(Stage)
    assert recheck_window((), NOWHERE, TEST_FLOW) == (), "no change opens no stage"
    table = replace(
        TEST_FLOW, recheck_domains={**TEST_FLOW.recheck_domains, NOWHERE: frozenset({"occurrences"})}
    )
    assert reopened_stages(("occurrences",), Stage.layout, table) == (Stage.ground,)
    assert recheck_window(("occurrences",), Stage.layout, table) == UP_TO_LAYOUT


def test_the_window_reads_a_one_shot_iterable_of_domains_once() -> None:
    assert recheck_window(iter(("geometry",)), Stage.layout, TEST_FLOW) == (Stage.layout,)


def test_an_explicit_empty_unread_input_gets_its_finding_at_design(lamp_arm: Path) -> None:
    """A directly built unread input with an empty path is still an input: its finding is filed at `design` and
    quotes the empty path, never dropped as if no input were named."""
    side = read_side(lamp_arm)
    impact = in_process(status="incomplete", incomplete=(UnreadInput("", ()),))

    found = reopen(impact, side, side, TEST_FLOW)  # payload refuses an empty input, as the contract requires

    incomplete = [f for f in found.findings if f.code == "recheck.comparison_incomplete"]
    assert [f.path for f in incomplete] == ["design"]
    assert "'' could not be read" in incomplete[0].message


def test_an_unread_input_a_finding_cannot_hold_widens_and_is_reported_at_design(lamp_arm: Path) -> None:
    """A directly built unread input whose path a finding refuses (a `..` component) never makes `reopen` raise:
    the window widens to every stage up to `flow.stage` and its one finding is filed at `design`."""
    side = read_side(lamp_arm)
    raw = f"hw/versions/../record/{SELECTION}"
    impact = in_process(status="incomplete", incomplete=(UnreadInput(raw, ()),))

    found = reopened(lamp_arm, impact, side, side)

    assert found.recheck_stages == UP_TO_LAYOUT
    incomplete = [f for f in found.findings if f.code == "recheck.comparison_incomplete"]
    assert [f.path for f in incomplete] == ["design"]
    assert repr(raw) in incomplete[0].message


@pytest.mark.parametrize(
    ("unread", "window"),
    [
        (f"design/{SELECTION}", (Stage.intent, Stage.layout)),
        (f"{SNAPSHOT}/{SELECTION}", (Stage.intent, Stage.layout)),
        (f"design/parts/LMP-0001/{SELECTION}", UP_TO_LAYOUT),
        (f"elsewhere/{SELECTION}", UP_TO_LAYOUT),
        (f"{SNAPSHOT}/parts/{SELECTION}", UP_TO_LAYOUT),
        (f"hw/versions/../record/{SELECTION}", UP_TO_LAYOUT),
        (f"hw/versions/V1/record/{SELECTION}", UP_TO_LAYOUT),
        (f"design/./{SELECTION}", UP_TO_LAYOUT),
        (f"design//{SELECTION}", UP_TO_LAYOUT),
        (f"design/parts/../{SELECTION}", UP_TO_LAYOUT),
    ],
    ids=[
        "current",
        "sealed",
        "under-a-part",
        "outside-the-record",
        "under-the-snapshot-parts",
        "dot-dot-as-the-version",
        "no-version-label",
        "dot-component",
        "empty-component",
        "dot-dot-under-the-current-root",
    ],
)
def test_only_the_selection_document_itself_opens_the_selection_window(
    lamp_arm: Path, unread: str, window: tuple[Stage, ...]
) -> None:
    """The selection window is for the record's own selection document, by its exact path under the current or
    a sealed record root, with a version label as its version. Any other path that ends the same way, one with an
    empty, `.` or `..` component among them, matches no rule and widens."""
    side = read_side(lamp_arm)
    impact = in_process(status="incomplete", incomplete=(UnreadInput(unread, ()),))
    assert reopened(lamp_arm, impact, side, side).recheck_stages == window


def test_a_selection_stage_outside_the_flow_widens_the_selection_window(lamp_arm: Path) -> None:
    side = read_side(lamp_arm)
    impact = in_process(status="incomplete", incomplete=(UnreadInput(f"design/{SELECTION}", ()),))
    table = replace(TEST_FLOW, selection_stages=frozenset({NOWHERE}))
    assert reopen(impact, side, side, table).recheck_stages == UP_TO_LAYOUT


def test_a_selection_stage_outside_the_flow_keeps_the_known_selection_stages_after_flow_stage(
    lamp_arm: Path,
) -> None:
    """At flow.stage intent, the widened selection window still holds layout, a known selection stage."""
    flow(lamp_arm, stage="intent", recheck_from="intent")
    side = read_side(lamp_arm)
    impact = in_process(status="incomplete", incomplete=(UnreadInput(f"design/{SELECTION}", ()),))
    table = replace(TEST_FLOW, selection_stages=frozenset({NOWHERE, Stage.layout}))
    assert reopen(impact, side, side, table).recheck_stages == (Stage.ground, Stage.intent, Stage.layout)


def test_a_flow_stage_outside_the_flow_gives_the_unread_selection_every_stage(lamp_arm: Path) -> None:
    side = read_side(lamp_arm)
    unknown = replace(side, record=replace(side.record, product=side.record.product.model_copy(deep=True)))
    unknown.record.product.flow.stage = NOWHERE
    impact = in_process(status="incomplete", incomplete=(UnreadInput(f"design/{SELECTION}", ()),))
    assert reopen(impact, side, unknown, TEST_FLOW).recheck_stages == tuple(Stage)


# --- the change set (FR-027, FR-057) --------------------------------------------------------------------------


def subject_keys(record: Record) -> set[str]:
    """`fingerprints.subject_key` of each subject the record documents name: product, each part, interface,
    assembly operation and requirement."""
    subjects: list[dict[str, Any]] = [{}, *({"PN": pn} for pn in record.parts)]
    subjects += [{"interface": row["id"]} for row in as_json(record.interfaces)["interfaces"]]
    subjects += [{"assembly_operation": op["id"]} for op in as_json(record.assembly)["operations"]]
    subjects += [{"requirements": [row["id"]]} for row in as_json(record.requirements)["requirements"]]
    return {fp.subject_key(subject) for subject in subjects}


def test_the_change_set_lists_changed_subjects_with_domains_an_addition_and_a_removal(lamp_arm: Path) -> None:
    before = read_side(lamp_arm)
    for change in (orientation, add_unlinked_part, remove_the_socket_insert):
        change(lamp_arm)
    after = read_side(lamp_arm)
    impact = compared(lamp_arm, before, after)
    shown = payload(impact, reopened(lamp_arm, impact, before, after))
    assert "orientation" in [domain.value for domain in shown.changed["LMP-0001"]]
    assert (shown.additions, shown.removals) == ([UNLINKED], ["LMP-0010", "op:heat_set_socket_insert"])
    keys = {*shown.changed, *shown.additions, *shown.removals}
    assert keys <= subject_keys(before.record) | subject_keys(after.record)
    assert {"LMP-0001", "product", "op:heat_set_head_bushing"} <= keys


# --- the affected parts after design freeze (FR-028) ----------------------------------------------------------


def test_after_freeze_a_part_change_names_it_and_its_transitive_dependents_and_no_unrelated_part(
    lamp_arm: Path,
) -> None:
    """LMP-0010's joint links it to the head LMP-0004, and joints and operations link the head on to the rest of
    the arm; LMP-0011 is reached only through LMP-0007 and its ring occurrence. LMP-0012 is linked to nothing."""
    add_unlinked_part(lamp_arm)
    flow(lamp_arm, frozen=FROZEN)
    impact, found = reopened_by(
        lamp_arm, lambda root: part(root, "LMP-0010", lambda data: data.update(finish="TST"))
    )
    assert [key for key in impact.changed if key.startswith("LMP-")] == ["LMP-0010"]
    assert found.affected_parts == LAMP_PARTS
    assert UNLINKED not in found.affected_parts
    assert found.findings == ()


def test_before_freeze_no_part_is_affected(lamp_arm: Path) -> None:
    _, found = reopened_by(
        lamp_arm, lambda root: part(root, "LMP-0010", lambda data: data.update(finish="TST"))
    )
    assert found.affected_parts == ()


def test_after_freeze_an_added_part_is_affected_with_what_links_to_it(lamp_arm: Path) -> None:
    """LMP-0012 added with a joint to LMP-0010 is affected, and so is the arm that LMP-0010 is part of."""
    flow(lamp_arm, frozen=FROZEN)

    def joined(root: Path) -> None:
        add_unlinked_part(root)
        assembly(
            root,
            lambda data: data["joints"].append(
                {
                    **next(j for j in data["joints"] if j["child"] == "LMP-0010"),
                    "id": "J-090",
                    "child": UNLINKED,
                }
            ),
        )

    _, found = reopened_by(lamp_arm, joined)
    assert found.affected_parts == (*LAMP_PARTS, UNLINKED)


def surface_of_another_part(root: Path) -> None:
    """IF-002's functional surface names the ring occurrence @ring-elbow under the lower link's PN."""
    surface_and_installer_by_occurrence("@ring-elbow", "@ring-base")(root)
    interfaces(root, lambda data: data["interfaces"][1]["functional"]["surfaces"][0].update(PN="LMP-0002"))


def installs(pn: str) -> Change:
    def change(root: Path) -> None:
        operations(root, lambda ops: next(op for op in ops if op["id"] == "ring_base").update(part=pn))

    return change


@pytest.mark.parametrize(
    ("reference", "subject"),
    [
        (
            lambda root: interfaces(
                root, lambda data: data["interfaces"].append(clearance(["@ring-nowhere", "LMP-0002"]))
            ),
            "@ring-nowhere",
        ),
        (
            lambda root: interfaces(
                root, lambda data: data["interfaces"].append(clearance(["LMP-0099", "LMP-0002"]))
            ),
            "LMP-0099",
        ),
        (installs("LMP-0099"), "LMP-0099"),
        (surface_of_another_part, "@ring-elbow"),
    ],
    ids=["unknown-occurrence", "unknown-interface-pn", "unknown-operation-pn", "occurrence-of-another-part"],
)
def test_after_freeze_a_reference_that_names_no_part_makes_every_part_of_its_side_affected(
    lamp_arm: Path, reference: Change, subject: str
) -> None:
    """A reference that names no part of its side, or a surface occurrence that belongs to another part than the
    surface's PN, proves no part of that side unrelated (lead ruling 2)."""
    add_unlinked_part(lamp_arm)
    flow(lamp_arm, frozen=FROZEN)
    before = read_side(lamp_arm)
    reference(lamp_arm)
    part(lamp_arm, "LMP-0010", lambda data: data.update(finish="TST"))
    after = read_side(lamp_arm)
    found = reopened(lamp_arm, compared(lamp_arm, before, after), before, after)
    assert found.affected_parts == (*LAMP_PARTS, UNLINKED)
    assert [(item.code, item.subject) for item in found.findings] == [(AFFECTED_PARTS_UNRESOLVED, subject)]


def test_after_freeze_an_unresolved_reference_with_no_changed_part_makes_every_part_affected(
    lamp_arm: Path,
) -> None:
    """The record compared with itself changes no part, so nothing seeds the closure; the reference that names no
    part still proves no part unrelated, once for the two sides that name it at the same place."""
    add_unlinked_part(lamp_arm)
    flow(lamp_arm, frozen=FROZEN)
    interfaces(lamp_arm, lambda data: data["interfaces"].append(clearance(["@ring-nowhere", "LMP-0002"])))
    before, after = read_side(lamp_arm), read_side(lamp_arm)
    impact = compared(lamp_arm, before, after)
    assert (impact.changed, impact.additions, impact.removals) == ({}, (), ())
    found = reopened(lamp_arm, impact, before, after)
    assert found.affected_parts == (*LAMP_PARTS, UNLINKED)
    assert [(item.code, item.subject) for item in found.findings] == [
        (AFFECTED_PARTS_UNRESOLVED, "@ring-nowhere")
    ]


# --- the whole change set, never the cut payload (FR-056) -----------------------------------------------------


def test_the_threshold_and_the_affected_parts_come_from_the_whole_change_set_when_the_payload_is_cut(
    lamp_arm: Path,
) -> None:
    """LMP-0010's geometry change sorts after IMPACT_MAX_ENTRIES other changed subjects, so the payload cuts it;
    the proposal and the affected parts it gives still stand."""
    flow(lamp_arm, stage="analysis", recheck_from="analysis", frozen=FROZEN)
    side = read_side(lamp_arm)
    filler = {f"IF-{number:04d}": ("finish",) for number in range(1, IMPACT_MAX_ENTRIES + 1)}
    impact = in_process(changed={**filler, "LMP-0010": ("geometry",)})
    shown = payload(impact, found := reopened(lamp_arm, impact, side, side))
    assert "LMP-0010" not in shown.changed
    assert {name.value: omitted for name, omitted in shown.truncated.items()} == {"changed": 1}
    assert shown.proposed_recheck_from == found.proposed_recheck_from == Stage.layout
    assert shown.affected_parts == list(found.affected_parts) == list(LAMP_PARTS)
    assert [stage.value for stage in shown.recheck.stages] == ["layout", "detail"]


# --- an incomplete comparison (FR-070, FR-076) ----------------------------------------------------------------


def assert_emitted_window(shown: ChangeImpact, stages: tuple[Stage, ...], selection: str) -> None:
    """The emitted `recheck` of an unread selection side: incomplete, with exactly `stages` as its window, which
    holds layout, the stage whose gate reads the selection, and one `recheck.comparison_incomplete` finding, on
    the selection input."""
    assert shown.recheck.status.value == "incomplete"
    assert [stage.value for stage in shown.recheck.stages] == [stage.value for stage in stages]
    assert Stage.layout in stages
    assert [item.path for item in shown.findings if item.code == COMPARISON_INCOMPLETE] == [selection]


def test_an_unreadable_earlier_selection_side_puts_the_selection_stages_in_the_window(lamp_arm: Path) -> None:
    """With the earlier side unread the current digest still matches, so only the emitted window stops the
    layout gate (FR-076). That side was not compared at all, so the window is every stage up to layout."""
    record_assessment(lamp_arm)
    build(lamp_arm)
    unreadable_snapshot_selection(lamp_arm)
    assert is_current(load_record(lamp_arm)) is True, "the current digest still matches"
    earlier, current = sealed_v1(lamp_arm, load_record(lamp_arm)), current_record(lamp_arm)
    impact = compared(lamp_arm, earlier, current)
    found = reopened(lamp_arm, impact, earlier, current)
    assert found.proposed_recheck_from is None, "no change is proved"
    assert_emitted_window(payload(impact, found), UP_TO_LAYOUT, f"{SNAPSHOT}/{SELECTION}")


def test_an_unreadable_earlier_selection_with_a_purpose_change_keeps_intent_in_the_emitted_window(
    lamp_arm: Path,
) -> None:
    """The sealed reader gives no earlier side when its selection doesn't read, so the purpose change, which would
    reopen intent, is not proved. The window still holds intent, because nothing of that side was compared."""
    record_assessment(lamp_arm)
    build(lamp_arm)
    unreadable_snapshot_selection(lamp_arm)
    purpose(lamp_arm)
    earlier, current = sealed_v1(lamp_arm, load_record(lamp_arm)), current_record(lamp_arm)
    assert isinstance(earlier, NoSide)
    impact = compared(lamp_arm, earlier, current)
    assert Stage.intent in UP_TO_LAYOUT
    assert_emitted_window(
        payload(impact, reopened(lamp_arm, impact, earlier, current)), UP_TO_LAYOUT, f"{SNAPSHOT}/{SELECTION}"
    )


def test_an_unreadable_current_selection_side_puts_the_selection_stages_in_the_window(lamp_arm: Path) -> None:
    """The grade change is proved and reopens parts, which is later than flow.stage layout; the unread selection
    still opens intent and layout."""
    record_assessment(lamp_arm)
    build(lamp_arm)
    other_grade(lamp_arm)
    (lamp_arm / "design" / SELECTION).write_text("status: [not, a, status\n", encoding="utf-8")
    current = current_read_side(lamp_arm, read_record(lamp_arm))
    assert isinstance(current, Side) and current.unread
    earlier = sealed_v1(lamp_arm, current.record)
    impact = compared(lamp_arm, earlier, current)
    found = reopened(lamp_arm, impact, earlier, current)
    assert found.proposed_recheck_from == Stage.layout
    assert_emitted_window(payload(impact, found), (Stage.intent, Stage.layout), f"design/{SELECTION}")


def test_an_unread_input_other_than_the_selection_opens_every_stage_at_or_before_flow_stage(
    lamp_arm: Path,
) -> None:
    """An unread input other than the selection or a guideline file leaves the rest of the record not compared, so
    it opens every stage at or before flow.stage. It invents no proposal."""
    unread = "design/parts/LMP-0001/part.yaml"
    flow(lamp_arm, stage="analysis", recheck_from="analysis")
    side = read_side(lamp_arm)
    impact = in_process(status="incomplete", incomplete=(UnreadInput(unread, ("LMP-0001",)),))
    found = reopened(lamp_arm, impact, side, side)
    window = tuple(Stage)[: tuple(Stage).index(Stage.analysis) + 1]
    assert (found.proposed_recheck_from, found.recheck_stages) == (None, window)
    assert [(item.code, item.path) for item in found.findings] == [(COMPARISON_INCOMPLETE, unread)]


@pytest.mark.parametrize(
    ("unread", "stage", "window"),
    [
        ("design/manufacturing/guidelines/fdm.yaml", "analysis", (Stage.parts,)),
        ("hw/versions/v1/record/manufacturing/guidelines/fdm.yaml", "analysis", (Stage.parts,)),
        ("design/manufacturing/guidelines", "release", (Stage.parts,)),
        ("design/manufacturing/guidelines/fdm.yaml", "layout", ()),
    ],
    ids=["current", "sealed", "folder", "before-parts"],
)
def test_an_unread_guideline_of_two_read_sides_opens_the_stages_that_name_source(
    lamp_arm: Path, unread: str, stage: str, window: tuple[Stage, ...]
) -> None:
    """A guideline file feeds `source` alone, so with both sides read it opens each stage at or before flow.stage
    whose recheck_domains names `source`, and invents no proposal (FR-070)."""
    flow(lamp_arm, stage=stage, recheck_from=stage)
    side = read_side(lamp_arm)
    impact = in_process(status="incomplete", incomplete=(UnreadInput(unread, ("LMP-0001",)),))
    found = reopened(lamp_arm, impact, side, side)
    assert (found.proposed_recheck_from, found.recheck_stages) == (None, window)
    assert [(item.code, item.path) for item in found.findings] == [(COMPARISON_INCOMPLETE, unread)]


def test_an_unread_guideline_opens_no_stage_when_no_stage_names_source(lamp_arm: Path) -> None:
    """The window of an unread guideline file is the stages that name `source`: under a flow where none does, it
    is empty and never widens to every stage at or before flow.stage, and the finding still names the file
    (FR-070)."""
    unread = "design/manufacturing/guidelines/fdm.yaml"
    flow(lamp_arm, stage="analysis", recheck_from="analysis")
    side = read_side(lamp_arm)
    impact = in_process(status="incomplete", incomplete=(UnreadInput(unread, ("LMP-0001",)),))
    no_source = replace(
        TEST_FLOW,
        recheck_domains={stage: domains - {"source"} for stage, domains in TEST_FLOW.recheck_domains.items()},
    )
    found = reopen(impact, side, side, no_source)
    assert (found.proposed_recheck_from, found.recheck_stages) == (None, ())
    assert [(item.code, item.path) for item in found.findings] == [(COMPARISON_INCOMPLETE, unread)]


def test_a_refused_guideline_gives_an_incomplete_verdict_with_its_window_and_names_its_subjects(
    lamp_arm: Path,
) -> None:
    """FR-070 end to end (analyze ruling, FR-059): a guideline file of the current record that doesn't read gives
    the loader's finding and leaves the current side formed. The comparison is incomplete and proves no `source`
    change. It names the file with every part whose route names a capability profile, the two PETG parts on h2d,
    and no evidence of theirs carries forward. The window is the stages at or before flow.stage whose
    recheck_domains names `source`, with one recheck.comparison_incomplete finding, and no proposal."""
    flow(lamp_arm, stage="analysis", recheck_from="analysis")
    built_with_ledger(lamp_arm)
    record = load_record(lamp_arm)
    readable = compared(lamp_arm, sealed_v1(lamp_arm, record), current_record(lamp_arm))
    assert [item.evidence for item in readable.carry_forward] == ["EV-001", "EV-002"]
    guideline = refused_guideline(lamp_arm)
    current = current_read_side(lamp_arm, read_record(lamp_arm))
    assert isinstance(current, Side)
    earlier = sealed_v1(lamp_arm, record)
    impact = compared(lamp_arm, earlier, current)
    found = reopened(lamp_arm, impact, earlier, current)
    shown = payload(impact, found)
    assert shown.status.value == shown.recheck.status.value == "incomplete"
    assert [stage.value for stage in shown.recheck.stages] == ["parts"]
    assert found.proposed_recheck_from is None and shown.proposed_recheck_from is None
    assert dict(impact.changed) == {}
    assert impact.incomplete == (UnreadInput(guideline, ("LMP-0001", "LMP-0004")),)
    assert [item.evidence for item in impact.carry_forward] == ["EV-002"]
    assert [(item.code, item.path) for item in shown.findings] == [
        ("record.unreadable", guideline),
        (COMPARISON_INCOMPLETE, guideline),
    ]
    assert shown.findings[1].message == (
        f"the comparison is incomplete: {guideline!r} could not be read, so it may affect 2 subject(s): "
        "LMP-0001, LMP-0004, and stage(s) parts need a recheck"
    )


def test_an_unread_input_of_an_unformed_side_names_the_first_subjects_and_counts_the_rest(
    lamp_arm: Path,
) -> None:
    """A part.yaml of the current record that doesn't read leaves no current side, so the input may affect every
    subject of the earlier side: the finding names the first NAMED_SUBJECTS of them and the count of the rest,
    and the window is every stage, because the current flow state was not read."""
    built_with_ledger(lamp_arm)
    record = load_record(lamp_arm)
    unread_part = "design/parts/LMP-0002/part.yaml"
    (lamp_arm / unread_part).write_text("PN: [not, a, pn\n", encoding="utf-8")
    current = current_read_side(lamp_arm, read_record(lamp_arm))
    assert isinstance(current, NoSide)
    earlier = sealed_v1(lamp_arm, record)
    impact = compared(lamp_arm, earlier, current)
    shown = payload(impact, reopened(lamp_arm, impact, earlier, current))
    assert [stage.value for stage in shown.recheck.stages] == [stage.value for stage in Stage]
    (unread,) = impact.incomplete
    assert unread.input == unread_part
    assert set(LAMP_PARTS) <= set(unread.subjects)
    assert len(unread.subjects) > NAMED_SUBJECTS
    (finding,) = [found for found in shown.findings if found.code == COMPARISON_INCOMPLETE]
    named = ", ".join(sorted(unread.subjects)[:NAMED_SUBJECTS])
    rest = len(unread.subjects) - NAMED_SUBJECTS
    assert f"{len(unread.subjects)} subject(s): {named} and {rest} more," in finding.message


def refused_guideline(root: Path) -> str:
    """design/manufacturing/guidelines/fdm.yaml made a file that doesn't read; its path."""
    guideline = f"{documents.GUIDELINES_DIR}/fdm.yaml"
    (root / guideline).parent.mkdir(parents=True, exist_ok=True)
    (root / guideline).write_text("status: [not, a, status\n", encoding="utf-8")
    return guideline


def test_a_refused_guideline_names_a_part_only_the_current_record_has(lamp_arm: Path) -> None:
    """A printed part added after v1 is sealed exists on the current side only. It is still among the subjects
    the refused guideline may affect, and the finding counts and names it (FR-070)."""
    built_with_ledger(lamp_arm)
    record = load_record(lamp_arm)
    add_unlinked_part(lamp_arm)
    guideline = refused_guideline(lamp_arm)
    current = current_read_side(lamp_arm, read_record(lamp_arm))
    assert isinstance(current, Side)
    earlier = sealed_v1(lamp_arm, record)
    impact = compared(lamp_arm, earlier, current)
    shown = payload(impact, reopened(lamp_arm, impact, earlier, current))
    (unread,) = impact.incomplete
    assert unread.input == guideline
    assert UNLINKED in unread.subjects and not unread.subjects_unknown
    assert UNLINKED in [subject for item in shown.incomplete for subject in item.subjects]
    (finding,) = [found for found in shown.findings if found.code == COMPARISON_INCOMPLETE]
    assert f"may affect {len(unread.subjects)} subject(s): " in finding.message
    assert UNLINKED in finding.message


def test_a_refused_guideline_with_a_part_that_does_not_read_says_its_subjects_are_unknown(
    lamp_arm: Path,
) -> None:
    """A part.yaml of the current record that doesn't read leaves its part number unknown, so the subjects of
    each unread input other than the selection are unknown, never a short list. The parts that did read are kept
    among them, so a readable part is still named."""
    built_with_ledger(lamp_arm)
    record = load_record(lamp_arm)
    add_unlinked_part(lamp_arm)
    readable = "LMP-0013"
    shutil.copytree(lamp_arm / "design" / "parts" / "LMP-0001", lamp_arm / "design" / "parts" / readable)
    part(lamp_arm, readable, lambda data: data.update(PN=readable))
    assembly(lamp_arm, lambda data: data["subassemblies"][0]["parts"].append(readable))
    refused_guideline(lamp_arm)
    (lamp_arm / "design" / "parts" / UNLINKED / "part.yaml").write_text("PN: [not, a, pn\n", encoding="utf-8")
    current = current_read_side(lamp_arm, read_record(lamp_arm))
    assert isinstance(current, NoSide)
    earlier = sealed_v1(lamp_arm, record)
    impact = compared(lamp_arm, earlier, current)
    shown = payload(impact, reopened(lamp_arm, impact, earlier, current))
    findings = [found for found in shown.findings if found.code == COMPARISON_INCOMPLETE]
    assert findings and len(findings) == len(impact.incomplete)
    assert all("may affect unknown subjects, at least " in found.message for found in findings)
    assert not current.parts_complete
    assert readable in current.parts and UNLINKED not in current.parts
    assert all(unread.subjects_unknown for unread in impact.incomplete)
    # The readable new part is in no sealed side, so only the current side's read parts can name it.
    assert all(any(readable in subject for subject in unread.subjects) for unread in impact.incomplete)
    assert all(readable in found.message for found in findings)
