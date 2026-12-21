# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Changed since approval (spec 012, AP-6, plan B7; FR-028 to FR-031, FR-066, FR-067, FR-069, SC-005).

The cases run on the synthetic record of `test_approval_scope` (one part and two interfaces) and on a copy of the
reference lamp-arm record. An approval goes through the decision writer, the record is read again from disk after
each change, and `current_item_states` fingerprints its items as their files read then. The selector cases run
the flow's `reapproval_scope` through the loader's own checked program."""

from __future__ import annotations

import dataclasses
import shutil
from collections.abc import Mapping
from pathlib import Path

import pytest
import yaml
from benchhand_contracts.models.flow.activation_schema import ReapprovalChange, ReapprovalItem
from benchhand_contracts.models.flow.flow_schema import ApprovedItem, ApprovedItemKind, ApprovedItemStatus
from benchhand_contracts.models.record.decision_schema import Channel, GateDecision, Status
from benchhand_core.flow.approval_scope import ItemScope, item_scope
from benchhand_core.flow.cel import ScopeSlot
from benchhand_core.flow.definition import Flow
from benchhand_core.flow.item_states import Selector, baselines, current_item_states, item_states
from benchhand_core.flow.loader import load_flow
from benchhand_core.record.model import Record, as_json

from .conftest import SyntaxOnlyCel, flow_source, verified_bundles
from .test_approval_scope import (
    DECISIONS,
    INSERT,
    LMP_0010,
    SCORES,
    _approved,
    _record,
    _synthetic,
    _without_requirements,
)
from .test_approval_scope import hybrid as hybrid  # noqa: F401 - the fixture

APPROVED = ApprovedItemStatus.approved
CHANGED = ApprovedItemStatus.changed_since_approval
PRODUCT = "design/product.yaml"
INTERFACES = "design/interfaces.yaml"


def _read(root: Path) -> Record:
    """The synthetic record as read from disk, with its requirements dropped in process as `_synthetic` does."""
    return _without_requirements(_record(root))


def _states(root: Path, selector: Selector | None = None) -> dict[tuple[str, str], tuple[str, str | None]]:
    """Each approved item's (status, fingerprint) by (kind, id), computed from the record read from disk."""
    found = current_item_states(root, _read(root), selector)
    return {(state.kind.value, state.id): (state.status.value, state.fingerprint) for state in found.states}


def _statuses(root: Path, selector: Selector | None = None) -> dict[tuple[str, str], str]:
    return {key: status for key, (status, _) in _states(root, selector).items()}


def _edit_interface(root: Path, ident: str, description: str) -> str:
    """Change `description` of interface `ident` in interfaces.yaml; the text before the edit."""
    path = root / INTERFACES
    before = path.read_text(encoding="utf-8")
    data = yaml.safe_load(before)
    next(item for item in data["interfaces"] if item["id"] == ident)["description"] = description
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return before


# Two interfaces between things outside the record's parts, so that an edit of one moves no part: a part's
# fingerprint follows every interface that names it (spec 007's `interface` domain).
OUTSIDE = [
    {"id": "IF-001", "type": "mounting", "from": "work_surface", "to": "shaft", "description": "Sits."},
    {"id": "IF-002", "type": "mounting", "from": "work_surface", "to": "base", "description": "Grips."},
]


def _approved_synthetic(tmp_path: Path, hybrid: Flow) -> Path:
    """The synthetic record, with its two interfaces outside its part, approved: three items."""
    root = tmp_path / "project"
    _synthetic(root, tmp_path / "lamp-arm")
    (root / INTERFACES).write_text(yaml.safe_dump({"interfaces": OUTSIDE}), encoding="utf-8")
    _approved(root, hybrid, item_scope(root, _read(root)))
    return root


def _selector(text: str, flow_root: Path) -> Selector:
    """The selector of a flow whose `reapproval_scope` is `text`, through the loader's checked program."""
    source = flow_source(flow_root).replace(
        b"\nrules:\n", f"\nreapproval_scope: '{text}'\n\nrules:\n".encode(), 1
    )
    cel = SyntaxOnlyCel()
    load = load_flow(source, cel=cel, rule_lists=verified_bundles(flow_root))
    assert load.flow is not None, load.issues
    assert (ScopeSlot.approval_scope_selector, text) in cel.checked
    selector = Selector.of(load.flow, cel)
    assert selector is not None
    return selector


# --- the state of each item ---------------------------------------------------------------------------------


