# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``checks.json`` a build writes is checked against the published ``store/checks`` schema first (bead
bhn-fl8jn): the generated model leaves out the schema's ``dependentRequired``, so a ``limit`` with no ``measured``
passes the model and only the schema refuses it."""

from __future__ import annotations

import json
from pathlib import Path

import pygit2
import pytest
from benchhand_contracts import Finding
from benchhand_contracts.models.common.quantity_schema import Units
from benchhand_contracts.models.process.check_result_schema import (
    CheckResult,
    CheckResultComparison,
    CheckResultLimit,
    CheckResultMeasured,
    CheckResultMilestone,
    CheckResultStatus,
)
from benchhand_core.kernel.build_job import _checks_bytes
from benchhand_core.project.job import Job


def _job(folder: Path) -> Job:
    return Job("job", folder, "v1", pygit2.Oid(hex="a" * 40), folder, {}, (0, 0))


def _result(*, measured: bool) -> CheckResult:
    return CheckResult(
        milestone=CheckResultMilestone.build,
        check="mass_target",
        subject="LMP-0004",
        status=CheckResultStatus.pass_,
        message="the mass is within its band",
        measured=CheckResultMeasured(quantity="mass", value=10.0, unit=Units.g) if measured else None,
        limit=CheckResultLimit(
            quantity="mass", comparison=CheckResultComparison.within, lower=9.0, upper=11.0, unit=Units.g
        ),
    )


def test_a_limit_with_no_measured_value_is_refused_and_never_becomes_bytes(tmp_path: Path) -> None:
    refused = _checks_bytes(_job(tmp_path), [_result(measured=False)], {})

    assert isinstance(refused, Finding)
    assert (refused.code, refused.path) == ("build.checks_invalid", "checks.json")
    assert refused.pointer == "/checks/0"
    assert (
        refused.message == "the build's checks break their contract at /checks/0: dependentRequired isn't met"
    )


def test_a_limit_beside_its_measured_value_is_written(tmp_path: Path) -> None:
    data = _checks_bytes(_job(tmp_path), [_result(measured=True)], {})

    assert isinstance(data, bytes)
    [written] = json.loads(data)["checks"]
    assert (written["measured"]["value"], written["limit"]["lower"], written["limit"]["upper"]) == (
        10.0,
        9.0,
        11.0,
    )


def _with(result: CheckResult, **changes: object) -> CheckResult:
    return result.model_copy(update=changes)


def _limited(comparison: CheckResultComparison, **bounds: float) -> CheckResult:
    limit = CheckResultLimit(quantity="mass", comparison=comparison, unit=Units.g, **bounds)
    return _with(_result(measured=True), limit=limit)


@pytest.mark.parametrize(
    ("name", "broken", "pointer"),
    [
        (
            "not_applicable with no reason",
            _with(_result(measured=True), status=CheckResultStatus.not_applicable),
            "/checks/1",
        ),
        (
            "within with no upper",
            _limited(CheckResultComparison.within, lower=9.0),
            "/checks/1/limit",
        ),
        ("at_least with no value", _limited(CheckResultComparison.at_least), "/checks/1/limit"),
    ],
)
def test_a_result_the_model_lets_through_but_the_schema_refuses_is_never_written(
    tmp_path: Path, name: str, broken: CheckResult, pointer: str
) -> None:
    """The schema's ``if`` and ``then`` are as absent from the generated model as its ``dependentRequired``."""
    refused = _checks_bytes(_job(tmp_path), [_result(measured=True), broken], {})

    assert isinstance(refused, Finding), name
    assert (refused.code, refused.pointer) == ("build.checks_invalid", pointer)


def test_a_refusal_no_schema_keyword_made_gives_the_rule_it_broke_not_an_empty_keyword(
    tmp_path: Path,
) -> None:
    """A NaN has no schema path, as no keyword judges it: the message names the rule instead (review r1 of PR #1579,
    bead bhn-po3d4), and quotes nothing."""
    nan = _result(measured=True).model_copy(
        update={"measured": CheckResultMeasured(quantity="mass", value=float("nan"), unit=Units.g)}
    )

    refused = _checks_bytes(_job(tmp_path), [nan], {})

    assert isinstance(refused, Finding)
    assert (refused.code, refused.pointer) == ("build.checks_invalid", "/checks/0/measured/value")
    assert refused.message == (
        "the build's checks break their contract at /checks/0/measured/value: "
        "NaN and Infinity are not JSON numbers"
    )
