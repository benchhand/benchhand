# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The expected checks of a freeze or an issue, the bundles that show each, and whether a version failed (spec
001, FR-017 and FR-072)."""

from __future__ import annotations

from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_contracts.models.flow.activation_schema import Iteration, ResultOutcome
from benchhand_contracts.models.flow.flow_schema import CheckEvidence, CheckEvidenceTop
from benchhand_contracts.models.record.bundle_manifest_schema import (
    BundleKind,
    BundleManifest,
)
from benchhand_contracts.models.record.decision_schema import CommitmentKind
from benchhand_core.flow import loader
from benchhand_core.flow.expected import (
    ISSUE_ACT,
    BundleRow,
    ExpectedCheck,
    MissingCase,
    SealedBundle,
    expected_checks,
    failed_checks,
    match_expected,
    pinned_evidence,
)
from benchhand_core.flow.loader import load_flow

from .conftest import PROTOTYPE_FLOW, SyntaxOnlyCel, flow_source, verified_bundles

SHA = "a" * 64
OTHER_SHA = "b" * 64
OBLIGATION = "motion.clearance@product"
SWEEP_OPTIONS = {"smoke": False, "changed_only": None}

# The prototype list's outputs for one version at analysis with an independent movable joint
# (checks-by-iteration.celpolicy at 412b5d9), with sweep and FEA evidence stale for the design freeze.
FULL = (
    "validate",
    "static.all_pairs",
    "form_check.due",
    "motion.default_render",
    "bom.reconcile",
    "fits.stackup",
    "sweep.full",
    "fea.all_cases",
    "evidence.check",
    "recheck.stamp",
)
DESIGN_FREEZE = ("validate", "bom.reconcile", "fits.stackup", "evidence.check", "recheck.stamp", "sweep.full")
RELEASE = ("validate", "bom.reconcile", "build_guide", "release.seal")
OUTPUTS = {Iteration.full: FULL, Iteration.design_freeze: DESIGN_FREEZE, Iteration.release: RELEASE}


def _row(
    outcome: ResultOutcome = ResultOutcome.pass_, *, due: bool = True, in_scope: bool = True
) -> BundleRow:
    return BundleRow(OBLIGATION, outcome, due, in_scope, accepted_not_verified=False)


def _bundle(path: str, top: BundleKind, *rows: BundleRow, sha: str = SHA, **identity: Any) -> SealedBundle:
    return SealedBundle(
        f".benchhand/sealed/{path}",
        top,
        sha,
        seal_verified=True,
        complete=True,
        rows=rows or (_row(),),
        **identity,
    )


def _sweep(path: str, *rows: BundleRow, sha: str = SHA, **options: Any) -> SealedBundle:
    return _bundle(
        path,
        BundleKind.motion,
        *rows,
        sha=sha,
        operation="sweep",
        options=SWEEP_OPTIONS | options,
        case="full",
    )


def _analysis(case: str, *rows: BundleRow, sha: str = SHA, check: str | None = None) -> SealedBundle:
    return _bundle(
        f"checks/v4/fea-{case}-{len(rows)}",
        BundleKind.checks,
        *rows,
        sha=sha,
        producer="cad-analysis",
        case=case,
        check=check,
    )


def _expect(*checks: str) -> tuple[ExpectedCheck, ...]:
    return tuple(ExpectedCheck(Iteration.full, check) for check in checks)


def test_the_pinned_bundle_identities_are_the_prototype_hybrid_profiles() -> None:
    # The pin is the hybrid example's check_evidence, and the shipped hybrid profile agrees with it.
    for source in (
        PROTOTYPE_FLOW / "hybrid-flow.yaml",
        Path(str(files("benchhand_core.flow") / "data" / "hybrid.yaml")),
    ):
        entries = yaml.safe_load(source.read_text(encoding="utf-8"))["check_evidence"]
        assert len(entries) == 6
        for check, entry in entries.items():
            assert pinned_evidence(check) == CheckEvidence.model_validate(entry), check
    assert pinned_evidence("validate") == CheckEvidence(top=CheckEvidenceTop.checks, kind="validate")


def test_the_pin_is_a_copy() -> None:
    pinned_evidence("sweep.full").options["smoke"] = True  # type: ignore[index]
    assert pinned_evidence("sweep.full").options == SWEEP_OPTIONS


def test_a_freeze_expects_the_full_and_design_freeze_checks() -> None:
    expected = expected_checks(CommitmentKind.freeze, OUTPUTS, {})
    assert expected == (
        *(ExpectedCheck(Iteration.full, check) for check in FULL),
        *(ExpectedCheck(Iteration.design_freeze, check) for check in DESIGN_FREEZE),
    )


def test_an_issue_keeps_the_freezes_checks() -> None:
    expected = expected_checks(CommitmentKind.issue, OUTPUTS, {})
    assert expected is not None
    release = [item.check for item in expected if item.iteration is Iteration.release]
    # Each check once, the freeze's first, so validate, bom.reconcile and the rest aren't repeated.
    assert release == [*DESIGN_FREEZE, "build_guide"]
    assert [item.check for item in expected if item.iteration is Iteration.design_freeze] == list(
        DESIGN_FREEZE
    )


def test_an_issue_doesnt_require_the_seal_it_is_about_to_create() -> None:
    # FR-057: packaging creates the release.seal bundle after the recheck, so the recheck can't need it. The release
    # list's other checks stay expected.
    expected = expected_checks(CommitmentKind.issue, OUTPUTS, {})
    assert expected is not None
    checks = {item.check for item in expected}
    assert ISSUE_ACT not in checks and "build_guide" in checks


def test_a_check_with_no_applicable_obligation_isnt_expected() -> None:
    # FR-072: the due and service-class predicates apply to the expected checks too.
    expected = expected_checks(CommitmentKind.freeze, OUTPUTS, {"form_check.due": False, "validate": True})
    assert expected is not None
    checks = [item.check for item in expected]
    assert "form_check.due" not in checks and "validate" in checks


def test_a_check_whose_applicability_isnt_known_stays_expected() -> None:
    expected = expected_checks(CommitmentKind.freeze, OUTPUTS, {"validate": False})
    assert expected is not None
    assert "form_check.due" in {item.check for item in expected}


@pytest.mark.parametrize("step", [CommitmentKind.freeze, CommitmentKind.issue])
@pytest.mark.parametrize("iteration", [Iteration.full, Iteration.design_freeze])
def test_a_list_not_evaluated_or_unknown_fails_closed(step: CommitmentKind, iteration: Iteration) -> None:
    outputs: dict[Iteration, tuple[str, ...] | None] = dict(OUTPUTS)
    outputs[iteration] = None
    assert expected_checks(step, outputs, {}) is None
    del outputs[iteration]
    assert expected_checks(step, outputs, {}) is None


def test_an_issue_without_the_release_list_fails_closed_and_a_freeze_doesnt_need_it() -> None:
    outputs = {Iteration.full: FULL, Iteration.design_freeze: DESIGN_FREEZE}
    assert expected_checks(CommitmentKind.issue, outputs, {}) is None
    assert expected_checks(CommitmentKind.freeze, outputs, {}) is not None


def test_an_empty_set_the_lists_gave_is_accepted() -> None:
    outputs = {Iteration.full: (), Iteration.design_freeze: (), Iteration.release: ()}
    assert expected_checks(CommitmentKind.issue, outputs, {}) == ()
    evidence = match_expected((), (), {}, SHA)
    assert evidence is not None and evidence.expected_checks == () and evidence.results == ()


def test_only_a_freeze_or_an_issue_expects_checks() -> None:
    with pytest.raises(ValueError, match="freeze or an issue"):
        expected_checks(CommitmentKind.brief, {}, {})


def test_a_retained_full_sweep_failure_counts_whatever_the_profile_maps(hybrid_folder: Path) -> None:
    # The replay review's case: a profile maps the full sweep as motion.default_render. Loading refuses it, and
    # the engine's match reads only the pinned identity, so the failed sweep stays counted beside its passing rerun.
    text = (hybrid_folder / "flow.yaml").read_text(encoding="utf-8")
    sweep = "  sweep.full:\n    top: motion\n    operation: sweep\n"
    sweep += "    options: {smoke: false, changed_only: null}\n    case_excludes: smoke\n"
    remapped = text.replace(sweep, "  sweep.full: {top: motion, operation: motion_render}\n")
    assert remapped != text
    (hybrid_folder / "flow.yaml").write_text(remapped, encoding="utf-8")
    load = load_flow(
        flow_source(hybrid_folder), cel=SyntaxOnlyCel(), rule_lists=verified_bundles(hybrid_folder)
    )
    assert [issue.code for issue in load.issues] == [loader.FULL_SWEEP_REMAPPED]

    failed = _sweep("motion/v4/sweep-1", _row(ResultOutcome.fail))
    rerun = _sweep("motion/v4/sweep-2")
    render = _bundle("motion/v4/render-1", BundleKind.motion, operation="motion_render")
    bundles = (failed, rerun, render)
    assert failed_checks(bundles, SHA) == ("sweep.full",)
    evidence = match_expected(_expect("sweep.full", "motion.default_render"), bundles, {}, SHA)
    assert evidence is not None
    by_check = {(result.check, result.bundle) for result in evidence.results}
    assert by_check == {
        ("sweep.full", failed.path),
        ("sweep.full", rerun.path),
        ("motion.default_render", render.path),
    }


def test_a_check_expected_when_it_ran_stays_failed_after_a_profile_change() -> None:
    # FR-017, amended H-4: profile A selected static.changed_only at full, and its run failed. Profile B omits it,
    # so the current selection has no result of it, and the failure still counts.
    run = _bundle(
        "checks/v4/static-1",
        BundleKind.checks,
        _row(ResultOutcome.fail),
        kind="static.changed_only",
        expected_when_run=True,
    )
    evidence = match_expected(_expect("validate"), (run,), {}, SHA)
    assert evidence is not None and evidence.results == ()
    assert failed_checks((run,), SHA) == ("static.changed_only",)


def test_a_diagnostic_run_blocks_nothing() -> None:
    # FR-072: sourcing.selection ran at commit on a detail-stage version, where no freeze or issue expects it, so its
    # bundle records that it wasn't expected.
    run = _bundle(
        "checks/v4/sourcing-1",
        BundleKind.checks,
        _row(ResultOutcome.fail),
        kind="sourcing.selection",
        expected_when_run=False,
    )
    assert failed_checks((run,), SHA) == ()


def test_a_run_whose_expectation_isnt_recorded_fails_closed() -> None:
    # A bundle whose manifest predates expected_when_run counts as expected.
    run = _bundle(
        "checks/v4/sourcing-1", BundleKind.checks, _row(ResultOutcome.fail), kind="sourcing.selection"
    )
    assert run.expected_when_run is None
    assert failed_checks((run,), SHA) == ("sourcing.selection",)


def test_a_diagnostic_rerun_doesnt_clear_an_expected_failure() -> None:
    # FR-017, amended H-4: the expected run failed, and a later diagnostic run of the same check failed too. Each
    # bundle counts by its own record, so the diagnostic blocks nothing and the expected failure stands.
    expected = _bundle(
        "checks/v4/static-1",
        BundleKind.checks,
        _row(ResultOutcome.fail),
        kind="static.changed_only",
        expected_when_run=True,
    )
    diagnostic = _bundle(
        "checks/v4/static-2",
        BundleKind.checks,
        _row(ResultOutcome.fail),
        kind="static.changed_only",
        expected_when_run=False,
    )
    assert failed_checks((diagnostic,), SHA) == ()
    assert failed_checks((expected, diagnostic), SHA) == ("static.changed_only",)


def test_a_failed_case_no_longer_selected_still_counts() -> None:
    # FR-017, amended H-4: a passing rerun makes the case no longer stale, and the list selects no stale case now.
    # The failure is derived from the version's own results, not from what is expected now.
    bundles = (
        _analysis("hinge_torque", _row(ResultOutcome.fail), check="fea.stale_cases"),
        _analysis("hinge_torque", check="fea.stale_cases"),
    )
    evidence = match_expected(_expect("fea.stale_cases"), bundles, {"fea.stale_cases": ()}, SHA)
    assert evidence is not None and evidence.results == ()
    assert failed_checks(bundles, SHA) == ("fea.stale_cases",)


def test_a_failed_analysis_bundle_counts_for_the_check_that_produced_it() -> None:
    # Both analysis checks have one pinned identity, so the bundle's run names its check, and one fault gives one
    # check failed.
    run = _analysis("hinge_torque", _row(ResultOutcome.fail), check="fea.all_cases")
    assert failed_checks((run,), SHA) == ("fea.all_cases",)


def test_a_failed_bundle_whose_check_cant_be_told_fails_closed() -> None:
    # It matches both analysis checks and names neither, or names a check its identity doesn't match.
    for check in (None, "sweep.full"):
        assert failed_checks((_analysis("hinge_torque", _row(ResultOutcome.fail), check=check),), SHA) is None


def _manifest(**recorded: Any) -> BundleManifest:
    return BundleManifest.model_validate(
        {"files": {"result.json": SHA}, "version_manifest_sha256": SHA, **recorded}
    )


@pytest.mark.parametrize("check", ["fea.all_cases", "fea.stale_cases"])
def test_the_check_a_manifest_records_attributes_an_analysis_failure_exactly(check: str) -> None:
    # record/bundle-manifest 1.2.0: the run's check id decides between the two analysis checks, whose pinned
    # identities the bundle both matches. The bundle is bound to the version its manifest names.
    run = _analysis("hinge_torque", _row(ResultOutcome.fail), sha=OTHER_SHA)
    read = run.with_manifest(_manifest(check=check, expected_when_run=True))
    assert (read.check, read.expected_when_run, read.version_manifest_sha256) == (check, True, SHA)
    assert failed_checks((read,), SHA) == (check,)


def test_a_manifest_without_the_check_fails_an_analysis_failure_closed() -> None:
    # The run names a check, but the manifest is the record of the run, and it names none.
    run = _analysis("hinge_torque", _row(ResultOutcome.fail), check="fea.all_cases")
    read = run.with_manifest(_manifest(expected_when_run=True))
    assert read.check is None
    assert failed_checks((read,), SHA) is None


def test_a_manifest_without_the_check_still_attributes_a_bundle_that_matches_one_check() -> None:
    sweep = _sweep("motion/v4/sweep-1", _row(ResultOutcome.fail)).with_manifest(_manifest())
    assert failed_checks((sweep,), SHA) == ("sweep.full",)


@pytest.mark.parametrize(
    ("ran", "expected"), [("fea.stale_cases", "fea.all_cases"), ("fea.all_cases", "fea.stale_cases")]
)
def test_a_bundle_counts_only_for_the_check_its_manifest_records(ran: str, expected: str) -> None:
    # Only the sibling check ran: its passing bundle matches both analysis identities, but its manifest names the
    # check it ran as, so the expected check has no bundle for the case and isn't present. Its other facts judge only
    # the bundles found, so the invariant reports the case once, as missing (test_invariant).
    run = _analysis("hinge_torque").with_manifest(_manifest(check=ran, expected_when_run=True))
    cases = {expected: ("hinge_torque",), ran: ("hinge_torque",)}
    evidence = match_expected(_expect(expected), (run,), cases, SHA)
    assert evidence is not None
    assert evidence.missing_cases == (MissingCase(expected, "hinge_torque"),)
    assert [facts.present for facts in evidence.expected_checks] == [False]
    assert evidence.results == ()
    own = match_expected(_expect(ran), (run,), cases, SHA)
    assert own is not None and [facts.present for facts in own.expected_checks] == [True]
    assert [result.bundle for result in own.results] == [run.path]


def test_a_bundle_whose_recorded_check_its_identity_doesnt_match_counts_for_no_check() -> None:
    # The manifest names a check the bundle isn't evidence of, so the bundle stands in for neither analysis check.
    run = _analysis("hinge_torque").with_manifest(_manifest(check="sweep.full"))
    cases = {"fea.all_cases": ("hinge_torque",)}
    evidence = match_expected(_expect("fea.all_cases", "sweep.full"), (run,), cases, SHA)
    assert evidence is not None
    assert [facts.present for facts in evidence.expected_checks] == [False, False]


def test_a_failed_bundle_recording_a_check_its_identity_lacks_fails_closed() -> None:
    # Its identity matches only the full sweep, but its run ran as another check, so its failure can't be told.
    sweep = _sweep("motion/v4/sweep-1", _row(ResultOutcome.fail)).with_manifest(
        _manifest(check="drawings.all")
    )
    assert failed_checks((sweep,), SHA) is None


@pytest.mark.parametrize("recorded", ["sweep.full", "no_such.check"])
def test_a_failed_bundle_recording_a_check_no_identity_of_it_matches_fails_closed(recorded: str) -> None:
    # A smoke sweep's identity matches no pinned check. Its run records a check, so its failure is never dropped:
    # a later passing full sweep can't leave the version with no failure on record.
    smoke = _sweep("motion/v4/smoke", _row(ResultOutcome.fail), smoke=True).with_manifest(
        _manifest(check=recorded, expected_when_run=True)
    )
    full = _sweep("motion/v4/sweep-2").with_manifest(_manifest(check="sweep.full", expected_when_run=True))
    assert failed_checks((smoke,), SHA) is None
    assert failed_checks((smoke, full), SHA) is None


def test_a_passing_bundle_recording_a_check_its_identity_lacks_is_no_evidence_of_it() -> None:
    smoke = _sweep("motion/v4/smoke", smoke=True).with_manifest(_manifest(check="sweep.full"))
    evidence = match_expected(_expect("sweep.full"), (smoke,), {}, SHA)
    assert evidence is not None
    assert [facts.present for facts in evidence.expected_checks] == [False]
    assert evidence.results == ()


def test_a_failed_bundle_bound_to_another_manifest_is_another_versions() -> None:
    bundles = (
        _sweep("motion/v3/sweep-1", _row(ResultOutcome.fail), sha=OTHER_SHA),
        _analysis("hinge_torque", _row(ResultOutcome.fail), sha=OTHER_SHA, check="fea.stale_cases"),
    )
    assert failed_checks(bundles, SHA) == ()
    assert failed_checks(bundles, OTHER_SHA) == ("fea.stale_cases", "sweep.full")


def test_a_failed_bundle_that_is_no_checks_evidence_counts_for_none() -> None:
    smoke = _sweep("motion/v4/smoke", _row(ResultOutcome.fail), smoke=True)
    assert failed_checks((smoke,), SHA) == ()


def test_an_unsealed_version_has_nothing_failed() -> None:
    assert failed_checks((_sweep("motion/v4/sweep-1", _row(ResultOutcome.fail)),), None) == ()


def test_no_smoke_or_changed_only_sweep_stands_in_for_the_full_sweep() -> None:
    smoke = _sweep("motion/v4/smoke", _row(ResultOutcome.fail), smoke=True)
    changed = _sweep("motion/v4/changed", changed_only=["LMP-0001"])
    smoke_case = _bundle(
        "motion/v4/coarse", BundleKind.motion, operation="sweep", options=SWEEP_OPTIONS, case="smoke_coarse"
    )
    evidence = match_expected(_expect("sweep.full"), (smoke, changed, smoke_case), {}, SHA)
    assert evidence is not None
    assert [facts.present for facts in evidence.expected_checks] == [False]
    assert evidence.results == ()


def test_a_check_without_a_pinned_entry_is_its_own_check_bundle() -> None:
    own = _bundle("checks/v4/validate", BundleKind.checks, kind="validate", check="validate")
    other = _bundle("checks/v4/process", BundleKind.checks, _row(ResultOutcome.fail), kind="process")
    evidence = match_expected(_expect("validate"), (own, other), {}, SHA)
    assert evidence is not None
    assert [result.bundle for result in evidence.results] == [own.path]


@pytest.mark.parametrize(("check", "folder"), [("validate", "validate"), ("form_check.due", "process")])
def test_a_bundle_only_its_folder_names_is_no_evidence_of_the_check(check: str, folder: str) -> None:
    """The pin of validate, and of form_check.due, names only where a bundle lies: a bundle there whose manifest
    records no check is no evidence of it, so the check isn't present and has no result (FR-072)."""
    bundle = _bundle(f"checks/v4/{folder}", BundleKind.checks, kind=folder, producer="TST producer 1.0")
    evidence = match_expected(_expect(check), (bundle,), {}, SHA)
    assert evidence is not None
    assert ([facts.present for facts in evidence.expected_checks], evidence.results) == ([False], ())