def test_an_item_is_approved_while_its_fingerprint_matches_the_one_recorded_at_approval(
    tmp_path: Path, hybrid: Flow
) -> None:
    root = _approved_synthetic(tmp_path, hybrid)

    assert _states(root) == {
        ("interface", "IF-001"): (
            "approved",
            "cdc63265f1e2ca01c7258f8699f1dca2ff7fe0a1cc489e7c6f416169a916d8c3",
        ),
        ("interface", "IF-002"): (
            "approved",
            "7093eaa6946761ea3c10906bc8f4e8f46e3c7536e4d55869e70bed3887ba2552",
        ),
        ("part", "PRT-0001"): (
            "approved",
            "e9de052438a30e370e7ba699a73feb6abfc7d5c506b14a4fc00d05c42fc35c82",
        ),
    }
    found = current_item_states(root, _read(root))
    assert {state.decision for state in found.states} == {"DR-001"}
    assert (found.additions, found.incomplete_scope, found.findings) == ((), (), ())


def test_changing_one_of_two_approved_interfaces_marks_only_that_one_and_leaves_the_rest_alone(
    tmp_path: Path, hybrid: Flow, flow_folder: Path
) -> None:
    root = _approved_synthetic(tmp_path, hybrid)
    before = _states(root)
    decisions = {path.name: path.read_bytes() for path in (root / DECISIONS).iterdir()}
    product = (root / PRODUCT).read_bytes()

    _edit_interface(root, "IF-002", "Grips the shaft harder.")

    after = _states(root)
    assert {key: status for key, (status, _) in after.items()} == {
        ("interface", "IF-001"): "approved",
        ("interface", "IF-002"): "changed_since_approval",
        ("part", "PRT-0001"): "approved",
    }
    assert after[("interface", "IF-002")][1] != before[("interface", "IF-002")][1]
    assert after[("interface", "IF-001")] == before[("interface", "IF-001")]
    assert after[("part", "PRT-0001")] == before[("part", "PRT-0001")]
    # A flow whose selector adds nothing gives the same states (SC-005).
    assert _states(root, _selector("false", flow_folder)) == after
    # The stage and the approval's own file stay where they are: a change writes nothing (FR-029).
    assert (root / PRODUCT).read_bytes() == product
    assert {path.name: path.read_bytes() for path in (root / DECISIONS).iterdir()} == decisions


def test_a_restored_fingerprint_returns_the_item_to_approved(tmp_path: Path, hybrid: Flow) -> None:
    root = _approved_synthetic(tmp_path, hybrid)
    original = _edit_interface(root, "IF-001", "Sits somewhere else.")
    assert _statuses(root)[("interface", "IF-001")] == "changed_since_approval"

    (root / INTERFACES).write_text(original, encoding="utf-8")

    assert _statuses(root) == {
        ("interface", "IF-001"): "approved",
        ("interface", "IF-002"): "approved",
        ("part", "PRT-0001"): "approved",
    }


def test_an_approved_item_that_is_gone_is_removed_with_no_fingerprint_and_the_others_stay(
    tmp_path: Path, hybrid: Flow
) -> None:
    root = _approved_synthetic(tmp_path, hybrid)
    path = root / INTERFACES
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["interfaces"] = [item for item in data["interfaces"] if item["id"] != "IF-002"]
    path.write_text(yaml.safe_dump(data), encoding="utf-8")

    found = current_item_states(root, _read(root))

    assert [(s.kind.value, s.id, s.decision, s.status.value, s.fingerprint) for s in found.states] == [
        (
            "interface",
            "IF-001",
            "DR-001",
            "approved",
            "cdc63265f1e2ca01c7258f8699f1dca2ff7fe0a1cc489e7c6f416169a916d8c3",
        ),
        ("interface", "IF-002", "DR-001", "removed", None),
        (
            "part",
            "PRT-0001",
            "DR-001",
            "approved",
            "e9de052438a30e370e7ba699a73feb6abfc7d5c506b14a4fc00d05c42fc35c82",
        ),
    ]
    assert found.additions == ()


# --- additions ---------------------------------------------------------------------------------------------------


def test_a_new_interface_is_an_addition_and_changes_no_approved_item(tmp_path: Path, hybrid: Flow) -> None:
    root = _approved_synthetic(tmp_path, hybrid)
    before = _states(root)
    path = root / INTERFACES
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["interfaces"].append(
        {
            "id": "IF-003",
            "type": "mounting",
            "from": "work_surface",
            "to": "wall",
            "description": "Bolts down.",
        }
    )
    path.write_text(yaml.safe_dump(data), encoding="utf-8")

    found = current_item_states(root, _read(root))

    assert [(item.kind.value, item.id) for item in found.additions] == [("interface", "IF-003")]
    assert {(s.kind.value, s.id): (s.status.value, s.fingerprint) for s in found.states} == before


