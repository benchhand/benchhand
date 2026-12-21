# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""benchhand's four shipped rule lists, through their shipped bundles (spec 002, FR-021, FR-032, FR-033, FR-034;
SC-004, SC-007). Every case loads the list from ``flow/data/`` by its bundle, as the host does for benchhand's own
lists, and evaluates it on the typed environment of its scope: no list is read as source, and no variable is ``dyn``.

The cases are the prototype's. ``reference/skills/cad-record/tests/test_fail_fast.py:93`` and ``:103`` and
``reference/skills/cad-design/tests/test_process_checks.py:862`` are ported as named below; the cases of
``tests/test_flow_contract.py`` that ran the fixture's lists on the untyped stand-in moved here (FR-034).
``test_flow_profile_gate.py:348`` is compared with the rigor list at ``test_the_rigor_list_covers_regulated_...``."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_contracts.models.cel.bundle_schema import RuleListKind
from benchhand_contracts.models.cel.scope_schema import ScopeSlot
from benchhand_core.cel import CelHost
from benchhand_core.cel.bundle import LoadedBundle, Origin, RuleListSource
from benchhand_core.cel.rule_lists import RuleListResult, evaluate_rule_list, load_rule_lists

REPO_ROOT = Path(__file__).resolve().parents[4]
DATA = REPO_ROOT / "packages" / "benchhand-core" / "src" / "benchhand_core" / "flow" / "data"
STEMS = {
    RuleListKind.checks_by_iteration: "checks-by-iteration",
    RuleListKind.dispatch: "dispatch",
    RuleListKind.fidelity: "fidelity",
    RuleListKind.rigor: "rigor",
}
SCOPES = {ScopeSlot(kind.value): f"rule_list.{kind.value}" for kind in STEMS}
# The obligation families the prototype's process-check producer owns (dispatch.py OWNED_PREFIXES and
# OWNED_FAMILIES), minus physically_validated ones. The dispatch list sees only these.
OWNED_DISPATCH_PREFIXES = ("process.", "purchase.", "route.")
OWNED_DISPATCH_FAMILIES = frozenset({"optical.route"})


def _source(kind: RuleListKind) -> RuleListSource:
    return RuleListSource(Origin.benchhand, kind, f"{STEMS[kind]}.celpolicy", DATA)


@pytest.fixture(scope="module")
def host() -> CelHost:
    return CelHost(SCOPES)


@pytest.fixture(scope="module")
def lists(host: CelHost) -> dict[RuleListKind, LoadedBundle]:
    """The four lists, loaded from the bundles beside them. No compiler is given: a bundle that isn't valid
    refuses the load, and nothing compiles a benchhand list at load."""
    report = load_rule_lists(host, [_source(kind) for kind in STEMS])
    assert report.findings == ()
    return {loaded.source.kind: loaded for loaded in report.lists}


def _run(
    host: CelHost, lists: dict[RuleListKind, LoadedBundle], kind: RuleListKind, activation: dict[str, Any]
) -> RuleListResult:
    return evaluate_rule_list(host, lists[kind], activation)


def _list(kind: RuleListKind) -> dict[str, Any]:
    """The shipped list's source, parsed."""
    return yaml.safe_load((DATA / f"{STEMS[kind]}.celpolicy").read_text(encoding="utf-8"))


# --- loading ----------------------------------------------------------------------------------------------------


def test_the_four_shipped_lists_load_from_their_bundles(host: CelHost) -> None:
    report = load_rule_lists(host, [_source(kind) for kind in STEMS])
    assert report.findings == ()
    assert [loaded.source.kind for loaded in report.lists] == list(STEMS)
    assert report.compiles == ()
    assert report.written == ()


# --- checks_by_iteration ----------------------------------------------------------------------------------------

