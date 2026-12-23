# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What the transition test modules, and the flow tests that build on them, share: the reference lamp-arm record, the shipped flow and the helpers that decide, derive and approve over it."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import replace
from datetime import date
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_contracts import violations
from benchhand_contracts.base import ContractModel
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.flow.activation_schema import (
    ConceptHandoffFacts,
    CritiqueFacts,
    CritiqueFindings,
    DrawingFacts,
    LightReviewFacts,
    LightReviewFinding,
    LightReviewFindings,
    ProvisionalChecks,
    ReviewReturn,
    SweepFacts,
)
from benchhand_contracts.models.flow.flow_schema import FlowEdge, TransitionRequest
from benchhand_contracts.models.record.change_impact_schema import RecheckStatus, RecheckWindow
from benchhand_contracts.models.record.common_schema import Stage
from benchhand_contracts.models.record.decision_schema import (
    DesignDecision,
    GateDecision,
)
from benchhand_core.flow import (
    transition_load,
)
from benchhand_core.flow.activation import (
    GateContext,
    GateInputs,
    SealedVersion,
    bindings,
    frozen_sealed,
    gate_activation,
    gate_context,
    open_profile_findings,
    read_sealed_version,
)
from benchhand_core.flow.boundary import WriteBoundary
from benchhand_core.flow.decision_writer import FlowDecisionWriter, declared_edges
from benchhand_core.flow.decisions import RecordStoreDecisionWriter
from benchhand_core.flow.facts import FactReader, NoLateFacts
from benchhand_core.flow.gates import DerivedGate
from benchhand_core.flow.policy import EffectivePolicy, PolicyService
from benchhand_core.flow.records import read_evaluation_record
from benchhand_core.flow.sealed_basis import sealed_history
from benchhand_core.flow.transition import (
    FlowResult,
    TransitionState,
    transition,
)
from benchhand_core.gateflow.definition import LoadedFlow
from benchhand_core.record.evidence.obligations import required_checks
from benchhand_core.record.evidence.view import view
from benchhand_core.record.finding import warning
from benchhand_core.record.model import Decision, Record, as_json
from benchhand_core.record.selection.refresh import RefreshPlan
from benchhand_core.record.store import decision_from_text, render_new_decision
from benchhand_core.storage.labels import check_label_collisions, write_label_claim
from benchhand_core.storage.layout import ProjectLayout
from record.evidence.conftest import build, seal_check
from record.selection.test_confirm import ready as ready  # a fixture

from flow.legacy_loader import load_flow

from .conftest import SyntaxOnlyCel, flow_source, shipped_rule_lists, verified_bundles

ACTIVATION = "https://benchhand.dev/contracts/flow/activation.schema.json"


GATE_STATE = "https://benchhand.dev/contracts/flow/gate-state.schema.json"


EVIDENCE = "a" * 64


STAGE_OF = {"intent": "intent", "layout_freeze": "layout", "parts": "parts", "detail": "detail"}


@pytest.fixture
def flow(flow_folder: Path) -> LoadedFlow:
    load = load_flow(flow_source(flow_folder), cel=SyntaxOnlyCel(), rule_lists=verified_bundles(flow_folder))
    assert load.flow is not None, load.issues
    return load.flow


def _shipped(name: str) -> LoadedFlow:
    source = (files("benchhand_core.flow") / "data" / name).read_bytes()
    load = load_flow(source, cel=SyntaxOnlyCel(), rule_lists=shipped_rule_lists())
    assert load.flow is not None, load.issues
    return load.flow


@pytest.fixture
def shipped_flow() -> LoadedFlow:
    """The shipped flow.yaml, the pinned legacy profile whose predicates the late-fact stubs must fail."""
    return _shipped("flow.yaml")


def _decide(root: Path, number: int, gate: str, status: str, **fields: Any) -> None:
    """Write gate decision DR-<number> on v1, with any other front-matter `fields` (`version=None` for none), as
    the record store renders a new one. Only an approval carries the user's approval; a VOID names in
    `supersedes` the decision it withdraws."""
    front: dict[str, Any] = {
        "id": f"DR-{number:03d}",
        "kind": "gate",
        "title": f"{gate} {status}",
        "date": "2026-12-01",
        "status": status,
        "gate": gate,
        "stage": STAGE_OF.get(gate, gate),
    }
    front.update({"version": "v1", "evidence_sha256": EVIDENCE, **fields})
    front = {key: value for key, value in front.items() if value is not None}
    if status == "approved":
        front["approval"] = {"channel": "chat", "by": "owner", "quote": f"{status} {gate}"}
    path, text = render_new_decision(
        Decision(f"{gate.replace('_', '-')}-{status}", GateDecision.model_validate(front), "Body.\n")
    )
    (root / path).write_text(text, encoding="utf-8")


