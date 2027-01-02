# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The lamp's wheel cases judge a build's ``fea.*`` results with ``_fea_evidence.fea_faults`` (M3.18, bead
bhn-ni4ib.19), over the two results both of w2's clean builds of lamp-fdm-fea recorded on Linux aarch64
(``fixtures/fea-reports/lamp-fdm-fea-linux-aarch64.json``): ``unknown`` with ``fea.not_converged`` after five levels,
the stress still changing by 24.95 % between the last two. Each case changes that record as a defect in the build
could, and the judge must name what makes it no evidence. The first two are r1's regressions of #1287: a study
stopped after two levels, and a report labelled converged, with measured passes, over the same 24.95 %. The converged
controls hold the lamp's load and a reaction that balances it, as the analysis schema requires; r2's regressions empty
those, add an explicit ``measured: null``, keep a stress eligible over too few nodes outside the zone, and round a
failing safety factor to 1.0. Bead bhn-1n1pz's regressions pass the whole part's strength on its regional factor, or
state a whole-part safety factor in the report."""

from __future__ import annotations

import copy
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from _fea_evidence import STIFFNESS, STRENGTH, Bound, fea_faults, stiffness_bindings

RECORDED = Path(__file__).parent / "fixtures" / "fea-reports" / "lamp-fdm-fea-linux-aarch64.json"
STRENGTH_MPA = 40.0
"""lamp-fdm-fea's PETG ``strength_mpa``."""
LOADS = [{"feature": "seat", "applied_n": [0.0, 0.0, -7.85], "resultant_n": [0.0, 0.0, -7.85]}]
"""The load check of lamp-fdm-fea's ``head``: 7.85 N down on ``seat``, all of it on the mesh."""
REACTION_N = [0.0, 0.0, 7.85]
"""The reaction at the held faces that balances it."""
LAMP_FEA = Path(__file__).parent / "fixtures" / "lamp-fdm-fea"
BINDINGS = stiffness_bindings(LAMP_FEA, "LMP-0001/head")
"""The displacement limits lamp-fdm-fea authors for its load case: none, so its stiffness isn't judged."""

Rows = dict[str, dict[str, Any]]


def _recorded() -> Rows:
    rows = json.loads(RECORDED.read_text(encoding="utf-8"))["checks"]
    return {row["check"]: row for row in rows}


def _with_report(rows: Rows, change: Callable[[dict[str, Any]], None]) -> Rows:
    """``rows`` with ``change`` made to their one report, which both results then hold."""
    report = copy.deepcopy(rows[STRENGTH]["report"])
    change(report)
    for row in rows.values():
        row["report"] = report
    return rows


def _converged(rows: Rows, *, eligible: bool, strength_mpa: float = STRENGTH_MPA) -> Rows:
    """The recorded study as if its fifth level had converged: its stress 1 % above the fourth's, so both changes are
    under 3 %, with the results the core gives such a report. When ``eligible``, the report holds the regional safety
    factor over ``strength_mpa``, and ``fea.strength`` is ``fail`` with it measured below 1, else ``unknown`` with
    ``fea.strength_regional`` (bead bhn-1n1pz)."""

    def change(report: dict[str, Any]) -> None:
        fourth, fifth = report["levels"][3], report["levels"][4]
        fifth["max_von_mises_mpa"] = fourth["max_von_mises_mpa"] * 1.01
        report["convergence"]["stress_pct"] = 1 / 1.01
        _label_converged(report, eligible=eligible)
        if eligible:
            report["regional_safety_factor"] = strength_mpa / fifth["max_von_mises_mpa"]
        else:
            report["eligibility"]["reason"] = "peak_at_zone_edge"

    rows = _with_report(rows, change)
    report = rows[STRENGTH]["report"]
    # The lamp states no displacement requirement, so its stiffness isn't judged (bead bhn-s25t2).
    measured = _measured("displacement", report["displacement_mm"], "mm")
    rows[STIFFNESS].update(status="unknown", reason="limit.missing", measured=measured)
    if eligible and report["regional_safety_factor"] < 1:
        measured = _measured("safety_factor", report["regional_safety_factor"], "dimensionless")
        rows[STRENGTH].update(status="fail", measured=measured)
        rows[STRENGTH].pop("reason")
    elif eligible:
        rows[STRENGTH]["reason"] = "fea.strength_regional"
    else:
        rows[STRENGTH]["reason"] = "fea.strength_ineligible"
    return rows