STAGES = ("ground", "intent", "specify", "concept", "layout", "parts", "detail")
STAGES += ("bom", "analysis", "critique", "reconcile", "design_freeze", "release")
STAGE_ORDER = {"entries": {name: index for index, name in enumerate(STAGES)}}
JOINT = {"version": {"has_independent_joint": True, "git_commit": True}}
FORM_STALE = {"stale": {"items": [{"family": "form", "changed_part": True}]}}


def _record() -> dict[str, Any]:
    return {
        "use_case": {"present": True},
        "requirements": [],
        "interfaces": {"present": True},
        "selection": {"decision": {"present": True}},
        "concept": {},
        "bom": {"reconciled": True},
        "made_parts": [],
        "frozen": {"present": False},
        "flow": {"profile": []},
        "profile": {"findings": []},
    }


def _checks(iteration: str, stage: str, overrides: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "iteration": iteration,
        "stage": stage,
        "stage_order": STAGE_ORDER,
        "unit": {"moving_pairs_changed": False, "role": "cad-part-designer"},
        "record": _record(),
        "stale": {"items": []},
        "version": {"has_independent_joint": False, "git_commit": False},
        "gates": {"entries": {"release": {"approved": False}}},
        **(overrides or {}),
    }


def _checks_value(
    host: CelHost,
    lists: dict[RuleListKind, LoadedBundle],
    iteration: str,
    stage: str,
    overrides: dict[str, Any],
) -> list[str]:
    result = _run(host, lists, RuleListKind.checks_by_iteration, _checks(iteration, stage, overrides))
    assert result.unknown is None
    assert isinstance(result.value, tuple)
    return list(result.value)


def test_a_commit_iteration_at_parts_gives_the_form_check_then_the_changed_only_check(
    host: CelHost, lists: dict[RuleListKind, LoadedBundle]
) -> None:
    # test_fail_fast.py:93: a scope runs its stale form check and the changed-only static check, in fail-fast order.
    checks = _checks_value(host, lists, "commit", "parts", FORM_STALE)
    assert checks == ["validate", "build", "form_check.changed", "static.changed_only", "render.views"] + [
        "bom.reconcile"
    ]
    assert checks.index("form_check.changed") < checks.index("static.changed_only")


def test_a_commit_iteration_at_parts_with_nothing_stale_runs_no_form_check(
    host: CelHost, lists: dict[RuleListKind, LoadedBundle]
) -> None:
    # test_fail_fast.py:93, its "nothing stale" case: the form check is conditional, the changed-only check isn't.
    assert _checks_value(host, lists, "commit", "parts", {}) == [
        "validate",
        "build",
        "static.changed_only",
        "render.views",
        "bom.reconcile",
    ]


def test_a_step_that_doesnt_apply_is_left_out_of_the_list(
    host: CelHost, lists: dict[RuleListKind, LoadedBundle]
) -> None:
    # test_fail_fast.py:103: the smoke sweep and the motion render apply only to a version with an independent movable
    # joint (evidence.py _not_applicable). The list's output is check ids; its explanation carries the reason.
    fixed = _checks_value(host, lists, "commit", "parts", {})
    movable = _checks_value(host, lists, "commit", "parts", JOINT)
    assert "sweep.smoke_changed" not in fixed
    assert "motion.default_render" not in fixed
    assert movable == [
        "validate",
        "build",
        "static.changed_only",
        "sweep.smoke_changed",
        "render.views",
        "motion.default_render",
        "bom.reconcile",
        "recheck.stamp",
    ]


def test_a_step_that_doesnt_apply_reports_its_reason(
    host: CelHost, lists: dict[RuleListKind, LoadedBundle]
) -> None:
    # test_fail_fast.py:103 asserts steps[-1].skip == "no independent movable joint": the list's explanation, on the
    # same typed activation as its output, names the steps it leaves out and that reason.
    result = _run(host, lists, RuleListKind.checks_by_iteration, _checks("commit", "parts", {}))
    assert result.unknown is None
    assert result.value == ("validate", "build", "static.changed_only", "render.views", "bom.reconcile")
    assert result.explanation == (
        "sweep.smoke_changed and motion.default_render are skipped: no independent movable joint"
    )


