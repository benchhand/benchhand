# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Gate obligations, judged from the evidence assessment (spec 001, FR-019 to FR-023, US4, research R12).

The assessments here come from `record.evidence.assess` over the lamp-arm record with sealed producer packets, never
from raw packet outcomes. The prototype cases are ported from reference/skills/cad-record/tests/test_evidence.py
(lines 133, 158, 189, 194 and 753, at release.toml reference_commit 412b5d9): an incomplete packet reads unknown,
not_assessed never becomes pass, and a gate names each not_assessed obligation without blocking on it.
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_contracts import EvidenceAssessment
from benchhand_contracts.models.flow.activation_schema import Iteration, ResultOutcome
from benchhand_contracts.models.record.bundle_manifest_schema import BundleKind
from benchhand_contracts.models.record.common_schema import EvidenceLevel, Stage
from benchhand_contracts.models.record.decision_schema import DesignDecision
from benchhand_contracts.models.record.evidence_assessment_schema import EvidenceResult
from benchhand_core.flow import obligations
from benchhand_core.flow.expected import (
    BundleRow,
    ExpectedCheck,
    SealedBundle,
    failed_checks,
    inconsistent,
    match_expected,
)
from benchhand_core.flow.findings import (
    OBLIGATION_ACCEPTANCE_REFUSED,
    OBLIGATION_ACCEPTED_NOT_VERIFIED,
    OBLIGATION_CONCEPT_OVERLAY,
    OBLIGATION_FAILED,
    OBLIGATION_NOT_ASSESSED,
    OBLIGATION_NOT_DUE,
    OBLIGATION_OUT_OF_SCOPE,
    OBLIGATION_UNRESOLVED,
)
from benchhand_core.flow.obligations import ORDER, aggregate, judge
from benchhand_core.record.evidence.assess import assess
from benchhand_core.record.evidence.built import BuiltVersion, Packet
from benchhand_core.record.evidence.reader import read_built_version
from benchhand_core.record.model import Decision, Record
from benchhand_core.record.store import load_record
from record.evidence.conftest import build, seal_check, sha256, write_yaml
from record.evidence.test_evidence import APPROVED, READBACK, ROUTE, TODAY, packet, waiver

READY = Stage.release
SHA = "a" * 64
SECOND = "cad.readback@LMP-0002"
SEALED_BUNDLE = ".benchhand/sealed/checks/v1/route"
# The cad_valid row REQ-001 asks for once it names that evidence (`_govern`): REQ-001 governs it.
GOVERNED = "requirement.cad_valid@REQ-001"
# A structural obligation, outside the fit_assembly class's families (service-scope.yaml), due at analysis.
STRENGTH = "engineering.strength@LMP-0001"
FINDINGS = Path("design/manufacturing/findings.yaml")
# A producer finding that fails the route check (common.tsp `finding`): not critical, so a waiver may settle it.
ROUTE_FAIL = {
    "id": "route_open",
    "code": "route.consistency",
    "obligation": ROUTE,
    "subject": {"PN": "LMP-0001"},
    "severity": "major",
    "outcome": "fail",
    "measured": {"text": "TST"},
    "criterion": {"status": "unknown", "reason": "TST"},
    "method": {"name": "TST"},
    "uncertainty": "TST",
    "consequence": "TST",
    "remedy": "TST",
    "recheck": {"families": ["route.consistency"], "earliest_stage": "parts"},
}


def _write_bundle(root: Path, name: str, data: dict[str, Any], version_sha: str, **fields: Any) -> Path:
    bundle = root / ".benchhand/sealed/checks/v1" / name
    bundle.mkdir(parents=True, exist_ok=True)
    (bundle / "result.json").write_text(json.dumps(data, indent=1), encoding="utf-8")
    seal_check(bundle, version_manifest_sha256=version_sha, **fields)
    return bundle


def _assess(
    root: Path, *, record: Record | None = None, built: BuiltVersion | None = None
) -> EvidenceAssessment:
    found = record or load_record(root)
    sealed = built or read_built_version(root, found, "v1", shipped_guidelines=None, legacy_record=True)
    return assess(found, sealed, TODAY)


def _status(assessment: EvidenceAssessment, ident: str) -> str:
    (found,) = [s for s in assessment.statuses if s.obligation.id == ident]
    return found.result.value


def _outcome(judgement: obligations.GateJudgement, ident: str) -> obligations.ObligationOutcome:
    (found,) = [o for o in judgement.outcomes if o.obligation == ident]
    return found


def _codes(judgement: obligations.GateJudgement, ident: str) -> set[str]:
    return {f.code for f in judgement.findings if f.subject == ident}


