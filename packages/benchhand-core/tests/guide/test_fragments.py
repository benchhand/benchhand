# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Guide fragments read by name from the package resources, and each package file reported (spec 008, B5; FR-050,
FR-052; ADR-0026)."""

from __future__ import annotations

import hashlib
import os
from collections.abc import Callable
from importlib.resources import files
from pathlib import Path
from typing import NamedTuple

import pytest
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_core.guide import fragments
from benchhand_core.guide.fragments import (
    FRAGMENT_INVALID,
    SHIPPED_FLOW,
    FragmentInvalid,
    GuidePackage,
    GuideReader,
    resolve,
    section,
    slug,
)
from benchhand_core.middleware.containment import NamedRoot
from benchhand_core.middleware.step import ReportedInput

SECRET = "outside-secret.md"
"""The name of a file outside the guide folder, which no fragment name may reach."""
SECRET_TEXT = "## Part unit\n\nSECRET CONTENT\n"

PARTS = """\
# Parts

Pick the parts.

## Part unit: the loop!

Design one part.

```text
# not a heading
## Light review
```

### Inner

Inner text.

## Light review

Review it.
"""

TOOLS = """\
# Tools

## flow.guide

Call it first.

## record.read

Read the record.
"""


class Tree(NamedTuple):
    package: Path
    guides: Path
    outside: Path


@pytest.fixture
def tree(tmp_path: Path) -> Tree:
    package = tmp_path / "package"
    guides = package / "flow" / "data" / "guides"
    guides.mkdir(parents=True)
    (package / "flow" / "data" / "flow.toml").write_text("stages = []\n", encoding="utf-8")
    (guides / "parts.md").write_text(PARTS, encoding="utf-8")
    (guides / "tools.md").write_text(TOOLS, encoding="utf-8")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / SECRET).write_text(SECRET_TEXT, encoding="utf-8")
    return Tree(package=package, guides=guides, outside=outside)


def reader(tree: Tree, sink: Callable[[ReportedInput], None] | None = None) -> GuideReader:
    return GuideReader(GuidePackage(root=tree.package), sink or (lambda _read: None), ())


def refused(call: Callable[[], object], tree: Tree) -> FragmentInvalid:
    """The refusal ``call`` raises, checked to be an ``error`` with the guide code that quotes no host path and
    no outside content."""
    with pytest.raises(FragmentInvalid) as caught:
        call()
    failure = caught.value
    assert failure.status is EnvelopeStatus.error
    assert failure.finding.code == FRAGMENT_INVALID
    dumped = failure.finding.model_dump_json()
    assert str(tree.package.parent) not in dumped
    assert "SECRET" not in dumped
    return failure


def test_resolves_file_and_heading(tree: Tree) -> None:
    target = resolve("guides/parts.md#part-unit-the-loop")
    assert (target.file, target.anchor) == ("parts.md", "part-unit-the-loop")
    assert resolve("guides/sub/parts.md").anchor is None
    assert slug("Part unit: the loop!") == "part-unit-the-loop"
    assert slug("  Snake_case and-dash  ") == "snake_case-and-dash"

    guide = reader(tree)
    section = guide.fragment("guides/parts.md#part-unit-the-loop")
    # From the heading to the next heading of the same level, through the fenced block and the deeper heading.
    assert section == PARTS[PARTS.index("## Part unit") : PARTS.index("## Light review\n\nReview")]
    assert guide.fragment("guides/parts.md#light-review") == "## Light review\n\nReview it.\n"
    assert guide.fragment("guides/parts.md#inner") == "### Inner\n\nInner text.\n\n"
    assert guide.fragment("guides/parts.md#parts") == PARTS
    assert guide.fragment("guides/parts.md") == PARTS
    assert guide.tool_note("flow.guide") == "## flow.guide\n\nCall it first.\n\n"


def test_the_first_of_two_headings_with_one_slug_is_the_one_an_anchor_names(tree: Tree) -> None:
    (tree.guides / "twice.md").write_text(
        "# Top\n\n## Same\n\nFirst.\n\n## Same!\n\nSecond.\n", encoding="utf-8"
    )
    assert reader(tree).fragment("guides/twice.md#same") == "## Same\n\nFirst.\n\n"


@pytest.mark.parametrize(
    "fragment",
    [
        pytest.param("guides/../../../../outside/" + SECRET, id="dot-dot-under-guides"),
        pytest.param("../outside/" + SECRET, id="dot-dot"),
        pytest.param("guides/./parts.md", id="dot-part"),
        pytest.param("/srv/" + SECRET, id="absolute"),
        pytest.param("guides/", id="no-file"),
    ],
)
def test_a_climbing_or_absolute_fragment_name_is_refused(tree: Tree, fragment: str) -> None:
    reads: list[ReportedInput] = []
    refused(lambda: reader(tree, reads.append).fragment(fragment), tree)
    refused(lambda: resolve(fragment), tree)
    assert reads == []


def test_an_absolute_name_to_a_real_guide_file_is_refused(tree: Tree) -> None:
    refused(lambda: reader(tree).fragment(str(tree.guides / "parts.md")), tree)


def test_a_guide_path_that_is_not_a_file_is_refused(tree: Tree) -> None:
    (tree.guides / "folder.md").mkdir()
    refused(lambda: reader(tree).fragment("guides/folder.md"), tree)


def test_missing_heading_refused(tree: Tree) -> None:
    guide = reader(tree)
    refused(lambda: guide.fragment("guides/parts.md#no-such-heading"), tree)
    # A heading-like line inside a fenced block is no heading.
    (tree.guides / "fenced.md").write_text("# Top\n\n```\n## Hidden\n```\n", encoding="utf-8")
    refused(lambda: guide.fragment("guides/fenced.md#hidden"), tree)
    refused(lambda: guide.tool_note("job.run"), tree)


FENCED = {
    "backtick": "```\n## Hidden\n```\n",
    "tilde": "~~~\n## Hidden\n~~~\n",
    "backtick indented two spaces": "  ```text\n## Hidden\n  ```\n",
    "tilde indented three spaces": "   ~~~~ yaml\n## Hidden\n   ~~~~\n",
    "closed by a longer run": "```\n## Hidden\n`````\n",
    "four backticks with a three-backtick line inside": "````\n```\n## Hidden\n```\n````\n",
    "tilde with backticks inside": "~~~\n```\n## Hidden\n```\n~~~\n",
    "backtick with tildes inside": "```\n~~~\n## Hidden\n~~~\n```\n",
    "a close with text after it is no close": "```\n``` text\n## Hidden\n```\n",
    "never closed": "```\n## Hidden\n",
}


@pytest.mark.parametrize("case", FENCED.keys())
def test_a_heading_like_line_inside_any_fence_is_no_anchor(tree: Tree, case: str) -> None:
    (tree.guides / "fenced.md").write_text("# Top\n\n" + FENCED[case] + "\n## After\n", encoding="utf-8")
    guide = reader(tree)
    refused(lambda: guide.fragment("guides/fenced.md#hidden"), tree)


NOT_FENCED = {
    "indented four spaces": "    ```\n## Shown\n",
    "two backticks": "``\n## Shown\n",
    "backtick in a backtick info string": "``` a`b\n## Shown\n",
    "after a closed fence": "~~~\nx\n~~~\n## Shown\n",
}


@pytest.mark.parametrize("case", NOT_FENCED.keys())
def test_a_heading_after_a_line_that_opens_no_fence_is_an_anchor(case: str) -> None:
    assert section(NOT_FENCED[case], "shown") == "## Shown\n"


def test_a_section_does_not_end_at_a_heading_like_line_inside_a_fence() -> None:
    body = "".join(FENCED[case] + "\n" for case in FENCED if case != "never closed")
    text = "# Top\n\n## First\n\n" + body + "## After\n\nTail.\n"
    assert section(text, "first") == "## First\n\n" + body
    assert section(text, "after") == "## After\n\nTail.\n"


def test_missing_file_refused(tree: Tree) -> None:
    failure = refused(lambda: reader(tree).fragment("guides/gone.md#part-unit"), tree)
    assert "ENOENT" in failure.finding.message
    (tree.guides / "tools.md").unlink()
    refused(lambda: reader(tree).tool_note("flow.guide"), tree)


def test_a_file_that_is_not_utf8_text_is_refused(tree: Tree) -> None:
    (tree.guides / "binary.md").write_bytes(b"\xff\xfe")
    refused(lambda: reader(tree).fragment("guides/binary.md"), tree)


def test_a_guide_name_that_names_a_fifo_is_refused_without_blocking(tree: Tree) -> None:
    os.mkfifo(tree.guides / "pipe.md")  # reading a FIFO with no writer would block
    refused(lambda: reader(tree).fragment("guides/pipe.md"), tree)


def test_a_guide_file_past_the_byte_cap_is_refused(tree: Tree, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fragments, "MAX_GUIDE_BYTES", 64)
    (tree.guides / "big.md").write_text("## Big\n\n" + "x" * 64, encoding="utf-8")
    refused(lambda: reader(tree).fragment("guides/big.md"), tree)


def test_a_guide_name_that_is_a_link_to_a_regular_file_is_read(tree: Tree) -> None:
    (tree.guides / "linked.md").symlink_to(tree.guides / "parts.md")
    assert reader(tree).fragment("guides/linked.md#light-review") == "## Light review\n\nReview it.\n"


def test_package_reads_reported(tree: Tree) -> None:
    reads: list[ReportedInput] = []
    guide = reader(tree, reads.append)
    assert guide.flow() == b"stages = []\n"
    guide.fragment("guides/parts.md#light-review")
    guide.fragment("guides/parts.md#inner")
    guide.tool_note("flow.guide")
    guide.tool_note("record.read")

    def digest(path: Path) -> str:
        return hashlib.sha256(path.read_bytes()).hexdigest()

    assert reads == [
        ReportedInput(
            NamedRoot.package, "flow/data/flow.toml", digest(tree.package / "flow" / "data" / "flow.toml")
        ),
        ReportedInput(NamedRoot.package, "flow/data/guides/parts.md", digest(tree.guides / "parts.md")),
        ReportedInput(NamedRoot.package, "flow/data/guides/tools.md", digest(tree.guides / "tools.md")),
    ]


def test_the_shipped_flow_is_read_and_reported() -> None:
    # Main ships no guide file yet (bead bhn-635k adds them), so only the shipped flow is read for real here.
    reads: list[ReportedInput] = []
    shipped = GuidePackage.shipped()
    assert shipped.flow == SHIPPED_FLOW
    data = GuideReader(shipped, reads.append, ()).flow()
    assert data == (files("benchhand_core.flow") / "data" / "flow.toml").read_bytes()
    assert reads == [ReportedInput(NamedRoot.package, SHIPPED_FLOW, hashlib.sha256(data).hexdigest())]