@pytest.mark.parametrize(
    "case",
    [
        (
            "commit",
            "parts",
            JOINT,
            "sweep.smoke_changed and motion.default_render run: the version has an independent movable joint",
        ),
        (
            "provisional",
            "layout",
            {},
            "motion.default_render_result and sweep.smoke_result are skipped: no independent movable joint",
        ),
        (
            "full",
            "detail",
            {},
            "motion.default_render and sweep.full are skipped: no independent movable joint",
        ),
        (
            "full",
            "detail",
            JOINT,
            "motion.default_render and sweep.full run: the version has an independent movable joint",
        ),
        (
            "full",
            "bom",
            JOINT,
            "motion.default_render runs; sweep.full is not scheduled at stage bom",
        ),
        (
            "full",
            "bom",
            {},
            "motion.default_render is skipped: no independent movable joint",
        ),
        (
            "design_freeze",
            "design_freeze",
            {"stale": {"items": [{"family": "form", "changed_part": True}]}, **JOINT},
            "sweep.full is not scheduled: no sweep evidence is stale",
        ),
        (
            "design_freeze",
            "design_freeze",
            {"stale": {"items": [{"family": "sweep", "changed_part": False}]}},
            "sweep.full is skipped: no independent movable joint",
        ),
        (
            "full",
            "reconcile",
            {},
            "motion.default_render is skipped: no independent movable joint",
        ),
        (
            "design_freeze",
            "design_freeze",
            {"stale": {"items": [{"family": "sweep", "changed_part": False}]}, **JOINT},
            "sweep.full runs for the stale sweep evidence: the version has an independent movable joint",
        ),
        (
            "design_freeze",
            "design_freeze",
            {},
            "sweep.full is not scheduled: no sweep evidence is stale",
        ),
        ("inner", "layout", {}, "the inner loop runs the scratch checks of the unit"),
        ("release", "release", {}, "nothing runs before the RELEASE gate is approved"),
    ],
)
def test_each_iteration_explains_the_joint_steps_it_runs_or_skips(
    host: CelHost,
    lists: dict[RuleListKind, LoadedBundle],
    case: tuple[str, str, dict[str, Any], str],
) -> None:
    iteration, stage, overrides, explanation = case
    # evidence.py _not_applicable: every sweep and motion render of a version with no independent movable joint is
    # skipped for that reason, at each iteration that would run one.
    result = _run(host, lists, RuleListKind.checks_by_iteration, _checks(iteration, stage, overrides))
    assert result.unknown is None
    assert result.explanation == explanation


def test_a_full_gate_at_bom_with_a_movable_joint_runs_the_motion_render_but_not_the_sweep(
    host: CelHost, lists: dict[RuleListKind, LoadedBundle]
) -> None:
    # The sweep's predicate lists layout, parts, detail and analysis, so bom, between detail and analysis, omits it:
    # the explanation is derived from that same predicate and must not claim the sweep runs.
    result = _run(host, lists, RuleListKind.checks_by_iteration, _checks("full", "bom", JOINT))
    assert result.unknown is None
    assert isinstance(result.value, tuple)
    assert "motion.default_render" in result.value
    assert "sweep.full" not in result.value
    assert result.explanation == "motion.default_render runs; sweep.full is not scheduled at stage bom"


def test_a_design_freeze_with_only_stale_form_evidence_schedules_no_sweep_and_claims_no_rerun(
    host: CelHost, lists: dict[RuleListKind, LoadedBundle]
) -> None:
    stale = {"stale": {"items": [{"family": "form", "changed_part": True}]}, **JOINT}
    result = _run(
        host, lists, RuleListKind.checks_by_iteration, _checks("design_freeze", "design_freeze", stale)
    )
    assert result.unknown is None
    assert result.value == ("validate", "bom.reconcile", "fits.stackup", "evidence.check", "recheck.stamp")
    assert result.explanation == "sweep.full is not scheduled: no sweep evidence is stale"


