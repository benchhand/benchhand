# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``fea.stiffness`` credits a displacement only when a requirement's limit judges it (bead bhn-s25t2).

A converged model says nothing about whether the part is stiff enough. Without a displacement limit the check read
``pass``, which credited stiffness that nothing judged. These cases pin the status each limit gives, and that a
stored pass from an older build, which carries no limit, reads as unknown."""

from __future__ import annotations

from typing import Any

import pytest
from benchhand_contracts.models.project.requirements_schema import RequirementsFile
from benchhand_contracts.models.solver.analysis_schema import AnalysisReport
from benchhand_core.checks.credit import credited_rows
from benchhand_core.checks.fea import LABEL, results

SUBJECT = "BEAM-0001/tip"


def _converged(displacement_mm: float) -> AnalysisReport:
    return AnalysisReport.model_validate(
        {
            "part": "BEAM-0001",
            "load_case": "tip",
            "label": LABEL,
            "status": "converged",
            "levels": [
                {
                    "level": n,
                    "size_mm": 5.0 / n,
                    "nodes": 20000,
                    "max_displacement_mm": displacement_mm,
                    "max_von_mises_mpa": 5.0,
                    "nodes_outside_zone": 12000,
                }
                for n in (1, 2)
            ],
            "zone": {"exclude_mm": 5.0, "features": ["fixed_end", "load_end"]},
            "loads": [{"feature": "load_end", "applied_n": [0, 0, -10], "resultant_n": [0, 0, -10]}],
            "reaction_n": [0, 0, 10],
            "eligibility": {"eligible": True, "kept_fraction": 0.6},
            "displacement_mm": displacement_mm,
        }
    )


def _requirement(
    limit: dict[str, Any], subject: str = SUBJECT, quantity: str = "displacement"
) -> RequirementsFile:
    return RequirementsFile.model_validate(
        {
            "REQ-001": {
                "text": "The beam tip moves at most 5 mm under 10 N.",
                "priority": "must",
                "quantity": quantity,
                "limit": limit,
                "verified_by": [{"check": "fea.stiffness", "subject": subject}],
            }
        }
    )


def _stiffness(displacement_mm: float, requirements: RequirementsFile | None) -> tuple[str, str | None, bool]:
    _, stiffness = results(_converged(displacement_mm), 40.0, requirements)
    assert stiffness.measured is not None
    assert stiffness.measured.value == displacement_mm
    return stiffness.status.value, stiffness.reason, stiffness.limit is not None


@pytest.mark.parametrize(
    ("displacement_mm", "requirements", "expected"),
    [
        # No requirement at all: the owner's walkthrough case, which read pass.
        (2.0, None, ("unknown", "limit.missing", False)),
        # A requirement of displacement verified by another load case bounds nothing here.
        (
            2.0,
            _requirement({"max": 5, "unit": "mm"}, subject="BEAM-0001/side"),
            ("unknown", "limit.missing", False),
        ),
        # A limit in a unit that isn't a length can't bound a displacement.
        (2.0, _requirement({"max": 5, "unit": "kg"}), ("unknown", "limit.missing", False)),
        (2.0, _requirement({"max": 5, "unit": "mm"}), ("pass", None, True)),
        (5.0, _requirement({"max": 5, "unit": "mm"}), ("pass", None, True)),
        (5.1, _requirement({"max": 5, "unit": "mm"}), ("fail", None, True)),
        (2.0, _requirement({"max": 1, "unit": "mm"}), ("fail", None, True)),
    ],
)
def test_stiffness_passes_only_within_a_requirement_limit(
    displacement_mm: float, requirements: RequirementsFile | None, expected: tuple[str, str | None, bool]
) -> None:
    assert _stiffness(displacement_mm, requirements) == expected


def test_a_stored_stiffness_pass_with_no_limit_reads_unknown_and_one_with_a_limit_stays() -> None:
    unjudged = {
        "milestone": "build",
        "check": "fea.stiffness",
        "subject": SUBJECT,
        "status": "pass",
        "message": "m",
    }
    judged = {
        **unjudged,
        "limit": {"quantity": "displacement", "comparison": "at_most", "value": 5, "unit": "mm"},
    }

    withheld, kept = credited_rows([unjudged, judged], {})

    assert (withheld["status"], withheld["reason"]) == ("unknown", "limit.missing")
    assert kept == judged


def test_a_stored_strength_pass_still_reads_unknown() -> None:
    row = {
        "milestone": "build",
        "check": "fea.strength",
        "subject": SUBJECT,
        "status": "pass",
        "message": "m",
    }

    (withheld,) = credited_rows([row], {})

    assert (withheld["status"], withheld["reason"]) == ("unknown", "fea.strength_regional")
