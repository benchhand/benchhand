# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What an expression reads, by its member selections (`cel.reads`): how the flow engine tells that a refused rule
reads the open profile findings (spec 001, FR-059), whatever the rule's spacing."""

from __future__ import annotations

import pytest
from benchhand_core.cel.reads import reads

FINDINGS = ("record", "profile", "findings")


@pytest.mark.parametrize(
    "expression",
    [
        "record.profile.findings.size() == 0",
        "record .profile .findings.size() == 0",
        "record.profile\n  // the open findings\n  .findings.size() == 0",
        "record.interfaces.present && size(record.profile.findings) == 0",
        "record.profile.findings[0].code == 'x'",
        "has(record.profile.findings)",
        "record.profile == other",
        "record == other",
        ".record.profile.findings.size() == 0",
        "has(.record.profile.findings)",
        "!has(.record.profile.findings)",
        "[1].exists(x, record.profile.findings.size() == x)",
    ],
)
def test_a_selection_of_the_findings_or_what_holds_them_reads_them(expression: str) -> None:
    assert reads(expression, FINDINGS)


@pytest.mark.parametrize(
    "expression",
    [
        "record.requirements.size() > 0 && record.interfaces.present",
        "'record.profile.findings' == name",
        "other.record.profile.findings.size() == 0",
        "items.exists(record, record.profile.findings.size() == 0)",
        "record.profile.answers.size() == 0",
    ],
)
def test_text_that_only_looks_like_the_findings_doesnt_read_them(expression: str) -> None:
    assert not reads(expression, FINDINGS)


def test_text_that_doesnt_parse_reads_everything() -> None:
    assert reads("record.profile.(", FINDINGS)