def test_every_choice_of_the_checks_by_iteration_list_has_an_explanation() -> None:
    assert all("explanation" in choice for choice in _list(RuleListKind.checks_by_iteration)["rule"]["match"])


def test_the_shipped_checks_by_iteration_list_keeps_the_fixtures_tables() -> None:
    # The explanations add a reason, not a check: each choice's condition and output are the prototype fixture's.
    fixture = (
        REPO_ROOT / "tests" / "fixtures" / "flow" / "prototype-412b5d9" / "checks-by-iteration.celpolicy"
    )
    prototype = yaml.safe_load(fixture.read_text(encoding="utf-8"))["rule"]["match"]
    shipped = _list(RuleListKind.checks_by_iteration)["rule"]["match"]
    assert [{key: choice[key] for key in choice if key != "explanation"} for choice in shipped] == prototype


# The prototype's check sets per iteration (skills/cad-flow/references/flow.md, "Checks by iteration"),
# as (case, iteration, stage, activation overrides, expected checks in run order).
CHECKS_BY_ITERATION = [
    (
        "inner, layout",
        "inner",
        "layout",
        {},
        ["validate", "scratch.build", "form_check.unit", "evidence.check_scratch"],
    ),
    ("inner, concept, before L1", "inner", "concept", {}, ["validate", "evidence.check_scratch"]),
    (
        "inner, detail, a moving pair changed and a visibility binding",
        "inner",
        "detail",
        {
            "unit": {"moving_pairs_changed": True, "role": "cad-part-designer"},
            "record": {**_record(), "requirements": [{"id": "REQ-001", "binds_visibility": True}]},
        },
        ["validate", "scratch.build", "form_check.unit", "evidence.check_scratch", "fits.stackup"]
        + ["drawings.completeness_unit", "sweep.smoke_changed", "render.visibility"],
    ),
    (
        "inner, analysis, an analyst",
        "inner",
        "analysis",
        {"unit": {"moving_pairs_changed": False, "role": "cad-analyst"}},
        ["validate", "scratch.build", "form_check.unit", "evidence.check_scratch", "fea.smoke_coarse"],
    ),
    (
        "commit, parts, a joint, at a git commit",
        "commit",
        "parts",
        JOINT,
        ["validate", "build", "static.changed_only", "sweep.smoke_changed", "render.views"]
        + ["motion.default_render", "bom.reconcile", "recheck.stamp"],
    ),
    (
        "commit, detail, stale form, drawings and sourcing",
        "commit",
        "detail",
        {
            "stale": {
                "items": [
                    {"family": "form", "changed_part": True},
                    {"family": "drawing", "changed_part": False},
                    {"family": "sourcing", "changed_part": False},
                ]
            }
        },
        ["validate", "build", "form_check.changed", "static.changed_only", "render.views", "bom.reconcile"]
        + ["fits.stackup", "drawings.parts", "sourcing.selection"],
    ),
    (
        "provisional, a joint",
        "provisional",
        "layout",
        JOINT,
        ["validate.result", "render.visibility_result", "motion.default_render_result", "bom.result"]
        + ["fits.stackup_result", "form_check.result", "static.result", "sweep.smoke_result"]
        + ["evidence.check_stage", "evidence.check_stage_after_advance"],
    ),
    *(
        (
            f"full, {stage}, {assembly}",
            "full",
            stage,
            overrides,
            ["validate", "static.all_pairs", "form_check.due", *motion, "bom.reconcile", "fits.stackup"]
            + [*sweep, *extra, "evidence.check", "recheck.stamp"],
        )
        for stage, extra in [
            ("layout", []),
            ("parts", ["sourcing.selection"]),
            ("detail", ["drawings.all"]),
            ("analysis", ["fea.all_cases"]),
            ("reconcile", ["fea.stale_cases"]),
        ]
        # evidence.py _not_applicable: no motion render or sweep without an independent movable joint.
        for assembly, overrides, motion, sweep in [
            ("fixed joints only", {}, [], []),
            (
                "a movable joint",
                JOINT,
                ["motion.default_render"],
                [] if stage == "reconcile" else ["sweep.full"],
            ),
        ]
    ),
    (
        "design freeze, a stale sweep, a movable joint",
        "design_freeze",
        "design_freeze",
        {"stale": {"items": [{"family": "sweep", "changed_part": False}]}, **JOINT},
        ["validate", "bom.reconcile", "fits.stackup", "evidence.check", "recheck.stamp", "sweep.full"],
    ),
    (
        "design freeze, a stale sweep, fixed joints only",
        "design_freeze",
        "design_freeze",
        {"stale": {"items": [{"family": "sweep", "changed_part": False}]}},
        ["validate", "bom.reconcile", "fits.stackup", "evidence.check", "recheck.stamp"],
    ),
    (
        "design freeze, stale drawings and FEA",
        "design_freeze",
        "design_freeze",
        {
            "stale": {
                "items": [
                    {"family": "drawing", "changed_part": False},
                    {"family": "fea", "changed_part": False},
                ]
            }
        },
        ["validate", "bom.reconcile", "fits.stackup", "evidence.check", "recheck.stamp", "drawings.all"]
        + ["fea.stale_cases"],
    ),
    ("release, before the approval", "release", "release", {}, []),
    (
        "release, approved",
        "release",
        "release",
        {"gates": {"entries": {"release": {"approved": True}}}},
        ["validate", "bom.reconcile", "build_guide", "release.seal"],
    ),
]
# What an output names besides check ids: stage names, evidence families and agent roles.
NOT_CHECK_IDS = {*STAGES, "form", "drawing", "sourcing", "sweep", "fea", "cad-analyst"}