def _failed_route(root: Path, version_sha: str) -> Path:
    """v1's route check, failing with its finding; its manifest records the check id its run ran as."""
    data = packet(root, {ROUTE: "fail"}, findings=[ROUTE_FAIL])
    return _write_bundle(root, "route", data, version_sha, check="route")


def _waive(root: Path, bundle: Path, **fields: Any) -> None:
    disposition = {
        "finding": "route_open",
        "producer": {
            "bundle": f".benchhand/sealed/checks/v1/{bundle.name}",
            "manifest_sha256": sha256(bundle / "manifest.json"),
        },
        "status": "accepted_waiver",
        "reason": "TST",
        "decision": APPROVED,
        "waiver": waiver(),
        **fields,
    }
    write_yaml(root / FINDINGS, {"dispositions": [disposition]})


# --- IR-001: a gate judges the assessment, which applies the waiver (FR-019, US4 scenario 1) ---------------------


def test_a_process_check_fail_settled_by_an_approved_waiver_bound_to_its_bundle_does_not_block(
    lamp_arm: Path,
) -> None:
    version_sha = build(lamp_arm, carried=("route",))
    _waive(lamp_arm, _failed_route(lamp_arm, version_sha))
    judgement = judge(_assess(lamp_arm), READY)
    found = _outcome(judgement, ROUTE)
    assert (found.status, found.result, found.blocks) == ("waived", "pass", False)
    assert OBLIGATION_FAILED not in _codes(judgement, ROUTE)


def test_the_same_fail_without_the_waiver_blocks(lamp_arm: Path) -> None:
    _failed_route(lamp_arm, build(lamp_arm, carried=("route",)))
    judgement = judge(_assess(lamp_arm), READY)
    found = _outcome(judgement, ROUTE)
    assert (found.status, found.result, found.blocks) == ("fail", "fail", True)
    assert judgement.blocks
    assert judgement.result == "fail"
    assert OBLIGATION_FAILED in _codes(judgement, ROUTE)


def test_a_waiver_bound_to_another_bundle_manifest_settles_nothing(lamp_arm: Path) -> None:
    """The disposition names its bundle by manifest sha256: another manifest is another bundle."""
    bundle = _failed_route(lamp_arm, build(lamp_arm, carried=("route",)))
    _waive(
        lamp_arm,
        bundle,
        producer={"bundle": ".benchhand/sealed/checks/v1/route", "manifest_sha256": "f" * 64},
    )
    found = _outcome(judge(_assess(lamp_arm), READY), ROUTE)
    assert (found.status, found.blocks) == ("fail", True)


def test_a_waiver_for_one_failing_bundle_does_not_settle_another_bundles_fail(lamp_arm: Path) -> None:
    """r1 P1: two bundles fail the same process check and an approved waiver covers only the first. The waiver binds
    its own bundle, so the second bundle's fail stands and the obligation still blocks."""
    version_sha = build(lamp_arm, carried=("route", "route2"))
    first = _failed_route(lamp_arm, version_sha)
    _write_bundle(lamp_arm, "route2", packet(lamp_arm, {ROUTE: "fail"}, findings=[ROUTE_FAIL]), version_sha)
    _waive(lamp_arm, first)
    assessment = _assess(lamp_arm)
    assert _status(assessment, ROUTE) == "fail"
    judgement = judge(assessment, READY)
    found = _outcome(judgement, ROUTE)
    assert (found.status, found.result, found.blocks) == ("fail", "fail", True)
    assert OBLIGATION_FAILED in _codes(judgement, ROUTE)


def test_waivers_for_every_failing_bundle_settle_the_obligation(lamp_arm: Path) -> None:
    version_sha = build(lamp_arm, carried=("route", "route2"))
    first = _failed_route(lamp_arm, version_sha)
    second = _write_bundle(
        lamp_arm, "route2", packet(lamp_arm, {ROUTE: "fail"}, findings=[ROUTE_FAIL]), version_sha
    )
    dispositions = []
    for bundle in (first, second):
        _waive(lamp_arm, bundle)
        dispositions += yaml.safe_load((lamp_arm / FINDINGS).read_text(encoding="utf-8"))["dispositions"]
    write_yaml(lamp_arm / FINDINGS, {"dispositions": dispositions})
    found = _outcome(judge(_assess(lamp_arm), READY), ROUTE)
    assert (found.status, found.result, found.blocks) == ("waived", "pass", False)


# --- r1 P1: a refused packet behind an obligation keeps it from passing, whatever a rerun shows (FR-019) ----------

LIARS = {
    "claims fail while its rows pass": ("pass", "fail"),
    "claims pass while a row fails": ("fail", "pass"),
}


