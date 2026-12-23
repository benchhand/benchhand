# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""No recheck record gives gate credit (spec 013, FR-043; bead `bhn-mol-g7o.18`, fix r3).

Every place that turns a cited decision id into gate credit resolves it through `cites_approval`, so an id that
names no decision, or one that approves nothing such as a recheck record, gives none. Each case builds the record on
disk, with a recheck record written through the record store, and runs the production path: the transition over the
hybrid profile, the activation's record facts over the validated record, the policy service's write and load, and
the decision writer over the loaded policy. Each pairs the recheck citation with the same record citing an approving
decision, so the credit the recheck record would get is shown to be the one the case withholds."""

from __future__ import annotations

import datetime
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.record.common_schema import Stage
from benchhand_contracts.models.record.decision_schema import Channel, DecisionFrontMatter
from benchhand_contracts.models.record.policy_schema import Mode
from benchhand_core.flow.activation import frozen_sealed, open_profile_findings, record_facts
from benchhand_core.flow.boundary import WriteBoundary
from benchhand_core.flow.decisions import RecordStoreDecisionWriter
from benchhand_core.flow.facts import NoLateFacts
from benchhand_core.flow.findings import RELAXATION_NOT_APPROVING
from benchhand_core.flow.policy import POLICY, GateModeChange, PolicyService, Source
from benchhand_core.flow.records import read_evaluation_record
from benchhand_core.flow.transition import transition
from benchhand_core.gateflow.definition import Flow, LoadedFlow
from benchhand_core.record.model import Decision
from benchhand_core.record.store import save_decision
from record.evidence.conftest import build as build_sealed
from record.evidence.conftest import build_legacy as build
from record.selection.test_confirm import SELECTION, confirm, publish
from record.selection.test_confirm import ready as ready  # a fixture
from record.test_record_commitments import set_flow, write_freeze_decision

from flow.legacy_loader import load_flow

from .conftest import SyntaxOnlyCel, flow_source, verified_bundles
from .test_decision_citations import _gated
from .test_decision_request import APPROVAL, _flow, _front, _refused, _request, decide
from .transition_support import _at, _stage_of, _state

RECHECK_ID = "DR-030"
TODAY = datetime.date(2026, 12, 18)
SHA = "ab" * 32


def _recheck(root: Path) -> str:
    """A recheck record, written through the record store: an accepted design decision that approves nothing."""
    front = {
        "id": RECHECK_ID,
        "kind": "design",
        "title": "Recheck from specify (was layout)",
        "date": "2026-12-18",
        "status": "accepted",
        "decision_makers": ["benchhand flow engine"],
        "recheck": {"from": "layout", "to": "specify", "impact": SHA},
    }
    save_decision(root, Decision("recheck", DecisionFrontMatter.model_validate(front).root, "# Recheck\n"))
    return RECHECK_ID


def _files(root: Path) -> dict[str, bytes]:
    return {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in sorted(root.rglob("*"))
        if p.is_file() and ".benchhand" not in p.relative_to(root).parts
    }


@pytest.fixture
def hybrid_loaded(hybrid_folder: Path) -> LoadedFlow:
    load = load_flow(
        flow_source(hybrid_folder), cel=SyntaxOnlyCel(), rule_lists=verified_bundles(hybrid_folder)
    )
    assert load.flow is not None, load.issues
    return load.flow


@pytest.fixture
def hybrid(hybrid_folder: Path) -> Flow:
    return _flow(hybrid_folder)


# --- record.selection.decision (flow/activation.py) ---------------------------------------------------------


def _cite_in_selection(root: Path, decision_id: str) -> None:
    path = root / SELECTION
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["assessment"]["decision"] = decision_id
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


@pytest.mark.parametrize("cited", ["the confirming decision", "a recheck record"])
def test_the_hybrid_intent_gate_takes_no_selection_decision_from_a_recheck_record(
    ready: Path, hybrid_loaded: LoadedFlow, cited: str
) -> None:
    """The agent-owned intent gate's one human requirement is `record.selection.decision.present`."""
    outcome = publish(ready, confirm(ready))
    assert outcome.decision_id == "DR-011"
    if cited == "a recheck record":
        _cite_in_selection(ready, _recheck(ready))
    (ready / POLICY).write_text(yaml.safe_dump({"policy_version": 1}), encoding="utf-8")
    _at(ready, "intent")
    build(ready)

    result = transition(_state(ready, hybrid_loaded), to=Stage.specify, version="v1")

    if cited == "the confirming decision":
        assert (result.status, _stage_of(ready)) == (EnvelopeStatus.ok, "specify")
    else:
        assert result.status is EnvelopeStatus.refused
        assert result.reason == "the human step of gate intent doesn't hold: /gates/1/requires/human/0"
        assert result.decision_id is None
        assert _stage_of(ready) == "intent"