@pytest.mark.parametrize(
    "case", [case[1:] for case in CHECKS_BY_ITERATION], ids=[case[0] for case in CHECKS_BY_ITERATION]
)
def test_the_checks_by_iteration_list_gives_the_prototypes_checks(
    host: CelHost, lists: dict[RuleListKind, LoadedBundle], case: tuple[str, str, dict[str, Any], list[str]]
) -> None:
    iteration, stage, overrides, expected = case
    assert _checks_value(host, lists, iteration, stage, overrides) == expected


@pytest.mark.parametrize("iteration", sorted({case[1] for case in CHECKS_BY_ITERATION}))
def test_the_checks_by_iteration_list_names_only_the_prototypes_check_ids(iteration: str) -> None:
    # Without evaluating: every literal in the iteration's output is a check id the cases expect, or a name.
    items = _list(RuleListKind.checks_by_iteration)["rule"]["match"]
    named = {
        literal
        for item in items
        if f'iteration == "{iteration}"' in item.get("condition", "")
        for literal in re.findall(r'"([^"]*)"', item["output"])
    }
    expected = {check for case in CHECKS_BY_ITERATION if case[1] == iteration for check in case[4]}
    assert named - NOT_CHECK_IDS == expected


# --- dispatch ---------------------------------------------------------------------------------------------------


def _dispatch(family: str, operation: dict[str, str] | None) -> dict[str, Any]:
    """A dispatch activation: the dispatcher always binds ``operation``, as ``{}`` when the subject names none."""
    anchor = "product" if family == "optical.route" else "LMP-0002"
    subject: dict[str, Any] = {"product": True} if anchor == "product" else {"PN": anchor}
    if operation and family.startswith("process."):
        anchor, subject = f"{anchor}/print", {**subject, "operation": "print"}
    obligation = {
        "id": f"{family}@{anchor}",
        "family": family,
        "subject": subject,
        "level": "process_planned",
        "stage": "parts",
        "basis": "the route operation print",
    }
    return {"obligation": obligation, "operation": operation or {}}


