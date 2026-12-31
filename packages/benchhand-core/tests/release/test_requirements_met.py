# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``requirements_met`` judges each ``must`` requirement by measurement, never by its author's status (design-v8.7 §2
Requirements; V7-5, C-09, C-54, C-62; bead bhn-hdcaj.5, M4.5).

Each case loads its ``requirements.toml`` through the project loader, as a save reads it, and judges it against the
build results a kept build's ``checks.json`` would hold. On main, ``benchhand_core.release`` doesn't exist."""

from __future__ import annotations

from benchhand_contracts.models.common.quantity_schema import Units
from benchhand_contracts.models.process.check_result_schema import (
    CheckResult,
    CheckResultMeasured,
    CheckResultMilestone,
    CheckResultStatus,
)
from benchhand_contracts.models.project.part_schema import PartFile
from benchhand_contracts.models.project.requirements_schema import RequirementsFile
from benchhand_contracts.models.release.view_schema import ReleaseResult, ReleaseView, RequirementCredit
from benchhand_core.project.load import REQUIREMENTS, judge
from benchhand_core.release.requirements import by_pair, requirements_met

_REQ_101 = """
[REQ-101]
text = "The head weighs at most 50 g"
priority = "must"
quantity = "mass"
{limit}
verified_by = {pairs}
"""
_LIMIT = 'limit = { max = 50, unit = "g" }'
_HEAD = '[{ check = "mass_target", subject = "LMP-0004" }]'


def _requirements(text: str) -> RequirementsFile:
    loaded = judge("requirements.toml", text, REQUIREMENTS)
    assert loaded.model is not None, loaded.findings
    return loaded.model


def _mass(subject: str, grams: float, status: CheckResultStatus = CheckResultStatus.pass_) -> CheckResult:
    return CheckResult(
        milestone=CheckResultMilestone.build,
        check="mass_target",
        subject=subject,
        status=status,
        measured=CheckResultMeasured(quantity="mass", value=grams, unit=Units("g")),
        message=f"{grams:g} g, within 10 % of the 60 g target",
    )


def _judged(text: str, *results: CheckResult) -> ReleaseResult:
    (found,) = requirements_met(_requirements(text), by_pair(results), {})
    return found


def test_a_60_g_head_that_passes_its_own_mass_target_fails_a_requirement_of_at_most_50_g() -> None:
    found = _judged(_REQ_101.format(limit=_LIMIT, pairs=_HEAD), _mass("LMP-0004", 60))

    assert (found.subject, found.status, found.reason) == (
        "REQ-101",
        CheckResultStatus.fail,
        "requirement.not_met",
    )
    assert "60 g" in found.message and "at most 50 g" in found.message
    assert found.credit is RequirementCredit.measured
    assert found.measured is not None and found.measured.value == 60


def test_a_45_g_head_is_measured_and_met() -> None:
    found = _judged(_REQ_101.format(limit=_LIMIT, pairs=_HEAD), _mass("LMP-0004", 45))

    assert (found.status, found.reason, found.credit) == (
        CheckResultStatus.pass_,
        None,
        RequirementCredit.measured,
    )
    assert "measured, met" in found.message and "45 g on LMP-0004" in found.message


def test_the_same_requirement_with_no_verified_by_pair_is_unknown() -> None:
    found = _judged(_REQ_101.format(limit=_LIMIT, pairs="[]"), _mass("LMP-0004", 45))

    assert (found.status, found.reason) == (CheckResultStatus.unknown, "requirement.unverified")
    assert found.credit is RequirementCredit.none


def test_the_same_requirement_without_a_limit_is_mass_measured_criterion_not_assessed() -> None:
    found = _judged(_REQ_101.format(limit="", pairs=_HEAD), _mass("LMP-0004", 45))

    assert (found.status, found.reason) == (CheckResultStatus.unknown, "requirement.no_limit")
    assert found.message == "REQ-101: mass measured, criterion not assessed"


def test_one_failing_pair_beside_one_missing_pair_fails_the_requirement() -> None:
    pairs = (
        '[{ check = "mass_target", subject = "LMP-0004" }, { check = "mass_target", subject = "LMP-0001" }]'
    )
    found = _judged(_REQ_101.format(limit=_LIMIT, pairs=pairs), _mass("LMP-0004", 40, CheckResultStatus.fail))

    assert (found.status, found.reason) == (CheckResultStatus.fail, "requirement.not_met")
    assert [(pair.subject, pair.status) for pair in found.covers] == [
        ("LMP-0004", CheckResultStatus.fail),
        ("LMP-0001", "missing"),
    ]


def test_an_unknown_pair_with_no_failure_leaves_the_requirement_unknown_never_met() -> None:
    unknown = _mass("LMP-0004", 45, CheckResultStatus.unknown)
    found = _judged(_REQ_101.format(limit=_LIMIT, pairs=_HEAD), unknown)

    assert (found.status, found.reason) == (CheckResultStatus.unknown, "requirement.pair_unknown")


def test_an_author_s_met_with_nothing_measured_shows_as_asserted_not_measured() -> None:
    text = '[REQ-004]\ntext = "Holds a 0.8 kg head"\npriority = "must"\nstatus = "met"\n'
    found = _judged(text)

    assert (found.status, found.reason) == (CheckResultStatus.unknown, "requirement.not_measured")
    assert found.credit is RequirementCredit.asserted
    assert found.message.endswith("asserted, not measured")


def test_only_must_requirements_are_judged_and_none_is_not_applicable_never_a_pass() -> None:
    text = '[REQ-002]\ntext = "Looks nice"\npriority = "should"\n'
    (found,) = requirements_met(_requirements(text), {}, {})

    assert (found.subject, found.status, found.reason) == (
        "project",
        CheckResultStatus.not_applicable,
        "requirement.no_must",
    )


def test_a_dimensionless_safety_factor_limit_round_trips_from_the_loader_to_the_release_view() -> None:
    text = """
