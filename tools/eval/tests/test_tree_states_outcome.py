# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The literal result a tree-state call must give (spec 017 F6, F7): ``env.doctor``'s ``doctor.<check>.<status>``
findings depend on the host, so they are judged by rule, and any other finding or a wrong verdict still fails."""

from __future__ import annotations

from typing import Any

import pytest
from release_eval.tree_states import ExpectedOutcome, outcome_problem

DOCTOR = ExpectedOutcome("ok", (), environment_prefix="doctor.")


def finding(code: str, severity: str = "warning") -> dict[str, str]:
    return {"code": code, "severity": severity}


def envelope(verdict: str, *findings: dict[str, str]) -> dict[str, Any]:
    return {"status": "ok", "verdict": verdict, "findings": list(findings)}


@pytest.mark.parametrize(
    "result",
    [
        envelope("pass"),
        envelope("pass", finding("doctor.git.warn")),
        envelope("unknown", finding("doctor.freecad.unknown")),
        envelope(
            "fail",
            finding("doctor.uv.fail", "error"),
            finding("doctor.provider.environment.unknown"),
            finding("doctor.git.warn"),
        ),
    ],
)
def test_the_hosts_doctor_findings_are_judged_by_rule(result: dict[str, Any]) -> None:
    assert outcome_problem(DOCTOR, result) is None


@pytest.mark.parametrize(
    ("result", "named"),
    [
        (envelope("pass", finding("doctor.uv.fail", "error")), "verdict pass with error"),
        (envelope("fail", finding("doctor.git.warn")), "verdict fail with no error"),
        (envelope("fail"), "verdict fail with no error"),
        (envelope("pass", finding("doctor.made.up")), "doctor.made.up"),
        (envelope("pass", finding("doctor.uv.pass")), "doctor.uv.pass"),
        (envelope("pass", finding("recheck.stray_file")), "recheck.stray_file"),
    ],
)
def test_a_wrong_verdict_or_a_finding_outside_the_rule_fails(result: dict[str, Any], named: str) -> None:
    problem = outcome_problem(DOCTOR, result)

    assert problem is not None
    assert named in problem


def test_an_outcome_without_a_prefix_stays_literal() -> None:
    expected = ExpectedOutcome("ok", ("doctor.uv.fail",), verdict="fail")

    assert outcome_problem(expected, envelope("fail", finding("doctor.uv.fail", "error"))) is None
    assert outcome_problem(expected, envelope("fail", finding("doctor.git.warn"))) is not None