DISPATCH = [
    ("process.fdm.orientation", {"kind": "fdm"}, "process.fdm.orientation"),
    ("process.waterjet.edge", {"kind": "waterjet"}, "process.waterjet.edge"),
    ("process.moulding.draft", {"kind": "moulding"}, "process.moulding.draft"),
    ("process.fdm.orientation", {"kind": "cnc"}, "unknown"),
    ("process.fdm.orientation", None, "unknown"),
    ("process.fdm.overhang", {"kind": "fdm"}, "unknown"),
    ("process.fdm.coverage", {"kind": "fdm"}, "unknown"),
    ("process.welding.coverage", {"kind": "welding"}, "unknown"),
    ("purchase.rating", None, "purchase.rating"),
    ("purchase.price", None, "unknown"),
    ("route.operation_plan", None, "route.operation_plan"),
    ("optical.route", None, "optical.route"),
]


@pytest.mark.parametrize(("family", "operation", "handler"), DISPATCH)
def test_the_dispatch_list_follows_handler_for(
    host: CelHost,
    lists: dict[RuleListKind, LoadedBundle],
    family: str,
    operation: dict[str, str] | None,
    handler: str,
) -> None:
    # dispatch.py handler_for: the operation's kind must match a process family, and the check must be in
    # that kind's table; anything else, and every coverage obligation, is UNKNOWN.
    result = _run(host, lists, RuleListKind.dispatch, _dispatch(family, operation))
    assert result.value == handler


def test_a_process_with_no_handler_gives_unknown_coverage_never_a_pass(
    host: CelHost, lists: dict[RuleListKind, LoadedBundle]
) -> None:
    # test_process_checks.py:862: a sintering operation has no check contract, so its coverage is UNKNOWN: no other
    # process's checks stand in, and nothing is a handler id that could pass.
    result = _run(
        host, lists, RuleListKind.dispatch, _dispatch("process.sintering.coverage", {"kind": "sintering"})
    )
    assert result.value == "unknown"
    assert result.explanation == (
        "no handler exists for process.sintering.coverage: its kind has no check contract, so its"
        " manufacturability is not assessed"
    )
    assert result.unknown is not None
    assert result.unknown.code == "cel.dispatch.unknown"
    assert result.unknown.message == result.explanation


def test_a_handled_obligation_carries_no_unknown_finding(
    host: CelHost, lists: dict[RuleListKind, LoadedBundle]
) -> None:
    result = _run(host, lists, RuleListKind.dispatch, _dispatch("process.fdm.orientation", {"kind": "fdm"}))
    assert result.value == "process.fdm.orientation"
    assert result.unknown is None


@pytest.mark.parametrize(
    ("family", "operation", "text"),
    [
        ("process.fdm.orientation", {"kind": "fdm"}, "handled by process.fdm.orientation"),
        (
            "process.welding.coverage",
            {"kind": "welding"},
            "no handler exists for process.welding.coverage: its kind has no check contract, so its"
            " manufacturability is not assessed",
        ),
        ("purchase.price", None, "this producer has no handler for purchase.price, so it is not assessed"),
        (
            "process.fdm.orientation",
            {"kind": "cnc"},
            "this producer has no handler for process.fdm.orientation, so it is not assessed",
        ),
    ],
)
def test_the_dispatch_list_explains_a_missing_handler_as_the_prototype_did(
    host: CelHost,
    lists: dict[RuleListKind, LoadedBundle],
    family: str,
    operation: dict[str, str] | None,
    text: str,
) -> None:
    # dispatch.py coverage_gap and _no_handler: a coverage obligation has no check contract, and any other
    # unhandled family has no handler; both are UNKNOWN, and the explanation carries the finding's text.
    assert _run(host, lists, RuleListKind.dispatch, _dispatch(family, operation)).explanation == text


def test_every_choice_of_the_dispatch_list_has_an_explanation() -> None:
    assert all("explanation" in choice for choice in _list(RuleListKind.dispatch)["rule"]["match"])