def _packet(record: Record, result: str) -> dict[str, Any]:
    """A manufacturing-check-result for LMP-0001's CAD readback, the record's own obligation, with `result`."""
    obligations = {o.id: as_json(o) for o in required_checks(view(record)).obligations}
    readback = obligations["cad.readback@LMP-0001"]
    return {
        "schema_version": 1,
        "record_version": record.product.record_version,
        "producer": "TST producer 1.0",
        "scope": [{"PN": "LMP-0001"}],
        "expected": [readback],
        "outcomes": [
            {"obligation": readback["id"], "outcome": result, "method": "TST", "coverage": "the STEP"}
        ],
        "findings": [],
        "dependencies": {"geometry": "a" * 64},
        "complete": True,
        "result": result,
    }


def _bundle(  # noqa: PLR0913 - the bundle's place, its packet, its binding and its run, each its own argument
    root: Path,
    version: str,
    name: str,
    data: dict[str, Any],
    version_sha: str | None,
    check: str | None = None,
) -> None:
    """Write .benchhand/sealed/checks/<version>/<name>/result.json, sealed to `version_sha`; None leaves it staged,
    unsealed. `build` lists `name` as carried, so a sealed one is read. Its manifest records `check` as the check
    its run ran as, which a fast check needs to be credited; None records none."""
    bundle = root / ".benchhand/sealed/checks" / version / name
    bundle.mkdir(parents=True, exist_ok=True)
    (bundle / "result.json").write_text(json.dumps(data), encoding="utf-8")
    if version_sha is not None:
        run = {} if check is None else {"check": check}
        seal_check(bundle, version_manifest_sha256=version_sha, **run)


def _record(root: Path) -> Record:
    read = read_evaluation_record(root)
    assert read.record is not None, read.findings
    return read.record


def _sealed(root: Path, record: Record, *labels: str) -> dict[str, SealedVersion]:
    sealed = {label: read_sealed_version(root, record, label, legacy_record=True) for label in labels}
    return {label: s for label, s in sealed.items() if s is not None}


def _derive(root: Path, flow: LoadedFlow, reader: FactReader, *labels: str) -> GateContext:
    """The gate context of one call on the record at `root`, its versions `labels` and the late facts `reader`."""
    record = _record(root)
    inputs = GateInputs(
        flow,
        record,
        _policy(root, flow),
        reader,
        history=sealed_history(root, record),
        frozen=frozen_sealed(root, record),
        profile=open_profile_findings(root),
    )
    return gate_context(inputs, SyntaxOnlyCel(), _sealed(root, record, *labels))


def _gates(
    root: Path, flow: LoadedFlow, reader: FactReader | None = None, *labels: str
) -> dict[str, DerivedGate]:
    return {gate.id: gate for gate in _derive(root, flow, reader or NoLateFacts(), *labels).gates}


def _policy(root: Path, flow: LoadedFlow) -> EffectivePolicy:
    load = PolicyService(WriteBoundary(root, RecordStoreDecisionWriter()), flow.flow).load()
    assert load.policy is not None, load.findings
    return load.policy


def _valid(model: str, built: ContractModel) -> dict[str, object]:
    data = bindings(built)
    found = violations(f"{ACTIVATION}#/$defs/{model}", data)
    assert found == [], [str(violation) for violation in found]
    return data


def _with_edge(flow: LoadedFlow, edge: dict[str, str]) -> LoadedFlow:
    """`flow` with one more declared edge."""
    return replace(
        flow, flow=flow.flow.model_copy(update={"edges": [*flow.flow.edges, FlowEdge.model_validate(edge)]})
    )


def _approved_on(context: GateContext, gate_id: str, edge: tuple[str, str] | None) -> bool:
    """Whether `gate_id` reads approved in `gates` of its own activation judging `edge`."""
    items = gate_activation(context, gate_id, edge=edge).gates.items
    return next(item for item in items if item.id == gate_id).approved


class _MajorReview(NoLateFacts):
    def light_reviews(self, version: str) -> LightReviewFacts | None:
        return LightReviewFacts(findings=LightReviewFindings(items=[LightReviewFinding(severity="major")]))


# --- activations ---------------------------------------------------------------------------------------------


def _context(root: Path, flow: LoadedFlow, reader: FactReader) -> GateContext:
    return _derive(root, flow, reader)


