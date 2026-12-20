# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The invariant of freeze and issue over the typed facts of the exact sealed version (spec 001, FR-072)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

import pytest
from benchhand_contracts.models.flow.activation_schema import (
    ExpectedCheckFacts,
    Iteration,
    OutputFacts,
    ResultFacts,
    ResultOutcome,
    VersionFacts,
)
from benchhand_contracts.models.record.bundle_manifest_schema import BundleKind
from benchhand_contracts.models.record.decision_schema import CommitmentKind
from benchhand_core.flow import invariant
from benchhand_core.flow.expected import (
    BundleRow,
    ExpectedEvidence,
    MissingCase,
    SealedBundle,
    expected_checks,
    failed_checks,
    match_expected,
)
from benchhand_core.flow.invariant import invariant_refusals
from benchhand_core.record.finding import Finding

SHA = "a" * 64
MANIFEST = ".benchhand/sealed/versions/v4/manifest.json"
OBLIGATION = "motion.clearance@product"
SWEEP_OPTIONS = {"smoke": False, "changed_only": None}
PASS = BundleRow(OBLIGATION, ResultOutcome.pass_, due=True, in_scope=True, accepted_not_verified=False)
FAIL = BundleRow(OBLIGATION, ResultOutcome.fail, due=True, in_scope=True, accepted_not_verified=False)


def _version(
    evidence: ExpectedEvidence,
    outputs: Sequence[OutputFacts] = (),
    manifest: str | None = SHA,
    failed: Sequence[str] = (),
) -> VersionFacts:
    return VersionFacts(
        label="v4",
        manifest_sha256=manifest,
        fast_checks=[],
        drawings=[],
        failed=list(failed),
        outputs=list(outputs),
        expected_checks=list(evidence.expected_checks),
        results=list(evidence.results),
    )


def _derived(
    outputs: Mapping[Iteration, Sequence[str]],
    bundles: Sequence[SealedBundle],
    cases: Mapping[str, Sequence[str]] | None = None,
    applicable: Mapping[str, bool] | None = None,
) -> tuple[VersionFacts, ExpectedEvidence]:
    """The version facts the caller (STUB(bhn-bmzl)) builds from the list outputs and the version's bundles, for an
    issue when the outputs hold the release list's and for a freeze otherwise."""
    step = CommitmentKind.issue if Iteration.release in outputs else CommitmentKind.freeze
    evidence = match_expected(expected_checks(step, outputs, applicable or {}), bundles, cases or {}, SHA)
    failed = failed_checks(bundles, SHA)
    assert evidence is not None and failed is not None
    return _version(evidence, failed=failed), evidence


def _facts(check: str, **flags: bool) -> ExpectedCheckFacts:
    values = {"present": True, "bound": True, "sealed": True, "complete": True} | flags
    return ExpectedCheckFacts(check=check, iteration=Iteration.full, **values)


def _result(
    outcome: ResultOutcome,
    *,
    accepted: bool = False,
    due: bool = True,
    in_scope: bool = True,
    check: str = "validate",
) -> ResultFacts:
    return ResultFacts(
        check=check,
        bundle=".benchhand/sealed/checks/v4/validate",
        obligation=OBLIGATION,
        outcome=outcome,
        due=due,
        in_scope=in_scope,
        accepted_not_verified=accepted,
    )


def _evidence(
    checks: Sequence[ExpectedCheckFacts] = (), results: Sequence[ResultFacts] = ()
) -> ExpectedEvidence:
    return ExpectedEvidence(tuple(checks), tuple(results), ())


def _codes(findings: Sequence[Finding]) -> list[tuple[str, str | None]]:
    return [(finding.code, finding.subject) for finding in findings]


def _sweep(path: str, row: BundleRow) -> SealedBundle:
    return SealedBundle(
        f".benchhand/sealed/motion/v4/{path}",
        BundleKind.motion,
        SHA,
        True,
        True,
        (row,),
        operation="sweep",
        options=SWEEP_OPTIONS,
        case="full",
    )


def _analysis(
    case: str, row: BundleRow = PASS, *, sealed: bool = True, check: str | None = "fea.all_cases"
) -> SealedBundle:
    return SealedBundle(
        f".benchhand/sealed/checks/v4/fea-{case}-{row.outcome.value}",
        BundleKind.checks,
        SHA,
        sealed,
        True,
        (row,),
        producer="cad-analysis",
        case=case,
        check=check,
    )


def _checks(*checks: str) -> tuple[SealedBundle, ...]:
    return tuple(
        SealedBundle(
            f".benchhand/sealed/checks/v4/{check}",
            BundleKind.checks,
            SHA,
            True,
            True,
            (PASS,),
            kind=check,
            check=check,
        )
        for check in checks
    )