@pytest.mark.parametrize("row, claimed", LIARS.values(), ids=list(LIARS))
def test_an_inconsistent_packet_followed_by_a_valid_pass_still_blocks(
    lamp_arm: Path, row: str, claimed: str
) -> None:
    """The packet is read from disk, refused with packet.invalid, and its refusal reaches the gate: the passing rerun
    beside it doesn't make the obligation pass."""
    version_sha = build(lamp_arm, carried=("liar", "rerun"))
    _write_bundle(lamp_arm, "rerun", packet(lamp_arm, {READBACK: "pass"}), version_sha)
    assert _outcome(judge(_assess(lamp_arm), READY), READBACK).result == "pass"
    liar = {**packet(lamp_arm, {READBACK: row}), "result": claimed}
    _write_bundle(lamp_arm, "liar", liar, version_sha)
    assessment = _assess(lamp_arm)
    assert "packet.invalid" in {f.code for f in assessment.findings}
    assert _status(assessment, READBACK) in ("fail", "unknown")
    judgement = judge(assessment, READY)
    found = _outcome(judgement, READBACK)
    assert found.result != "pass"
    assert found.blocks
    assert judgement.blocks


def test_the_gate_reads_the_assessment_not_the_raw_packet_outcome(lamp_arm: Path) -> None:
    """The packet's own outcome for the route check is fail, and the gate doesn't show it: the waived status does."""
    version_sha = build(lamp_arm, carried=("route",))
    bundle = _failed_route(lamp_arm, version_sha)
    _waive(lamp_arm, bundle)
    raw = json.loads((bundle / "result.json").read_text(encoding="utf-8"))
    assert {row["obligation"]: row["outcome"] for row in raw["outcomes"]} == {ROUTE: "fail"}
    assert _outcome(judge(_assess(lamp_arm), READY), ROUTE).result == "pass"


# --- FR-021: unknown never passes, results order fail, unknown, not_assessed, pass (SC-004) -------------------


def test_an_unknown_obligation_never_passes(lamp_arm: Path) -> None:
    build(lamp_arm)
    assessment = _assess(lamp_arm)
    assert _status(assessment, READBACK) == "unknown"
    judgement = judge(assessment, READY)
    found = _outcome(judgement, READBACK)
    assert (found.result, found.blocks, found.accepted_not_verified) == ("unknown", True, False)
    assert OBLIGATION_UNRESOLVED in _codes(judgement, READBACK)
    assert judgement.blocks
    assert judgement.result != "pass"


@pytest.mark.parametrize("status", ["unknown", "stale", "planned"])
def test_an_unresolved_status_reads_unknown_and_blocks(lamp_arm: Path, status: str) -> None:
    build(lamp_arm)
    assessment = _assessment_with(_assess(lamp_arm), READBACK, result=status)
    found = _outcome(judge(assessment, READY), READBACK)
    assert (found.status, found.result, found.blocks) == (status, "unknown", True)


def _assessment_with(assessment: EvidenceAssessment, ident: str, **changes: Any) -> EvidenceAssessment:
    """`assessment` with the status of `ident` changed, as the contract validates it."""
    wire = assessment.model_dump(mode="json", by_alias=True)
    for status in wire["statuses"]:
        if status["obligation"]["id"] == ident:
            status.update(changes)
    return type(assessment).model_validate(_without_nulls(wire))


def _without_nulls(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _without_nulls(item) for key, item in value.items() if item is not None}
    if isinstance(value, list):
        return [_without_nulls(item) for item in value]
    return value


def test_an_aggregate_of_passes_and_not_assessed_results_reads_not_assessed() -> None:
    assert aggregate(["pass", "pass", "not_assessed"]) == "not_assessed"
    assert aggregate(["not_assessed", "not_assessed"]) == "not_assessed"
    assert aggregate(["pass", "pass"]) == "pass"
    assert aggregate([]) == "not_assessed"


def test_results_order_fail_unknown_not_assessed_pass() -> None:
    assert ORDER == ("fail", "unknown", "not_assessed", "pass")
    for worse, better in zip(ORDER, ORDER[1:], strict=False):
        assert aggregate([better, worse]) == worse
        assert aggregate([worse, better]) == worse
    assert aggregate(["pass", "not_assessed", "unknown", "fail"]) == "fail"
    assert aggregate(["pass", "not_assessed", "unknown"]) == "unknown"


# --- ported: test_evidence.py:133, :158, :189 and :194 ------------------------------------------------------------


def _not_assessed_packet(
    root: Path, *others: tuple[str, str], result: str = "not_assessed"
) -> dict[str, Any]:
    """A producer packet whose every row is not_assessed (calibration off) except the `others`, each given as
    (obligation, outcome); `result` is the status it states for the packet."""
    wanted = {READBACK: "not_assessed", SECOND: "not_assessed", **dict(others)}
    data = packet(root, wanted)
    return {**data, "result": result}