def _request(quote: str | None = None, **fields: Any) -> TransitionRequest:
    """A transition request; with `quote`, it carries the user's approval in chat with those words."""
    approval = (
        {"approval": {"channel": "chat", "by": "the user", "quote": quote}} if quote is not None else {}
    )
    return TransitionRequest.model_validate({**approval, **fields})


def _passes(flow: LoadedFlow, gate: str, step: str, data: dict[str, object], text: str) -> bool:
    requirement = next(r for r in flow.requirements(gate, step) if r.expression == text)
    try:
        return SyntaxOnlyCel().eval(requirement.program, data) is True
    except RuntimeError:
        return False


def _collide(root: Path, label: str = "v1") -> None:
    """Seal `label` twice with different manifests, the first one's claim left standing, as a merge of two
    branches that each sealed it leaves the project (spec 003, FR-024)."""
    build(root, label)
    write_label_claim(ProjectLayout(root.resolve()), label)
    (root / f".benchhand/sealed/versions/{label}/record/notes.txt").write_text("resealed\n", encoding="utf-8")
    build(root, label)
    collisions = check_label_collisions(ProjectLayout(root.resolve()))
    assert (label, "version.label_collision") in [(found.subject, found.code) for found in collisions]


def _holds(flow: LoadedFlow, gate: str, step: str, data: dict[str, object], fragment: str) -> bool:
    """Whether the one requirement of `step` of `gate` whose text holds `fragment` holds on `data`."""
    (text,) = [r.expression for r in flow.requirements(gate, step) if fragment in r.expression]
    return _passes(flow, gate, step, data, text)


def _passing_full_check(root: Path, gate: str) -> SealedVersion:
    """Built v1 with a sealed, passing full packet, and a provisional decision of `gate` on it."""
    sha = build(root, carried=("full",))
    _bundle(root, "v1", "full", _packet(_record(root), "pass"), sha)
    _decide(root, 11, gate, "provisional")
    sealed = read_sealed_version(root, _record(root), "v1", legacy_record=True)
    assert sealed is not None and sealed.full_check is not None
    return sealed


def _answer_storage(root: Path) -> None:
    """Record the storage question's answer, the default `ignored` accepted, so the profile check of the lamp-arm
    record, whose one open finding is that question never asked, finds none."""
    data = yaml.safe_load((root / PRODUCT).read_text(encoding="utf-8"))
    data["storage"] = {**data.get("storage", {}), "sealed_binaries": "ignored"}
    data["flow"]["profile"]["asked"]["storage/sealed_binaries"] = "asked-accepted-default"
    (root / PRODUCT).write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def _walk_to(root: Path, stage: str) -> None:
    """Edit product.yaml by hand so that `flow.stage` moves from where it is to `stage`."""
    data = yaml.safe_load((root / PRODUCT).read_text(encoding="utf-8"))
    data["flow"]["stage"] = stage
    (root / PRODUCT).write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


class _Synthetic(NoLateFacts):
    """Schema-valid synthetic late facts, as a Phase 4 producer gives them."""

    def concept_handoff(self) -> ConceptHandoffFacts | None:
        return ConceptHandoffFacts(checked=True)

    def light_reviews(self, version: str) -> LightReviewFacts | None:
        returned = ReviewReturn(returned=True)
        return LightReviewFacts(mechanical=returned, dfm=returned, findings=LightReviewFindings(items=[]))

    def critique(self) -> CritiqueFacts | None:
        return CritiqueFacts(findings=CritiqueFindings(items=[]))


# --- the transition ------------------------------------------------------------------------------------------

PRODUCT = "design/product.yaml"


POLICY_FILE = "design/policy.yaml"


APPROVAL = {"channel": "chat", "by": "the owner", "quote": "Yes, approve the intent."}


INTENT_HUMAN = "        - record.selection.decision.present\n        - answer.approved\n"


OPEN_INTENT = '        - policy.mode == "auto" || answer.approved\n'


def _edited_flow(folder: Path, *edits: tuple[str, str]) -> LoadedFlow:
    """The prototype flow in `folder` with each (old, new) text replaced once, loaded."""
    source = (folder / "flow.yaml").read_text(encoding="utf-8")
    for old, new in edits:
        assert old in source
        source = source.replace(old, new, 1)
    (folder / "flow.yaml").write_text(source, encoding="utf-8")
    load = load_flow(flow_source(folder), cel=SyntaxOnlyCel(), rule_lists=verified_bundles(folder))
    assert load.flow is not None, load.issues
    return load.flow


@pytest.fixture
def intent_flow(flow_folder: Path) -> LoadedFlow:
    """The prototype flow with the intent gate's selection requirement dropped and the shipped flow's auto form of
    its approval: the lamp-arm record has no selection decision yet, and these cases are about the transition."""
    return _edited_flow(flow_folder, (INTENT_HUMAN, OPEN_INTENT))