def _with_scores(lamp_arm: Path) -> ItemScope:
    """The lamp-arm record's items with a candidate that has preference scores, so that all nine kinds are held."""
    record = _record(lamp_arm)
    selection = record.manufacturing["selection"]
    data = as_json(selection)
    data["candidates"] = [
        {
            "id": "printed",
            "title": "Printed arm",
            "architecture": "one printed arm",
            "parts": [
                {
                    "PN": "LMP-0001",
                    "material_profile": "petg",
                    "route": [{"kind": "fdm", "capability": "h2d"}],
                }
            ],
            "evaluations": [{"requirement": "REQ-001", "outcome": "unknown", "method": "no data"}],
            "pros": ["cheap"],
            "cons": ["slow"],
            "tradeoffs": ["cost against time"],
            "preference_scores": SCORES,
        }
    ]
    data.update(
        status="assessed",
        assessment={"input_sha256": "a" * 64, "method": "selection 1", "date": "2026-01-01"},
    )
    manufacturing = {**record.manufacturing, "selection": type(selection).model_validate(data)}
    return item_scope(lamp_arm, dataclasses.replace(record, manufacturing=manufacturing))


def test_an_item_of_each_of_the_nine_kinds_the_approval_doesnt_list_is_an_addition(
    lamp_arm: Path, hybrid: Flow
) -> None:
    # The approval lists every item but the first of each kind, as if those were new since: a new requirement
    # (which the five kinds of the first ADR left out) among them.
    scope = _with_scores(lamp_arm)
    first = {item.kind: item for item in reversed(scope.items)}
    assert {kind.value for kind in first} == {
        "concept",
        "envelope",
        "interface",
        "joint",
        "part",
        "requirement",
        "verification",
        "variant",
        "scores",
    }
    _approved(
        lamp_arm, hybrid, ItemScope(tuple(item for item in scope.items if first[item.kind] is not item))
    )

    found = item_states(_record(lamp_arm), scope)

    assert {(item.kind.value, item.id) for item in found.additions} == {
        (kind.value, item.id) for kind, item in first.items()
    }
    assert len(found.additions) == 9
    assert {state.status for state in found.states} == {APPROVED}
    assert len(found.states) == len(scope.items) - 9


def test_a_new_requirement_is_an_addition_with_its_verification(lamp_arm: Path, hybrid: Flow) -> None:
    _approved(lamp_arm, hybrid, item_scope(lamp_arm, _record(lamp_arm)))
    path = lamp_arm / "design" / "requirements.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    extra = dict(data["requirements"][0], id="REQ-099", text="A requirement added after the approval")
    data["requirements"].append(extra)
    path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")

    record = _record(lamp_arm)
    found = item_states(record, item_scope(lamp_arm, record))

    assert [(item.kind.value, item.id) for item in found.additions] == [
        ("requirement", "REQ-099"),
        ("verification", "REQ-099"),
    ]
    # The concept's own fingerprint reads the requirements, so it is the one change; no other item moves.
    assert [(s.kind.value, s.id) for s in found.states if s.status is CHANGED] == [("concept", "concept")]


# --- the baseline --------------------------------------------------------------------------------------------


def test_a_second_change_after_a_re_approval_compares_with_the_re_approval(
    tmp_path: Path, hybrid: Flow
) -> None:
    root = _approved_synthetic(tmp_path, hybrid)
    _edit_interface(root, "IF-001", "First change.")
    assert _statuses(root)[("interface", "IF-001")] == "changed_since_approval"
    _approved(root, hybrid, item_scope(root, _read(root)))
    assert baselines(_read(root))[(ApprovedItemKind.interface, "IF-001")].decision == "DR-002"
    assert _statuses(root)[("interface", "IF-001")] == "approved"

    _edit_interface(root, "IF-001", "Second change.")

    found = current_item_states(root, _read(root))
    assert {(s.id, s.decision, s.status.value) for s in found.states} == {
        ("IF-001", "DR-002", "changed_since_approval"),
        ("IF-002", "DR-002", "approved"),
        ("PRT-0001", "DR-002", "approved"),
    }
    # The first approval's fingerprint no longer counts: undoing the second change to it isn't an approval.
    _edit_interface(root, "IF-001", "First change.")
    assert _statuses(root)[("interface", "IF-001")] == "approved"


