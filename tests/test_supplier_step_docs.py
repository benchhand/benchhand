# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Bead bhn-1fn: the docs warn before a supplier STEP file is committed, and state the policy."""

from __future__ import annotations

import re
from pathlib import Path

DOCS = Path(__file__).resolve().parents[1] / "docs"
ADR = (DOCS / "adr" / "0023-storage-layout.md").read_text(encoding="utf-8")
NOTE = (DOCS / "design" / "shared-parts.md").read_text(encoding="utf-8")


def _section(text: str, heading: str) -> str:
    match = re.search(rf"^## {re.escape(heading)}\n(.*?)(?=^## |\Z)", text, re.S | re.M)
    assert match, heading
    return match.group(1)


def test_the_layout_adr_warns_before_a_supplier_step_is_committed() -> None:
    bullet = next(line for line in ADR.splitlines() if line.startswith("- **A supplier STEP in `design/`"))
    assert "licence problem in a public repository" in bullet
    assert "Commit its bytes only where the supplier's terms allow it" in bullet
    assert "(../design/shared-parts.md#supplier-step-files)" in bullet


def test_the_design_note_carries_the_warning_and_the_policy() -> None:
    section = _section(NOTE, "Supplier STEP files")
    assert "**Warning: don't commit a supplier's STEP file to a public repository" in section
    assert "**Record the sha256 always.**" in section
    assert "**Commit the bytes only where the terms allow it.**" in section
    assert "`run` fails when a STEP frozen as required evidence is missing or changed" in section
    assert "**The user approves each download**" in section


def test_the_design_note_states_the_library_first_sourcing_rule() -> None:
    section = _section(NOTE, "Supplier STEP files")
    assert "**Source a part from a library first.**" in section
    order = [line for line in section.splitlines() if re.match(r"^[1-4]\. ", line)]
    assert [line.split()[1] for line in order] == ["the", "the", "open", "a"]
    assert "bd_warehouse" in order[0]
    assert "Fasteners" in order[1]
    assert "supplier datasheet or STEP" in order[3]


def test_both_docs_warn_that_ignoring_a_step_in_design_does_not_keep_it_out_of_a_seal() -> None:
    section = _section(NOTE, "Supplier STEP files")
    adr_bullet = next(
        line for line in ADR.splitlines() if line.startswith("- **A supplier STEP in `design/`")
    )
    for text in (section, adr_bullet):
        assert "`.benchhand/sealed/versions/<V>/record/`" in text
        assert "`storage/seal.py`" in text
        assert "whatever `.gitignore` says" in text
        assert "outside `design/` and out of commits" in text
        assert "without an `artifact`" in text
        assert "`contracts/record/part.tsp`" in text
        assert "don't publish a snapshot that already contains the file" in text.lower()
