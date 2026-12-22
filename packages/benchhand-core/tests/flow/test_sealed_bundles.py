# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The sealed bundles and outputs of a version, as the gate facts read them (spec 001, FR-017, FR-072; spec 003,
FR-016; `sealed_bundles`, `activation.sealed_version`). Each check bundle's manifest is read and validated, and the
bundle is credited to the check that produced it (`expected.credited_check`), never to the one its folder names
alone: the manifest's recorded check decides, and a bundle whose check can't be told leaves the fast checks
incomplete. The failed checks and the outputs are derived from the bundles and spec 003's reader. Each case is on
the reference lamp-arm record, read through `read_sealed_version` as the transition reads it."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_contracts.models.cel.scope_schema import ScopeSlot
from benchhand_contracts.models.flow.activation_schema import OutputFacts
from benchhand_contracts.models.record.common_schema import Stage
from benchhand_core.cel import CelHost
from benchhand_core.flow import snapshot
from benchhand_core.flow.activation import FAILED_NOT_DERIVED, read_sealed_version
from benchhand_core.flow.findings import OBLIGATION_OUT_OF_SCOPE
from benchhand_core.flow.transition import transition
from benchhand_core.gateflow.definition import LoadedFlow
from benchhand_core.record.finding import Finding
from benchhand_core.record.impact.sides import Since
from benchhand_core.record.selection.refresh import RefreshKind, RefreshPlan
from record.evidence.conftest import build, seal, seal_check, sha256

from .test_activation_facts import _activation, _context
from .test_obligations import ROUTE_FAIL
from .test_prototype_expressions import SCOPES
from .test_transition import (
    _REFRESH_FINDING,
    _approval_request,
    _at,
    _decide,
    _gates,
    _packet,
    _record,
    _state,
    _with_refresh,
)
from .test_transition import flow as flow  # noqa: F401 - the fixture
from .test_transition import intent_flow as intent_flow  # noqa: F401 - the fixture

INCOMPLETE = [{"id": "fast_checks.incomplete", "status": "fail", "current": False}]
TST = "TST producer 1.0"
READBACK = "cad.readback@LMP-0001"
STRENGTH = "engineering.strength@LMP-0001"
LOAD = "function.load@LMP-0001"
ANALYSIS = "cad-analysis 2.1"


def _write_check(root: Path, sha: str, name: str, data: dict[str, Any], **manifest: Any) -> None:
    """The check bundle `name` of v1 with the packet `data`, its manifest bound to v1's `sha` and recording
    `manifest`'s fields, such as the check the run ran as."""
    bundle = root / ".benchhand/sealed/checks/v1" / name
    bundle.mkdir(parents=True)
    (bundle / "result.json").write_text(json.dumps(data), encoding="utf-8")
    seal_check(bundle, version_manifest_sha256=sha, **manifest)


def _check_bundle(root: Path, name: str, result: str, producer: str = TST, **manifest: Any) -> None:
    """v1, which carries the check bundle `name`, and that bundle with a packet of `result` by `producer`
    (`_write_check`)."""
    sha = build(root, carried=(name,))
    _write_check(root, sha, name, _packet(_record(root), result) | {"producer": producer}, **manifest)


def _fast_checks(root: Path) -> list[dict[str, Any]]:
    """The fast checks of v1, every bundle of which the evidence reader read: none is stale, so only its
    attribution can leave them incomplete."""
    sealed = read_sealed_version(root, _record(root), "v1")
    assert sealed is not None
    assert (sealed.stale, len(sealed.packets)) == (frozenset(), 1)
    return [check.model_dump(mode="json") for check in sealed.version.fast_checks]


def _failed(root: Path) -> list[str]:
    sealed = read_sealed_version(root, _record(root), "v1")
    assert sealed is not None
    return [str(check) for check in sealed.version.failed]


def test_a_bundle_whose_manifest_records_its_check_is_that_fast_check(lamp_arm: Path) -> None:
    _check_bundle(lamp_arm, "validate", "pass", check="validate")

    assert _fast_checks(lamp_arm) == [{"id": "validate", "status": "pass", "current": True}]


