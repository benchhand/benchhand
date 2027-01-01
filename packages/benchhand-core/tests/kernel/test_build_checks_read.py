# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What a finished build's checks say in ``jobs.result`` (bead bhn-69j78): a job that succeeded means only that the
build ran, so the verdict is its checks', and each failing check is an error."""

from __future__ import annotations

from typing import Any

from benchhand_contracts.models.envelope.envelope_schema import Verdict
from benchhand_core.kernel.build_checks_read import CHECK_FAILED, CHECKS_COUNTED, FAILS_NAMED, checks_read
from benchhand_core.record.finding import Severity

JOB = "01JH0000000000000000000001"


def check(status: str, subject: str = "LMP-0001", milestone: str = "build") -> dict[str, Any]:
    return {
        "milestone": milestone,
        "check": "fdm.min_feature",
        "subject": subject,
        "status": status,
        "message": "m",
    }


def test_a_failing_check_reads_fail_with_an_error_naming_it_and_the_counts() -> None:
    read = checks_read(
        JOB, [check("pass"), check("fail", "LMP-0004"), check("unknown"), check("not_applicable")]
    )

    assert read.verdict is Verdict.fail
    (failed, counted) = read.findings
    assert (failed.code, failed.severity, failed.subject) == (
        CHECK_FAILED,
        Severity.error,
        "fdm.min_feature/LMP-0004",
    )
    assert failed.path == f".benchhand/tmp/job-{JOB}/checks.json"
    assert counted.code == CHECKS_COUNTED
    assert "4 build checks: 1 fail, 1 unknown, 1 pass, 1 not_applicable" in counted.message


def test_the_verdict_is_never_stronger_than_its_weakest_judged_check() -> None:
    assert checks_read(JOB, [check("pass"), check("warn")]).verdict is Verdict.unknown
    assert checks_read(JOB, [check("pass"), check("not_applicable")]).verdict is Verdict.pass_
    assert checks_read(JOB, [check("not_applicable")]).verdict is Verdict.not_assessed
    assert checks_read(JOB, []).verdict is Verdict.not_assessed


def test_only_the_build_milestone_counts() -> None:
    read = checks_read(JOB, [check("pass"), check("fail", milestone="release")])

    assert read.verdict is Verdict.pass_
    assert [each.code for each in read.findings] == [CHECKS_COUNTED]


def test_past_the_cap_the_failures_are_counted_and_the_first_named() -> None:
    read = checks_read(JOB, [check("fail", f"P-{n:03d}") for n in range(FAILS_NAMED + 5)])

    assert sum(each.code == CHECK_FAILED for each in read.findings) == FAILS_NAMED
    assert (
        f"the first {FAILS_NAMED} of the {FAILS_NAMED + 5} that fail are named" in read.findings[-1].message
    )
