# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The provisional step of a staged gate, `provisional_for_request` (spec 012, AP-4; bead `bhn-xuc`): FR-020 to
FR-023, FR-062 (the recorded step of a repeat) and FR-070.

Each case runs the production path on the reference lamp-arm record and the hybrid profile: the version's facts come
from `activation.sealed_version`, the effective policy from `PolicyService.load`, and a new decision is written
through the write boundary and `FlowDecisionWriter`. Spec 001's check_evidence mapping doesn't derive
`version.provisional_checks` yet (STUB bhn-bmzl), so each case sets that set on the derived facts; a fingerprint
mismatch is likewise set as `current: false`. Each refusal is checked against a snapshot of the project tree."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_contracts.models.flow.activation_schema import ProvisionalChecks, ResultOutcome, VersionFacts
from benchhand_contracts.models.flow.flow_schema import TransitionRequest
from benchhand_contracts.models.record.bundle_manifest_schema import BundleKind
from benchhand_contracts.models.record.common_schema import Stage
from benchhand_contracts.models.record.decision_schema import Channel, GateDecision
from benchhand_core.flow.activation import BundleReads, sealed_version
from benchhand_core.flow.decision_request import RequestContext, engine_void, provisional_for_request
from benchhand_core.flow.decision_writer import GateDecisionError
from benchhand_core.flow.expected import BundleRow, SealedBundle
from benchhand_core.gateflow.definition import Flow
from benchhand_core.record import documents
from benchhand_core.record.evidence.built import Packet
from benchhand_core.record.model import Decision
from benchhand_core.record.store import read_record
from benchhand_core.record.validate import validate

from .test_decision_request import DAY, DEFAULT_POLICY, DIGEST, _flow, _policy, _tree, _write, _write_policy

VERSION = "v3"
EVIDENCE = "design/checks/v3/assembly/result.json"
SOURCE = "the engine's provisional step: every fast check it requires passed and is current"


@pytest.fixture
def hybrid(hybrid_folder: Path) -> Flow:
    return _flow(hybrid_folder)


def _bundle(label: str, check: str, result: str) -> SealedBundle:
    """The sealed bundle of `check` on `label`, bound to its manifest, which records `check` as the check its run
    ran as, with one row of `result`."""
    row = BundleRow(
        f"{check}@product", ResultOutcome(result), due=True, in_scope=True, accepted_not_verified=False
    )
    return SealedBundle(
        path=f"hw/checks/{label}/{check}",
        top=BundleKind.checks,
        version_manifest_sha256="ef" * 32,
        seal_verified=True,
        complete=True,
        rows=(row,),
        kind=check,
        check=check,
        result=result,
    )


def _facts(results: dict[str, str], required: list[str] | None, label: str = VERSION) -> VersionFacts:
    """The facts `sealed_version` derives from one packet and sealed bundle per check of `results`, with `required`
    as the set the provisional step requires (None: not derived)."""
    packets = [
        Packet(f"hw/checks/{label}/{check}", "cd" * 32, {"result": result})
        for check, result in results.items()
    ]
    bundles = tuple(_bundle(label, check, result) for check, result in results.items())
    facts = sealed_version(label, "ef" * 32, packets, reads=BundleReads(bundles)).version
    if required is None:
        return facts
    return facts.model_copy(update={"provisional_checks": ProvisionalChecks(items=required)})


PASSING = _facts({"validate": "pass", "fits.stackup": "pass"}, ["validate", "fits.stackup"])


def _stale(facts: VersionFacts, check: str) -> VersionFacts:
    """`facts` with the fingerprints of `check` no longer matching the version's inputs."""
    fast = [item.model_copy(update={"current": item.id != check}) for item in facts.fast_checks]
    return facts.model_copy(update={"fast_checks": fast})


def _gate_decisions(root: Path) -> list[GateDecision]:
    return [d.front for d in read_record(root).decisions.values() if isinstance(d.front, GateDecision)]


def _context(
    root: Path,
    flow: Flow,
    stage: Stage,
    version: VersionFacts | None = PASSING,
    evidence: tuple[str, ...] = (EVIDENCE,),
) -> RequestContext:
    _write_policy(root, DEFAULT_POLICY)
    return RequestContext(
        flow,
        _policy(root, flow),
        stage,
        _gate_decisions(root),
        DIGEST,
        DAY,
        evidence=evidence,
        version=version,
    )


def _request(**fields: Any) -> TransitionRequest:
    return TransitionRequest.model_validate(fields)


def _new(context: RequestContext, request: TransitionRequest) -> Decision:
    decision = provisional_for_request(context, request)
    assert isinstance(decision, Decision), decision
    return decision