@pytest.mark.parametrize("folder", ["validate", "process"])
def test_a_bundle_only_its_folder_names_is_credited_with_no_check(lamp_arm: Path, folder: str) -> None:
    """A generic producer's passing bundle under validate/, or under process/ where form_check.due's bundles lie,
    whose manifest records no check: the pin names only where the bundle lies, and the seal proves the bytes are
    the version's, not which check ran, so the bundle leaves the fast checks incomplete (FR-072)."""
    _check_bundle(lamp_arm, folder, "pass")

    assert _fast_checks(lamp_arm) == INCOMPLETE


def test_a_process_bundle_whose_manifest_records_form_check_due_is_that_fast_check(lamp_arm: Path) -> None:
    """The check a run records and the folder it lies in are distinct for form_check.due, whose bundles lie under
    process/: the evidence reader reads the bundle, and it is credited to the check it records."""
    _check_bundle(lamp_arm, "process", "pass", check="form_check.due")

    assert _fast_checks(lamp_arm) == [{"id": "form_check.due", "status": "pass", "current": True}]


def test_an_analysis_bundle_is_the_check_its_manifest_records(lamp_arm: Path) -> None:
    _check_bundle(lamp_arm, "fea.all_cases", "pass", ANALYSIS, check="fea.all_cases")

    assert _fast_checks(lamp_arm) == [{"id": "fea.all_cases", "status": "pass", "current": True}]


@pytest.mark.parametrize(
    "manifest",
    [pytest.param({}, id="no-check-recorded"), pytest.param({"check": "fea.all_cases"}, id="check-recorded")],
)
def test_a_bundle_in_a_check_ids_folder_that_another_producer_made_is_not_credited(
    lamp_arm: Path, manifest: dict[str, Any]
) -> None:
    """A bundle under fea.all_cases/ that the analysis producer didn't make lacks the check's pinned identity, so
    its folder alone credits it with nothing, whatever the manifest records (FR-072)."""
    _check_bundle(lamp_arm, "fea.all_cases", "pass", TST, **manifest)

    assert _fast_checks(lamp_arm) == INCOMPLETE


def test_a_bundle_that_matches_several_checks_and_records_none_leaves_the_fast_checks_incomplete(
    lamp_arm: Path,
) -> None:
    """The analysis producer's bundle has the identity of both fea.all_cases and fea.stale_cases, and its manifest
    records neither: its check, and so its failure, can be told for none."""
    _check_bundle(lamp_arm, "fea.all_cases", "fail", ANALYSIS)

    assert _fast_checks(lamp_arm) == INCOMPLETE
    assert _failed(lamp_arm) == [FAILED_NOT_DERIVED]


def test_a_bundle_of_no_pinned_check_leaves_the_fast_checks_incomplete(lamp_arm: Path) -> None:
    _check_bundle(lamp_arm, "LMP-0001", "pass")

    assert _fast_checks(lamp_arm) == INCOMPLETE


@pytest.mark.parametrize(
    ("manifest", "failed"),
    [
        pytest.param({}, ["validate"], id="expected-by-default"),
        pytest.param({"expected_when_run": True}, ["validate"], id="expected-when-run"),
        pytest.param({"expected_when_run": False}, [], id="a-diagnostic"),
    ],
)
def test_a_failed_bundle_fails_the_check_that_produced_it_unless_it_was_a_diagnostic(
    lamp_arm: Path, manifest: dict[str, Any], failed: list[str]
) -> None:
    _check_bundle(lamp_arm, "validate", "fail", **manifest)

    assert _failed(lamp_arm) == failed


def _set_class(root: Path, value: str) -> None:
    """The product's service class as a contract-valid known fact."""
    path = root / "design/product.yaml"
    product = yaml.safe_load(path.read_text(encoding="utf-8"))
    sources = [{"kind": "user", "reference": "TST", "origin": "the owner"}]
    product["use_case"]["service_class"] = {
        "status": "known",
        "value": value,
        "sources": sources,
        "basis": "user_declared",
    }
    path.write_text(yaml.safe_dump(product, sort_keys=False), encoding="utf-8")


