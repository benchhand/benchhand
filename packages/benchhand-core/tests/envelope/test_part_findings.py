# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The interference and build-error findings name the blocking detail in the short result (spec 008 FR-010,
FR-011, FR-036; IR-200's envelope part; bhn-9mh; quickstart.md scenario 2; SC-002)."""

from __future__ import annotations

import pytest
from benchhand_contracts import violations
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_core.envelope import ResultParts, build, build_error_finding, interference_finding
from benchhand_core.record.finding import Finding, Severity, info

FINDING_ID = "https://benchhand.github.io/benchhand/contracts/common/finding.schema.json"
MODEL_FILE = "design/parts/LMP-0002/model.py"


def overlap() -> Finding:
    """The interference fixture: an undeclared overlap of 4.5 mm³ between two parts."""
    return interference_finding(
        code="check.interference", first="LMP-0002", second="LMP-0003", overlap_mm3=4.5
    )


def failed_fillet(line: int | None = 42, model_file: str | None = MODEL_FILE) -> Finding:
    """The build-error fixture: a fillet that fails at line 42 of a part's model."""
    return build_error_finding(
        code="build.failed",
        part="LMP-0002",
        error_text="Standard_Failure: BRep_API: command not done",
        model_file=model_file,
        line=line,
    )


def test_interference_names_both_parts_and_the_overlap_and_subjects_the_first() -> None:
    found = overlap()
    assert found.subject == "LMP-0002"
    assert found.severity == Severity.error
    assert found.message == "LMP-0002 interferes with LMP-0003 by 4.5 mm³"
    assert found.measured is not None
    assert (found.measured.value, found.measured.units.value) == (4.5, "mm3")


def test_interference_finding_validates_against_the_finding_contract() -> None:
    assert violations(FINDING_ID, overlap().model_dump(mode="json", exclude_none=True)) == []


def test_the_short_result_leads_with_the_interference_and_its_guidance_names_the_part_and_the_overlap() -> (
    None
):
    envelope = build(
        ResultParts(
            status=EnvelopeStatus.error,
            findings=[info("check.pairs", "hw/checks.json", "30 pairs checked"), overlap()],
        )
    )
    assert envelope.findings[0].subject == "LMP-0002"
    assert envelope.guidance is not None
    assert "LMP-0002" in envelope.guidance
    assert "LMP-0003 by 4.5 mm³" in envelope.guidance


def test_build_error_names_the_part_the_model_file_and_the_line() -> None:
    found = failed_fillet()
    assert (found.subject, found.path, found.line) == ("LMP-0002", MODEL_FILE, 42)
    assert found.severity == Severity.error
    assert found.message == "LMP-0002 failed to build: Standard_Failure: BRep_API: command not done"
    assert violations(FINDING_ID, found.model_dump(mode="json", exclude_none=True)) == []


def test_the_build_error_guidance_names_its_path_and_line() -> None:
    envelope = build(ResultParts(status=EnvelopeStatus.error, findings=[failed_fillet()]))
    assert envelope.guidance is not None
    assert 'on "LMP-0002" at "design/parts/LMP-0002/model.py:42"' in envelope.guidance


def test_a_build_error_the_kernel_cannot_place_has_the_part_and_no_path_or_line() -> None:
    found = failed_fillet(line=None, model_file=None)
    assert (found.subject, found.path, found.line) == ("LMP-0002", None, None)
    assert violations(FINDING_ID, found.model_dump(mode="json", exclude_none=True)) == []


def test_a_build_error_with_a_file_and_no_line_names_the_file_only() -> None:
    found = failed_fillet(line=None)
    assert (found.path, found.line) == (MODEL_FILE, None)


def test_a_traceback_is_one_line_cut_to_the_quote_bound() -> None:
    found = build_error_finding(
        code="build.failed",
        part="LMP-0002",
        error_text="Traceback (most recent call last):\n  File model.py, line 42\n" + "x" * 500,
        model_file=MODEL_FILE,
        line=42,
    )
    assert "\n" not in found.message
    assert found.message.startswith(
        "LMP-0002 failed to build: Traceback (most recent call last): File model.py"
    )
    assert len(found.message) <= len("LMP-0002 failed to build: ") + 200
    assert found.message.endswith("…")


def test_a_line_without_its_file_is_refused_by_the_finding_contract() -> None:
    with pytest.raises(ValueError):
        failed_fillet(model_file=None)