def _recorded(root: Path, flow: Flow, stage: Stage, request: TransitionRequest) -> GateDecision:
    """The provisional step of `request`, written through the write boundary and read back."""
    written = _write(root, _new(_context(root, flow, stage), request), flow)
    assert isinstance(written.front, GateDecision)
    return written.front


def _refused(root: Path, context: RequestContext, request: TransitionRequest) -> GateDecisionError:
    before = _tree(root)
    with pytest.raises(GateDecisionError) as refusal:
        provisional_for_request(context, request)
    assert _tree(root) == before
    return refusal.value


def _repeat(root: Path, context: RequestContext, request: TransitionRequest) -> object:
    """The repeat's outcome, which writes no file."""
    before = _tree(root)
    outcome = provisional_for_request(context, request)
    assert _tree(root) == before
    return outcome


def _summary(refusal: GateDecisionError) -> tuple[str, str | None]:
    return refusal.finding.code, refusal.finding.pointer


def _actions(refusal: GateDecisionError) -> list[tuple[str, dict[str, Any] | None, bool]]:
    return [(action.tool, action.arguments, action.needs_user) for action in refusal.next_actions]


# --- FR-020: the request ---------------------------------------------------------------------------------------


def test_a_provisional_step_without_a_version_is_refused(lamp_arm: Path, hybrid: Flow) -> None:
    refusal = _refused(lamp_arm, _context(lamp_arm, hybrid, Stage.layout), _request(to="parts"))

    assert _summary(refusal) == ("approval.provisional_version_missing", "/version")


def test_a_provisional_step_with_an_approval_is_refused(lamp_arm: Path, hybrid: Flow) -> None:
    approval = {"channel": "chat", "by": "the user", "quote": "Yes, go ahead."}
    request = _request(to="parts", version=VERSION, approval=approval)

    refusal = _refused(lamp_arm, _context(lamp_arm, hybrid, Stage.layout), request)

    assert _summary(refusal) == ("approval.provisional_approval_given", "/approval")


# --- FR-022: the decision --------------------------------------------------------------------------------------


def test_passing_current_fast_checks_give_one_provisional_decision_through_channel_auto_citing_the_evidence(
    lamp_arm: Path, hybrid: Flow
) -> None:
    before = set(_tree(lamp_arm))

    written = _recorded(lamp_arm, hybrid, Stage.layout, _request(version=VERSION))
    added = {path for path in set(_tree(lamp_arm)) - before if path.startswith(documents.DECISIONS_DIR)}

    assert written.model_dump(mode="json", by_alias=True, exclude_none=True) == {
        "id": "DR-011",
        "kind": "gate",
        "title": "layout_freeze provisional on v3",
        "date": DAY,
        "status": "provisional",
        "gate": "layout_freeze",
        "stage": "layout",
        "version": "v3",
        "evidence": [EVIDENCE],
        "approval": {"channel": "auto", "by": SOURCE},
        "transition": {"from": "layout", "to": "parts"},
        "evidence_sha256": DIGEST,
    }
    assert added == {"design/decisions/DR-011-layout-freeze-provisional-on-v3.md"}
    body = (lamp_arm / "design/decisions/DR-011-layout-freeze-provisional-on-v3.md").read_text(
        encoding="utf-8"
    )
    assert f"Recorded through channel auto: {SOURCE}. Fast checks: validate, fits.stackup." in body


def test_an_empty_required_set_gives_the_decision(lamp_arm: Path, hybrid: Flow) -> None:
    context = _context(lamp_arm, hybrid, Stage.layout, _facts({}, []))

    decision = _new(context, _request(to="parts", version=VERSION))

    assert isinstance(decision.front, GateDecision)
    assert decision.front.status.value == "provisional"
    assert decision.front.approval is not None and decision.front.approval.channel is Channel.auto
    assert decision.body.endswith("Fast checks: none required.\n")


def test_passing_required_checks_with_no_result_file_to_cite_are_refused_and_write_nothing(
    lamp_arm: Path, hybrid: Flow
) -> None:
    """FR-022: a new provisional decision cites the evidence it relied on, so with none named it is refused."""
    context = _context(lamp_arm, hybrid, Stage.layout, evidence=())

    refusal = _refused(lamp_arm, context, _request(to="parts", version=VERSION))

    assert _summary(refusal) == ("approval.provisional_checks_unknown", "/evidence")
    assert refusal.finding.message == (
        "the required fast checks passed, but the call names no result file they rest on to cite"
    )
    assert refusal.next_actions == ()
    assert sorted((lamp_arm / documents.DECISIONS_DIR).glob("DR-011-*")) == []