def _label_converged(report: dict[str, Any], *, eligible: bool) -> None:
    """``report`` made converged with the finest level's displacement, the lamp's load and its reaction, and an
    eligibility whose ``kept_fraction`` is the finest level's share of nodes outside the zone."""
    fifth = report["levels"][-1]
    report.update(
        status="converged",
        displacement_mm=fifth["max_displacement_mm"],
        loads=copy.deepcopy(LOADS),
        reaction_n=list(REACTION_N),
    )
    report.pop("code")
    report["eligibility"] = {
        "eligible": eligible,
        "kept_fraction": fifth["nodes_outside_zone"] / fifth["nodes"],
    }


def _measured(quantity: str, value: float, unit: str) -> dict[str, Any]:
    return {"quantity": quantity, "value": value, "unit": unit}


def _stopped_after_two_levels(rows: Rows) -> Rows:
    """r1's first regression: the study stopped after level 2, its 0.1299 to 0.1786 MPa still not converged."""

    def change(report: dict[str, Any]) -> None:
        first, second = report["levels"][:2]
        report["levels"] = [first, second]
        report["convergence"] = {
            "displacement_pct": abs(second["max_displacement_mm"] - first["max_displacement_mm"])
            / second["max_displacement_mm"]
            * 100,
            "stress_pct": abs(second["max_von_mises_mpa"] - first["max_von_mises_mpa"])
            / second["max_von_mises_mpa"]
            * 100,
        }

    return _with_report(rows, change)


def _labelled_converged(rows: Rows) -> Rows:
    """r1's second regression: the recorded levels, their 24.95 % stress change kept, labelled converged with both
    results passed and measured."""

    def change(report: dict[str, Any]) -> None:
        fifth = report["levels"][4]
        _label_converged(report, eligible=True)
        report["safety_factor"] = STRENGTH_MPA / fifth["max_von_mises_mpa"]

    rows = _with_report(rows, change)
    report = rows[STRENGTH]["report"]
    rows[STIFFNESS].update(status="pass", measured=_measured("displacement", report["displacement_mm"], "mm"))
    rows[STRENGTH].update(
        status="pass", measured=_measured("safety_factor", report["safety_factor"], "dimensionless")
    )
    for row in rows.values():
        row.pop("reason")
    return rows


def _stiffness_passed_without_limit(rows: Rows) -> Rows:
    """Bead bhn-s25t2: a converged displacement that no requirement's limit judged, credited as a pass."""
    rows[STIFFNESS].update(status="pass")
    rows[STIFFNESS].pop("reason")
    return rows


def _stiffness_in_metres(rows: Rows) -> Rows:
    measured = rows[STIFFNESS]["measured"]
    measured.update(value=measured["value"] / 1000, unit="m")
    return rows


def _stiffness_off_the_report(rows: Rows) -> Rows:
    rows[STIFFNESS]["measured"]["value"] *= 0.9
    return rows


def _strength_measured_while_ineligible(rows: Rows) -> Rows:
    rows[STRENGTH]["measured"] = _measured("safety_factor", 99.0, "dimensionless")
    return rows


def _safety_factor_off_the_stress(rows: Rows) -> Rows:
    """A regional safety factor twice what the material's strength over the finest stress gives."""
    return _with_report(
        rows, lambda report: report.update(regional_safety_factor=report["regional_safety_factor"] * 2)
    )


def _whole_part_pass(rows: Rows) -> Rows:
    """The regression of bead bhn-1n1pz: the eligible study's strength passed with its regional factor measured, as
    though the stress outside the zones bounded the whole part's."""
    factor = rows[STRENGTH]["report"]["regional_safety_factor"]
    rows[STRENGTH].update(status="pass", measured=_measured("safety_factor", factor, "dimensionless"))
    rows[STRENGTH].pop("reason")
    return rows


