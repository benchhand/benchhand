# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The release gate's veraPDF run, without veraPDF (bead bhn-hdcaj.31): the pinned downloads and the reading of a
veraPDF report. The run itself is ``packages/benchhand-core/tests/drawing/test_verapdf.py`` (``task verapdf``).

The reports below are cut from real veraPDF 1.30.4 output (``--format json``), one for a compliant file and one for
a PDF that has no PDF/A identification."""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

import pytest
from install_verapdf import Download, InstallError, fetch, read_pins
from pins.entries import find_pin_files
from pins.entries import read_pins as read_download_pins
from verapdf_check import PDF_A_3A, PDF_UA_1, failures

ROOT = Path(__file__).resolve().parents[1]
PIN_FILE = ROOT / "tools" / "ci" / "verapdf-pins.toml"
VERSION = "1.30.4"
PDF = Path("/work/BRK-0001.pdf")


def _report(
    profile: str = "PDF/A-3a validation profile",
    rules: list[dict[str, Any]] | None = None,
    **changes: Any,
) -> str:
    failed = rules or []
    result: dict[str, Any] = {
        "details": {
            "passedRules": 155 - len(failed),
            "failedRules": len(failed),
            "passedChecks": 7398,
            "failedChecks": len(failed),
            "ruleSummaries": failed,
        },
        "jobEndStatus": "normal",
        "profileName": profile,
        "statement": "PDF file is compliant with Validation Profile requirements.",
        "compliant": not failed,
    }
    report: dict[str, Any] = {
        "buildInformation": {
            "releaseDetails": [{"id": "core", "version": VERSION}, {"id": "apps", "version": VERSION}]
        },
        "jobs": [{"itemDetails": {"name": str(PDF), "size": 30117}, "validationResult": [result]}],
        "batchSummary": {"totalJobs": 1, "outOfMemory": 0, "veraExceptions": 0, "failedParsingJobs": 0},
    }
    for path, value in changes.items():
        target: Any = report
        *parents, last = path.split("__")
        for step in parents:
            target = target[int(step)] if step.isdigit() else target[step]
        target[int(last) if last.isdigit() else last] = value
    return json.dumps({"report": report})


IDENTIFICATION_RULE = {
    "ruleStatus": "FAILED",
    "specification": "ISO 19005-3:2012",
    "clause": "6.6.4",
    "testNumber": 1,
    "status": "failed",
    "failedChecks": 1,
    "description": "The PDF/A version and conformance level of a file shall be specified using the PDF/A Identification extension schema",
    "checks": [],
}


def test_a_compliant_report_for_the_profile_has_no_failure() -> None:
    assert failures(_report(), PDF, PDF_A_3A, VERSION) == []
    assert failures(_report("PDF/UA-1 validation profile"), PDF, PDF_UA_1, VERSION) == []


def test_a_failed_rule_is_named_by_its_specification_clause_and_test() -> None:
    assert failures(_report(rules=[IDENTIFICATION_RULE]), PDF, PDF_A_3A, VERSION) == [
        "BRK-0001.pdf: PDF/A-3a: rule ISO 19005-3:2012 6.6.4-1 failed: The PDF/A version and conformance level "
        "of a file shall be specified using the PDF/A Identification extension schema"
    ]


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("", "veraPDF wrote no readable report"),
        ("not json", "veraPDF wrote no readable report"),
        ("[]", "veraPDF wrote no readable report"),
        ('{"report": {}}', "the report lacks a field this check reads"),
        (
            _report(jobs__0__itemDetails__name="/work/other.pdf"),
            "the report doesn't hold exactly one result for this file",
        ),
        (_report(jobs=[]), "the report doesn't hold exactly one result for this file"),
        (_report(batchSummary__failedParsingJobs=1), "veraPDF reports failedParsingJobs = 1"),
        (_report(batchSummary__veraExceptions=1), "veraPDF reports veraExceptions = 1"),
        (_report(batchSummary__outOfMemory=1), "veraPDF reports outOfMemory = 1"),
        (_report(buildInformation__releaseDetails=[]), "veraPDF is [], not the pinned 1.30.4"),
        (
            _report(buildInformation__releaseDetails=[{"id": "apps", "version": "1.28.2"}]),
            "veraPDF is ['1.28.2'], not the pinned 1.30.4",
        ),
        (
            _report("PDF/UA-1 validation profile"),
            "the report is not for the profile 'PDF/A-3a validation profile'",
        ),
        (
            _report(jobs__0__validationResult=[]),
            "the report is not for the profile 'PDF/A-3a validation profile'",
        ),
        (_report(jobs__0__validationResult__0__jobEndStatus="timeout"), "the job ended 'timeout'"),
        (
            _report(jobs__0__validationResult__0__compliant=False),
            "the file is not reported compliant, and no failed rule is named",
        ),
        (_report(jobs__0__validationResult__0__details__passedRules=0), "no rule was checked"),
        (_report(jobs__0__validationResult__0__details__passedRules=None), "no rule was checked"),
        (_report(jobs__0__validationResult__0__details=None), "the result lacks a field this check reads"),
    ],
)
def test_a_report_that_does_not_show_the_file_passing_is_a_failure_with_its_reason(
    text: str, reason: str
) -> None:
    """Each row is a report that must never read as a pass: no report, another file, version or profile, an
    incomplete job, a file that is not compliant with no rule named, and no rule checked."""
    assert failures(text, PDF, PDF_A_3A, VERSION) == [f"BRK-0001.pdf: PDF/A-3a: {reason}"]


# --- the pinned downloads -------------------------------------------------------------------------------------------

BYTES = b"installer bytes"
BYTES_SHA = "7e1b6a4d3b5c4b1f3a5d0b14d3a6a3a6f5f1d9f2a6b6b3c2d1e0f9a8b7c6d5e4"
"""A digest that is not the bytes' own."""