def test_a_version_with_every_expected_check_passing_holds() -> None:
    outputs = {
        Iteration.full: ("validate", "sweep.full"),
        Iteration.design_freeze: ("validate", "recheck.stamp"),
    }
    bundles = (*_checks("validate", "recheck.stamp"), _sweep("sweep-1", PASS))
    version, evidence = _derived(outputs, bundles)
    version.outputs = [OutputFacts(part="LMP-0001", path="parts/LMP-0001.step", sha256=SHA, sealed=True)]
    assert invariant_refusals(version, evidence.missing_cases) == ()


def test_an_issue_holds_before_packaging_creates_its_seal() -> None:
    # FR-057: the recheck before packaging runs with no release.seal bundle, which packaging is about to create.
    outputs = {
        Iteration.full: ("validate",),
        Iteration.design_freeze: ("validate",),
        Iteration.release: ("validate", "build_guide", "release.seal"),
    }
    version, evidence = _derived(outputs, _checks("validate", "build_guide"))
    assert invariant_refusals(version, evidence.missing_cases) == ()


def test_a_rerun_never_makes_a_failed_version_eligible() -> None:
    # FR-017 and FR-072: the failed full sweep stays beside its passing rerun, so the version stays failed.
    outputs = {Iteration.full: ("sweep.full",), Iteration.design_freeze: ()}
    version, evidence = _derived(outputs, (_sweep("sweep-1", FAIL), _sweep("sweep-2", PASS)))
    refusals = invariant_refusals(version, evidence.missing_cases)
    # The fail is the check's one fault: its row isn't refused a second time.
    assert _codes(refusals) == [(invariant.CHECK_FAILED, "sweep.full")]
    assert refusals[0].path == MANIFEST


def test_a_failed_case_no_longer_stale_still_refuses() -> None:
    # FR-017, amended H-4: the rerun passed, so the case isn't stale and the design freeze list selects no FEA check.
    outputs = {Iteration.full: ("validate",), Iteration.design_freeze: ()}
    bundles = (
        *_checks("validate"),
        _analysis("hinge_torque", FAIL, check="fea.stale_cases"),
        _analysis("hinge_torque", check="fea.stale_cases"),
    )
    version, evidence = _derived(outputs, bundles)
    # The failed bundle counts for the one check that produced it, so one fault gives one finding.
    assert _codes(invariant_refusals(version, evidence.missing_cases)) == [
        (invariant.CHECK_FAILED, "fea.stale_cases"),
    ]


def test_a_failure_expected_when_it_ran_still_refuses_after_a_profile_change() -> None:
    # Profile A selected static.changed_only at full and its run failed. Profile B selects only validate now.
    outputs = {Iteration.full: ("validate",), Iteration.design_freeze: ()}
    for expected_when_run, refusals in (
        (True, [(invariant.CHECK_FAILED, "static.changed_only")]),
        (False, []),
    ):
        run = SealedBundle(
            ".benchhand/sealed/checks/v4/static",
            BundleKind.checks,
            SHA,
            True,
            True,
            (FAIL,),
            kind="static.changed_only",
            expected_when_run=expected_when_run,
        )
        version, evidence = _derived(outputs, (*_checks("validate"), run))
        assert _codes(invariant_refusals(version, evidence.missing_cases)) == refusals


def test_an_absent_analysis_case_is_named_missing() -> None:
    outputs = {Iteration.full: ("fea.all_cases",), Iteration.design_freeze: ()}
    cases = {"fea.all_cases": ("bracket_load", "hinge_torque")}
    version, evidence = _derived(outputs, (_analysis("bracket_load"),), cases)
    refusals = invariant_refusals(version, evidence.missing_cases)
    assert _codes(refusals) == [(invariant.CASE_MISSING, "hinge_torque")]
    assert "hinge" not in refusals[0].message and "bracket" not in refusals[0].message


def test_a_missing_case_and_a_bad_seal_on_another_case_are_both_refused() -> None:
    outputs = {Iteration.full: ("fea.all_cases",), Iteration.design_freeze: ()}
    cases = {"fea.all_cases": ("bracket_load", "hinge_torque")}
    version, evidence = _derived(outputs, (_analysis("bracket_load", sealed=False),), cases)
    assert _codes(invariant_refusals(version, evidence.missing_cases)) == [
        (invariant.CHECK_SEAL_UNVERIFIED, "fea.all_cases"),
        (invariant.CASE_MISSING, "hinge_torque"),
    ]


def test_a_case_two_checks_miss_is_one_finding() -> None:
    outputs = {Iteration.full: ("fea.all_cases",), Iteration.design_freeze: ("fea.stale_cases",)}
    cases = {"fea.all_cases": ("hinge_torque",), "fea.stale_cases": ("hinge_torque",)}
    version, evidence = _derived(outputs, (), cases)
    assert len(evidence.missing_cases) == 2
    assert _codes(invariant_refusals(version, evidence.missing_cases)) == [
        (invariant.CASE_MISSING, "hinge_torque")
    ]