def _strength(data: dict[str, Any]) -> dict[str, Any]:
    """The packet `data` with its one obligation a simulated strength check of LMP-0001 instead, a family no
    appearance_concept release resolves."""
    (expected,) = data["expected"]
    obligation = expected | {
        "id": "engineering.strength@LMP-0001",
        "family": "engineering.strength",
        "level": "simulation_supported",
    }
    outcomes = [outcome | {"obligation": obligation["id"]} for outcome in data["outcomes"]]
    return data | {"expected": [obligation], "outcomes": outcomes}


def _load_function(data: dict[str, Any]) -> dict[str, Any]:
    """The packet `data` with its one obligation a simulated load function check of LMP-0001 instead, another
    family no appearance_concept release resolves."""
    (expected,) = data["expected"]
    obligation = expected | {"id": LOAD, "family": "function.load", "level": "simulation_supported"}
    outcomes = [outcome | {"obligation": LOAD} for outcome in data["outcomes"]]
    return data | {"expected": [obligation], "outcomes": outcomes}


def _readback_finding(record: Any) -> dict[str, Any]:
    """The packet that fails LMP-0001's CAD readback, in scope for every class, with the run's own finding on it,
    whose code is the engine's flow.obligation.out_of_scope: the packet contract takes any producer code."""
    finding = ROUTE_FAIL | {"id": "readback_open", "code": OBLIGATION_OUT_OF_SCOPE, "obligation": READBACK}
    return _packet(record, "fail") | {"findings": [finding]}


def test_a_failure_out_of_scope_for_the_sealed_versions_class_fails_no_check(lamp_arm: Path) -> None:
    """v1 is sealed from a record whose service class is appearance_concept. Its validate run fails a strength
    obligation, which no appearance release resolves, so it blocks nothing (FR-072); its build run fails the CAD
    readback, which every class resolves, so build failed. The class is the sealed record's: the product's class
    now, functional_demo, would put the strength obligation in scope."""
    _set_class(lamp_arm, "appearance_concept")
    sha = build(lamp_arm, carried=("build", "validate"))
    record = _record(lamp_arm)
    _write_check(lamp_arm, sha, "validate", _strength(_packet(record, "fail")), check="validate")
    _write_check(lamp_arm, sha, "build", _packet(record, "fail"), check="build")
    _set_class(lamp_arm, "functional_demo")

    sealed = read_sealed_version(lamp_arm, _record(lamp_arm), "v1")

    assert sealed is not None
    assert (sealed.stale, len(sealed.packets)) == (frozenset(), 2)
    assert sealed.version.failed == ["build"]


def test_an_obligation_the_packet_expects_twice_stays_in_scope_though_its_first_entry_is_out_of_scope(
    lamp_arm: Path,
) -> None:
    """v1 is sealed from an appearance_concept record. Its build packet lists the CAD readback of LMP-0001 twice,
    first at simulation_supported, which no appearance release resolves, then at cad_valid, which it does, and
    fails it once: which entry the outcome answers can't be told, so it stays in scope and build failed."""
    _set_class(lamp_arm, "appearance_concept")
    sha = build(lamp_arm, carried=("build",))
    data = _packet(_record(lamp_arm), "fail")
    (readback,) = data["expected"]
    data["expected"] = [readback | {"level": "simulation_supported"}, readback | {"level": "cad_valid"}]
    _write_check(lamp_arm, sha, "build", data, check="build")

    sealed = read_sealed_version(lamp_arm, _record(lamp_arm), "v1")

    assert sealed is not None
    assert (sealed.stale, len(sealed.packets)) == (frozenset(), 1)
    assert sealed.version.failed == ["build"]