def test_an_empty_required_set_with_no_result_file_gives_the_decision_without_evidence(
    lamp_arm: Path, hybrid: Flow
) -> None:
    context = _context(lamp_arm, hybrid, Stage.layout, _facts({}, []), evidence=())

    front = _new(context, _request(to="parts", version=VERSION)).front

    assert isinstance(front, GateDecision)
    assert (front.status.value, front.evidence) == ("provisional", None)


# --- FR-021, FR-070: the fast checks ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "version",
    [None, _facts({"validate": "pass"}, None), _facts({"validate": "pass"}, ["validate"], label="v2")],
    ids=["no-facts", "set-not-derived", "facts-of-another-version"],
)
def test_a_required_set_that_is_not_derived_is_refused(
    lamp_arm: Path, hybrid: Flow, version: VersionFacts | None
) -> None:
    context = _context(lamp_arm, hybrid, Stage.layout, version)

    refusal = _refused(lamp_arm, context, _request(to="parts", version=VERSION))

    assert _summary(refusal) == ("approval.provisional_checks_unknown", "/version")
    assert refusal.next_actions == ()


def test_a_required_check_whose_only_failure_is_out_of_scope_gives_the_decision(
    lamp_arm: Path, hybrid: Flow
) -> None:
    """fits.stackup's bundle fails a row the version's service class keeps out of scope and passes the other: the
    step reads the status its applicable rows show, a pass, so the failure blocks nothing (FR-072)."""
    rows = (
        BundleRow("fits.stackup@product", ResultOutcome.pass_, True, True, False),
        BundleRow("fits.stackup@LMP-0001", ResultOutcome.fail, True, False, False),
    )
    bundles = (
        _bundle(VERSION, "validate", "pass"),
        replace(_bundle(VERSION, "fits.stackup", "fail"), rows=rows),
    )
    packets = [Packet(bundle.path, "cd" * 32, {"result": bundle.result}) for bundle in bundles]
    facts = sealed_version(VERSION, "ef" * 32, packets, reads=BundleReads(bundles)).version
    required = facts.model_copy(
        update={"provisional_checks": ProvisionalChecks(items=["validate", "fits.stackup"])}
    )

    decision = _new(_context(lamp_arm, hybrid, Stage.layout, required), _request(to="parts", version=VERSION))

    assert isinstance(decision.front, GateDecision)
    assert decision.front.status.value == "provisional"


@pytest.mark.parametrize(
    "version",
    [
        _facts({"validate": "pass", "fits.stackup": "fail"}, ["validate", "fits.stackup"]),
        _stale(PASSING, "fits.stackup"),
        _facts({"validate": "pass"}, ["validate", "fits.stackup"]),
    ],
    ids=["failed", "stale", "no-result"],
)
def test_a_required_check_that_failed_is_stale_or_has_no_result_is_refused_naming_the_check_to_run(
    lamp_arm: Path, hybrid: Flow, version: VersionFacts
) -> None:
    context = _context(lamp_arm, hybrid, Stage.layout, version)

    refusal = _refused(lamp_arm, context, _request(to="parts", version=VERSION))

    assert _summary(refusal) == ("approval.provisional_check", "/version")
    assert refusal.finding.message == (
        "a fast check the provisional step requires has no passing, current result on the version"
    )
    assert _actions(refusal) == [("checks.run", {"version": "v3", "check": "fits.stackup"}, False)]


# --- FR-023, FR-070: the repeat --------------------------------------------------------------------------------


def test_a_repeat_for_the_same_gate_and_version_writes_nothing_and_returns_the_decision(
    lamp_arm: Path, hybrid: Flow
) -> None:
    first = _recorded(lamp_arm, hybrid, Stage.layout, _request(version=VERSION))

    repeat = _repeat(lamp_arm, _context(lamp_arm, hybrid, Stage.layout), _request(version=VERSION))

    assert repeat == first and isinstance(repeat, GateDecision) and repeat.id == "DR-011"


def test_a_repeat_after_an_input_changed_is_refused(lamp_arm: Path, hybrid: Flow) -> None:
    _recorded(lamp_arm, hybrid, Stage.layout, _request(version=VERSION))
    context = _context(lamp_arm, hybrid, Stage.parts, _stale(PASSING, "validate"))

    refusal = _refused(lamp_arm, context, _request(to="parts", version=VERSION))

    assert _summary(refusal) == ("approval.provisional_check", "/version")
    assert _actions(refusal) == [("checks.run", {"version": "v3", "check": "validate"}, False)]


