# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The docs and specs cite docs/contract/flow.md by heading anchor: a line number goes stale when the contract
gains or loses a line, and a heading anchor survives it."""

from __future__ import annotations

import re
from pathlib import Path

from capability_catalogue.checks import heading_section

REPO_ROOT = Path(__file__).resolve().parent.parent
FLOW = REPO_ROOT / "docs" / "contract" / "flow.md"
CITATION_ROOTS = ("docs", "specs", "tools/eval/inventory/bindings")
LINE_CITATION = re.compile(r"contract/flow\.md:[0-9]")
ANCHOR_CITATION = re.compile(r"contract/flow\.md#([A-Za-z0-9_-]+)")


def _cited_files() -> list[Path]:
    files = [
        path
        for root in CITATION_ROOTS
        for path in (REPO_ROOT / root).rglob("*")
        if path.suffix in {".md", ".yaml"} and path != FLOW and "generated" not in path.parts
    ]
    assert files, "no document to check"
    return files


def test_no_doc_or_spec_cites_flow_md_by_line_number() -> None:
    cited = sorted(
        f"{path.relative_to(REPO_ROOT)}:{number}"
        for path in _cited_files()
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1)
        if LINE_CITATION.search(line)
    )
    assert cited == []


def test_every_anchor_citation_of_flow_md_names_a_heading_of_it() -> None:
    anchors = {
        match
        for path in _cited_files()
        for match in ANCHOR_CITATION.findall(path.read_text(encoding="utf-8"))
    }
    assert "decided-2026-11-27-one-transition-tool" in anchors
    assert sorted(anchor for anchor in anchors if heading_section(FLOW, anchor) is None) == []