def test_a_full_check_whose_only_failure_is_out_of_scope_for_the_sealed_class_is_no_pending_void(
    lamp_arm: Path, flow: LoadedFlow
) -> None:
    """v1 is sealed from an appearance_concept record, and its full check fails only a strength obligation, which
    no appearance release resolves: the gate reads the status its applicable rows show, a pass, so the provisional
    layout gate is full_passed, not a pending VOID, and v1 isn't ineligible (FR-072)."""
    _set_class(lamp_arm, "appearance_concept")
    sha = build(lamp_arm, carried=("full",))
    _decide(lamp_arm, 11, "layout_freeze", "provisional")
    _write_check(lamp_arm, sha, "full", _strength(_packet(_record(lamp_arm), "fail")))

    assert _gates(lamp_arm, flow, None, "v1")["layout_freeze"].state == "full_passed"


def _unreported_readback(record: Any) -> dict[str, Any]:
    """A packet that expects both a strength check of LMP-0001 and its CAD readback, reports only the strength
    failure, and still claims to be complete and failed: the readback has no outcome."""
    data = _packet(record, "fail")
    strength = _strength(data)
    return strength | {"expected": strength["expected"] + data["expected"]}


def test_a_fast_check_that_omits_an_expected_outcome_is_no_pass_though_its_reported_failure_is_out_of_scope(
    lamp_arm: Path,
) -> None:
    """v1 is sealed from an appearance_concept record. Its validate packet expects the strength check and the CAD
    readback and reports only the strength failure, out of scope for the class: the omitted readback makes it
    incomplete whatever it claims, so the fast check is unknown, never a pass of no rows."""
    _set_class(lamp_arm, "appearance_concept")
    sha = build(lamp_arm, carried=("validate",))
    _write_check(lamp_arm, sha, "validate", _unreported_readback(_record(lamp_arm)), check="validate")

    assert _fast_checks(lamp_arm) == [{"id": "validate", "status": "unknown", "current": True}]


def test_a_full_check_that_omits_an_expected_outcome_is_not_full_passed(
    lamp_arm: Path, flow: LoadedFlow
) -> None:
    """The full check of the case above: an omitted outcome leaves the provisional layout gate provisional, never
    full_passed, though the one failure it reports is out of scope."""
    _set_class(lamp_arm, "appearance_concept")
    sha = build(lamp_arm, carried=("full",))
    _decide(lamp_arm, 11, "layout_freeze", "provisional")
    _write_check(lamp_arm, sha, "full", _unreported_readback(_record(lamp_arm)))

    assert _gates(lamp_arm, flow, None, "v1")["layout_freeze"].state == "provisional"


def _out_of_scope_row(record: Any, row: str, claim: str, *, complete: bool = True) -> dict[str, Any]:
    """A packet that expects LMP-0001's CAD readback, which passes, and a strength check of it, a family no
    appearance_concept release resolves, whose outcome is `row`; it claims `claim` and says it is `complete`."""
    readback = _packet(record, "pass")
    strength = _strength(_packet(record, row))
    if row == "not_assessed":
        strength["outcomes"] = [outcome | {"reason": "calibration_off"} for outcome in strength["outcomes"]]
    return readback | {
        "expected": readback["expected"] + strength["expected"],
        "outcomes": readback["outcomes"] + strength["outcomes"],
        "complete": complete,
        "result": claim,
    }


@pytest.mark.parametrize("row", ["unknown", "not_assessed"])
def test_a_fast_check_whose_only_unresolved_row_is_out_of_scope_passes(lamp_arm: Path, row: str) -> None:
    """v1 is sealed from an appearance_concept record. Its validate packet is complete, passes the CAD readback
    and gives the strength check, out of scope for the class, as `row`, so it claims `row`, as its rows show: every
    applicable row passed and a known out-of-scope result blocks nothing, so the fast check passes (FR-072)."""
    _set_class(lamp_arm, "appearance_concept")
    sha = build(lamp_arm, carried=("validate",))
    _write_check(lamp_arm, sha, "validate", _out_of_scope_row(_record(lamp_arm), row, row), check="validate")

    assert _fast_checks(lamp_arm) == [{"id": "validate", "status": "pass", "current": True}]