def test_every_dispatch_case_is_an_owned_obligation() -> None:
    for family, _, _ in DISPATCH:
        assert family in OWNED_DISPATCH_FAMILIES or family.startswith(OWNED_DISPATCH_PREFIXES)


def test_the_dispatch_list_only_routes_owned_families() -> None:
    families = re.findall(r'"([a-z_]+\.[a-z_.]+)"', yaml.safe_dump(_list(RuleListKind.dispatch)))
    assert families
    for family in families:
        assert family in OWNED_DISPATCH_FAMILIES or family.startswith(OWNED_DISPATCH_PREFIXES)


# --- fidelity ---------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("stage", "fidelity"),
    [("concept", "F0"), ("layout", "F1"), ("parts", "F2"), ("detail", "F3"), ("analysis", "F3")],
)
def test_the_fidelity_list_gives_the_stage_fidelity(
    host: CelHost, lists: dict[RuleListKind, LoadedBundle], stage: str, fidelity: str
) -> None:
    activation = {"stage": stage, "stage_order": STAGE_ORDER}
    assert _run(host, lists, RuleListKind.fidelity, activation).value == fidelity


# --- rigor ------------------------------------------------------------------------------------------------------

REFUSAL = "regulated rigor refuses a flow profile that turns a check off"


def _rigor(rigor: str, turns_check_off: bool) -> dict[str, Any]:
    record = {**_record(), "flow": {"profile": [{"turns_check_off": turns_check_off}]}}
    return {"policy": {"rigor": rigor}, "record": record}


@pytest.mark.parametrize(
    ("rigor", "turns_check_off", "unmet"),
    [("regulated", True, (REFUSAL,)), ("regulated", False, ()), ("standard", True, ())],
)
def test_the_rigor_list_covers_regulated_rigor_refusing_a_profile_that_turns_a_check_off(
    host: CelHost,
    lists: dict[RuleListKind, LoadedBundle],
    rigor: str,
    turns_check_off: bool,
    unmet: tuple[str, ...],
) -> None:
    # test_flow_profile_gate.py:348 refuses every off and light setting under safety-critical service or regulated
    # rigor. The list reads only the policy's rigor and the profile's turns_check_off, so it covers the regulated
    # half and any setting that turns a check off, and not the service class or which setting is light: those
    # have no fact in the rigor scope, and the case isn't ported beyond this.
    assert _run(host, lists, RuleListKind.rigor, _rigor(rigor, turns_check_off)).value == unmet


# --- the final default of each kind (FR-032) --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "default"),
    [
        (RuleListKind.checks_by_iteration, "[]"),
        (RuleListKind.dispatch, '"unknown"'),
        (RuleListKind.fidelity, '"F0"'),
        (RuleListKind.rigor, "[]"),
    ],
)
def test_each_list_ends_with_the_default_its_kind_gives(kind: RuleListKind, default: str) -> None:
    *_, last = _list(kind)["rule"]["match"]
    assert "condition" not in last
    assert last["output"] == default


@pytest.mark.parametrize(
    ("kind", "activation", "default"),
    [
        (RuleListKind.checks_by_iteration, _checks("release", "release"), ()),
        (RuleListKind.dispatch, _dispatch("purchase.price", None), "unknown"),
        (RuleListKind.fidelity, {"stage": "ground", "stage_order": STAGE_ORDER}, "F0"),
        (RuleListKind.rigor, _rigor("standard", False), ()),
    ],
)
def test_an_activation_no_choice_names_gives_the_final_default(
    host: CelHost,
    lists: dict[RuleListKind, LoadedBundle],
    kind: RuleListKind,
    activation: dict[str, Any],
    default: object,
) -> None:
    assert _run(host, lists, kind, activation).value == default


# --- stale bundles (FR-021, SC-007) -----------------------------------------------------------------------------


def _need_just_and_go() -> None:
    if shutil.which("just") and shutil.which("go"):
        return
    message = "just and go are needed to run `just cel-bundles-check`: run `mise install`"
    if os.environ.get("CI"):
        pytest.fail(message)
    pytest.skip(message)