def test_an_incomplete_packet_is_unknown_even_with_not_assessed_outcomes(lamp_arm: Path) -> None:
    """test_evidence.py:133: a packet that gives not_assessed for one obligation and no outcome for the other reads
    unknown, so it can't state not_assessed; the obligation it leaves out reads unknown at the gate."""
    version_sha = build(lamp_arm, carried=("tst",))
    data = _not_assessed_packet(lamp_arm)
    data = {**data, "outcomes": data["outcomes"][:1], "complete": False}
    _write_bundle(lamp_arm, "tst", {**data, "result": "not_assessed"}, version_sha)
    assert "packet.invalid" in {f.code for f in _assess(lamp_arm).findings}
    _write_bundle(lamp_arm, "tst", {**data, "result": "unknown"}, version_sha)
    assessment = _assess(lamp_arm)
    assert "packet.invalid" not in {f.code for f in assessment.findings}
    judgement = judge(assessment, READY)
    assert _outcome(judgement, SECOND).result == "unknown"
    assert judgement.result == "unknown"


def test_a_not_assessed_outcome_never_becomes_a_pass_for_its_obligation(lamp_arm: Path) -> None:
    """test_evidence.py:158."""
    version_sha = build(lamp_arm, carried=("tst",))
    _write_bundle(lamp_arm, "tst", _not_assessed_packet(lamp_arm), version_sha)
    assessment = _assess(lamp_arm)
    (status,) = [s for s in assessment.statuses if s.obligation.id == READBACK]
    assert (status.result.value, status.sources, status.reasons) == (
        "not_assessed",
        [".benchhand/sealed/checks/v1/tst"],
        ["calibration_off"],
    )
    found = _outcome(judge(assessment, READY), READBACK)
    assert (found.result, found.blocks) == ("not_assessed", False)


@pytest.mark.parametrize("stage", [Stage.parts, Stage.detail, Stage.design_freeze, Stage.release])
def test_no_stage_gate_blocks_on_a_not_assessed_obligation(lamp_arm: Path, stage: Stage) -> None:
    """test_evidence.py:189."""
    version_sha = build(lamp_arm, carried=("tst",))
    _write_bundle(lamp_arm, "tst", _not_assessed_packet(lamp_arm), version_sha)
    assessment = _assess(lamp_arm)
    shown = {s.obligation.id for s in assessment.statuses if s.result.value == "not_assessed"}
    assert READBACK in shown
    judgement = judge(assessment, stage)
    assert {o.obligation for o in judgement.outcomes if o.blocks} & shown == set()


@pytest.mark.parametrize("stage", [Stage.parts, Stage.design_freeze, Stage.release])
def test_the_gate_names_each_not_assessed_obligation_without_an_error(lamp_arm: Path, stage: Stage) -> None:
    """test_evidence.py:194."""
    version_sha = build(lamp_arm, carried=("tst",))
    _write_bundle(lamp_arm, "tst", _not_assessed_packet(lamp_arm), version_sha)
    assessment = _assess(lamp_arm)
    judgement = judge(assessment, stage)
    judged = {o.obligation for o in judgement.outcomes if o.result == "not_assessed"}
    assert READBACK in judged
    named = {f.subject: f.severity.value for f in judgement.findings if f.code == OBLIGATION_NOT_ASSESSED}
    assert named == dict.fromkeys(judged, "info")


# --- FR-020, research R12: the scope of spec 007's service-class table ------------------------------------------


def _with_strength(root: Path, result: EvidenceResult, *, only: bool = False) -> EvidenceAssessment:
    """The lamp arm's assessment with one more status, `STRENGTH`, as the record of a structural part gives it
    (obligations.py `engineering.strength`: simulation_supported, due at analysis) and reading `result`. With `only`
    it is the one status."""
    build(root)
    assessment = _assess(root)
    (route,) = [s for s in assessment.statuses if s.obligation.id == ROUTE]
    obligation = route.obligation.model_copy(
        update={
            "id": STRENGTH,
            "family": "engineering.strength",
            "level": EvidenceLevel.simulation_supported,
            "stage": Stage.analysis,
        }
    )
    strength = route.model_copy(update={"obligation": obligation, "result": result})
    kept = [] if only else list(assessment.statuses)
    return assessment.model_copy(update={"statuses": [*kept, strength]})


@pytest.mark.parametrize("stage", [Stage.analysis, Stage.design_freeze])
def test_fit_assembly_out_of_scope(lamp_arm: Path, stage: Stage) -> None:
    """US4 scenario 2 (IR-048): a fit_assembly design with unknown strength gives an information finding that names
    the rule and the class, and blocks no gate; a production design with the same gap blocks."""
    assessment = _with_strength(lamp_arm, EvidenceResult.unknown, only=True)
    fit = judge(assessment, stage, "fit_assembly")
    (found,) = fit.findings
    assert (found.code, found.severity.value, found.subject) == (OBLIGATION_OUT_OF_SCOPE, "info", STRENGTH)
    assert found.message == (
        "the rule engineering.strength is out of scope for the service class fit_assembly, so it blocks no gate"
    )
    assert (fit.outcomes, fit.blocks) == ((), False)
    production = judge(assessment, stage, "production")
    assert OBLIGATION_OUT_OF_SCOPE not in {f.code for f in production.findings}
    assert (_outcome(production, STRENGTH).result, production.blocks) == ("unknown", True)