@pytest.mark.parametrize("row", ["unknown", "not_assessed"])
def test_a_full_check_whose_only_unresolved_row_is_out_of_scope_is_full_passed(
    lamp_arm: Path, flow: LoadedFlow, row: str
) -> None:
    """The full check of the case above: the provisional layout gate is full_passed on v1 (FR-015, FR-072)."""
    _set_class(lamp_arm, "appearance_concept")
    sha = build(lamp_arm, carried=("full",))
    _decide(lamp_arm, 11, "layout_freeze", "provisional")
    _write_check(lamp_arm, sha, "full", _out_of_scope_row(_record(lamp_arm), row, row))

    assert _gates(lamp_arm, flow, None, "v1")["layout_freeze"].state == "full_passed"


@pytest.mark.parametrize(
    ("claim", "complete", "checks"),
    [
        pytest.param(
            "unknown", False, [{"id": "validate", "status": "unknown", "current": True}], id="incomplete"
        ),
        pytest.param("not_assessed", True, INCOMPLETE, id="claim-contradicts-an-unknown-row"),
    ],
)
def test_a_fast_check_whose_out_of_scope_row_is_unresolved_is_no_pass_when_incomplete_or_contradicted(
    lamp_arm: Path, claim: str, complete: bool, checks: list[dict[str, Any]]
) -> None:
    """v1's validate packet passes the CAD readback and gives the out-of-scope strength check as unknown, but says
    it is incomplete, so the fast check is unknown, or claims not_assessed, which its unknown row contradicts, so
    the bundle is credited to no check and the fast checks are incomplete: neither is a pass."""
    _set_class(lamp_arm, "appearance_concept")
    sha = build(lamp_arm, carried=("validate",))
    data = _out_of_scope_row(_record(lamp_arm), "unknown", claim, complete=complete)
    _write_check(lamp_arm, sha, "validate", data, check="validate")

    assert _fast_checks(lamp_arm) == checks


@pytest.mark.parametrize("complete", [False, True], ids=["incomplete", "claim-contradicts-the-rows"])
def test_a_full_check_whose_out_of_scope_row_is_unresolved_is_not_full_passed_when_incomplete_or_contradicted(
    lamp_arm: Path, flow: LoadedFlow, complete: bool
) -> None:
    """v1's full packet gives the out-of-scope strength check as unknown and claims not_assessed, and is incomplete
    or contradicted by that row: the provisional layout gate stays provisional, never full_passed."""
    _set_class(lamp_arm, "appearance_concept")
    sha = build(lamp_arm, carried=("full",))
    _decide(lamp_arm, 11, "layout_freeze", "provisional")
    claim = "not_assessed" if complete else "unknown"
    data = _out_of_scope_row(_record(lamp_arm), "unknown", claim, complete=complete)
    _write_check(lamp_arm, sha, "full", data)

    assert _gates(lamp_arm, flow, None, "v1")["layout_freeze"].state == "provisional"


def _second_strength_pass(record: Any) -> dict[str, Any]:
    """The complete packet that passes the CAD readback and gives the out-of-scope strength check as unknown,
    claiming unknown, with a second outcome of pass for the same strength obligation: the evidence assessor refuses
    a packet that gives an obligation two outcomes, before any row is scoped."""
    data = _out_of_scope_row(record, "unknown", "unknown")
    strength = next(o for o in data["outcomes"] if o["obligation"] == "engineering.strength@LMP-0001")
    return data | {"outcomes": [*data["outcomes"], strength | {"outcome": "pass"}]}


def test_a_fast_check_that_gives_an_obligation_two_outcomes_is_no_pass(lamp_arm: Path) -> None:
    """v1's validate packet of the case above, sealed from an appearance_concept record: which of the strength
    check's two outcomes answers it can't be told, so the bundle is incomplete and the fast check reads unknown,
    though both strength rows are out of scope and the readback passes."""
    _set_class(lamp_arm, "appearance_concept")
    sha = build(lamp_arm, carried=("validate",))
    _write_check(lamp_arm, sha, "validate", _second_strength_pass(_record(lamp_arm)), check="validate")

    assert _fast_checks(lamp_arm) == [{"id": "validate", "status": "unknown", "current": True}]