def _whole_part_safety_factor(rows: Rows) -> Rows:
    """An eligible study whose report also states the whole part's safety factor, which no report may credit."""
    return _with_report(rows, lambda report: report.update(safety_factor=report["regional_safety_factor"]))


def _no_load_check(rows: Rows) -> Rows:
    """r2's first regression: a converged report with no load check, which the analysis schema refuses."""
    return _with_report(rows, lambda report: report.update(loads=[]))


def _no_reaction(rows: Rows) -> Rows:
    """A converged report whose reaction has no component, which the analysis schema refuses."""
    return _with_report(rows, lambda report: report.update(reaction_n=[]))


def _strength_measured_null(rows: Rows) -> Rows:
    """The recorded nonconverged strength with an explicit ``measured: null``, which the check-result schema refuses
    and an omitted ``measured`` isn't."""
    rows[STRENGTH]["measured"] = None
    return rows


def _eligible_with_too_few_nodes_outside(rows: Rows) -> Rows:
    """r2's second regression: the finest level at 2,000 nodes with 999 outside the zone, under the core's 1,000, and
    the report still eligible with that share as ``kept_fraction``."""

    def change(report: dict[str, Any]) -> None:
        report["levels"][-1].update(nodes=2000, nodes_outside_zone=999)
        report["eligibility"]["kept_fraction"] = 0.4995

    return _with_report(rows, change)


def _failing_factor_rounded_to_a_pass(rows: Rows) -> Rows:
    """r2's third regression: the last two stresses at 40.00000002 MPa, no change between them, and a regional safety
    factor of 1.0 reported and left ``unknown``, within the tolerance of 40 / 40.00000002, which is below 1 and
    fails."""
    stress = 40.00000002

    def change(report: dict[str, Any]) -> None:
        for level in report["levels"][-2:]:
            level["max_von_mises_mpa"] = stress
        report["convergence"]["stress_pct"] = 0.0
        report["regional_safety_factor"] = 1.0

    return _with_report(rows, change)


def _a_failed_solve(rows: Rows) -> Rows:
    rows = _with_report(rows, lambda report: report.update(status="failed", code="fea.solver_failed"))
    for row in rows.values():
        row["reason"] = "fea.solver_failed"
    return rows


def test_the_recorded_study_not_converged_after_five_levels_is_evidence_of_its_outcome() -> None:
    assert BINDINGS == []
    assert fea_faults(_recorded(), STRENGTH_MPA, BINDINGS) == []


@pytest.mark.parametrize(
    ("eligible", "strength_mpa"),
    [(True, STRENGTH_MPA), (True, 0.01), (False, STRENGTH_MPA)],
    ids=["strength-regional", "regional-factor-below-1-fails", "strength-ineligible"],
)
def test_a_converged_study_is_evidence_with_its_strength_regional_failed_or_withheld(
    eligible: bool, strength_mpa: float
) -> None:
    rows = _converged(_recorded(), eligible=eligible, strength_mpa=strength_mpa)
    assert fea_faults(rows, strength_mpa, BINDINGS) == []


@pytest.mark.parametrize(
    ("defect", "eligible", "fault"),
    [
        (_stopped_after_two_levels, None, ("report", "levels_not_exhausted")),
        (_labelled_converged, None, ("report", "change_not_under_criterion")),
        (_stiffness_passed_without_limit, True, (STIFFNESS, "status_disagrees_with_bindings")),
        (_stiffness_in_metres, True, (STIFFNESS, "measured_quantity_or_unit")),
        (_stiffness_off_the_report, True, (STIFFNESS, "measured_disagrees_with_report")),
        (_strength_measured_while_ineligible, False, (STRENGTH, "judged_without_eligibility")),
        (_safety_factor_off_the_stress, True, ("report", "safety_factor_misreported")),
        (_a_failed_solve, None, ("report", "status_failed")),
        (_no_load_check, True, ("report", "schema")),
        (_no_reaction, True, ("report", "schema")),
        (_strength_measured_null, None, (STRENGTH, "schema")),
        (_eligible_with_too_few_nodes_outside, True, ("report", "eligibility_unsubstantiated")),
        (_failing_factor_rounded_to_a_pass, True, (STRENGTH, "status_disagrees_with_safety_factor")),
        (_whole_part_pass, True, (STRENGTH, "whole_part_credited")),
        (_whole_part_safety_factor, True, (STRENGTH, "whole_part_credited")),
    ],
    ids=lambda value: value.__name__.strip("_").replace("_", "-") if callable(value) else None,
)
def test_a_build_s_results_that_aren_t_evidence_of_their_outcome_are_named_by_their_fault(
    defect: Callable[[Rows], Rows], eligible: bool | None, fault: tuple[str, str]
) -> None:
    rows = _recorded() if eligible is None else _converged(_recorded(), eligible=eligible)
    assert fault in fea_faults(defect(rows), STRENGTH_MPA, BINDINGS)