@pytest.mark.parametrize("service_class", [None, "unknown", "production", "safety_critical"])
def test_an_unknown_or_absent_service_class_keeps_every_obligation_in_scope(
    lamp_arm: Path, service_class: str | None
) -> None:
    assessment = _with_strength(lamp_arm, EvidenceResult.unknown)
    assert len(assessment.statuses) > 1
    for status in assessment.statuses:
        assert obligations.in_scope(status.obligation, service_class), status.obligation.id
    judgement = judge(assessment, Stage.release, service_class)
    assert OBLIGATION_OUT_OF_SCOPE not in {f.code for f in judgement.findings}
    assert len(judgement.outcomes) == len(assessment.statuses)


def test_an_unknown_service_class_blocks_the_release(lamp_arm: Path) -> None:
    """test_evidence.py:753: with no known class every obligation stays in scope, so the unknown readback blocks
    the release and nothing is left out for its class. (The `release.service_class` finding is release packaging's,
    007's research R2.)"""
    build(lamp_arm)
    assessment = _assess(lamp_arm)
    judgement = judge(assessment, Stage.release, None)
    assert len(judgement.outcomes) == len(assessment.statuses)
    assert OBLIGATION_OUT_OF_SCOPE not in {f.code for f in judgement.findings}
    assert _outcome(judgement, READBACK).blocks
    assert judgement.blocks


def test_a_fail_out_of_scope_blocks_no_gate_and_its_result_isnt_rewritten(lamp_arm: Path) -> None:
    """FR-020: the fail stays a fail in the assessment, shows as an information finding, and blocks nothing."""
    assessment = _with_strength(lamp_arm, EvidenceResult.fail, only=True)
    judgement = judge(assessment, Stage.design_freeze, "fit_assembly")
    (found,) = judgement.findings
    assert (found.code, found.severity.value, found.subject) == (OBLIGATION_OUT_OF_SCOPE, "info", STRENGTH)
    assert (judgement.outcomes, judgement.blocks) == ((), False)
    assert _status(assessment, STRENGTH) == "fail"
    assert judge(assessment, Stage.design_freeze, "production").result == "fail"


# --- FR-021: no obligation is dropped without a finding -----------------------------------------------------------


def test_every_omitted_obligation_has_a_finding(lamp_arm: Path) -> None:
    """Each obligation the gate doesn't judge, for any reason, gives a finding that names it: here some are out of
    scope for the class and the rest aren't due at the gate's stage."""
    assessment = _with_strength(lamp_arm, EvidenceResult.unknown)
    judgement = judge(assessment, Stage.design_freeze, "fit_assembly")
    every = {s.obligation.id for s in assessment.statuses}
    judged = {o.obligation for o in judgement.outcomes}
    omitted = every - judged
    assert STRENGTH in omitted
    assert omitted
    assert judged
    for ident in omitted:
        assert _codes(judgement, ident) & {OBLIGATION_OUT_OF_SCOPE, OBLIGATION_NOT_DUE}, ident
    assert OBLIGATION_NOT_DUE in {f.code for f in judgement.findings}
    assert OBLIGATION_OUT_OF_SCOPE in _codes(judgement, STRENGTH)
    assert judged | omitted == every
    assert judged & omitted == set()


def test_an_obligation_due_after_the_stage_is_not_judged_and_is_named(lamp_arm: Path) -> None:
    build(lamp_arm)
    assessment = _assess(lamp_arm)
    late = [s.obligation for s in assessment.statuses if s.obligation.stage is Stage.release]
    assert late
    judgement = judge(assessment, Stage.detail)
    for obligation in late:
        assert obligation.id not in {o.obligation for o in judgement.outcomes}
        assert OBLIGATION_NOT_DUE in _codes(judgement, obligation.id)


# --- FR-023: a concept overlay is no record geometry --------------------------------------------------------------


def _passing_readback(root: Path, bundle: str) -> EvidenceAssessment:
    """The assessment of the lamp arm with a sealed packet at `bundle` that passes cad.readback."""
    version_sha = build(root)
    record = load_record(root)
    built = read_built_version(root, record, "v1", shipped_guidelines=None, legacy_record=True)
    sealed = Packet(bundle, version_sha, packet(root, {READBACK: "pass"}))
    return _assess(root, record=record, built=replace(built, packets=(sealed,)))