def _at(root: Path, stage: str) -> None:
    """Edit product.yaml by hand so that `flow.stage` is `stage`, as a person could."""
    text = (root / PRODUCT).read_text(encoding="utf-8")
    assert "\n  stage: layout\n" in text
    (root / PRODUCT).write_text(
        text.replace("\n  stage: layout\n", f"\n  stage: {stage}\n", 1), encoding="utf-8"
    )


def _stage_of(root: Path) -> str:
    return str(yaml.safe_load((root / PRODUCT).read_text(encoding="utf-8"))["flow"]["stage"])


def _state(root: Path, flow: LoadedFlow) -> TransitionState:
    writer = FlowDecisionWriter(declared_edges(flow.flow))
    return TransitionState(
        WriteBoundary(root, writer), flow, SyntaxOnlyCel(), date(2026, 12, 11), legacy_record=True
    )


def _project(root: Path) -> dict[str, bytes]:
    """Every file of the project but the engine's own state under .benchhand/ (the lock and the record generation)."""
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file() and ".benchhand" not in path.relative_to(root).parts
    }


def _written(before: dict[str, bytes], root: Path) -> dict[str, bytes]:
    """The files the call added or changed."""
    return {path: data for path, data in _project(root).items() if before.get(path) != data}


def _approval_request(**fields: Any) -> TransitionRequest:
    return TransitionRequest.model_validate({"approval": APPROVAL, **fields})


def _approve(
    state: TransitionState, *, to: Stage | None = None, version: str | None = None, request: TransitionRequest
) -> FlowResult:
    """The call of a chat caller that approves a human gate: the first call, with no `listing_sha256`, is refused
    with `approval.view_stale` and the fresh gate view, and the replay carries the view's `listing_sha256` (spec 012,
    FR-065, FR-073). Any other result of the first call is the result."""
    first = transition(state, to=to, version=version, request=request)
    if [finding.code for finding in first.findings] != ["approval.view_stale"]:
        return first
    assert first.gate_view is not None
    replay = request.model_copy(update={"listing_sha256": first.gate_view.listing_sha256})
    return transition(state, to=to, version=version, request=replay)


def _refused_with(result: FlowResult, *, stage: str) -> None:
    assert result.status is EnvelopeStatus.refused
    assert result.stage is not None and result.stage.value == stage
    assert result.reason and result.next_actions
    assert result.decision_id is None


def _decision(root: Path, decision_id: str) -> GateDecision:
    path = next((root / "design" / "decisions").glob(f"{decision_id}-*.md"))
    front = decision_from_text(path.name, path.read_text(encoding="utf-8")).front
    assert isinstance(front, GateDecision)
    return front


def _staged_record(root: Path, fast: str = "pass", *, carried: tuple[str, ...] = ("validate",)) -> str:
    """The lamp-arm record at `layout` with the gates behind it approved, v1 built, and one sealed fast check,
    `validate`, with result `fast`; returns v1's manifest sha256. v1 lists the checks `carried` as carried: each
    other one the caller seals."""
    _decide(root, 11, "intent", "approved", transition={"from": "intent", "to": "specify"})
    _decide(root, 12, "variant", "approved", stage="concept", transition={"from": "concept", "to": "layout"})
    sha = build(root, carried=carried)
    _bundle(root, "v1", "validate", _packet(_record(root), fast), sha, check="validate")
    return sha


def _derived_checks(
    monkeypatch: pytest.MonkeyPatch,
    required: list[str],
    stale: tuple[str, ...] = (),
    *,
    sweep_proved: bool = False,
    failed: tuple[str, ...] = (),
) -> None:
    """Derive `required` as the version's provisional_checks, and mark each check of `stale` as no longer current,
    on what the transition reads of each sealed version. No producer derives the set yet (STUB(bhn-bdbzh)).
    `sweep_proved` gives a full check's sweep no unproved interval, which no producer assesses yet either
    (STUB(bhn-mol-g7o.20)). `failed` stands for the version's permanent failed checks the bundles give."""
    read = transition_load.read_sealed_version

    def derived(
        root: Path, record: Record, label: str, *, legacy_record: bool = False
    ) -> SealedVersion | None:
        sealed = read(root, record, label, legacy_record=legacy_record)
        if sealed is None:
            return None
        fast = [
            check.model_copy(update={"current": check.id not in stale})
            for check in sealed.version.fast_checks
        ]
        facts = sealed.version.model_copy(
            update={
                "provisional_checks": ProvisionalChecks(items=required),
                "fast_checks": fast,
                "failed": list(failed),
            }
        )
        full = sealed.full_check
        if sweep_proved and full is not None:
            full = full.model_copy(update={"sweep": SweepFacts(unproved_intervals=[])})
        return replace(sealed, version=facts, full_check=full)

    monkeypatch.setattr(transition_load, "read_sealed_version", derived)