def _go_caches() -> dict[str, str]:
    """Go's module and build caches as the real home has them. The package's conftest points HOME at a temporary
    folder, and `go` would find no module there; read at import, before that."""
    if not shutil.which("go"):
        return {}
    ran = subprocess.run(  # noqa: S603
        ["go", "env", "GOMODCACHE", "GOCACHE"],  # noqa: S607
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    modcache, _, gocache = ran.stdout.strip().partition("\n")
    return {"GOMODCACHE": modcache, "GOCACHE": gocache} if ran.returncode == 0 and gocache else {}


GO_CACHES = _go_caches()


def _just(recipe: str, folder: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603
        ["just", recipe, str(folder)],  # noqa: S607
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
        env={**os.environ, **GO_CACHES},
    )


def _check_bundles(folder: Path) -> subprocess.CompletedProcess[str]:
    return _just("cel-bundles-check", folder)


def _recompile(folder: Path) -> subprocess.CompletedProcess[str]:
    return _just("cel-bundles-recompile", folder)


@pytest.fixture(scope="module")
def pristine_bundles(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The shipped lists and bundles in a folder of the module, which both the bundle check and the recompile
    accept: that control runs once, and each test edits its own copy."""
    _need_just_and_go()
    folder = tmp_path_factory.mktemp("pristine")
    for stem in STEMS.values():
        for suffix in (".celpolicy", ".celbundle.json"):
            shutil.copy(DATA / f"{stem}{suffix}", folder / f"{stem}{suffix}")
    assert _check_bundles(folder).returncode == 0
    assert _recompile(folder).returncode == 0
    return folder


@pytest.fixture
def copied(pristine_bundles: Path, tmp_path: Path) -> Path:
    return Path(shutil.copytree(pristine_bundles, tmp_path / "data"))


@pytest.mark.parametrize("stem", STEMS.values())
def test_editing_a_shipped_list_without_recompiling_fails_the_bundle_check(copied: Path, stem: str) -> None:
    path = copied / f"{stem}.celpolicy"
    path.write_text(path.read_text(encoding="utf-8") + "# edited\n", encoding="utf-8")
    ran = _check_bundles(copied)
    assert ran.returncode != 0
    assert f"stale bundle: {copied / (stem + '.celbundle.json')}" in ran.stderr
    others = [other for other in STEMS.values() if other != stem]
    assert not any(f"stale bundle: {copied / (other + '.celbundle.json')}" in ran.stderr for other in others)


@pytest.mark.parametrize("stem", STEMS.values())
def test_a_bundle_that_differs_from_a_fresh_compile_fails_the_recompile_check(
    copied: Path, stem: str
) -> None:
    # FR-021, FR-041: CI compiles each list with the pinned tool and requires the committed bundle to match byte for
    # byte. A bundle `verify` would still accept (same content, other bytes) differs from the compile.
    bundle = copied / f"{stem}.celbundle.json"
    bundle.write_bytes(bundle.read_bytes() + b"\n")
    ran = _recompile(copied)
    assert ran.returncode != 0
    assert f"bundle differs from a fresh compile: {bundle}" in ran.stderr
    others = [other for other in STEMS.values() if other != stem]
    assert not any(f"fresh compile: {copied / (other + '.celbundle.json')}" in ran.stderr for other in others)
    assert (copied / f"{stem}.celpolicy").read_bytes() == (DATA / f"{stem}.celpolicy").read_bytes()


def test_ci_runs_the_recompile_check() -> None:
    workflow = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "run: just cel-bundles-recompile" in workflow
    assert "run: just cel-bundles-check" in workflow


def test_just_check_runs_the_bundle_check() -> None:
    _need_just_and_go()
    ran = subprocess.run(  # noqa: S603
        ["just", "--evaluate", "checks"],  # noqa: S607
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert ran.returncode == 0
    assert "cel-bundles-check" in ran.stdout.split()