def test_a_transition_reports_the_relaxation_its_policy_load_ignored(
    ready: Path, hybrid_loaded: LoadedFlow
) -> None:
    assert publish(ready, confirm(ready)).decision_id == "DR-011"
    cited = _recheck(ready)
    policy = {"policy_version": 1, "gates": {"analysis": {"mode": "auto", "decision": cited}}}
    (ready / POLICY).write_text(yaml.safe_dump(policy), encoding="utf-8")
    _at(ready, "intent")
    build(ready)

    result = transition(_state(ready, hybrid_loaded), to=Stage.specify, version="v1")

    assert (result.status, _stage_of(ready)) == (EnvelopeStatus.ok, "specify")
    assert [(f.code, f.pointer) for f in result.findings] == [
        (RELAXATION_NOT_APPROVING, "/gates/analysis/decision")
    ]


# --- record.frozen (flow/activation.py) ---------------------------------------------------------------------


@pytest.mark.parametrize(("cited", "present"), [("DR-031", True), (RECHECK_ID, False)])
def test_a_freeze_on_a_recheck_record_is_no_frozen_record(lamp_arm: Path, cited: str, present: bool) -> None:
    _recheck(lamp_arm)
    write_freeze_decision(lamp_arm, "DR-031")
    sha = build_sealed(lamp_arm)
    set_flow(lamp_arm, frozen={"version": "v1", "manifest_sha256": sha, "decision": cited})
    read = read_evaluation_record(lamp_arm)
    assert read.record is not None, read.findings
    frozen = frozen_sealed(lamp_arm, read.record)

    assert (
        record_facts(
            read.record, NoLateFacts(), open_profile_findings(lamp_arm), frozen=frozen
        ).frozen.present
        is present
    )


# --- the gate policy (flow/policy.py) -----------------------------------------------------------------------


def _service(root: Path, flow: Flow) -> PolicyService:
    return PolicyService(WriteBoundary(root, RecordStoreDecisionWriter()), flow)


def test_the_policy_writer_refuses_a_relaxation_that_cites_a_recheck_record(
    lamp_arm: Path, hybrid: Flow
) -> None:
    cited = _recheck(lamp_arm)
    before = _files(lamp_arm)

    outcome = _service(lamp_arm, hybrid).set(
        GateModeChange("analysis", Mode.auto, "Let analysis close on its own.", decision=cited), today=TODAY
    )

    assert (outcome.policy, outcome.decision_id) == (None, None)
    assert [(f.code, f.subject) for f in outcome.findings] == [(RELAXATION_NOT_APPROVING, "analysis")]
    assert _files(lamp_arm) == before


def test_the_policy_writer_takes_a_relaxation_that_cites_an_approving_decision(
    lamp_arm: Path, hybrid: Flow
) -> None:
    outcome = _service(lamp_arm, hybrid).set(
        GateModeChange("analysis", Mode.auto, "Let analysis close on its own.", decision="DR-004"),
        today=TODAY,
    )

    assert outcome.findings == ()
    assert outcome.policy is not None and outcome.policy.mode("analysis").mode is Mode.auto


def _policy_file(root: Path, policy: dict[str, Any]) -> None:
    (root / POLICY).write_text(yaml.safe_dump({"policy_version": 1} | policy), encoding="utf-8")


def test_the_policy_load_ignores_a_gate_relaxation_that_cites_a_recheck_record(
    lamp_arm: Path, hybrid: Flow
) -> None:
    cited = _recheck(lamp_arm)
    _policy_file(lamp_arm, {"gates": {"analysis": {"mode": "auto", "decision": cited}}})

    load = _service(lamp_arm, hybrid).load()

    assert load.policy is not None
    mode = load.policy.mode("analysis")
    assert (mode.mode, mode.source, mode.decision) == (Mode.ask, Source.default, None)
    assert [(f.code, f.severity.value, f.pointer, f.subject) for f in load.findings] == [
        (RELAXATION_NOT_APPROVING, "warning", "/gates/analysis/decision", "analysis")
    ]


