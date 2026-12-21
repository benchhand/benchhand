# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""No document cites docs/contract/flow.md by line number: the line goes stale when the contract gains or loses a
line. The capability catalogue and the capability specs check their own pointers (heading anchors resolve, line
pointers are refused), so this one check covers the rest, the docs and the SpecKit specs outside docs/specs/."""

from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
FLOW = REPO_ROOT / "docs" / "contract" / "flow.md"
CITATION_ROOTS = ("docs", "specs")
LINE_CITATION = re.compile(r"contract/flow\.md:[0-9]")


def test_no_doc_or_spec_cites_flow_md_by_line_number() -> None:
    files = [
        path
        for root in CITATION_ROOTS
        for path in (REPO_ROOT / root).rglob("*")
        if path.suffix in {".md", ".yaml"} and path != FLOW and "generated" not in path.parts
    ]
    assert files, "no document to check"
    cited = sorted(
        f"{path.relative_to(REPO_ROOT)}:{number}"
        for path in files
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1)
        if LINE_CITATION.search(line)
    )
    assert cited == []
