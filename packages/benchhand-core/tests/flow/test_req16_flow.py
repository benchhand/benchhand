# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""REQ-16 end to end through the services (spec 012, B11; FR-038, FR-043, FR-045, SC-001, SC-003, SC-004, SC-005,
SC-008; quickstart section 7). It extends spec 001's FR-051 flow test.

The run is on a synthetic record, the project template with one bought part and two interfaces, and the prototype
flow whose analysis gate is a single human gate (`test_freeze_check`) and whose freeze edge declares no gate. Every
decision is written by the writer, through `flow.transition`; the test touches `design/decisions/` only to read it.
The steps:

1. the analysis gate is approved on v1: DR-001, with one item per approved thing the record holds;
2. the stage is put at the design freeze by hand, as a person could, and one interface is changed;
3. the freeze is refused naming that one item, and writes nothing;
4. the analysis gate comes up again on v2: its view lists the one item with its diff, and the approval, DR-002,
   re-approves it;
5. the freeze goes through.

The provisional step of SC-004 runs on a copy of the record at the start, on the hybrid profile."""

from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_contracts import schema_at
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.flow.flow_schema import ApprovedItemStatus, GateView
from benchhand_contracts.models.record.common_schema import Stage
from benchhand_contracts.models.record.decision_schema import Channel, GateDecision, Status
from benchhand_core.flow.approval_scope import item_scope
from benchhand_core.flow.decision_request import RequestContext
from benchhand_core.flow.decision_writer import declared_edges
from benchhand_core.flow.item_states import current_item_states
from benchhand_core.flow.transition import FlowResult, transition
from benchhand_core.flow.unconfirmed import UnconfirmedItems, current_unconfirmed_items
from benchhand_core.gateflow.definition import LoadedFlow
from benchhand_core.record import documents
from benchhand_core.record.evidence.reader import version_digest
from benchhand_core.record.store import decision_from_text, read_record, render_new_decision
from benchhand_core.record.validate import validate
from capability_catalogue.catalogue import load_catalogue
from record.evidence.conftest import build_legacy as build
from repo_support import CHECKOUT

from .conftest import PROTOTYPE_FLOW
from .test_approval_scope import _record, _synthetic
from .test_decision_request import APPROVAL, DAY, _policy, _write, decide
from .test_freeze_check import FREEZE_EDGE, _freeze_flow
from .test_item_states import INTERFACES, OUTSIDE, _edit_interface
from .test_migrated_confirmation import _stage
from .test_provisional_step import VERSION, _context, _flow, _recorded, _repeat, _request
from .transition_support import _approval_request, _approve, _project, _stage_of, _state

DECISIONS = documents.DECISIONS_DIR
CHANGED_TEXT = "Grips the shaft harder."
ITEM = ("interface", "IF-002")


def _decisions(root: Path) -> dict[str, bytes]:
    """Every file of `design/decisions/` by name, as it lies on disk."""
    folder = root / DECISIONS
    return {path.name: path.read_bytes() for path in sorted(folder.glob("*")) if folder.is_dir()}


def _front(root: Path, decision_id: str) -> GateDecision:
    path = next((root / DECISIONS).glob(f"{decision_id}-*.md"))
    front = decision_from_text(path.name, path.read_text(encoding="utf-8")).front
    assert isinstance(front, GateDecision)
    return front


@dataclass
class Provisional:
    """The provisional step on a copy of the record: the decision it wrote, the folder after it and after the
    repeat of the same request, and what the repeat returned."""

    root: Path
    written: GateDecision
    before_repeat: dict[str, bytes]
    after_repeat: dict[str, bytes]
    repeat: object


@dataclass
class Run:
    """What the REQ-16 run saw, step by step."""

    root: Path
    flow: LoadedFlow
    approved: FlowResult
    scope_items: int
    stage_after_approval: str
    stage_after_change: str
    changed: list[tuple[str, str, str]]
    unconfirmed_after_change: UnconfirmedItems
    refused_freeze: FlowResult
    project_before_refusal: dict[str, bytes]
    project_after_refusal: dict[str, bytes]
    card: FlowResult
    reapproved: FlowResult
    unconfirmed_after_reapproval: UnconfirmedItems
    freeze: FlowResult
    decisions_written: dict[str, bytes]
    provisional: Provisional


def _install_flow(tmp_path: Path) -> LoadedFlow:
    folder = tmp_path / "flow"
    shutil.copytree(PROTOTYPE_FLOW, folder)
    return _freeze_flow(folder, FREEZE_EDGE)


def _changed(root: Path) -> list[tuple[str, str, str]]:
    """The items that aren't `approved` now, from the record read from disk."""
    states = current_item_states(root, _record(root)).states
    return [
        (s.kind.value, s.id, s.status.value) for s in states if s.status is not ApprovedItemStatus.approved
    ]