def test_the_policy_load_reads_a_relaxed_default_on_a_recheck_record_as_ask(
    lamp_arm: Path, hybrid: Flow
) -> None:
    cited = _recheck(lamp_arm)
    _policy_file(lamp_arm, {"default": "auto", "decision": cited})

    load = _service(lamp_arm, hybrid).load()

    assert load.policy is not None
    assert (load.policy.default, load.policy.decision) == (Mode.ask, None)
    assert {gate: mode.mode for gate, mode in load.policy.gates.items()} == dict.fromkeys(
        load.policy.gates, Mode.ask
    )
    assert [(f.code, f.pointer) for f in load.findings] == [(RELAXATION_NOT_APPROVING, "/decision")]


# --- the gate decision's relaxation (flow/decision_request.py) ----------------------------------------------


ANALYSIS_AGENT_OWNED = (
    "  - id: analysis\n    stage: analysis\n    kind: provisional+full+human\n    asks_user: false\n"
)


@pytest.fixture
def asking_analysis(hybrid_folder: Path) -> Flow:
    """The hybrid profile with its analysis step asking the user, so that only an `auto` mode waives it."""
    source = (hybrid_folder / "flow.yaml").read_text(encoding="utf-8")
    assert ANALYSIS_AGENT_OWNED in source
    asking = ANALYSIS_AGENT_OWNED.replace("asks_user: false", "asks_user: true")
    (hybrid_folder / "flow.yaml").write_text(
        source.replace(ANALYSIS_AGENT_OWNED, asking, 1), encoding="utf-8"
    )
    return _flow(hybrid_folder)


@pytest.mark.parametrize("cited", ["DR-004", RECHECK_ID])
def test_an_auto_mode_on_a_recheck_record_waives_no_approval(
    lamp_arm: Path, asking_analysis: Flow, cited: str
) -> None:
    _recheck(lamp_arm)
    policy = {"gates": {"analysis": {"mode": "auto", "decision": cited}}}
    context = _gated(lamp_arm, asking_analysis, policy, Stage.analysis)
    request = _request(to="critique", version="v3")

    if cited == "DR-004":
        front = _front(decide(context, request))
        assert front.approval is not None and front.approval.channel is Channel.auto
        assert front.relaxation == "DR-004"
    else:
        refusal = _refused(lamp_arm, context, request)
        assert refusal.finding.code == "decision.approval_missing"


@pytest.mark.parametrize("cited", ["DR-005", RECHECK_ID])
def test_an_approved_gate_decision_never_cites_a_recheck_record_as_its_relaxation(
    lamp_arm: Path, hybrid: Flow, cited: str
) -> None:
    _recheck(lamp_arm)
    context = _gated(
        lamp_arm, hybrid, {"gates": {"release": {"mode": "chat", "decision": cited}}}, Stage.release
    )

    front = _front(decide(context, _request(to="release", version="v3", approval=APPROVAL)))

    assert front.approval is not None and front.approval.channel is Channel.chat
    assert front.relaxation == (None if cited == RECHECK_ID else cited)


def test_a_rejected_override_under_an_approved_auto_default_resolves_to_ask_not_auto(
    lamp_arm: Path, asking_analysis: Flow
) -> None:
    """The gate's own entry cites a recheck record, so it is dropped with the warning. The gate then asks: it
    doesn't inherit the approved `auto` default, which would record an approval without a person."""
    cited = _recheck(lamp_arm)
    policy = {
        "default": "auto",
        "decision": "DR-004",
        "gates": {"analysis": {"mode": "chat", "decision": cited}},
    }
    context = _gated(lamp_arm, asking_analysis, policy, Stage.analysis)

    assert context.policy is not None
    assert context.policy.mode("analysis").mode is Mode.ask
    assert context.policy.mode("detail").mode is Mode.auto  # an untouched gate keeps the approved default
    refusal = _refused(lamp_arm, context, _request(to="critique", version="v3"))
    assert refusal.finding.code == "decision.approval_missing"
