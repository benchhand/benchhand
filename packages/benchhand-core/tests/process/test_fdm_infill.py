# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Which load cases of an FDM part the infill suggestion reads and how it combines them (design-v8.8 M6.5c, bead
bhn-bn3w.9.17): the cases a build can't reach through one load case alone, such as two cases of one part, a case with no
requirement, and a part of another process. The parts are lamp-fdm-fea's, through the production loaders."""

from __future__ import annotations

from typing import Any

from benchhand_contracts.models.process.check_result_schema import CheckResult
from benchhand_contracts.models.project.part_schema import PartFile
from benchhand_contracts.models.project.requirements_schema import RequirementsFile
from benchhand_core.process.fdm.infill import suggestions
from checks_support import lamp_parts
from repo_support import CHECKOUT

LAMP_FDM_FEA = CHECKOUT / "tests" / "fixtures" / "lamp-fdm-fea"
FACTOR = 8.0


def _parts() -> dict[str, PartFile]:
    """lamp-fdm-fea's parts, with a second load case ``tip`` on LMP-0001."""
    parts = lamp_parts(LAMP_FDM_FEA)
    head = parts["LMP-0001"]
    (case,) = head.load_case or []
    parts["LMP-0001"] = head.model_copy(update={"load_case": [case, case.model_copy(update={"id": "tip"})]})
    return parts


def _requirement(req_id: str, minimum: float, *cases: str, unit: str = "dimensionless") -> dict[str, Any]:
    return {
        req_id: {
            "text": "The base plate holds.",
            "priority": "must",
            "quantity": "safety_factor",
            "limit": {"min": minimum, "unit": unit},
            "verified_by": [{"check": "fea.strength", "subject": f"LMP-0001/{case}"} for case in cases],
        }
    }


def _requirements(*each: dict[str, Any]) -> RequirementsFile:
    return RequirementsFile.model_validate({key: value for found in each for key, value in found.items()})


def _strength(case: str, factor: float | None) -> CheckResult:
    measured = (
        None if factor is None else {"quantity": "safety_factor", "value": factor, "unit": "dimensionless"}
    )
    return CheckResult.model_validate(
        {
            "milestone": "build",
            "check": "fea.strength",
            "subject": f"LMP-0001/{case}",
            "status": "unknown" if factor is None else "pass",
            "reason": "fea.not_converged" if factor is None else None,
            "measured": measured,
            "message": f"LMP-0001/{case} strength",
        }
    )


def _of(requirements: RequirementsFile | None, **factors: float | None) -> dict[str, Any]:
    """The suggestions of LMP-0001 over the safety factor each case ``factors`` names, as JSON."""
    results = {"LMP-0001": [_strength(case, factor) for case, factor in factors.items()]}
    found = suggestions(_parts(), requirements, results)
    return {pn: each.model_dump(mode="json", exclude_none=True) for pn, each in found.items()}


def test_the_part_s_infill_is_the_highest_of_its_cases_lowest_so_it_meets_every_limit() -> None:
    """head needs 2 of 8 (40 %), tip needs 4 of 8 (100 %, as 60 % gives 3.7)."""
    requirements = _requirements(_requirement("REQ-102", 2, "head"), _requirement("REQ-103", 4, "tip"))

    found = _of(requirements, head=FACTOR, tip=FACTOR)

    assert found["LMP-0001"]["infill_pct"] == 100
    assert [
        (each["load_case"], each["requirement"], each["infill_pct"]) for each in found["LMP-0001"]["cases"]
    ] == [
        ("head", "REQ-102", 40),
        ("tip", "REQ-103", 100),
    ]


def test_one_case_that_no_infill_meets_leaves_the_part_with_none_though_another_is_met() -> None:
    requirements = _requirements(_requirement("REQ-102", 2, "head"), _requirement("REQ-103", 9, "tip"))

    found = _of(requirements, head=FACTOR, tip=FACTOR)["LMP-0001"]

    assert (found["outcome"], "infill_pct" in found) == ("no infill meets the limit", False)
    assert [each.get("infill_pct") for each in found["cases"]] == [40, None]


def test_an_unconverged_case_is_left_out_and_never_read_as_met() -> None:
    requirements = _requirements(_requirement("REQ-102", 2, "head", "tip"))

    found = _of(requirements, head=FACTOR, tip=None)["LMP-0001"]

    assert [each["load_case"] for each in found["cases"]] == ["head"]
    assert _of(requirements, head=None, tip=None) == {}


def test_a_failing_regional_safety_factor_is_no_credit_and_gives_no_suggestion() -> None:
    """FEA credits only the region outside its zones (bead bhn-1n1pz). A regional factor below 1 fails the part,
    measured, but it is no whole-part figure to scale, so even a limit the scaled 15 % would meet gives none."""
    requirements = _requirements(_requirement("REQ-102", 0.01, "head"))
    result = CheckResult.model_validate(
        {
            "milestone": "build",
            "check": "fea.strength",
            "subject": "LMP-0001/head",
            "status": "fail",
            "measured": {"quantity": "safety_factor", "value": 0.8, "unit": "dimensionless"},
            "message": "LMP-0001/head strength",
        }
    )
    assert suggestions(_parts(), requirements, {"LMP-0001": [result]}) == {}


def test_the_largest_minimum_of_the_requirements_that_verify_a_case_judges_it() -> None:
    requirements = _requirements(_requirement("REQ-102", 1, "head"), _requirement("REQ-104", 3, "head"))

    found = _of(requirements, head=FACTOR)["LMP-0001"]

    assert [(each["requirement"], each["limit_min"], each["infill_pct"]) for each in found["cases"]] == [
        ("REQ-104", 3.0, 60)
    ]


def test_a_percent_limit_gives_the_suggestion_of_the_equal_dimensionless_limit() -> None:
    """A solid factor of 8 meets 200 percent (a ratio of 2) at 40 %, as it meets 2 dimensionless."""
    in_percent = _requirements(_requirement("REQ-102", 200, "head", unit="percent"))
    as_ratio = _requirements(_requirement("REQ-102", 2, "head"))

    found = _of(in_percent, head=FACTOR)["LMP-0001"]

    assert found == _of(as_ratio, head=FACTOR)["LMP-0001"]
    assert [(each["limit_min"], each["infill_pct"]) for each in found["cases"]] == [(2.0, 40)]


def test_a_case_no_requirement_judges_by_a_ratio_limit_has_no_suggestion() -> None:
    other = _requirement("REQ-103", 2, "tip")
    in_mass = _requirement("REQ-104", 2, "head", unit="kg")
    no_pair = {"REQ-105": {**_requirement("REQ-105", 2)["REQ-105"], "verified_by": None}}
    assert _of(_requirements(other, in_mass, no_pair), head=FACTOR) == {}
    assert _of(None, head=FACTOR) == {}


def test_a_part_of_another_process_has_no_suggestion() -> None:
    parts = _parts()
    parts["LMP-0001"] = parts["LMP-0001"].model_copy(update={"process": "sheet"})
    requirements = _requirements(_requirement("REQ-102", 2, "head"))

    assert suggestions(parts, requirements, {"LMP-0001": [_strength("head", FACTOR)]}) == {}