def _provisional(tmp_path: Path, root: Path) -> Provisional:
    """The provisional step on a copy of the starting record, on the hybrid profile, then the same request again."""
    copy = tmp_path / "provisional"
    shutil.copytree(root, copy)
    hybrid_folder = tmp_path / "hybrid"
    shutil.copytree(PROTOTYPE_FLOW, hybrid_folder)
    shutil.copyfile(PROTOTYPE_FLOW.parent / "hybrid" / "flow.yaml", hybrid_folder / "flow.yaml")
    hybrid = _flow(hybrid_folder)
    request = _request(version=VERSION)
    written = _recorded(copy, hybrid, Stage.layout, request)
    before = _decisions(copy)
    repeat = _repeat(copy, _context(copy, hybrid, Stage.layout), request)
    return Provisional(copy, written, before, _decisions(copy), repeat)


@pytest.fixture(scope="module")
def run(tmp_path_factory: pytest.TempPathFactory) -> Run:
    tmp_path = tmp_path_factory.mktemp("req16")
    flow = _install_flow(tmp_path)
    root = tmp_path / "project"
    _synthetic(root, tmp_path / "lamp-arm")
    # Two interfaces between things outside the record's parts, so that an edit of one moves no part.
    (root / INTERFACES).write_text(yaml.safe_dump({"interfaces": OUTSIDE}), encoding="utf-8")
    provisional = _provisional(tmp_path, root)
    _stage(root, "analysis")
    build(root)
    state = _state(root, flow)

    approved = _approve(state, version="v1", request=_approval_request())
    assert approved.status is EnvelopeStatus.ok, (approved.reason, approved.findings)
    scope = _front(root, "DR-001").scope
    assert scope is not None
    stage_after_approval = _stage_of(root)
    _stage(root, "design_freeze")

    _edit_interface(root, ITEM[1], CHANGED_TEXT)
    changed = _changed(root)
    unconfirmed = current_unconfirmed_items(root, _record(root), legacy_record=True)
    stage_after_change = _stage_of(root)

    before = _project(root)
    refused = transition(state)
    after = _project(root)

    _stage(root, "analysis")
    build(root, "v2")
    card = transition(state, version="v2", request=_approval_request())
    assert card.gate_view is not None
    seen = _approval_request(listing_sha256=card.gate_view.listing_sha256)
    reapproved = transition(state, version="v2", request=seen)
    after_reapproval = current_unconfirmed_items(root, _record(root), legacy_record=True)
    _stage(root, "design_freeze")
    freeze = transition(state)
    return Run(
        root,
        flow,
        approved,
        len(scope.items),
        stage_after_approval,
        stage_after_change,
        changed,
        unconfirmed,
        refused,
        before,
        after,
        card,
        reapproved,
        after_reapproval,
        freeze,
        _decisions(root),
        provisional,
    )


# --- the run itself -------------------------------------------------------------------------------------------


def test_the_run_approves_then_reapproves_then_freezes_through_the_services(run: Run) -> None:
    assert (run.approved.status, run.approved.decision_id, run.stage_after_approval) == (
        EnvelopeStatus.ok,
        "DR-001",
        "critique",
    )
    assert (run.reapproved.status, run.reapproved.decision_id) == (EnvelopeStatus.ok, "DR-002")
    assert (run.freeze.status, run.freeze.reason, run.freeze.decision_id, run.freeze.findings) == (
        EnvelopeStatus.ok,
        None,
        None,
        (),
    )
    assert _stage_of(run.root) == "release"


# --- SC-001: the writer wrote every decision ------------------------------------------------------------------

INDEX = "index.md"


def _is_what_the_writer_renders(files: dict[str, bytes]) -> None:
    """Each decision file is byte for byte what the record store renders for the decision it parses to."""
    for name, data in files.items():
        if name != INDEX:
            path, text = render_new_decision(decision_from_text(name, data.decode("utf-8")))
            assert (Path(path).name, text.encode("utf-8")) == (name, data)


def test_every_decision_file_of_the_run_is_what_the_writer_renders_and_no_other_file_is_there(
    run: Run,
) -> None:
    """100% of the decision files come from the writer (SC-001): the folder holds DR-001, DR-002 and the index the
    writer regenerates, and nothing else; the test itself wrote none."""
    assert sorted(run.decisions_written) == [
        "DR-001-analysis-approved-on-v1.md",
        "DR-002-analysis-approved-on-v2.md",
        INDEX,
    ]
    _is_what_the_writer_renders(run.decisions_written)
    index = run.decisions_written[INDEX].decode("utf-8")
    assert "DR-001-analysis-approved-on-v1.md" in index and "DR-002-analysis-approved-on-v2.md" in index