def test_a_freeze_refuses_a_case_only_the_sibling_analysis_check_ran() -> None:
    # record/bundle-manifest 1.2.0: the passing bundle's run ran as fea.stale_cases, so it is no fea.all_cases
    # evidence for the case, and the freeze is refused with the case missing.
    stale = SealedBundle(
        ".benchhand/sealed/checks/v4/fea-hinge_torque",
        BundleKind.checks,
        SHA,
        seal_verified=True,
        complete=True,
        rows=(PASS,),
        producer="cad-analysis",
        case="hinge_torque",
        check="fea.stale_cases",
        expected_when_run=True,
    )
    outputs = {Iteration.full: ("fea.all_cases",), Iteration.design_freeze: ()}
    version, evidence = _derived(outputs, (stale,), {"fea.all_cases": ("hinge_torque",)})
    assert [facts.present for facts in evidence.expected_checks] == [False]
    assert _codes(invariant_refusals(version, evidence.missing_cases)) == [
        (invariant.CASE_MISSING, "hinge_torque")
    ]


def test_an_absent_check_with_no_applicable_obligation_isnt_missing() -> None:
    # FR-072: form_check.due is selected at full unconditionally, but none of its obligations applies here.
    outputs = {Iteration.full: ("validate", "form_check.due"), Iteration.design_freeze: ()}
    version, evidence = _derived(outputs, _checks("validate"), applicable={"form_check.due": False})
    assert invariant_refusals(version, evidence.missing_cases) == ()
    version, evidence = _derived(outputs, _checks("validate"))
    assert _codes(invariant_refusals(version, evidence.missing_cases)) == [
        (invariant.CHECK_MISSING, "form_check.due")
    ]


@pytest.mark.parametrize("missing", [None, ()])
def test_facts_not_derived_refuse(missing: tuple[MissingCase, ...] | None) -> None:
    version = None if missing is not None else _version(_evidence())
    assert _codes(invariant_refusals(version, missing)) == [(invariant.FACTS_ABSENT, None)]


def test_an_unsealed_version_is_refused_once() -> None:
    version = _version(_evidence([_facts("validate", bound=False)]), manifest=None)
    assert _codes(invariant_refusals(version, ())) == [(invariant.VERSION_UNSEALED, None)]


def test_each_bundle_fault_of_a_check_is_named_once() -> None:
    checks = [
        _facts("validate", present=False, bound=False, sealed=False, complete=False),
        _facts("validate", present=False, bound=False, sealed=False, complete=False).model_copy(
            update={"iteration": Iteration.design_freeze}
        ),
        _facts("bom.reconcile", bound=False),
        _facts("fits.stackup", sealed=False),
        _facts("recheck.stamp", complete=False),
    ]
    assert _codes(invariant_refusals(_version(_evidence(checks)), ())) == [
        (invariant.CHECK_MISSING, "validate"),
        (invariant.CHECK_UNBOUND, "bom.reconcile"),
        (invariant.CHECK_SEAL_UNVERIFIED, "fits.stackup"),
        (invariant.CHECK_INCOMPLETE, "recheck.stamp"),
    ]


@pytest.mark.parametrize(
    ("result", "refused"),
    [
        (_result(ResultOutcome.pass_), False),
        (_result(ResultOutcome.unknown, accepted=True), False),
        (_result(ResultOutcome.unknown), True),
        (_result(ResultOutcome.missing), True),
        (_result(ResultOutcome.missing, accepted=True), True),
        (_result(ResultOutcome.fail, accepted=True), True),
        (_result(ResultOutcome.unknown, due=False), False),
        (_result(ResultOutcome.fail, in_scope=False), False),
    ],
    ids=[
        "pass",
        "accepted-unknown",
        "unknown",
        "missing",
        "accepted-missing",
        "unlisted-fail",
        "not-due",
        "out-of-scope",
    ],
)
def test_an_applicable_result_must_pass_or_be_an_accepted_unknown(result: ResultFacts, refused: bool) -> None:
    refusals = invariant_refusals(_version(_evidence([_facts("validate")], [result])), ())
    assert _codes(refusals) == ([(invariant.RESULT_NOT_PASSED, OBLIGATION)] if refused else [])
    assert all(finding.path == result.bundle for finding in refusals)


def test_a_row_two_checks_share_is_one_finding() -> None:
    # fea.all_cases and fea.stale_cases match the same bundles, so an unknown row is in both checks' results.
    results = [_result(ResultOutcome.unknown, check=check) for check in ("fea.all_cases", "fea.stale_cases")]
    refusals = invariant_refusals(_version(_evidence([], results)), ())
    assert _codes(refusals) == [(invariant.RESULT_NOT_PASSED, OBLIGATION)]


def test_an_unsealed_output_is_refused() -> None:
    outputs = [
        OutputFacts(part="LMP-0001", path="parts/LMP-0001.step", sha256=SHA, sealed=True),
        OutputFacts(path="drawings/assembly.pdf", sha256=SHA, sealed=False),
    ]
    refusals = invariant_refusals(_version(_evidence(), outputs), ())
    assert _codes(refusals) == [(invariant.OUTPUT_UNSEALED, "drawings/assembly.pdf")]