def test_concept_overlay_evidence_never_satisfies_a_geometry_obligation(lamp_arm: Path) -> None:
    overlay = f".benchhand/sealed/{BundleKind.concept.value}/v1/overlay"
    assessment = _passing_readback(lamp_arm, overlay)
    assert _status(assessment, READBACK) == "pass"
    judgement = judge(assessment, READY)
    found = _outcome(judgement, READBACK)
    assert (found.status, found.result, found.blocks) == ("pass", "unknown", True)
    assert OBLIGATION_CONCEPT_OVERLAY in _codes(judgement, READBACK)


def test_the_same_evidence_from_a_check_bundle_satisfies_it(lamp_arm: Path) -> None:
    assessment = _passing_readback(lamp_arm, ".benchhand/sealed/checks/v1/cad")
    judgement = judge(assessment, READY)
    found = _outcome(judgement, READBACK)
    assert (found.status, found.result, found.blocks) == ("pass", "pass", False)
    assert OBLIGATION_CONCEPT_OVERLAY not in _codes(judgement, READBACK)


def test_a_concept_overlay_never_hides_a_fail(lamp_arm: Path) -> None:
    build(lamp_arm)
    base = _assess(lamp_arm)
    overlay = f".benchhand/sealed/{BundleKind.concept.value}/v1/overlay"
    failed = _assessment_with(base, READBACK, result="fail", sources=[overlay])
    found = _outcome(judge(failed, READY), READBACK)
    assert (found.result, found.blocks) == ("fail", True)


# --- FR-019, FR-021, FR-071: accepted, not verified ----------------------------------------------------------------


def _govern(root: Path) -> None:
    """Give REQ-001 a cad_valid evidence requirement, so the record expects GOVERNED, which REQ-001 governs."""
    path = root / "design/requirements.yaml"
    requirements = yaml.safe_load(path.read_text(encoding="utf-8"))
    requirements["requirements"][0]["evidence_required"] = ["cad_valid"]
    write_yaml(path, requirements)


def _decision(root: Path, **accepts: Any) -> Decision:
    scope = {
        "requirement": "REQ-001",
        "obligation": GOVERNED,
        "version": "v1",
        "bundle": SEALED_BUNDLE,
        "result": SHA,
        **accepts,
    }
    front = DesignDecision.model_validate(
        {
            "id": "DR-020",
            "kind": "design",
            "title": "Accept the REQ-001 check unverified",
            "date": "2026-05-30",
            "status": "accepted",
            "accepts": scope,
        }
    )
    return Decision("accept-req", front, "The owner accepts the REQ-001 check as not verified.\n")


def _accepted_disposition(**fields: Any) -> dict[str, Any]:
    return {
        "producer": {"bundle": SEALED_BUNDLE, "manifest_sha256": SHA},
        "status": "accepted_not_verified",
        "reason": "TST",
        "decision": "DR-020",
        "version": "v1",
        "requirement": "REQ-001",
        "obligation": GOVERNED,
        **fields,
    }


def _accept(
    root: Path, outcome: str, disposition: dict[str, Any], decision: Decision | None, row: str = GOVERNED
) -> EvidenceAssessment:
    """The assessment of the lamp arm, with REQ-001 governing GOVERNED, with a sealed packet at SEALED_BUNDLE where
    `row` reads `outcome`, the `disposition` in the findings file and `decision` in the record."""
    _govern(root)
    version_sha = build(root)
    write_yaml(root / FINDINGS, {"dispositions": [disposition]})
    record = load_record(root)
    if decision is not None:
        record.decisions[decision.id] = decision
    built = read_built_version(root, record, "v1", shipped_guidelines=None, legacy_record=True)
    sealed = Packet(SEALED_BUNDLE, SHA, packet(root, {row: outcome}))
    assert version_sha
    return _assess(root, record=record, built=replace(built, packets=(sealed,)))


def test_an_unknown_accepted_not_verified_lets_the_gate_pass_and_still_reads_unknown(lamp_arm: Path) -> None:
    assessment = _accept(lamp_arm, "unknown", _accepted_disposition(), _decision(lamp_arm))
    assert _status(assessment, GOVERNED) == "unknown"
    assert [(r.bundle, r.obligation) for r in assessment.accepted_not_verified or ()] == [
        (SEALED_BUNDLE, GOVERNED)
    ]
    judgement = judge(assessment, READY)
    found = _outcome(judgement, GOVERNED)
    assert (found.status, found.result, found.accepted_not_verified, found.blocks) == (
        "unknown",
        "unknown",
        True,
        False,
    )
    assert OBLIGATION_ACCEPTED_NOT_VERIFIED in _codes(judgement, GOVERNED)
    assert OBLIGATION_UNRESOLVED not in _codes(judgement, GOVERNED)