def test_the_provisional_decision_file_is_what_the_writer_renders_too(run: Run) -> None:
    assert sorted(run.provisional.after_repeat) == ["DR-001-layout-freeze-provisional-on-v3.md", INDEX]
    _is_what_the_writer_renders(run.provisional.after_repeat)


# --- SC-005: one item of N reopens and the stage stays --------------------------------------------------------


def test_changing_one_of_n_approved_items_marks_exactly_one_changed_and_leaves_the_stage(run: Run) -> None:
    assert run.scope_items == 5  # the part, the two interfaces, the one requirement and its verification
    assert run.changed == [("interface", "IF-002", "changed_since_approval")]
    assert run.stage_after_change == "design_freeze"


def test_the_unconfirmed_list_before_the_next_gate_holds_that_one_item_and_nothing_after_its_reapproval(
    run: Run,
) -> None:
    before = run.unconfirmed_after_change
    assert [(i.kind.value, i.id, i.decision, i.status.value) for i in before.items] == [
        ("interface", "IF-002", "DR-001", "changed_since_approval")
    ]
    assert (before.migrated_decisions, before.evidence_blockers) == ((), ())
    assert run.unconfirmed_after_reapproval.empty


def test_the_freeze_is_refused_naming_the_one_item_and_writes_nothing(run: Run) -> None:
    result = run.refused_freeze
    assert result.status is EnvelopeStatus.refused and result.decision_id is None
    assert [(f.code, f.subject) for f in result.findings] == [("approval.unconfirmed", "interface:IF-002")]
    assert run.project_after_refusal == run.project_before_refusal


# --- FR-038: the next gate shows the diff, and the re-approval reopens only that item -------------------------


def test_the_next_gate_lists_only_that_item_with_its_diff(run: Run) -> None:
    result = run.card
    assert result.status is EnvelopeStatus.refused
    assert [f.code for f in result.findings] == ["approval.view_stale"]
    view = result.gate_view
    assert isinstance(view, GateView)
    assert [(i.kind.value, i.id, i.status.value) for i in view.items] == [("interface", "IF-002", "changed")]
    (item,) = view.items
    assert item.baseline is not None and item.baseline.decision == "DR-001" and item.baseline.version == "v1"
    assert (
        '-  "description": "Grips."' in item.diff
        and '+  "description": "Grips the shaft harder."' in item.diff
    )
    assert (view.migrated_decisions, view.evidence_blockers) == ([], [])


def test_the_reapproval_reapproves_only_the_changed_item_and_the_others_keep_their_baseline(run: Run) -> None:
    front = _front(run.root, "DR-002")
    assert front.scope is not None and len(front.scope.items) == run.scope_items
    assert {(i.kind.value, i.id): i.reapproves for i in front.scope.items if i.reapproves} == {ITEM: "DR-001"}


# --- SC-003: what each gate decision carries ------------------------------------------------------------------


def _gate_decisions(root: Path) -> list[GateDecision]:
    return [d.front for d in read_record(root).decisions.values() if isinstance(d.front, GateDecision)]


def test_every_gate_decision_of_the_run_carries_its_evidence_digest_and_its_transition(run: Run) -> None:
    written = [*_gate_decisions(run.root), run.provisional.written]
    assert [(d.id, d.status.value) for d in written] == [
        ("DR-001", "approved"),
        ("DR-002", "approved"),
        ("DR-001", "provisional"),
    ]
    for front in written:
        assert front.evidence_sha256 is not None and len(front.evidence_sha256) == 64
        assert front.transition is not None
    assert [(d.transition.from_.value, d.transition.to.value) for d in written if d.transition] == [
        ("analysis", "critique"),
        ("analysis", "critique"),
        ("layout", "parts"),
    ]


def test_every_human_gate_approval_of_the_run_carries_its_scope(run: Run) -> None:
    approvals = [d for d in _gate_decisions(run.root) if d.status is Status.approved]
    assert [d.id for d in approvals] == ["DR-001", "DR-002"]
    assert all(d.scope is not None and d.scope.items for d in approvals)
    assert all(d.approval is not None and d.approval.channel is Channel.chat for d in approvals)


def test_the_release_decision_carries_its_digest_and_scope_and_no_transition(
    run: Run, tmp_path: Path
) -> None:
    """The release decision is the one gate decision with no edge (FR-054). `transition` leaves the release step
    to bead `bhn-9fbb` (STUB), so the decision comes from the request service and the writer it calls."""
    root = tmp_path / "release"
    shutil.copytree(run.root, root)
    flow = run.flow.flow
    record = _record(root)
    digest = version_digest(root, record, "v2", legacy_record=True).digest
    assert digest is not None
    context = RequestContext(
        flow, _policy(root, flow), Stage.release, _gate_decisions(root), digest, DAY,
        scope=item_scope(root, record),
    )  # fmt: skip
    request = _request(
        to="release", version="v2", decision={"gate": "release", "status": "approved"}, approval=APPROVAL
    )

    written = _write(root, decide(context, request), flow)

    front = written.front
    assert isinstance(front, GateDecision)
    assert (front.id, front.gate, front.transition) == ("DR-003", "release", None)
    assert front.evidence_sha256 == digest and front.scope is not None and front.scope.items


