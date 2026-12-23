# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The slug of a decision's title and the rewrite of the Markdown links to a renamed decision file (design-v8.7 §5
Decisions, step 4; bead bhn-gp6tx.13), ported from ``flow/test_decision_update.py`` with the functions they test."""

from __future__ import annotations

import dataclasses
import re
from collections.abc import Iterator
from typing import Any

import pytest
from benchhand_core.project import decision_links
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


@dataclasses.dataclass
class ScanWork:
    """What one `rewrite_links` call read, counted at the steps a quadratic scan would repeat. The counts are the
    work of the call, and they don't depend on how fast the machine is."""

    runs_read: int = 0  # backtick runs the scan took from a line
    closer_lookups: int = 0  # looks for the run that closes a code span
    index_probes: int = (
        0  # entries of the sorted run indexes that those looks read: a binary search reads few
    )
    escape_checks: int = 0  # checks of whether a run's first backtick follows a backslash
    quote_markers: int = 0  # attempts to match a block-quote marker


class _Probed(list[int]):
    """The sorted run indexes of one length, counting each entry a look-up reads: by index, by iteration (a
    linear scan) or by slice (the entries of the copy)."""

    def __init__(self, indexes: list[int], work: ScanWork) -> None:
        super().__init__(indexes)
        self._work = work

    def __getitem__(self, item: Any) -> Any:
        found = super().__getitem__(item)
        self._work.index_probes += len(found) if isinstance(item, slice) else 1
        return found

    def __iter__(self) -> Iterator[int]:
        for at in range(len(self)):
            self._work.index_probes += 1
            yield super().__getitem__(at)


@pytest.fixture
def scan_work(monkeypatch: pytest.MonkeyPatch) -> ScanWork:
    work = ScanWork()
    backticks, markers = decision_links._BACKTICK_RUN, decision_links._QUOTE_MARKER  # noqa: SLF001
    escaped, next_run = decision_links._escaped, decision_links._next_run  # noqa: SLF001

    class Runs:
        @staticmethod
        def finditer(line: str) -> Iterator[re.Match[str]]:
            for run in backticks.finditer(line):
                work.runs_read += 1
                yield run

    class Markers:
        @staticmethod
        def match(line: str, position: int) -> re.Match[str] | None:
            work.quote_markers += 1
            return markers.match(line, position)

    def counted_escape(line: str, at: int) -> bool:
        work.escape_checks += 1
        return escaped(line, at)

    probed: dict[int, tuple[list[int], _Probed]] = {}  # each list kept, so its id is not reused

    def counted_lookup(indexes: list[int], after: int) -> int | None:
        work.closer_lookups += 1
        _, watched = probed.setdefault(id(indexes), (indexes, _Probed(indexes, work)))
        return next_run(watched, after)

    monkeypatch.setattr(decision_links, "_BACKTICK_RUN", Runs)
    monkeypatch.setattr(decision_links, "_QUOTE_MARKER", Markers)
    monkeypatch.setattr(decision_links, "_escaped", counted_escape)
    monkeypatch.setattr(decision_links, "_next_run", counted_lookup)
    return work


def test_rewrite_links_scans_a_long_backtick_run_once(scan_work: ScanWork) -> None:
    """A run of backticks with no closer, then a long plain text, is not rescanned for each shorter run: the
    run is read once, and its closer is looked up once."""
    text = "a " + "`" * 10_000 + "x" * 100_000 + " [a](DR-003-old.md)\n"

    rewritten = rewrite_links(text, FROM_DECISIONS, OLD, NEW)

    assert rewritten == text.replace("DR-003-old.md", "DR-003-new.md")
    assert (scan_work.runs_read, scan_work.closer_lookups, scan_work.escape_checks) == (1, 1, 1)
    assert scan_work.index_probes == 1


def test_rewrite_links_scans_many_distinct_runs_without_closers_with_one_lookup_each(
    scan_work: ScanWork,
) -> None:
    """Runs of every length from 1 to 2,047, then 10,000 characters of text: each run is read once and its closer
    is a look-up, not a line scan, so the work is 2,047 of each and not a rescan of the text for every run."""
    runs = " ".join("`" * length for length in range(1, 2048))
    text = "a " + runs + " " + "x" * 10_000 + " [a](DR-003-old.md)\n"

    rewritten = rewrite_links(text, FROM_DECISIONS, OLD, NEW)

    assert rewritten == text.replace("DR-003-old.md", "DR-003-new.md")
    assert (scan_work.runs_read, scan_work.closer_lookups, scan_work.escape_checks) == (2047, 2047, 2047)
    assert scan_work.index_probes == 2047  # each look-up reads the one entry of its length's list


@pytest.mark.parametrize(
    ("line", "expected_work"),
    [
        pytest.param(
            "a " + "` " * 10_000,
            (10_000, 5_000, 5_000, 5, 71_809),
            id="ten-thousand-alternating-backticks-pair-up-into-5000-spans",
        ),
        pytest.param(
            "a " + "\\" * 10_000 + "`" * 100,
            (1, 1, 1, 5, 1),
            id="a-long-backslash-run-before-backticks-is-checked-once",
        ),
        pytest.param(
            ">" * 20_000,
            (0, 0, 0, 2 * 20_000 + 5, 0),
            id="twenty-thousand-quote-markers-are-each-matched-once-per-reading",
        ),
    ],
)
def test_rewrite_links_scans_a_dense_line_in_work_that_grows_with_its_length(
    scan_work: ScanWork, line: str, expected_work: tuple[int, int, int, int, int]
) -> None:
    """The line is a code fence's content, which only the quote markers of the fence check read, then a paragraph
    line that is read for code spans. The expected counts are literal: the quote markers are read once for each
    reading of the line, and the runs, the lookups and the escape checks once for each run. The 10,000 alternating
    backticks are one list of 10,000 run indexes, so each of the 5,000 look-ups is a binary search of about 14
    entries (71,809 in all), where a scan from the start of the list would read millions."""
    text = "```\n" + line + "\n```\n" + line + "\n[a](DR-003-old.md)\n"

    rewritten = rewrite_links(text, FROM_DECISIONS, OLD, NEW)

    assert rewritten == text.replace("DR-003-old.md", "DR-003-new.md")
    work = (
        scan_work.runs_read,
        scan_work.closer_lookups,
        scan_work.escape_checks,
        scan_work.quote_markers,
        scan_work.index_probes,
    )
    assert work == expected_work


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
