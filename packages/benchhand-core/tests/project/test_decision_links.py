# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The slug of a decision's title and the rewrite of the Markdown links to a renamed decision file (design-v8.7 §5
Decisions, step 4; bead bhn-gp6tx.13), ported from ``flow/test_decision_update.py`` with the functions they test."""

from __future__ import annotations

import pytest
from benchhand_core.project.decision_links import MAX_SLUG, rewrite_links, slug_words

OLD, NEW = "decisions/DR-003-old.md", "decisions/DR-003-new.md"
FROM_DECISIONS = "decisions/DR-004-other.md"

FROM_PARTS = "parts/x.md"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        pytest.param(
            "see [a](DR-003-old.md) and [b](DR-003-old.md)",
            "see [a](DR-003-new.md) and [b](DR-003-new.md)",
            id="an-inline-link",
        ),
        pytest.param(
            "see [a](../decisions/DR-003-old.md#why)",
            "see [a](../decisions/DR-003-new.md#why)",
            id="an-anchor-fragment-is-kept",
        ),
        pytest.param("[a]: DR-003-old.md\n", "[a]: DR-003-new.md\n", id="a-reference-definition"),
        pytest.param(
            "```\n[x](DR-003-old.md)\n```\n[y](DR-003-old.md)",
            "```\n[x](DR-003-old.md)\n```\n[y](DR-003-new.md)",
            id="a-fenced-block-is-skipped",
        ),
        pytest.param(
            "a `[x](DR-003-old.md)` b [y](DR-003-old.md)",
            "a `[x](DR-003-old.md)` b [y](DR-003-new.md)",
            id="an-inline-code-span-is-skipped",
        ),
        pytest.param("[a](DR-003-other.md)", "[a](DR-003-other.md)", id="a-link-to-another-file"),
    ],
)
def test_rewrite_links_changes_the_links_to_the_old_name_only(text: str, expected: str) -> None:
    assert rewrite_links(text, FROM_DECISIONS, OLD, NEW) == expected


@pytest.mark.parametrize(
    "text",
    [
        "[a](DR-003-old.md.bak)",
        "plain DR-003-old.md mention",
        "[a](https://example.com/DR-003-old.md)",
        "[a](../parts/DR-003-old.md)",
    ],
)
def test_rewrite_links_leaves_what_is_not_a_link_to_the_old_name(text: str) -> None:
    assert rewrite_links(text, FROM_DECISIONS, OLD, NEW) == text


def test_rewrite_links_resolves_a_link_from_the_folder_of_its_own_document() -> None:
    """The same text is a link to the old decision from `parts/` only when it climbs to `decisions/`."""
    assert rewrite_links("[a](../decisions/DR-003-old.md)", FROM_PARTS, OLD, NEW) == (
        "[a](../decisions/DR-003-new.md)"
    )
    assert rewrite_links("[a](DR-003-old.md)", FROM_PARTS, OLD, NEW) == "[a](DR-003-old.md)"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        pytest.param(
            "\\[pins](DR-003-old.md) and [pins](DR-003-old.md)",
            "\\[pins](DR-003-old.md) and [pins](DR-003-new.md)",
            id="an-escaped-bracket-is-prose",
        ),
        pytest.param(
            "> [pins]: DR-003-old.md\n\nSee [the pins][pins].\n",
            "> [pins]: DR-003-new.md\n\nSee [the pins][pins].\n",
            id="a-reference-definition-in-a-block-quote",
        ),
        pytest.param(
            "[a](..%2Fdecisions%2FDR-003-old.md)",
            "[a](..%2Fdecisions%2FDR-003-new.md)",
            id="an-encoded-separator-keeps-its-folder-part",
        ),
        pytest.param(
            '<a href="DR-003-old.md">a</a> <DR-003-old.md> [b](DR-003-old.md "DR-003-old.md")',
            '<a href="DR-003-old.md">a</a> <DR-003-old.md> [b](DR-003-new.md "DR-003-old.md")',
            id="html-an-angle-text-and-a-title-stay",
        ),
        pytest.param(
            "<https://example.com/decisions/DR-003-old.md> and ![plan](DR-003-old.md?raw=1)",
            "<https://example.com/decisions/DR-003-old.md> and ![plan](DR-003-new.md?raw=1)",
            id="an-autolink-stays-and-an-image-changes",
        ),
        pytest.param(
            "- a\n\n  ``code [x](DR-003-old.md) ``\n\n  [y]:\n    DR-003-old.md\n",
            "- a\n\n  ``code [x](DR-003-old.md) ``\n\n  [y]:\n    DR-003-new.md\n",
            id="a-code-span-in-a-list-and-a-definition-on-its-next-line",
        ),
        pytest.param(
            "> - [a](DR-003-old.md) [b](DR-003-old.md)\r\n>   [c](<DR-003-old.md#why>)\r\n\n# [d](DR-003-old.md) #\n",
            "> - [a](DR-003-new.md) [b](DR-003-new.md)\r\n>   [c](<DR-003-new.md#why>)\r\n\n# [d](DR-003-new.md) #\n",
            id="links-in-a-quoted-list-a-crlf-line-an-angle-destination-and-a-heading",
        ),
        pytest.param(
            "-\t[a](DR-003-old.md)\n\n>\t[e](DR-003-old.md)\n\n![a [b](DR-003-old.md)](DR-003-old.md)\n",
            "-\t[a](DR-003-new.md)\n\n>\t[e](DR-003-new.md)\n\n![a [b](DR-003-old.md)](DR-003-new.md)\n",
            id="tab-padded-items-and-a-link-in-an-image-description",
        ),
    ],
)
def test_rewrite_links_changes_only_what_markdown_parses_as_a_destination(text: str, expected: str) -> None:
    assert rewrite_links(text, FROM_DECISIONS, OLD, NEW) == expected


@pytest.mark.parametrize(
    "text",
    [
        pytest.param(
            "~~~example/../DR-003-old.md\n[x](DR-003-old.md)\n~~~\n", id="a-fence-whose-info-is-the-path"
        ),
        pytest.param("```\nsee [x](../decisions/DR-003-old.md)\n```\n", id="a-fenced-block"),
        pytest.param("para\n\n    [x](DR-003-old.md)\n    [y]: DR-003-old.md\n", id="an-indented-block"),
    ],
)
def test_rewrite_links_leaves_a_code_block_byte_for_byte(text: str) -> None:
    """Text in a code block that looks like a link, even one whose opening fence is itself a path to the old file,
    stays as it was."""
    assert rewrite_links(text, FROM_DECISIONS, OLD, NEW) == text


@pytest.mark.parametrize(
    "prefix",
    [
        pytest.param("a " + "`" * 10_000 + "x" * 100_000, id="a-long-backtick-run-with-no-closer"),
        pytest.param("a " + " ".join("`" * length for length in range(1, 2048)), id="runs-of-every-length"),
        pytest.param("a " + "` " * 10_000, id="alternating-backticks"),
        pytest.param("a " + "\\" * 10_000 + "`" * 100, id="a-long-backslash-run-before-backticks"),
    ],
)
def test_rewrite_links_after_a_dense_line_of_backticks_changes_only_the_link(prefix: str) -> None:
    text = "```\n" + prefix + "\n```\n" + prefix + "\n\n[a](DR-003-old.md)\n"

    assert rewrite_links(text, FROM_DECISIONS, OLD, NEW) == text.replace("(DR-003-old.md)", "(DR-003-new.md)")


@pytest.mark.parametrize(
    ("title", "slug"),
    [
        ("Press-fit pivot pins", "press-fit-pivot-pins"),
        ("  Bushings, lampholder insert & rings!  ", "bushings-lampholder-insert-rings"),
        ("Ünïcode plus ASCII 42", "n-code-plus-ascii-42"),
    ],
)
def test_slug_words_takes_lowercase_ascii_words(title: str, slug: str) -> None:
    assert slug_words(title) == slug


def test_slug_words_ends_a_long_title_at_a_whole_word() -> None:
    slug = slug_words(" ".join(["word"] * 60))

    assert len(slug) <= MAX_SLUG and slug.endswith("word") and not slug.endswith("-")


def test_a_title_with_no_ascii_letter_or_digit_has_no_slug() -> None:
    assert slug_words("???") == ""