def test_a_full_check_that_gives_an_obligation_two_outcomes_is_not_full_passed(
    lamp_arm: Path, flow: LoadedFlow
) -> None:
    """The full check of the case above leaves the provisional layout gate provisional, never full_passed."""
    _set_class(lamp_arm, "appearance_concept")
    sha = build(lamp_arm, carried=("full",))
    _decide(lamp_arm, 11, "layout_freeze", "provisional")
    _write_check(lamp_arm, sha, "full", _second_strength_pass(_record(lamp_arm)))

    assert _gates(lamp_arm, flow, None, "v1")["layout_freeze"].state == "provisional"


def _notices(found: tuple[Finding, ...]) -> list[dict[str, Any]]:
    return [
        notice.model_dump(mode="json", include={"code", "severity", "path", "subject"})
        for notice in found
        if notice.code == OBLIGATION_OUT_OF_SCOPE
    ]


def _notice(obligation: str) -> dict[str, Any]:
    return {
        "code": OBLIGATION_OUT_OF_SCOPE,
        "severity": "info",
        "path": ".benchhand/sealed/checks/v1/validate/result.json",
        "subject": obligation,
    }


@pytest.mark.parametrize("row", ["unknown", "not_assessed", "fail"])
def test_an_out_of_scope_row_is_an_engine_notice_apart_from_the_runs_findings(
    lamp_arm: Path, flow: LoadedFlow, row: str
) -> None:
    """v1 is sealed from an appearance_concept record, and its validate packet gives the strength check, out of
    scope for the class, as `row`. The engine gives one information notice for it, flow.obligation.out_of_scope,
    whose subject is the rule and whose message names the class and the row's outcome (FR-020, FR-021). It is no
    run's finding: the version's findings, which the gates read, hold none, and it asks the owner nothing. The
    in-scope readback gets no notice."""
    _set_class(lamp_arm, "appearance_concept")
    sha = build(lamp_arm, carried=("validate",))
    _write_check(lamp_arm, sha, "validate", _out_of_scope_row(_record(lamp_arm), row, row), check="validate")

    context, sealed = _context(lamp_arm, flow, "v1")

    version = sealed["v1"]
    assert _notices(version.scoped) == [_notice(STRENGTH)]
    (notice,) = version.scoped
    assert "appearance_concept" in notice.message
    assert row in notice.message
    assert version.version.findings is not None
    assert version.version.findings.items == []
    assert version.escalated == ()
    assert context.scoped == {"v1": version.scoped}


def test_two_out_of_scope_rows_of_one_bundle_are_two_notices(lamp_arm: Path, flow: LoadedFlow) -> None:
    """r3 P2: v1's validate packet gives two obligations out of scope for appearance_concept, the strength check
    and a load function check, both unknown. Each is its own notice, told apart by its obligation, and a
    transition result on v1 shows both as information after its own findings (FR-020, FR-021)."""
    _set_class(lamp_arm, "appearance_concept")
    sha = build(lamp_arm, carried=("validate",))
    record = _record(lamp_arm)
    data = _out_of_scope_row(record, "unknown", "unknown")
    load = _load_function(_packet(record, "unknown"))
    data = data | {
        "expected": data["expected"] + load["expected"],
        "outcomes": data["outcomes"] + load["outcomes"],
    }
    _write_check(lamp_arm, sha, "validate", data, check="validate")

    _, sealed = _context(lamp_arm, flow, "v1")
    result = transition(_state(lamp_arm, flow), to=Stage.parts, version="v1")

    assert _notices(sealed["v1"].scoped) == [_notice(STRENGTH), _notice(LOAD)]
    assert _notices(result.findings) == [_notice(STRENGTH), _notice(LOAD)]


