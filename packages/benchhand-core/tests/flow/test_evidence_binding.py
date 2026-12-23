# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The evidence-digest binding of an approval (spec 012, AP-6, plan B7; FR-033, FR-068, IR-060).

The cases run on a copy of the reference lamp-arm record. An approval goes through `transition` on its built version
v1, so it records the digest the evidence service forms; each change is made on disk and the record is read again
before the binding and the item states are computed."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.flow.flow_schema import GateViewEvidenceBlocker
from benchhand_core.flow import evidence_binding
from benchhand_core.flow.evidence_binding import BindingState, current_evidence_binding
from benchhand_core.flow.item_states import Selector, current_item_states
from benchhand_core.flow.transition import transition
from benchhand_core.gateflow.definition import LoadedFlow
from benchhand_core.record.model import Record
from benchhand_core.storage.baseline import check_freeze_precondition
from benchhand_core.storage.layout import ProjectLayout
from record.evidence.conftest import build, seal

from .test_approval_scope import DECISIONS, INSERT, UNSCOPED, _approve_intent, _ready, _record
from .test_decision_request import hybrid as hybrid  # noqa: F401 - the fixture
from .test_item_states import _selector
from .transition_support import (
    _approval_request,
    _approve,
    _at,
    _collide,
    _decision,
    _edited_flow,
    _project,
    _stage_of,
    _state,
)
from .transition_support import intent_flow as intent_flow  # noqa: F401 - the fixture

NOTE = "design/manufacturing/sources/note.md"
PICKS_IF_001 = 'item.kind == "interface" && item.id == "IF-001"'
MOVED = {("part", "LMP-0010"), ("joint", "J-009")}


def _binding(root: Path) -> tuple[Record, BindingState]:
    """The record read from disk now, and the binding of its latest person's approval."""
    record = _record(root)
    return record, current_evidence_binding(root, record, legacy_record=True).state


def _approved(root: Path, flow: LoadedFlow) -> str:
    """The intent gate's approval on v1 built; the evidence digest it stored."""
    _ready(root)
    assert _approve_intent(root, flow).decision_id == "DR-011"
    stored = _decision(root, "DR-011").evidence_sha256
    assert stored is not None
    return stored


def _flip_a_byte(path: Path) -> None:
    data = path.read_bytes()
    path.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))


def _add_source(root: Path) -> None:
    """A file under design/manufacturing/sources/: part of the acceptance inventory, relied on by no item."""
    (root / NOTE).parent.mkdir(parents=True, exist_ok=True)
    (root / NOTE).write_text("A measured value.\n", encoding="utf-8")


def _changed(root: Path, selector: Selector | None = None) -> dict[tuple[str, str], str]:
    """Each approved item's status that is not `approved`, from the record read from disk now."""
    record = _record(root)
    found = current_item_states(root, record, selector)
    return {(s.kind.value, s.id): s.status.value for s in found.states if s.status.value != "approved"}


def _states(root: Path, selector: Selector | None = None) -> dict[tuple[str, str], str]:
    """Every item's status, approved ones included, from the record read from disk now."""
    found = current_item_states(root, _record(root), selector)
    return {(s.kind.value, s.id): s.status.value for s in found.states}