def test_an_unknown_without_the_disposition_blocks(lamp_arm: Path) -> None:
    version_sha = build(lamp_arm)
    record = load_record(lamp_arm)
    built = read_built_version(lamp_arm, record, "v1", shipped_guidelines=None, legacy_record=True)
    sealed = Packet(SEALED_BUNDLE, SHA, packet(lamp_arm, {ROUTE: "unknown"}))
    assert version_sha
    assessment = _assess(lamp_arm, record=record, built=replace(built, packets=(sealed,)))
    assert assessment.accepted_not_verified is None
    assert _outcome(judge(assessment, READY), ROUTE).blocks


@pytest.mark.parametrize(
    "scope",
    [
        {"version": "v2"},
        {"requirement": "REQ-002"},
        {"result": "b" * 64},
        {"bundle": ".benchhand/sealed/checks/v1/x"},
    ],
)
def test_a_decision_scoped_to_another_version_requirement_or_result_accepts_nothing(
    lamp_arm: Path, scope: dict[str, str]
) -> None:
    assessment = _accept(lamp_arm, "unknown", _accepted_disposition(), _decision(lamp_arm, **scope))
    assert assessment.accepted_not_verified is None
    assert "evidence.acceptance_refused" in {f.code for f in assessment.findings}
    found = _outcome(judge(assessment, READY), GOVERNED)
    assert (found.accepted_not_verified, found.blocks) == (False, True)


def test_an_acceptance_whose_documents_agree_on_a_requirement_that_does_not_govern_the_row_accepts_nothing(
    lamp_arm: Path,
) -> None:
    """r1 P1, SC-004: the row is REQ-001's, and the disposition and its decision both name REQ-002. They agree with
    each other, and the acceptance still counts for nothing."""
    disposition = _accepted_disposition(requirement="REQ-002")
    assessment = _accept(lamp_arm, "unknown", disposition, _decision(lamp_arm, requirement="REQ-002"))
    assert assessment.accepted_not_verified is None
    (refusal,) = [f for f in assessment.findings if f.code == "evidence.acceptance_refused"]
    assert refusal.subject == GOVERNED
    assert "doesn't govern" in refusal.message
    found = _outcome(judge(assessment, READY), GOVERNED)
    assert (found.status, found.accepted_not_verified, found.blocks) == ("unknown", False, True)


def test_an_acceptance_of_a_row_no_requirement_governs_accepts_nothing(lamp_arm: Path) -> None:
    """The route check of a part derives from no requirement, so no requirement an acceptance names governs it: it
    fails closed."""
    disposition = _accepted_disposition(obligation=ROUTE)
    decision = _decision(lamp_arm, obligation=ROUTE)
    assessment = _accept(lamp_arm, "unknown", disposition, decision, row=ROUTE)
    assert assessment.accepted_not_verified is None
    assert "evidence.acceptance_refused" in {f.code for f in assessment.findings}
    assert _outcome(judge(assessment, READY), ROUTE).blocks


def test_a_disposition_whose_decision_is_missing_accepts_nothing(lamp_arm: Path) -> None:
    assessment = _accept(lamp_arm, "unknown", _accepted_disposition(), None)
    assert assessment.accepted_not_verified is None
    assert _outcome(judge(assessment, READY), GOVERNED).blocks


@pytest.mark.parametrize("outcome", ["fail", "pass"])
def test_an_acceptance_of_a_fail_or_a_pass_is_refused_by_name_and_counts_for_nothing(
    lamp_arm: Path, outcome: str
) -> None:
    assessment = _accept(lamp_arm, outcome, _accepted_disposition(), _decision(lamp_arm))
    assert assessment.accepted_not_verified is None
    (refusal,) = [f for f in assessment.findings if f.code == "evidence.acceptance_refused"]
    assert refusal.subject == GOVERNED
    assert SEALED_BUNDLE in refusal.message
    assert GOVERNED in refusal.message
    found = _outcome(judge(assessment, READY), GOVERNED)
    assert (found.status, found.accepted_not_verified) == (outcome, False)
    assert found.blocks is (outcome == "fail")


def test_the_gate_refuses_an_accepted_row_on_a_fail(lamp_arm: Path) -> None:
    """Even when an assessment lists an accepted row for an obligation that reads fail, the gate counts it for
    nothing, still blocks, and says it refused the row (FR-071)."""
    _failed_route(lamp_arm, build(lamp_arm, carried=("route",)))
    base = _assess(lamp_arm)
    wire = base.model_dump(mode="json", by_alias=True)
    wire["accepted_not_verified"] = [{"bundle": ".benchhand/sealed/checks/v1/route", "obligation": ROUTE}]
    assessment = type(base).model_validate(_without_nulls(wire))
    judgement = judge(assessment, READY)
    found = _outcome(judgement, ROUTE)
    assert (found.status, found.result, found.accepted_not_verified, found.blocks) == (
        "fail",
        "fail",
        False,
        True,
    )
    assert {OBLIGATION_ACCEPTANCE_REFUSED, OBLIGATION_FAILED} <= _codes(judgement, ROUTE)