def test_a_committed_advance_gives_the_out_of_scope_notices_after_the_refresh_findings(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    """A committed advance on v1, whose validate packet gives the strength check out of scope for
    appearance_concept, and whose selection refresh returns a finding: the result lists the refresh's finding, then
    the engine's notice (FR-020, FR-021; spec 013, FR-055). Status, decision and refresh kind are the advance's."""
    _set_class(lamp_arm, "appearance_concept")
    _at(lamp_arm, "intent")
    sha = build(lamp_arm, carried=("validate",))
    data = _out_of_scope_row(_record(lamp_arm), "unknown", "unknown")
    _write_check(lamp_arm, sha, "validate", data, check="validate")
    state = _with_refresh(
        _state(lamp_arm, intent_flow), lambda: RefreshPlan(RefreshKind.REOPENED, findings=(_REFRESH_FINDING,))
    )

    request = _approval_request()
    # the first call asks the gate view, whose hash the replay cites
    first = transition(state, to=Stage.specify, version="v1", request=request)
    assert first.gate_view is not None
    replay = request.model_copy(update={"listing_sha256": first.gate_view.listing_sha256})
    result = transition(state, to=Stage.specify, version="v1", request=replay)

    assert (result.status.value, result.decision_id, result.stage, result.refresh) == (
        "ok",
        "DR-011",
        Stage.specify,
        "reopened",
    )
    assert [(f.code, f.severity.value) for f in result.findings] == [
        ("selection.assessment_stale", "warning"),
        (OBLIGATION_OUT_OF_SCOPE, "info"),
    ]


def test_an_in_scope_producer_finding_with_the_out_of_scope_code_still_asks_the_owner(
    lamp_arm: Path, flow: LoadedFlow
) -> None:
    """r3 P1: a run's own finding on the in-scope CAD readback that fails is the owner's question whatever its code,
    flow.obligation.out_of_scope included (FR-070): only the engine's notices ask nothing, and they are never among
    the run's findings."""
    _set_class(lamp_arm, "appearance_concept")
    sha = build(lamp_arm, carried=("validate",))
    _write_check(lamp_arm, sha, "validate", _readback_finding(_record(lamp_arm)), check="validate")

    _, sealed = _context(lamp_arm, flow, "v1")

    (asked,) = sealed["v1"].escalated
    assert (asked.id, asked.code, asked.obligation, asked.outcome.value) == (
        "readback_open",
        OBLIGATION_OUT_OF_SCOPE,
        READBACK,
        "fail",
    )
    assert sealed["v1"].scoped == ()


OPEN_FAILURE_FREE = (
    'has(version.findings) && !version.findings.items.exists(f, f.status == "open" && f.outcome == "fail")'
)


@pytest.mark.parametrize(
    ("in_scope_failure", "holds"),
    [pytest.param(False, True, id="only-out-of-scope-fails"), pytest.param(True, False, id="readback-fails")],
)
def test_a_requirement_that_rejects_any_open_failing_finding_passes_when_only_an_out_of_scope_row_fails(
    lamp_arm: Path, flow: LoadedFlow, in_scope_failure: bool, holds: bool
) -> None:
    """r3 P1: a gate requirement that rejects any open failing run finding holds on v1 when the only failure is
    the strength check, out of scope for appearance_concept: a known out-of-scope failure blocks no gate (FR-020).
    A run's failing finding on the in-scope readback still makes it fail."""
    _set_class(lamp_arm, "appearance_concept")
    sha = build(lamp_arm, carried=("validate",))
    record = _record(lamp_arm)
    data = _out_of_scope_row(record, "fail", "fail")
    if in_scope_failure:
        data = data | {"findings": _readback_finding(record)["findings"]}
    _write_check(lamp_arm, sha, "validate", data, check="validate")

    activation = _activation(lamp_arm, flow, "v1")

    host = CelHost(SCOPES)
    checked = host.check(ScopeSlot.gate_requirement, OPEN_FAILURE_FREE)
    assert checked.program is not None, [issue.message for issue in checked.issues]
    evaluation = host.eval(host.program(checked.program.scope, checked.program), activation)
    assert (evaluation.unknown, evaluation.value) == (None, holds)


def test_a_version_of_an_unknown_class_has_no_out_of_scope_notice(lamp_arm: Path, flow: LoadedFlow) -> None:
    """v1 is sealed from a record whose service class is unknown, so the strength check stays in scope and no row is
    reported out of scope (FR-020)."""
    _set_class(lamp_arm, "unknown")
    sha = build(lamp_arm, carried=("validate",))
    data = _out_of_scope_row(_record(lamp_arm), "unknown", "unknown")
    _write_check(lamp_arm, sha, "validate", data, check="validate")

    context, sealed = _context(lamp_arm, flow, "v1")

    assert sealed["v1"].scoped == ()
    assert context.scoped == {}


@pytest.mark.parametrize(("row", "state"), [("unknown", "provisional"), ("fail", "void")])
def test_a_full_check_that_claims_a_pass_its_in_scope_rows_contradict_is_not_full_passed(
    lamp_arm: Path, flow: LoadedFlow, row: str, state: str
) -> None:
    """v1's full packet claims complete and pass, but gives its in-scope CAD readback as `row`: the claim can only
    lower the status, so an unknown leaves the provisional layout gate provisional and a fail makes it a pending
    VOID, never full_passed."""
    sha = build(lamp_arm, carried=("full",))
    _decide(lamp_arm, 11, "layout_freeze", "provisional")
    _write_check(lamp_arm, sha, "full", _packet(_record(lamp_arm), row) | {"result": "pass"})

    assert _gates(lamp_arm, flow, None, "v1")["layout_freeze"].state == state


def test_a_reread_of_another_snapshot_under_the_label_scopes_no_row(
    lamp_arm: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """v1 is sealed from a functional_demo record, so its validate run's strength failure is in scope. When the
    second read of v1's folder gives another snapshot, whose class is appearance_concept, its class scopes none of
    the first snapshot's packets: the rows stay in scope and validate failed."""
    _set_class(lamp_arm, "functional_demo")
    sha = build(lamp_arm, carried=("validate",))
    _write_check(lamp_arm, sha, "validate", _strength(_packet(_record(lamp_arm), "fail")), check="validate")
    _set_class(lamp_arm, "appearance_concept")
    other = _record(lamp_arm)
    read = snapshot.version_side

    def another(*args: Any, **kwargs: Any) -> Any:
        side = read(*args, **kwargs)
        return replace(side, record=other, since=Since("v1", "0" * 64))

    monkeypatch.setattr(snapshot, "version_side", another)

    assert _failed(lamp_arm) == ["validate"]


def test_a_passing_bundle_fails_no_check(lamp_arm: Path) -> None:
    _check_bundle(lamp_arm, "validate", "pass")

    assert _failed(lamp_arm) == []


def test_the_outputs_are_each_parts_sealed_outputs(lamp_arm: Path) -> None:
    """v1 lists one built output of LMP-0001 in its manifest; spec 003's reader verifies it against the manifest."""
    build(lamp_arm)
    folder = lamp_arm / ".benchhand/sealed/versions/v1"
    (folder / "build").mkdir()
    (folder / "build/LMP-0001.step").write_text("ISO-10303-21;\n", encoding="utf-8")
    published = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    published["parts"]["LMP-0001"]["outputs"] = ["LMP-0001.step"]
    seal(folder, **{key: value for key, value in published.items() if key != "files"})

    sealed = read_sealed_version(lamp_arm, _record(lamp_arm), "v1")

    assert sealed is not None
    assert sealed.version.outputs == [
        OutputFacts(
            part="LMP-0001",
            path="build/LMP-0001.step",
            sha256=sha256(folder / "build/LMP-0001.step"),
            sealed=True,
        )
    ]


def test_a_version_with_no_output_lists_none(lamp_arm: Path) -> None:
    build(lamp_arm)

    sealed = read_sealed_version(lamp_arm, _record(lamp_arm), "v1")

    assert sealed is not None
    assert (sealed.version.outputs, sealed.version.fast_checks) == ([], [])