def test_an_approval_whose_evidence_digest_changed_no_longer_authorises_the_advance(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    stored = _approved(lamp_arm, intent_flow)
    record, state = _binding(lamp_arm)
    assert state is BindingState.matched
    assert current_evidence_binding(lamp_arm, record, legacy_record=True).authorises
    before = _project(lamp_arm)
    states = _states(lamp_arm)
    assert set(states.values()) == {"approved"} and len(states) == 45

    _flip_a_byte(lamp_arm / INSERT)

    record = _record(lamp_arm)
    found = current_evidence_binding(lamp_arm, record, legacy_record=True)
    assert (found.state, found.authorises) == (BindingState.changed, False)
    assert found.blocker == GateViewEvidenceBlocker(decision="DR-011", evidence_sha256=stored)
    assert [(f.code, f.path, f.pointer, f.subject) for f in found.findings] == [
        ("approval.evidence_changed", "design/decisions", "/evidence_sha256", "DR-011")
    ]
    assert [(a.tool, a.needs_user) for a in found.next_actions] == [("flow.guide", True)]
    # The items the change reaches are changed; every other item keeps its state, and the stage stays (FR-029).
    assert _states(lamp_arm) == {**states, **{key: "changed_since_approval" for key in MOVED}}
    assert _stage_of(lamp_arm) == "specify"
    changed = {path for path, data in _project(lamp_arm).items() if before[path] != data}
    assert changed == {INSERT}


def test_a_changed_digest_with_no_item_change_lists_one_blocker_marks_no_item_and_keeps_the_stage(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    stored = _approved(lamp_arm, intent_flow)

    _add_source(lamp_arm)

    found = current_evidence_binding(lamp_arm, _record(lamp_arm), legacy_record=True)
    assert found.state is BindingState.changed and not found.authorises
    assert found.blocker == GateViewEvidenceBlocker(decision="DR-011", evidence_sha256=stored)
    assert [f.code for f in found.findings] == ["approval.evidence_changed"]
    assert _changed(lamp_arm) == {}
    assert _stage_of(lamp_arm) == "specify"


def test_only_the_latest_persons_approval_is_checked_and_a_later_one_with_the_current_digest_clears_it(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    first = _approved(lamp_arm, intent_flow)
    _add_source(lamp_arm)
    assert _binding(lamp_arm)[1] is BindingState.changed
    product = lamp_arm / "design/product.yaml"  # the stage is put back by hand, as a person could
    product.write_text(
        product.read_text(encoding="utf-8").replace("stage: specify", "stage: layout", 1), encoding="utf-8"
    )
    _at(lamp_arm, "intent")

    again = _approve(_state(lamp_arm, intent_flow), version="v1", request=_approval_request())

    assert (again.status, again.decision_id) == (EnvelopeStatus.ok, "DR-012")
    second = _decision(lamp_arm, "DR-012").evidence_sha256
    assert second is not None and second != first
    record = _record(lamp_arm)
    found = current_evidence_binding(lamp_arm, record, legacy_record=True)
    assert (found.state, found.blocker, found.findings, found.next_actions) == (
        BindingState.matched,
        None,
        (),
        (),
    )
    assert (
        _decision(lamp_arm, "DR-011").evidence_sha256 == first
    )  # the older approval is history, never checked


def test_a_legacy_decision_with_no_stored_digest_gives_no_blocker_and_reads_no_evidence(
    lamp_arm: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A gate decision in the 2.0.0 shape: no scope, no transition and no evidence_sha256.
    _ready(lamp_arm)
    (lamp_arm / DECISIONS / "DR-011-intent-approved.md").write_text(
        UNSCOPED.replace("DR-001", "DR-011"), "utf-8"
    )
    _add_source(lamp_arm)
    record = _record(lamp_arm)
    assert _decision(lamp_arm, "DR-011").evidence_sha256 is None
    reads: list[str] = []
    real = evidence_binding.version_digest

    def spy(*args: Any, **kwargs: Any) -> Any:
        reads.append(str(args[2]))
        return real(*args, **kwargs)

    monkeypatch.setattr(evidence_binding, "version_digest", spy)

    found = current_evidence_binding(lamp_arm, record, legacy_record=True)

    assert reads == []
    assert (found.state, found.blocker, found.findings, found.next_actions, found.authorises) == (
        BindingState.unchecked,
        None,
        (),
        (),
        True,
    )


def test_a_decision_whose_stored_digest_was_checked_and_matched_gives_no_blocker_and_no_finding(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    _approved(lamp_arm, intent_flow)

    found = current_evidence_binding(lamp_arm, _record(lamp_arm), legacy_record=True)

    assert (found.state, found.blocker, found.findings, found.next_actions) == (
        BindingState.matched,
        None,
        (),
        (),
    )


def test_a_record_with_no_person_approval_has_nothing_to_bind(lamp_arm: Path) -> None:
    found = current_evidence_binding(lamp_arm, _record(lamp_arm), legacy_record=True)

    assert (found.state, found.blocker, found.findings, found.authorises) == (
        BindingState.none,
        None,
        (),
        True,
    )


def test_an_approved_version_that_no_longer_forms_a_digest_is_a_blocker_not_a_pass(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    stored = _approved(lamp_arm, intent_flow)
    shutil.rmtree(lamp_arm / "hw" / "versions" / "v1")

    found = current_evidence_binding(lamp_arm, _record(lamp_arm), legacy_record=True)

    assert found.state is BindingState.changed and not found.authorises
    assert found.blocker == GateViewEvidenceBlocker(decision="DR-011", evidence_sha256=stored)
    assert [f.message for f in found.findings] == [
        "the evidence digest of the approved version can't be formed now, so nothing shows the approval still covers it"
    ]


def test_a_digest_change_and_a_selector_addition_on_one_reread_list_the_blocker_and_mark_only_the_picked_item(
    lamp_arm: Path, intent_flow: LoadedFlow, flow_folder: Path
) -> None:
    stored = _approved(lamp_arm, intent_flow)
    selector = _selector(PICKS_IF_001, flow_folder)
    assert _changed(lamp_arm, selector) == {("interface", "IF-001"): "changed_since_approval"}
    _add_source(lamp_arm)

    record = _record(lamp_arm)
    found = current_evidence_binding(lamp_arm, record, legacy_record=True)

    assert [(f.code, f.subject) for f in found.findings] == [("approval.evidence_changed", "DR-011")]
    assert found.blocker == GateViewEvidenceBlocker(decision="DR-011", evidence_sha256=stored)
    # The mismatch alone marks no item; the selector's addition is FR-067's, and every other item keeps its state.
    assert _changed(lamp_arm) == {}
    assert _changed(lamp_arm, selector) == {("interface", "IF-001"): "changed_since_approval"}
    assert _stage_of(lamp_arm) == "specify"


def test_an_approval_naming_a_version_that_forms_no_digest_is_refused_and_writes_nothing(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    _ready(lamp_arm)
    before = _project(lamp_arm)

    result = transition(_state(lamp_arm, intent_flow), version="v9", request=_approval_request())

    assert result.status is EnvelopeStatus.refused and result.decision_id is None
    assert [(f.code, f.pointer) for f in result.findings] == [("approval.evidence_unavailable", "/version")]
    assert result.next_actions
    assert _project(lamp_arm) == before
    assert _stage_of(lamp_arm) == "intent"


# --- the design freeze edge ---------------------------------------------------------------------------------

GATED_EDGES = (
    ("to: specify, gate: intent}", "to: specify}"),
    ("to: layout, gate: variant}", "to: layout}"),
    ("to: parts, gate: layout_freeze}", "to: parts}"),
    ("to: detail, gate: parts}", "to: detail}"),
    ("to: bom, gate: detail}", "to: bom}"),
    ("to: critique, gate: analysis}", "to: critique}"),
)
FREEZE_REQUIRES = """        - >-
          gates.items.filter(g, g.kind == "provisional+full+human")
          .all(g, g.approved)
        - record.made_parts.all(p, p.manufacturing_outputs.complete)
        - answer.approved
"""


def _at_freeze(root: Path) -> None:
    """The stage put at design_freeze by hand, as a person could."""
    product = root / "design/product.yaml"
    product.write_text(
        product.read_text(encoding="utf-8").replace("stage: specify", "stage: design_freeze", 1),
        encoding="utf-8",
    )


def test_the_design_freeze_decision_clears_the_evidence_blocker_its_step_listed_by_recording_the_current_digest(
    lamp_arm: Path, intent_flow: LoadedFlow, flow_folder: Path, tmp_path: Path
) -> None:
    stored = _approved(lamp_arm, intent_flow)
    # Every gate behind the freeze is off its edge, so only the freeze edge is judged. The first flow keeps the
    # freeze gate's requirements, which the stubbed facts (made parts' outputs never complete) fail; the second
    # drops all but the approval, so they hold.
    stubbed = _edited_flow(flow_folder, *GATED_EDGES)
    holding = _edited_flow(flow_folder, (FREEZE_REQUIRES, "        - answer.approved\n"))
    _at_freeze(lamp_arm)
    control = tmp_path / "control"
    shutil.copytree(lamp_arm, control)
    # The freeze names v2, sealed under `.benchhand/sealed/`: spec 003's freeze precondition finds no other version.
    build(control, "v2")
    approved = _approve(_state(control, holding), version="v2", request=_approval_request())
    assert (approved.status, approved.stage.value if approved.stage else None) == (
        EnvelopeStatus.ok,
        "release",
    )

    _flip_a_byte(lamp_arm / INSERT)
    build(lamp_arm, "v2")

    hidden = _approve(_state(lamp_arm, stubbed), version="v2", request=_approval_request())

    # The stubbed requirements refuse the step first: this path never reaches the freeze check there.
    assert hidden.status is EnvelopeStatus.refused
    assert hidden.reason and "the human step of gate design_freeze doesn't hold" in hidden.reason
    assert [f.code for f in hidden.findings] == []

    shown = transition(_state(lamp_arm, holding), version="v2", request=_approval_request())
    assert shown.gate_view is not None
    assert [b.decision for b in shown.gate_view.evidence_blockers] == ["DR-011"]
    before = _project(lamp_arm)

    passed = _approve(_state(lamp_arm, holding), version="v2", request=_approval_request())

    # The blocker is DR-011's digest, which no longer matches. The freeze decision records the current one (FR-061).
    assert (passed.status, passed.decision_id) == (EnvelopeStatus.ok, "DR-012")
    assert passed.stage is not None and passed.stage.value == "release"
    assert passed.findings == ()
    assert _decision(lamp_arm, "DR-012").evidence_sha256 != stored
    assert _project(lamp_arm) != before
    assert _stage_of(lamp_arm) == "release"
    assert (
        current_evidence_binding(lamp_arm, _record(lamp_arm), legacy_record=True).state
        is BindingState.matched
    )


@pytest.mark.parametrize("version", ["v2", "v1"], ids=["the-freezes-own-label", "another-label"])
def test_the_design_freeze_is_refused_while_any_label_collides_and_writes_nothing(
    lamp_arm: Path, intent_flow: LoadedFlow, flow_folder: Path, version: str
) -> None:
    """Spec 003, FR-024: "the next seal and the next freeze MUST be refused until the collision is resolved". With v2
    sealed twice, the freeze is refused with the reader's `version.label_collision` whether it names v2 itself or
    v1, whose seal stands alone; nothing is written and the stage stays. The intent approval is on v1, so the
    collision voids no earlier approval."""
    _approved(lamp_arm, intent_flow)
    # Every gate behind the freeze is off its edge, and the freeze gate keeps only its approval, so without the
    # collision the freeze passes (the case above).
    _edited_flow(flow_folder, *GATED_EDGES)
    holding = _edited_flow(flow_folder, (FREEZE_REQUIRES, "        - answer.approved\n"))
    _at_freeze(lamp_arm)
    _collide(lamp_arm, "v2")
    before = _project(lamp_arm)

    result = _approve(_state(lamp_arm, holding), version=version, request=_approval_request())

    assert (result.status, result.decision_id) == (EnvelopeStatus.refused, None)
    assert result.stage is not None and result.stage.value == "design_freeze"
    assert result.reason is not None and result.reason.startswith("version.label_collision: ")
    assert [(found.code, found.subject) for found in result.findings] == [("version.label_collision", "v2")]
    assert result.next_actions
    assert _project(lamp_arm) == before
    assert _stage_of(lamp_arm) == "design_freeze"


ASSEMBLY_STEP = "build/assembly.step"


def _assembly_binary(root: Path, label: str) -> Path:
    """Seal `label` with one manifest-listed assembly binary, as a build that exports the assembly does; returns the
    binary, whose bytes the freeze precondition then finds present."""
    build(root, label)
    folder = root / f".benchhand/sealed/versions/{label}"
    binary = folder / ASSEMBLY_STEP
    binary.parent.mkdir(parents=True, exist_ok=True)
    binary.write_bytes(b"ISO-10303-21;\n")
    published = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    seal(
        folder, **{key: value for key, value in published.items() if key != "files"}, binaries=[ASSEMBLY_STEP]
    )
    assert check_freeze_precondition(ProjectLayout(root.resolve()), label) == ()
    return binary


def test_the_design_freeze_is_refused_while_a_sealed_binary_is_absent_and_writes_nothing(
    lamp_arm: Path, intent_flow: LoadedFlow, flow_folder: Path, tmp_path: Path
) -> None:
    """Spec 003, FR-037: a freeze is refused while a cited artifact's bytes are absent. An ordinary clone that misses
    only the assembly binary v2's manifest lists still reads v2 as sealed, and the freeze gate's approval would hold;
    the freeze precondition refuses it with `objects.absent` naming the binary, no decision is written and the stage
    stays. With the binary present the same freeze passes."""
    _approved(lamp_arm, intent_flow)
    _edited_flow(flow_folder, *GATED_EDGES)
    holding = _edited_flow(flow_folder, (FREEZE_REQUIRES, "        - answer.approved\n"))
    _at_freeze(lamp_arm)
    binary = _assembly_binary(lamp_arm, "v2")
    control = tmp_path / "control"
    shutil.copytree(lamp_arm, control)
    passed = _approve(_state(control, holding), version="v2", request=_approval_request())
    assert (passed.status, _stage_of(control)) == (EnvelopeStatus.ok, "release")
    binary.unlink()
    before = _project(lamp_arm)

    result = _approve(_state(lamp_arm, holding), version="v2", request=_approval_request())

    assert (result.status, result.decision_id) == (EnvelopeStatus.refused, None)
    assert result.stage is not None and result.stage.value == "design_freeze"
    assert result.reason is not None and result.reason.startswith("objects.absent: ")
    absent = f".benchhand/sealed/versions/v2/{ASSEMBLY_STEP}"
    assert [(found.code, found.path) for found in result.findings] == [("objects.absent", absent)]
    assert result.next_actions
    assert _project(lamp_arm) == before
    assert _stage_of(lamp_arm) == "design_freeze"
    assert not list((lamp_arm / "design/decisions").glob("DR-012-*"))


def test_the_design_freeze_on_a_prototype_version_is_refused_as_not_sealed_and_writes_nothing(
    lamp_arm: Path, intent_flow: LoadedFlow, flow_folder: Path
) -> None:
    """v1 lies only in the prototype's `hw/versions/`, which spec 003's freeze precondition doesn't read: the freeze
    can't show its binaries present, so it is refused with `version.not_sealed` and nothing is written."""
    _approved(lamp_arm, intent_flow)
    _edited_flow(flow_folder, *GATED_EDGES)
    holding = _edited_flow(flow_folder, (FREEZE_REQUIRES, "        - answer.approved\n"))
    _at_freeze(lamp_arm)
    assert not (lamp_arm / ".benchhand/sealed/versions/v1").exists()
    before = _project(lamp_arm)

    result = _approve(_state(lamp_arm, holding), version="v1", request=_approval_request())

    assert (result.status, result.decision_id) == (EnvelopeStatus.refused, None)
    assert result.reason is not None and result.reason.startswith("version.not_sealed: ")
    assert [(found.code, found.subject) for found in result.findings] == [("version.not_sealed", "v1")]
    assert _project(lamp_arm) == before
    assert _stage_of(lamp_arm) == "design_freeze"