def test_a_provisional_a_voided_and_an_auto_approval_are_no_baseline(tmp_path: Path, hybrid: Flow) -> None:
    root = _approved_synthetic(tmp_path, hybrid)
    record = _read(root)
    (decision,) = record.decisions.values()
    front = decision.front
    assert isinstance(front, GateDecision) and front.approval is not None
    cases = {
        "provisional": front.model_copy(update={"status": Status.provisional, "approval": None}),
        "auto": front.model_copy(
            update={"approval": front.approval.model_copy(update={"channel": Channel.auto})}
        ),
        "unscoped": front.model_copy(update={"scope": None}),
    }
    for name, replaced in cases.items():
        record.decisions = {decision.front.id: dataclasses.replace(decision, front=replaced)}
        assert baselines(record) == {}, name
    void = front.model_copy(update={"id": "DR-002", "status": Status.void, "supersedes": [front.id]})
    record.decisions = {front.id: decision, "DR-002": dataclasses.replace(decision, front=void)}
    assert baselines(record) == {}


# --- the selector --------------------------------------------------------------------------------------------

# The lamp-arm record's insert file moves the part LMP-0010 and the joint J-009 and nothing else (spec 007's
# fingerprints); the selectors below add the interface IF-001 to a change of that part.
CHANGED_PART = 'change.items.exists(c, c.kind == "part" && c.id == "LMP-0010")'
PICKS_IF_001 = f'{CHANGED_PART} && item.kind == "interface" && item.id == "IF-001"'
MOVED = {("part", "LMP-0010"), ("joint", "J-009")}


def _approved_lamp_arm(lamp_arm: Path, hybrid: Flow) -> None:
    _approved(lamp_arm, hybrid, item_scope(lamp_arm, _record(lamp_arm)))


def _lamp_changed(root: Path, selector: Selector | None = None) -> set[tuple[str, str]]:
    """The items `changed_since_approval` in the lamp-arm record as read from disk now."""
    record = _record(root)
    found = item_states(record, item_scope(root, record), selector)
    return {(state.kind.value, state.id) for state in found.states if state.status is CHANGED}


def _change_insert(root: Path) -> bytes:
    """Flip one byte of the insert file; its bytes before."""
    path = root / INSERT
    data = path.read_bytes()
    path.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
    return data


def test_an_interface_the_selector_picks_for_a_changed_part_is_changed_and_returns_once_the_change_is_undone(
    lamp_arm: Path, hybrid: Flow, flow_folder: Path
) -> None:
    _approved_lamp_arm(lamp_arm, hybrid)
    selector = _selector(PICKS_IF_001, flow_folder)
    original = _change_insert(lamp_arm)

    assert _lamp_changed(lamp_arm) == MOVED
    assert _lamp_changed(lamp_arm, selector) == MOVED | {("interface", "IF-001")}
    (lamp_arm / INSERT).write_bytes(original)

    assert _lamp_changed(lamp_arm, selector) == set()


def test_an_interface_the_selector_picked_returns_to_approved_once_the_selector_gives_false(
    lamp_arm: Path, hybrid: Flow, flow_folder: Path
) -> None:
    _approved_lamp_arm(lamp_arm, hybrid)
    _change_insert(lamp_arm)
    picks = _selector(PICKS_IF_001, flow_folder)
    declines = _selector("false", flow_folder)

    assert ("interface", "IF-001") in _lamp_changed(lamp_arm, picks)
    assert _lamp_changed(lamp_arm, declines) == MOVED


def test_a_selector_that_gives_false_for_an_item_whose_fingerprint_changed_leaves_it_changed(
    lamp_arm: Path, hybrid: Flow, flow_folder: Path
) -> None:
    _approved_lamp_arm(lamp_arm, hybrid)
    _change_insert(lamp_arm)

    assert _lamp_changed(lamp_arm, _selector("false", flow_folder)) == MOVED


def test_a_selector_runs_for_every_item_in_scope_also_when_nothing_changed(
    lamp_arm: Path, hybrid: Flow, flow_folder: Path
) -> None:
    _approved_lamp_arm(lamp_arm, hybrid)

    assert _lamp_changed(
        lamp_arm, _selector('item.id == "IF-001" || item.id == "LMP-0010"', flow_folder)
    ) == {
        ("interface", "IF-001"),
        ("part", "LMP-0010"),
    }


def test_a_selector_that_fails_marks_the_item_changed_with_its_finding_though_nothing_changed(
    lamp_arm: Path, hybrid: Flow, flow_folder: Path
) -> None:
    _approved_lamp_arm(lamp_arm, hybrid)
    failing = _selector('item.id == "IF-002" && 1 / change.items.size() == 1', flow_folder)
    record = _record(lamp_arm)

    found = item_states(record, item_scope(lamp_arm, record), failing)

    assert {(s.kind.value, s.id) for s in found.states if s.status is CHANGED} == {("interface", "IF-002")}
    assert [(f.code, f.path, f.pointer, f.subject) for f in found.findings] == [
        ("approval.selector_failed", "flow.yaml", "/reapproval_scope", "interface:IF-002")
    ]


