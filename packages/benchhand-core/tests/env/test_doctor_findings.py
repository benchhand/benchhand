# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""One finding per doctor check that isn't ``pass`` or ``skip`` (spec 009, FR-009, FR-021, FR-063; bead bhn-xl9n)."""

from __future__ import annotations

import pytest
from benchhand_contracts import Finding
from benchhand_contracts.models.env.doctor_schema import CheckStatus, DoctorCheck
from benchhand_core import codes
from benchhand_core.env.findings import doctor_findings

FIX = "Run benchhand setup."


def check(check_id: str, status: CheckStatus, *, required: bool) -> DoctorCheck:
    return DoctorCheck(
        id=check_id,
        title="Title",
        owner="cli",
        required=required,
        status=status,
        reason="Because." if status in (CheckStatus.skip, CheckStatus.unknown) else None,
        fix=FIX if status in (CheckStatus.warn, CheckStatus.fail, CheckStatus.unknown) else None,
    )


@pytest.mark.parametrize(
    ("status", "required", "severity"),
    [
        (CheckStatus.fail, True, "error"),
        (CheckStatus.fail, False, "warning"),
        (CheckStatus.warn, True, "warning"),
        (CheckStatus.warn, False, "warning"),
        (CheckStatus.unknown, True, "warning"),
        (CheckStatus.unknown, False, "warning"),
    ],
)
def test_the_severity_of_each_status(status: CheckStatus, required: bool, severity: str) -> None:
    (found,) = doctor_findings([check("provider.environment.kernel_cadquery", status, required=required)])
    assert found.code == f"doctor.provider.environment.{status.value}"
    expected = (severity, "provider.environment.kernel_cadquery", FIX)
    assert (found.severity.value, found.subject, found.action) == expected


def test_pass_and_skip_have_no_finding() -> None:
    checks = [check("a", CheckStatus.pass_, required=True), check("b", CheckStatus.skip, required=True)]
    assert doctor_findings(checks) == []


def test_a_place_copies_its_location_and_not_its_message() -> None:
    place = Finding.model_validate(
        {
            "code": "settings.parse_error",
            "severity": "error",
            "message": "other",
            "subject": "benchhand.toml",
            "host_path": "~/.config/benchhand/benchhand.toml",
            "line": 3,
            "column": 7,
        }
    )
    (found,) = doctor_findings([check("config", CheckStatus.fail, required=True)], {"config": place})
    assert (found.host_path, found.line, found.column) == ("~/.config/benchhand/benchhand.toml", 3, 7)
    assert found.message == "Title: fail."


@pytest.mark.parametrize(
    ("check_id", "code"),
    [
        ("uv", "doctor.uv.warn"),
        ("git", "doctor.git.warn"),
        ("host.claude_code_project", "doctor.host.warn"),
        ("provider.manifests", "doctor.provider.manifests.warn"),
        ("provider.manifest.kernel_cadquery", "doctor.provider.manifest.warn"),
        ("provider.environment.kernel_cadquery", "doctor.provider.environment.warn"),
        ("doctor_source_3_x", "doctor.doctor_source.warn"),
        ("something.else", "doctor.check.warn"),
    ],
)
def test_each_code_is_a_registered_literal_and_a_provider_check_has_its_family_s_code(
    check_id: str, code: str
) -> None:
    (found,) = doctor_findings([check(check_id, CheckStatus.warn, required=False)])
    assert (found.code, found.subject) == (code, check_id)
    assert code in codes.CODES