def _published_drawings(monkeypatch: pytest.MonkeyPatch) -> None:
    """Give each version one published drawing on top of what `_derived_checks` derived, which no producer assesses
    yet either (STUB(bhn-mol-g7o.21))."""
    read = transition_load.read_sealed_version

    def published(
        root: Path, record: Record, label: str, *, legacy_record: bool = False
    ) -> SealedVersion | None:
        sealed = read(root, record, label, legacy_record=legacy_record)
        if sealed is None:
            return None
        facts = sealed.version.model_copy(update={"drawings": [DrawingFacts(id="drawing", published=True)]})
        return replace(sealed, version=facts)

    monkeypatch.setattr(transition_load, "read_sealed_version", published)


def _provisional_on_v1(root: Path) -> None:
    """Record layout_freeze's provisional decision DR-013 on v1 for its edge, and the stage it moved to."""
    _decide(root, 13, "layout_freeze", "provisional", transition={"from": "layout", "to": "parts"})
    _at(root, "parts")


def _decisions_of(root: Path) -> list[str]:
    return sorted(path.name for path in (root / "design" / "decisions").glob("DR-*.md"))


def _accept_intervals(root: Path, number: int, version: str, status: str = "accepted") -> None:
    """Write design decision DR-<number>, which accepts the unproved intervals of `version`'s full sweep (FR-011)."""
    front = DesignDecision.model_validate(
        {
            "id": f"DR-{number:03d}",
            "kind": "design",
            "title": f"The unproved sweep intervals of {version} accepted",
            "date": "2026-12-01",
            "status": status,
            "decision_makers": ["owner"],
            "accepts_unproved_intervals": {"version": version},
        }
    )
    path, text = render_new_decision(Decision("intervals-accepted", front, "Body.\n"))
    (root / path).write_text(text, encoding="utf-8")


# --- the recheck window of spec 013's comparison (FR-070, FR-076; bhn-mol-g7o.15) --------------------------------


class _Recheck(NoLateFacts):
    """A comparison's recheck window over `layout`, with `status`, and a selection that reads current."""

    def __init__(self, status: RecheckStatus) -> None:
        self.status = status

    def selection_current(self) -> bool | None:
        return True

    def recheck_window(self) -> RecheckWindow | None:
        return RecheckWindow(status=self.status, stages=[Stage.layout])


# --- the selection refresh after a committed advance (spec 013, FR-055; bhn-mol-g7o.15) ----------------------------

_REFRESH_FINDING = warning(
    "selection.assessment_stale", "manufacturing/selection.yaml", "the assessment is stale"
)


def _with_refresh(state: TransitionState, refresh: Callable[[], RefreshPlan]) -> TransitionState:
    return replace(state, refresh=refresh)


def _bom_edge_flow(flow_folder: Path) -> LoadedFlow:
    """The prototype flow whose plain edge `bom` to `analysis` has a guard the lamp-arm record holds."""
    return _edited_flow(flow_folder, ("guard: record.bom.reconciled", "guard: record.interfaces.present"))


def _approve_gates_before_bom(root: Path, *, detail: dict[str, Any]) -> None:
    """Hand-edit the stage to `bom` and decide each gate behind it; `detail` is the detail gate's own decision."""
    _at(root, "bom")
    _decide(root, 11, "intent", "approved", transition={"from": "intent", "to": "specify"})
    _decide(root, 12, "variant", "approved", stage="concept", transition={"from": "concept", "to": "layout"})
    _decide(root, 13, "layout_freeze", "approved", transition={"from": "layout", "to": "parts"})
    _decide(root, 14, "parts", "approved", transition={"from": "parts", "to": "detail"})
    _decide(root, 15, "detail", **detail)


def _two_edges_through_detail(flow_folder: Path) -> LoadedFlow:
    """The `bom` flow with a second edge, `parts` to `bom`, through the same gate as `detail` to `bom`."""
    return _edited_flow(
        flow_folder,
        ("guard: record.bom.reconciled", "guard: record.interfaces.present"),
        (
            "  - {from: detail, to: bom, gate: detail}\n",
            "  - {from: detail, to: bom, gate: detail}\n  - {from: parts, to: bom, gate: detail}\n",
        ),
    )