def test_a_selector_that_gives_no_true_or_false_marks_the_item_changed(
    lamp_arm: Path, hybrid: Flow, flow_folder: Path
) -> None:
    _approved_lamp_arm(lamp_arm, hybrid)
    record = _record(lamp_arm)
    selector = _selector("true", flow_folder)

    class Wordy(SyntaxOnlyCel):
        def eval(self, program: object, activation: Mapping[str, object]) -> object:
            return "yes"

    found = item_states(record, item_scope(lamp_arm, record), dataclasses.replace(selector, cel=Wordy()))

    assert {s.status for s in found.states} == {CHANGED}
    assert [f.code for f in found.findings] == ["approval.selector_failed"] * len(found.states)


# --- an item that doesn't read ---------------------------------------------------------------------------------


def test_an_item_whose_relied_on_file_does_not_read_is_unreadable_and_returns_once_it_reads_unchanged(
    lamp_arm: Path, hybrid: Flow
) -> None:
    _approved(lamp_arm, hybrid, item_scope(lamp_arm, _record(lamp_arm)))
    kept = lamp_arm.parent / "kept.md"
    shutil.move(lamp_arm / INSERT, kept)

    found = item_states(_record(lamp_arm), item_scope(lamp_arm, _record(lamp_arm)))

    unread = [
        (s.kind.value, s.id, s.status.value, s.fingerprint)
        for s in found.states
        if s.status.value != "approved"
    ]
    assert unread == [("joint", "J-009", "unreadable", None), ("part", "LMP-0010", "unreadable", None)]
    assert [(f.code, f.path, f.subject) for f in found.findings] == [
        ("approval.item_unreadable", INSERT, "joint:J-009"),
        ("approval.item_unreadable", INSERT, "part:LMP-0010"),
    ]
    shutil.move(kept, lamp_arm / INSERT)

    again = item_states(_record(lamp_arm), item_scope(lamp_arm, _record(lamp_arm)))

    assert {s.status for s in again.states} == {APPROVED}
    assert again.findings == ()
    states = {(s.kind.value, s.id): s.fingerprint for s in again.states}
    assert states[("part", "LMP-0010")] == LMP_0010


def test_a_never_approved_item_that_does_not_read_is_incomplete_scope_and_no_state(
    lamp_arm: Path, hybrid: Flow
) -> None:
    _approved(lamp_arm, hybrid, ItemScope(()))
    (lamp_arm / INSERT).unlink()

    found = item_states(_record(lamp_arm), item_scope(lamp_arm, _record(lamp_arm)))

    assert found.states == ()
    assert [(e.kind.value, e.id, e.path) for e in found.incomplete_scope] == [
        ("joint", "J-009", INSERT),
        ("part", "LMP-0010", INSERT),
    ]
    # FR-069: a never-approved item that doesn't read gets the finding too, with no approval at all to hold.
    assert [(f.code, f.path, f.subject) for f in found.findings] == [
        ("approval.item_unreadable", INSERT, "joint:J-009"),
        ("approval.item_unreadable", INSERT, "part:LMP-0010"),
    ]


# --- the cost ------------------------------------------------------------------------------------------------


def test_the_states_of_two_hundred_approved_items_evaluate_the_selector_once_per_item(
    tmp_path: Path, hybrid: Flow, flow_folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The work is counted, not timed: one selector evaluation for each held item, so 200, and not one for each pair
    of items."""
    root = tmp_path / "many"
    record = _synthetic(root, tmp_path / "lamp-arm")
    items = tuple(
        ApprovedItem(kind=ApprovedItemKind.interface, id=f"IF-{n:03d}", fingerprint=f"{n:064x}")
        for n in range(1, 201)
    )
    _approved(root, hybrid, ItemScope(items))
    now = ItemScope(
        tuple(
            item.model_copy(update={"fingerprint": "f" * 64}) if n % 10 == 0 else item
            for n, item in enumerate(items)
        )
    )
    selector = _selector(PICKS_IF_001, flow_folder)
    record = _read(root)

    evaluated: list[str] = []
    picks = Selector.picks

    def counting(self: Selector, item: ReapprovalItem, change: ReapprovalChange) -> bool | None:
        evaluated.append("picked")
        return picks(self, item, change)

    monkeypatch.setattr(Selector, "picks", counting)
    found = item_states(record, now, selector)

    assert len(evaluated) == 200
    assert len(found.states) == 200
    assert sum(state.status is CHANGED for state in found.states) == 20