[REQ-004]
text = "The base holds a 0.8 kg load at its pivot"
priority = "must"
quantity = "safety_factor"
limit = { min = 2, unit = "dimensionless" }
verified_by = [{ check = "fea.strength", subject = "LMP-0001/pivot" }]
"""
    result = CheckResult(
        milestone=CheckResultMilestone.build,
        check="fea.strength",
        subject="LMP-0001/pivot",
        status=CheckResultStatus.pass_,
        measured=CheckResultMeasured(quantity="safety_factor", value=3.1, unit=Units("dimensionless")),
        message="safety factor 3.1",
    )
    found = _judged(text, result)
    view = ReleaseView(
        version="0.1.0",
        version_commit="1" * 40,
        build_commit="2" * 40,
        checks=[found],
        waivable=[],
        failed=[],
        payload=[],
        missing=[],
        mates_with=[],
    )
    again = ReleaseView.model_validate_json(view.model_dump_json(by_alias=True, exclude_none=True))

    assert found.status is CheckResultStatus.pass_
    assert again.checks[0].limit is not None
    assert again.checks[0].limit.unit.value == "dimensionless"
    assert again.checks[0].limit.min == 2


def test_a_positive_minimum_in_um_no_float_factor_rounds_to_zero_fails_a_0_mm_displacement() -> None:
    # 5e-324 um times 0.001 rounds to 0.0 as a float, so a float comparison passes 0 mm against it; the exact one
    # of checks/motion doesn't (PR #1405 r1, P0).
    text = """
[REQ-005]
text = "The arm deflects at its tip"
priority = "must"
quantity = "displacement"
limit = { min = 5e-324, unit = "um" }
verified_by = [{ check = "fea.stiffness", subject = "LMP-0001" }]
"""
    result = CheckResult(
        milestone=CheckResultMilestone.build,
        check="fea.stiffness",
        subject="LMP-0001",
        status=CheckResultStatus.pass_,
        measured=CheckResultMeasured(quantity="displacement", value=0, unit=Units("mm")),
        message="the tip moves 0 mm",
    )
    found = _judged(text, result)

    assert (found.status, found.reason) == (CheckResultStatus.fail, "requirement.not_met")
    assert found.measured is not None and found.measured.value == 0


def _head(infill_pct: int) -> PartFile:
    hints = {"fdm": {"infill_pct": infill_pct}}
    return PartFile.model_validate(
        {"title": "Head", "supply": "make", "material": "petg", "process": "fdm", "hints": hints}
    )


_BOUNDED = 'limit = { min = 40, max = 50, unit = "g" }'


def test_an_in_range_nominal_mass_of_an_infilled_part_can_t_establish_a_minimum() -> None:
    """The nominal solid mass of a part printed below 100 % infill is only an upper bound: 45 g shows the head is at
    most 50 g, never that it is at least 40 g (C-16)."""
    requirements = _requirements(_REQ_101.format(limit=_BOUNDED, pairs=_HEAD))
    results = by_pair([_mass("LMP-0004", 45)])

    (infilled,) = requirements_met(requirements, results, {"LMP-0004": _head(25)})
    (solid,) = requirements_met(requirements, results, {"LMP-0004": _head(100)})

    assert (infilled.status, infilled.reason) == (CheckResultStatus.unknown, "requirement.bound_one_sided")
    assert (solid.status, solid.reason) == (CheckResultStatus.pass_, None)