def test_each_applicable_analysis_case_is_matched_by_its_identity() -> None:
    # One analysis bundle can't stand in for every case: the absent case is named missing.
    present = _analysis("bracket_load")
    elsewhere = _analysis("retired_case")
    cases = {"fea.all_cases": ("bracket_load", "hinge_torque")}
    evidence = match_expected(_expect("fea.all_cases"), (present, elsewhere), cases, SHA)
    assert evidence is not None
    assert evidence.missing_cases == (MissingCase("fea.all_cases", "hinge_torque"),)
    assert [facts.present for facts in evidence.expected_checks] == [False]
    assert [result.bundle for result in evidence.results] == [present.path]

    both = _bundle("checks/v4/fea-hinge", BundleKind.checks, producer="cad-analysis-2", case="hinge_torque")
    evidence = match_expected(_expect("fea.all_cases"), (present, both), cases, SHA)
    assert evidence is not None and evidence.missing_cases == ()
    assert [facts.present for facts in evidence.expected_checks] == [True]


def test_a_missing_case_hides_no_fault_of_another_cases_bundle() -> None:
    unsealed = SealedBundle(
        ".benchhand/sealed/checks/v4/fea-bracket",
        BundleKind.checks,
        SHA,
        False,
        True,
        (_row(),),
        producer="cad-analysis",
        case="bracket_load",
    )
    cases = {"fea.all_cases": ("bracket_load", "hinge_torque")}
    evidence = match_expected(_expect("fea.all_cases"), (unsealed,), cases, SHA)
    assert evidence is not None
    facts = evidence.expected_checks[0]
    assert (facts.present, facts.bound, facts.sealed, facts.complete) == (False, True, False, True)
    assert evidence.missing_cases == (MissingCase("fea.all_cases", "hinge_torque"),)


