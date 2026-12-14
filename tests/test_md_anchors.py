# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""tools/anchors: the heading anchors GitHub gives, which the catalogue and the specs checkers share."""

from __future__ import annotations

from pathlib import Path

import capability_catalogue.checks as catalogue_checks
import capability_specs.checks as specs_checks
import md_anchors
import pytest

# The anchors below are the ones GitHub renders for these headings.
DOCUMENT = """\
# Title
## [Scope](reference.md)
## ![logo](logo.png) *Rules* and `code_span`
## Snake_case and __bold__ words
## <b>Tagged</b> and [ref link][ref]
## Trailing hashes ##
## C#
~~~
## In a tilde fence
~~~
````
## In a long fence
```
## Still in the long fence
````
   ## Indented three
    ## Indented four is code
"""


def test_a_heading_takes_the_anchor_of_its_rendered_text() -> None:
    assert [heading.anchor for heading in md_anchors.headings(DOCUMENT)] == [
        "title",
        "scope",
        "logo-rules-and-code_span",
        "snake_case-and-bold-words",
        "tagged-and-ref-link",
        "trailing-hashes",
        "c",
        "indented-three",
    ]


def test_a_link_target_makes_no_anchor() -> None:
    anchors = md_anchors.anchors("## [Scope](reference.md)\n")
    assert anchors == {"scope"}


@pytest.mark.parametrize("fence", ["```", "~~~", "````", "   ~~~ text"])
def test_a_heading_inside_a_fence_makes_no_anchor(fence: str) -> None:
    closing = fence.strip()[0] * 4
    assert md_anchors.anchors(f"# Real\n{fence}\n## Hidden\n{closing}\n## After\n") == {"real", "after"}


def test_a_fence_is_closed_by_its_own_mark_only() -> None:
    text = "~~~\n```\n## Hidden\n```\n~~~\n## Shown\n"
    assert md_anchors.anchors(text) == {"shown"}


def test_a_repeated_slug_takes_the_next_suffix_nobody_holds() -> None:
    headings = md_anchors.headings("# Gate-1\n# Gate\n# Gate\n# Gate\n")
    assert [heading.anchor for heading in headings] == ["gate-1", "gate", "gate-2", "gate-3"]


def test_a_section_runs_to_the_next_heading_of_its_level_or_higher() -> None:
    text = "# A\n## B\ntext\n### C\n## D\n# E\n"
    assert md_anchors.section(text, "b") == ["## B", "text", "### C"]
    assert md_anchors.section(text, "e") == ["# E"]
    assert md_anchors.section(text, "missing") is None


def test_both_checkers_resolve_anchors_with_the_shared_resolver() -> None:
    assert specs_checks.anchors is md_anchors.anchors
    assert catalogue_checks.section is md_anchors.section


def test_the_catalogue_checker_follows_the_shared_resolver(tmp_path: Path) -> None:
    page = tmp_path / "page.md"
    page.write_text(
        "# Gate-1\n## Gate\n~~~\n## Hidden\n~~~\n## Gate\n## [Scope](reference.md)\n", encoding="utf-8"
    )
    found = {
        anchor: catalogue_checks.heading_section(page, anchor) is not None
        for anchor in ("gate-1", "gate", "gate-2", "hidden", "scope", "scopereferencemd")
    }
    assert found == {
        "gate-1": True,
        "gate": True,
        "gate-2": True,
        "hidden": False,
        "scope": True,
        "scopereferencemd": False,
    }