def _serving(data: bytes) -> Any:
    return lambda _url: io.BytesIO(data)


def test_a_download_whose_sha256_differs_from_its_pin_is_refused_and_not_kept(tmp_path: Path) -> None:
    target = tmp_path / "installer.zip"

    with pytest.raises(InstallError, match=r"hashes to e34210a6.*but the pin file says 7e1b6a4d"):
        fetch(Download("https://example.test/v.zip", BYTES_SHA), target, _serving(BYTES))

    assert not target.exists()


def test_a_download_with_its_pinned_sha256_is_kept(tmp_path: Path) -> None:
    target = tmp_path / "installer.zip"
    pin = Download(
        "https://example.test/v.zip", "e34210a6de4f653edf588301431c3d69a633638cbf587345cc50a7fed9f38f4c"
    )

    fetch(pin, target, _serving(BYTES))

    assert target.read_bytes() == BYTES


def test_the_pin_file_pins_veraPDF_and_a_jre_by_version_and_sha256() -> None:  # noqa: N802 - the tool's own name
    text = PIN_FILE.read_text(encoding="utf-8")
    pins = read_pins(text, "linux-x86_64")

    assert pins.version == "1.30.4"
    assert (
        pins.installer.url == "https://software.verapdf.org/rel/1.30/verapdf-greenfield-1.30.4-installer.zip"
    )
    assert pins.installer.sha256 == "04415ef3f149526a3048b9889723e81320ddf013bd891bcc7f0f297f3eadcc23"
    assert pins.jre.url.endswith("/jdk-21.0.13.1%2B2/OpenJDK21U-jre_x64_linux_hotspot_21.0.13.1_2.tar.gz")
    assert (
        read_pins(text, "linux-aarch64").jre.sha256
        == "52bc58323d9266538a6361a3cf8365fc1186dd9510d7f33f623681c4aabb7e72"
    )


def test_a_platform_with_no_jre_pin_is_refused() -> None:
    with pytest.raises(InstallError, match="no JRE is pinned for darwin-arm64"):
        read_pins(PIN_FILE.read_text(encoding="utf-8"), "darwin-arm64")


def test_task_pins_check_reads_the_three_downloads_of_the_pin_file() -> None:
    """``task pins-check`` and ``pins-refresh`` only keep a digest current when they find it."""
    assert ROOT / "tools" / "ci" / "verapdf-pins.toml" in find_pin_files(ROOT)
    pins = read_download_pins(PIN_FILE, PIN_FILE.read_text(encoding="utf-8"))
    assert sorted(pin.url.rsplit("/", 1)[1] for pin in pins) == [
        "OpenJDK21U-jre_aarch64_linux_hotspot_21.0.13.1_2.tar.gz",
        "OpenJDK21U-jre_x64_linux_hotspot_21.0.13.1_2.tar.gz",
        "verapdf-greenfield-1.30.4-installer.zip",
    ]
