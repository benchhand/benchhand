# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The phase projection and the view documents (spec 001, FR-066, FR-067; US10), over the hybrid profile as the
flow loader loads it."""

from __future__ import annotations

import copy
from pathlib import Path

import pytest
from benchhand_contracts import schema_at, violations
from benchhand_contracts.models.flow.activation_schema import CommitmentFacts
from benchhand_contracts.models.flow.flow_schema import FlowPhaseView
from benchhand_contracts.models.record.common_schema import Stage
from benchhand_contracts.models.record.decision_schema import CommitmentKind
from benchhand_core.flow.definition import Flow
from benchhand_core.flow.loader import load_flow
from benchhand_core.flow.phase import VIEW_DOCUMENTS, phase_of
from benchhand_core.record import documents

from .conftest import PROTOTYPE_FLOW, SyntaxOnlyCel, flow_source, verified_bundles

_PRODUCT = "https://benchhand.github.io/benchhand/contracts/record/product.schema.json"

# The shipped hybrid mapping of FR-066, by label.
_SHIPPED = {
    "Brief": (Stage.ground, Stage.intent, Stage.specify),
    "Choose a design": (Stage.concept, Stage.layout),
    "Develop and verify": (
        Stage.parts,
        Stage.detail,
        Stage.bom,
        Stage.analysis,
        Stage.critique,
        Stage.reconcile,
        Stage.design_freeze,
    ),
    "Issue a revision": (Stage.release,),
}


def _loaded(folder: Path) -> Flow:
    load = load_flow(flow_source(folder), cel=SyntaxOnlyCel(), rule_lists=verified_bundles(folder))
    assert load.flow is not None, load.issues
    return load.flow.flow


@pytest.fixture
def hybrid(hybrid_folder: Path) -> Flow:
    return _loaded(hybrid_folder)


def _commitment(
    kind: CommitmentKind, version: str, *, current: bool, decision: str = "DR-040"
) -> CommitmentFacts:
    changed = [] if current else ["design/versions/v36/manifest.json"]
    return CommitmentFacts(
        kind=kind,
        version=version,
        decision=decision,
        current=current,
        stale=not current,
        unconfirmed=False,
        changed_count=len(changed),
        changed=changed,
    )


def _label(
    flow: Flow, stage: Stage, *commitments: CommitmentFacts, version: str = "v36", opt_in: bool = False
) -> str:
    phase = phase_of(flow, stage, version, list(commitments), make_and_test=opt_in)
    assert phase is not None
    return phase.label


def test_the_legacy_profile_has_no_phase() -> None:
    legacy = _loaded(PROTOTYPE_FLOW)
    assert legacy.phases is None
    assert phase_of(legacy, Stage.parts, "v5", [], make_and_test=True) is None


@pytest.mark.parametrize(
    ("label", "stage"), [(label, stage) for label, stages in _SHIPPED.items() for stage in stages]
)
def test_each_stage_shows_its_shipped_phase(hybrid: Flow, label: str, stage: Stage) -> None:
    assert _label(hybrid, stage) == label


def test_every_stage_has_a_shipped_phase() -> None:
    assert sorted(stage for stages in _SHIPPED.values() for stage in stages) == sorted(Stage)


def test_design_freeze_shows_issue_while_the_freeze_on_its_version_is_current(hybrid: Flow) -> None:
    freeze = _commitment(CommitmentKind.freeze, "v36", current=True)
    assert _label(hybrid, Stage.design_freeze, freeze) == "Issue a revision"


def test_design_freeze_falls_back_when_the_freeze_goes_stale(hybrid: Flow) -> None:
    stale = _commitment(CommitmentKind.freeze, "v36", current=False)
    assert _label(hybrid, Stage.design_freeze, stale) == "Develop and verify"


def test_a_current_freeze_on_another_version_shows_develop(hybrid: Flow) -> None:
    other = _commitment(CommitmentKind.freeze, "v35", current=True)
    assert _label(hybrid, Stage.design_freeze, other, version="v36") == "Develop and verify"


def test_the_latest_freeze_decides_the_phase(hybrid: Flow) -> None:
    earlier = _commitment(CommitmentKind.freeze, "v36", current=True, decision="DR-040")
    later = _commitment(CommitmentKind.freeze, "v36", current=False, decision="DR-041")
    assert _label(hybrid, Stage.design_freeze, earlier, later) == "Develop and verify"
    assert _label(hybrid, Stage.design_freeze, later, earlier) == "Issue a revision"


def test_a_current_freeze_moves_no_other_stage(hybrid: Flow) -> None:
    freeze = _commitment(CommitmentKind.freeze, "v36", current=True)
    assert _label(hybrid, Stage.reconcile, freeze) == "Develop and verify"


def test_make_and_test_shows_when_switched_on_with_a_current_issue(hybrid: Flow) -> None:
    issue = _commitment(CommitmentKind.issue, "v36", current=True)
    assert _label(hybrid, Stage.release, issue, opt_in=True) == "Make and test"


@pytest.mark.parametrize(
    ("opt_in", "issue_current"),
    [(False, True), (True, False), (True, None)],
    ids=["switched-off", "stale-issue", "no-issue"],
)
def test_make_and_test_stays_hidden_otherwise(hybrid: Flow, opt_in: bool, issue_current: bool | None) -> None:
    commitments = (
        [] if issue_current is None else [_commitment(CommitmentKind.issue, "v36", current=issue_current)]
    )
    assert _label(hybrid, Stage.release, *commitments, opt_in=opt_in) == "Issue a revision"


def test_make_and_test_needs_no_issue_on_the_version_and_no_release_stage(hybrid: Flow) -> None:
    # FR-066 asks only that a current issue commitment exists; the opt-in shows Make and test at any stage.
    issue = _commitment(CommitmentKind.issue, "v12", current=True)
    assert _label(hybrid, Stage.parts, issue, version="v36", opt_in=True) == "Make and test"


def _with_ground_in_make_and_test(flow: Flow, *, keep_brief: bool) -> Flow:
    """`flow` with ground listed in its optional phase, put first; a profile the loader refuses, built directly."""
    moved = flow.model_copy(deep=True)
    assert moved.phases is not None
    optional = next(phase for phase in moved.phases if phase.optional)
    optional.stages.append(Stage.ground)
    if not keep_brief:
        for phase in moved.phases:
            if not phase.optional and Stage.ground in phase.stages:
                phase.stages.remove(Stage.ground)
    moved.phases.sort(key=lambda phase: not phase.optional)
    return moved


def test_the_stage_lookup_skips_the_optional_phase(hybrid: Flow) -> None:
    assert _label(_with_ground_in_make_and_test(hybrid, keep_brief=True), Stage.ground) == "Brief"
    with pytest.raises(ValueError, match="ground"):
        phase_of(
            _with_ground_in_make_and_test(hybrid, keep_brief=False),
            Stage.ground,
            "v1",
            [],
            make_and_test=False,
        )


def test_the_phase_is_a_copy_of_the_profile(hybrid: Flow) -> None:
    phase = phase_of(hybrid, Stage.parts, "v5", [], make_and_test=False)
    assert phase is not None
    phase.stages.clear()
    assert _label(hybrid, Stage.parts) == "Develop and verify"


def test_the_record_holds_no_phase() -> None:
    product = copy.deepcopy(schema_at(_PRODUCT)["examples"][0])
    assert violations(_PRODUCT, product) == []
    product["flow"]["phase"] = "develop"
    assert violations(_PRODUCT, product) != []


def test_every_view_of_the_profile_names_its_documents(hybrid: Flow) -> None:
    assert hybrid.phases is not None
    assert {phase.view for phase in hybrid.phases} <= set(VIEW_DOCUMENTS)
    assert set(VIEW_DOCUMENTS) == set(FlowPhaseView)


def test_each_view_document_is_a_record_document() -> None:
    known = {
        documents.REQUIREMENTS.path,
        documents.VERIFICATION.path,
        *(documents.manufacturing(name).path for name in documents.MANUFACTURING_DOCUMENTS),
    }
    # STUB(bhn-8vwk): design/trials.yaml joins record/documents.py with the trial contract.
    stubbed = {f"{documents.DESIGN}/trials.yaml"}
    for view, paths in VIEW_DOCUMENTS.items():
        assert set(paths) <= known | stubbed, view
    assert VIEW_DOCUMENTS[FlowPhaseView.obligations]
    assert VIEW_DOCUMENTS[FlowPhaseView.risks_and_options]