def _stiffness(rows: Rows, status: str, limit_mm: float | None) -> Rows:
    """The converged stiffness row as ``status``, with an ``at_most`` limit of ``limit_mm`` when given."""
    row = rows[STIFFNESS]
    row.update(status=status)
    row.pop("reason", None)
    if limit_mm is not None:
        row["limit"] = {"quantity": "displacement", "comparison": "at_most", "value": limit_mm, "unit": "mm"}
    return rows


_FAR, _NEAR = 1000.0, 1e-6
"""A displacement limit in mm the lamp's converged head clears, and one it lies far beyond."""


@pytest.mark.parametrize(
    ("status", "limit_mm", "bindings"),
    [
        pytest.param("pass", _FAR, [(None, _FAR)], id="a-pass-within-its-one-limit"),
        pytest.param(
            "fail", None, [(None, _FAR), (None, _NEAR)], id="a-fail-of-two-requirements-with-no-display-limit"
        ),
        pytest.param("fail", _NEAR, [(None, _NEAR)], id="a-fail-beyond-its-limit"),
    ],
)
def test_a_stiffness_outcome_the_authored_bindings_give_is_evidence(
    status: str, limit_mm: float | None, bindings: list[Bound | None]
) -> None:
    rows = _stiffness(_converged(_recorded(), eligible=True), status, limit_mm)
    assert fea_faults(rows, STRENGTH_MPA, bindings) == []


@pytest.mark.parametrize(
    ("status", "limit_mm", "bindings"),
    [
        pytest.param("pass", _NEAR, [(None, _NEAR)], id="a-pass-beyond-its-own-limit"),
        pytest.param("pass", _FAR, [(None, _FAR), (None, _NEAR)], id="a-pass-beyond-a-second-requirement"),
        pytest.param("pass", _FAR, [], id="a-pass-no-requirement-binds"),
        pytest.param("pass", _FAR, [None], id="a-pass-of-a-limit-in-no-length-unit"),
    ],
)
def test_a_stiffness_pass_the_authored_bindings_contradict_is_no_evidence(
    status: str, limit_mm: float, bindings: list[Bound | None]
) -> None:
    """The review's negative control (PR #1817 r1): a planted pass whose displacement lies beyond a limit the
    fixture authors, or that no limit bounds, names its fault, whatever limit the row itself displays."""
    rows = _stiffness(_converged(_recorded(), eligible=True), status, limit_mm)
    assert (STIFFNESS, "status_disagrees_with_bindings") in fea_faults(rows, STRENGTH_MPA, bindings)


def test_the_bindings_are_read_from_the_project_s_requirements(tmp_path: Path) -> None:
    (tmp_path / "requirements.toml").write_text(
        '[REQ-1]\ntext = "stiff"\nquantity = "displacement"\nlimit = { max = 0.5, unit = "cm" }\n'
        'verified_by = [{ check = "fea.stiffness", subject = "P/c" }]\n'
        '[REQ-2]\ntext = "bare"\nquantity = "displacement"\n'
        'verified_by = [{ check = "fea.stiffness", subject = "P/c" }]\n'
        '[REQ-3]\ntext = "other"\nquantity = "displacement"\nlimit = { max = 1, unit = "mm" }\n'
        'verified_by = [{ check = "fea.stiffness", subject = "Q/c" }]\n',
        encoding="utf-8",
    )
    assert stiffness_bindings(tmp_path, "P/c") == [(None, 5.0), None]