def test_a_repeat_after_a_void_on_the_same_gate_and_version_is_refused_naming_the_void(
    lamp_arm: Path, hybrid: Flow
) -> None:
    provisional = _recorded(lamp_arm, hybrid, Stage.layout, _request(version=VERSION))
    _write(lamp_arm, engine_void(_context(lamp_arm, hybrid, Stage.parts), provisional), hybrid)

    refusal = _refused(
        lamp_arm, _context(lamp_arm, hybrid, Stage.layout), _request(to="parts", version=VERSION)
    )

    assert _summary(refusal) == ("approval.provisional_voided", "/version")
    assert (
        refusal.finding.message == "DR-012 withdrew the provisional decision DR-011 of this gate and version"
    )


# --- FR-062: the recorded step after the stage advanced -------------------------------------------------------


def test_after_layout_moved_to_parts_a_provisional_request_resolves_by_its_to(
    lamp_arm: Path, hybrid: Flow
) -> None:
    layout = _recorded(lamp_arm, hybrid, Stage.layout, _request(version=VERSION))
    context = _context(lamp_arm, hybrid, Stage.parts)

    assert _repeat(lamp_arm, context, _request(to="parts", version=VERSION)) == layout

    ambiguous = _refused(lamp_arm, context, _request(version=VERSION))
    assert _summary(ambiguous) == ("flow.transition.target_ambiguous", "/to")
    assert [(action.arguments, action.needs_user) for action in ambiguous.next_actions] == [
        ({"to": "parts", "version": "v3"}, False),
        ({"to": "detail", "version": "v3"}, False),
    ]
    assert [action.reason for action in ambiguous.next_actions] == [
        "The provisional step of gate layout_freeze on layout to parts is a candidate; name it with `to`.",
        "The provisional step of gate parts on parts to detail is a candidate; name it with `to`.",
    ]

    undeclared = _refused(lamp_arm, context, _request(to="bom", version=VERSION))
    assert _summary(undeclared) == ("decision.transition_undeclared", "/to")

    parts = _new(context, _request(to="detail", version=VERSION)).front
    assert isinstance(parts, GateDecision) and parts.transition is not None
    assert (parts.gate, parts.stage.value, parts.transition.to.value) == ("parts", "parts", "detail")


def test_after_v3_also_moved_to_detail_a_request_without_to_names_every_candidate_edge(
    lamp_arm: Path, hybrid: Flow
) -> None:
    _recorded(lamp_arm, hybrid, Stage.layout, _request(version=VERSION))
    parts = _recorded(lamp_arm, hybrid, Stage.parts, _request(to="detail", version=VERSION))
    context = _context(lamp_arm, hybrid, Stage.detail)

    ambiguous = _refused(lamp_arm, context, _request(version=VERSION))
    assert _summary(ambiguous) == ("flow.transition.target_ambiguous", "/to")
    assert [(action.arguments or {}).get("to") for action in ambiguous.next_actions] == [
        "parts",
        "detail",
        "bom",
    ]

    assert _repeat(lamp_arm, context, _request(to="detail", version=VERSION)) == parts
    detail = _new(context, _request(to="bom", version=VERSION)).front
    assert isinstance(detail, GateDecision) and (detail.gate, detail.stage.value) == ("detail", "detail")


# --- the oracle: reference/skills/cad-record/tests/test_validate.py:541 ---------------------------------------


def test_a_provisional_decision_never_opens_an_engineering_change(lamp_arm: Path, hybrid: Flow) -> None:
    provisional = _recorded(lamp_arm, hybrid, Stage.layout, _request(version=VERSION))
    path = lamp_arm / documents.PRODUCT.path
    product = yaml.safe_load(path.read_text(encoding="utf-8"))
    product["flow"].update(
        stage="design_freeze", frozen={"version": "v1", "manifest_sha256": "0" * 64, "decision": "DR-004"}
    )
    product["flow"]["change"] = {
        "decision": provisional.id,
        "baseline_version": "v1",
        "affected_parts": ["LMP-0001"],
    }
    path.write_text(yaml.safe_dump(product, sort_keys=False), encoding="utf-8")

    found = [item for item in validate(lamp_arm) if item.pointer == "/flow/change/decision"]

    assert [(item.code, item.path, item.subject, item.message) for item in found] == [
        (
            "decision.not_approving",
            "design/product.yaml",
            "DR-011",
            "flow/change cites DR-011, a gate decision with status provisional; only an approving decision opens "
            "an engineering change: a gate approved or a design decision accepted",
        )
    ]