def test_an_analysis_check_whose_cases_werent_enumerated_fails_closed() -> None:
    assert match_expected(_expect("fea.stale_cases"), (), {"fea.all_cases": ()}, SHA) is None
    assert match_expected(_expect("fea.stale_cases"), (), {"fea.stale_cases": None}, SHA) is None
    evidence = match_expected(_expect("fea.stale_cases"), (), {"fea.stale_cases": ()}, SHA)
    assert evidence is not None and evidence.missing_cases == ()


def test_expected_checks_not_derived_give_no_facts() -> None:
    assert (
        match_expected(
            None,
            (_bundle("checks/v4/validate", BundleKind.checks, kind="validate", check="validate"),),
            {},
            SHA,
        )
        is None
    )


def test_a_check_id_the_contract_doesnt_allow_gives_no_facts() -> None:
    assert match_expected(_expect("Not A Check"), (), {}, SHA) is None


def test_every_bundle_of_a_check_must_be_bound_sealed_and_complete() -> None:
    good = _bundle("checks/v4/validate-1", BundleKind.checks, kind="validate", check="validate")
    path = ".benchhand/sealed/checks/v4/validate-2"
    flaws = {
        "bound": SealedBundle(
            path, BundleKind.checks, OTHER_SHA, True, True, kind="validate", check="validate"
        ),
        "sealed": SealedBundle(path, BundleKind.checks, SHA, False, True, kind="validate", check="validate"),
        "complete": SealedBundle(
            path, BundleKind.checks, SHA, True, False, kind="validate", check="validate"
        ),
    }
    for flag, flawed in flaws.items():
        evidence = match_expected(_expect("validate"), (good, flawed), {}, SHA)
        assert evidence is not None
        facts = evidence.expected_checks[0].model_dump()
        assert {name for name in ("present", "bound", "sealed", "complete") if not facts[name]} == {flag}