def test_an_accepted_not_verified_disposition_is_never_named_by_a_finding_id_of_none(lamp_arm: Path) -> None:
    """PR #64 review: a path problem in a disposition that names a row, with no finding id, reads by its bundle and
    obligation, and its message holds no `None`."""
    reason = "see ~/scratch/route-notes.txt"
    disposition = _accepted_disposition(reason=reason)
    assessment = _accept(lamp_arm, "unknown", disposition, _decision(lamp_arm))
    found = [f for f in assessment.findings if f.code == "evidence.scratch_path"]
    assert len(found) == 1
    assert "None" not in found[0].message
    assert found[0].message.startswith(f"bundle {SEALED_BUNDLE}, obligation {GOVERNED}: ")


# --- the engine regression from the replay review: a bundle whose status contradicts its rows --------------------

CASE = "validate"


def _row(outcome: ResultOutcome | str) -> BundleRow:
    """A row as the bundle gives it: "not_assessed" is a not_assessed row, which reads unknown."""
    if outcome == "not_assessed":
        return BundleRow(
            "cad.readback@product",
            ResultOutcome.unknown,
            True,
            True,
            accepted_not_verified=False,
            not_assessed=True,
        )
    return BundleRow("cad.readback@product", ResultOutcome(outcome), True, True, accepted_not_verified=False)


def _validate(name: str, status: str | None, *outcomes: ResultOutcome | str) -> SealedBundle:
    return SealedBundle(
        f".benchhand/sealed/checks/v1/{name}",
        BundleKind.checks,
        SHA,
        seal_verified=True,
        complete=True,
        rows=tuple(_row(o) for o in outcomes),
        kind="validate",
        result=status,
    )


def _present(*bundles: SealedBundle) -> bool:
    found = match_expected((ExpectedCheck(Iteration.full, CASE),), bundles, {}, SHA)
    assert found is not None
    (check,) = found.expected_checks
    return check.present


def test_a_bundle_whose_status_says_fail_while_its_rows_pass_is_refused_and_its_fail_stands() -> None:
    liar = _validate("liar", "fail", ResultOutcome.pass_)
    assert inconsistent(liar)
    assert not _present(liar)
    assert failed_checks([liar], SHA) == (CASE,)
    rerun = _validate("rerun", "pass", ResultOutcome.pass_)
    assert not inconsistent(rerun)
    assert _present(liar, rerun)
    assert failed_checks([liar, rerun], SHA) == (CASE,)


def test_a_bundle_whose_status_says_pass_while_a_row_fails_is_refused_and_its_fail_stands() -> None:
    liar = _validate("liar", "pass", ResultOutcome.fail)
    assert inconsistent(liar)
    assert not _present(liar)
    assert failed_checks([liar], SHA) == (CASE,)
    rerun = _validate("rerun", "pass", ResultOutcome.pass_)
    assert _present(liar, rerun)
    assert failed_checks([liar, rerun], SHA) == (CASE,)


def test_a_bundle_whose_status_matches_its_rows_is_consistent() -> None:
    assert not inconsistent(_validate("a", "pass", ResultOutcome.pass_))
    assert not inconsistent(_validate("b", "fail", ResultOutcome.pass_, ResultOutcome.fail))
    assert not inconsistent(_validate("c", "unknown", ResultOutcome.pass_, ResultOutcome.unknown))
    assert not inconsistent(_validate("d", "not_assessed", "not_assessed"))
    assert not inconsistent(_validate("e", None, ResultOutcome.fail))
    assert not inconsistent(_validate("f", "not_assessed", ResultOutcome.pass_, "not_assessed"))


@pytest.mark.parametrize(
    "status, rows",
    [
        ("not_assessed", (ResultOutcome.unknown,)),
        ("not_assessed", (ResultOutcome.pass_,)),
        ("unknown", ("not_assessed",)),
        ("pass", ("not_assessed",)),
    ],
)
def test_a_bundle_is_judged_by_its_rows_as_it_gives_them_before_not_assessed_reads_unknown(
    status: str, rows: tuple[ResultOutcome | str, ...]
) -> None:
    """r1 P1: a bundle that claims not_assessed over a raw unknown row contradicts itself, though a not_assessed row
    reads unknown once matched; it is refused and is no evidence of its check."""
    liar = _validate("liar", status, *rows)
    assert inconsistent(liar)
    assert not _present(liar)