# --- SC-004: the provisional step ----------------------------------------------------------------------------


def test_a_repeated_provisional_step_writes_no_file_and_returns_the_decision_it_wrote(run: Run) -> None:
    step = run.provisional
    assert step.before_repeat == step.after_repeat
    assert sorted(step.after_repeat) == ["DR-001-layout-freeze-provisional-on-v3.md", INDEX]
    assert isinstance(step.repeat, GateDecision) and step.repeat == step.written
    assert step.written.approval is not None and step.written.approval.channel is Channel.auto


# --- FR-045: a hand edit, and an engine that signs nothing ----------------------------------------------------


def _edges(run: Run) -> Any:
    return declared_edges(run.flow.flow)


def _own(root: Path, run: Run, name: str) -> list[tuple[str, str]]:
    return [
        (f.code, f.severity.value)
        for f in validate(root, edges=_edges(run))
        if f.path == f"{DECISIONS}/{name}"
    ]


def _edited(run: Run, tmp_path: Path, name: str, edit: Any) -> Path:
    root = tmp_path / "edited"
    shutil.copytree(run.root, root)
    path = root / DECISIONS / name
    front, _, body = path.read_text(encoding="utf-8").removeprefix("---\n").partition("\n---\n")
    data = yaml.safe_load(front)
    edit(data)
    path.write_text(f"---\n{yaml.safe_dump(data, sort_keys=False)}---\n{body}", encoding="utf-8")
    return root


SECOND = "DR-002-analysis-approved-on-v2.md"


def test_validate_reports_a_hand_edit_to_a_transition_the_flow_does_not_declare(
    run: Run, tmp_path: Path
) -> None:
    assert _own(run.root, run, SECOND) == []

    def backward(data: dict[str, Any]) -> None:
        data["transition"] = {"from": "critique", "to": "analysis"}

    root = _edited(run, tmp_path, SECOND, backward)

    assert _own(root, run, SECOND) == [("decision.transition_undeclared", "error")]


def test_validate_reports_a_hand_edit_the_contract_refuses(run: Run, tmp_path: Path) -> None:
    def blank_quote(data: dict[str, Any]) -> None:
        data["approval"]["quote"] = ""

    root = _edited(run, tmp_path, SECOND, blank_quote)

    found = _own(root, run, SECOND)
    assert found and all(severity == "error" for _, severity in found)


def test_a_hand_edit_the_rules_allow_is_no_finding_and_the_engine_reads_it_without_a_signature_to_break(
    run: Run, tmp_path: Path
) -> None:
    def reword(data: dict[str, Any]) -> None:
        data["title"] = "Analysis approved again, by hand"

    root = _edited(run, tmp_path, SECOND, reword)

    assert _own(root, run, SECOND) == []
    assert _front(root, "DR-002").title == "Analysis approved again, by hand"
    _stage(root, "design_freeze")
    result = transition(_state(root, run.flow))
    assert (result.status, result.findings) == (EnvelopeStatus.ok, ())
    assert _stage_of(root) == "release"


def test_the_engine_signs_nothing_the_contract_has_no_signature_field_and_the_approvals_carry_no_manifest_digest(
    run: Run,
) -> None:
    schema = schema_at("https://benchhand.dev/contracts/record/decision.schema.json")
    fields = {
        name
        for model in ("gate_decision", "design_decision", "approval")
        for name in schema["$defs"][model]["properties"]
    }
    assert not {name for name in fields if any(word in name for word in ("sign", "mac", "seal", "secret"))}
    assert [front.approval.manifest_sha256 for front in _gate_decisions(run.root) if front.approval] == [
        None,
        None,
    ]


# --- FR-043: no tool and no command of this spec --------------------------------------------------------------


def test_spec_012_adds_no_mcp_tool_and_no_cli_command_to_the_capability_catalogue() -> None:
    repo = CHECKOUT
    catalogue = load_catalogue(repo / "docs/architecture/capabilities").data
    spec_012 = {"decision-records", "scoped-reapproval", "decision-manifest-hash"}

    live = [
        (kind, entry["name"])
        for kind in ("tools", "cli")
        for entry in catalogue[kind]
        if entry["capability"] in spec_012 and entry["status"] != "dropped"
    ]

    assert live == []
    transition_tool = next(t for t in catalogue["tools"] if t["name"] == "flow.transition")
    assert transition_tool["capability"] == "flow-engine"