def test_no_bundle_is_bound_to_an_unsealed_version() -> None:
    evidence = match_expected(
        _expect("validate"),
        (_bundle("checks/v4/v", BundleKind.checks, kind="validate", check="validate"),),
        {},
        None,
    )
    assert evidence is not None
    assert (evidence.expected_checks[0].present, evidence.expected_checks[0].bound) == (True, False)


@pytest.mark.parametrize(("due", "in_scope"), [(False, True), (True, False)])
def test_a_fail_outside_either_scope_isnt_failed(due: bool, in_scope: bool) -> None:
    bundle = _bundle(
        "checks/v4/validate",
        BundleKind.checks,
        _row(ResultOutcome.fail, due=due, in_scope=in_scope),
        kind="validate",
        check="validate",
    )
    assert failed_checks((bundle,), SHA) == ()
    evidence = match_expected(_expect("validate"), (bundle,), {}, SHA)
    assert evidence is not None
    assert [result.outcome for result in evidence.results] == [ResultOutcome.fail]


def test_a_check_expected_at_two_iterations_has_its_results_once() -> None:
    bundle = _bundle("checks/v4/validate", BundleKind.checks, kind="validate", check="validate")
    expected = (ExpectedCheck(Iteration.full, "validate"), ExpectedCheck(Iteration.design_freeze, "validate"))
    evidence = match_expected(expected, (bundle,), {}, SHA)
    assert evidence is not None
    assert [facts.iteration for facts in evidence.expected_checks] == [
        Iteration.full,
        Iteration.design_freeze,
    ]
    assert len(evidence.results) == 1


def test_a_bundles_options_are_copied_in() -> None:
    options: dict[str, object] = dict(SWEEP_OPTIONS)
    bundle = SealedBundle(
        ".benchhand/sealed/motion/v4/s",
        BundleKind.motion,
        SHA,
        True,
        True,
        operation="sweep",
        options=options,
    )
    options["smoke"] = True
    evidence = match_expected(_expect("sweep.full"), (bundle,), {}, SHA)
    assert evidence is not None and evidence.expected_checks[0].present
