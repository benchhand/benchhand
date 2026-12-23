# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A decision's slug and the rewrite of the Markdown links to a decision file that a rename moves (design-v8.7 §5
Decisions, step 4; bead bhn-gp6tx.13) [INV-1].

``slug_words`` takes a title's ASCII letters and digits in lower case, as words joined by ``-``. ``rewrite_links``
points each relative Markdown link that resolves to the old file at the new one, and leaves a link with a scheme or
a host, an absolute link, a link to a same-named file elsewhere, and a link in a code span or a fenced block. Both
read and write no file. They moved here from ``flow/decisions.py``, which keeps using them until it goes."""

from __future__ import annotations

import bisect
import posixpath
import re
from collections.abc import Callable
from pathlib import PurePosixPath

__all__ = ["MAX_SLUG", "rewrite_links", "slug_words"]

MAX_SLUG = 100  # characters of a slug taken from a title, so a file name stays short


def slug_words(title: str) -> str:
    """The file-name slug of ``title``: its ASCII letters and digits in lower case, as words joined by ``-``, at
    most ``MAX_SLUG`` characters and ending at a whole word; empty for a title with none."""
    slug = "-".join(re.findall(r"[a-z0-9]+", title.lower()))
    if len(slug) > MAX_SLUG:
        slug = slug[: MAX_SLUG + 1].rpartition("-")[0] or slug[:MAX_SLUG]
    return slug


_QUOTE_MARKER = re.compile(r" {0,3}>[ \t]?")
_FENCE_OPEN = re.compile(r" {0,3}(`{3,}|~{3,})")
_FENCE_CLOSE = re.compile(r" {0,3}(`+|~+)[ \t]*\r?\n?")
_BACKTICK_RUN = re.compile(r"`+")
_SCHEME = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*:")
_INLINE_LINK = re.compile(r"(?P<lead>\]\(\s*<?)(?P<path>[^()\s<>#?]*)(?=[#?)>\s])")
_LINK_DEFINITION = re.compile(
    r"^(?P<lead> {0,3}\[[^\]\n]+\]:\s*<?)(?P<path>[^\s<>#?]*)(?=[#?>\s]|$)", re.MULTILINE
)


def rewrite_links(text: str, citing_path: str, old_path: str, new_path: str) -> str:
    """`text`, the content of the project file `citing_path`, with each Markdown link to the file `old_path`
    pointing at `new_path`, which is in the same folder: an inline link `[x](path/old.md)` and a reference
    definition `[x]: path/old.md`. Its folder form and its `#fragment` are kept. Only a relative link that resolves
    from the folder of `citing_path` to `old_path` changes; a link with a scheme or a host, an absolute link, and
    one to a file of another folder with the same name stay. Text in a code span or a fenced block is left alone.
    A fenced block ends at a line of the opening fence's character, at least as long as the opening one; the
    fence lines of a block quote are read after their `>` markers. A code span may cross a line break but not a
    blank line, and the destination of a reference definition may follow its label on the next line; a block
    quote's `>` markers are not read there, so a definition split across quoted lines stays as it is."""
    rewrite = _link_rewriter(citing_path, old_path, PurePosixPath(new_path).name)
    fence: tuple[str, int] | None = None  # the open fence and the block-quote depth it opened at
    lines: list[str] = []
    paragraph: list[
        str
    ] = []  # the lines of the open paragraph, read together so a code span can cross a line

    def flush() -> None:
        if paragraph:
            lines.append(_outside_code_spans("".join(paragraph), rewrite))
            paragraph.clear()

    for line in text.splitlines(keepends=True):
        depth, inner = _unquoted(line)
        if fence is not None and depth < fence[1]:
            fence = None  # the block quote the fence opened in has ended, and the fence with it
        if fence is not None:
            if _closes(fence[0], _unquoted(line, fence[1])[1]):
                fence = None
            lines.append(line)
        elif opening := _FENCE_OPEN.match(inner):
            flush()
            fence = (opening[1], depth)
            lines.append(line)
        elif inner.strip():
            paragraph.append(line)
        else:
            flush()  # a blank line ends a paragraph, and a code span with it
            lines.append(line)
    flush()
    return "".join(lines)


def _unquoted(line: str, most: int | None = None) -> tuple[int, str]:
    """The block-quote depth of `line`, counting at most `most` markers, and the line after them."""
    depth = position = 0
    while most is None or depth < most:
        marker = _QUOTE_MARKER.match(line, position)
        if marker is None:
            break
        position = marker.end()
        depth += 1
    return depth, line[position:]


def _closes(fence: str, line: str) -> bool:
    closing = _FENCE_CLOSE.fullmatch(line)
    return closing is not None and closing[1][0] == fence[0] and len(closing[1]) >= len(fence)


def _link_rewriter(citing_path: str, old_path: str, new_name: str) -> Callable[[str], str]:
    folder = posixpath.dirname(citing_path)
    old_name = PurePosixPath(old_path).name

    def swap(found: re.Match[str]) -> str:
        target = found["path"]
        local = not (target.startswith("/") or _SCHEME.match(target))
        named = target.rpartition("/")[2] == old_name  # `old.md/` names a folder, not the file
        if local and named and posixpath.normpath(posixpath.join(folder, target)) == old_path:
            return found["lead"] + target[: -len(old_name)] + new_name
        return found[0]

    return lambda piece: _LINK_DEFINITION.sub(swap, _INLINE_LINK.sub(swap, piece))


def _outside_code_spans(line: str, rewrite: Callable[[str], str]) -> str:
    pieces = []
    last = 0
    for start, end in _code_spans(line):
        pieces.extend((rewrite(line[last:start]), line[start:end]))
        last = end
    pieces.append(rewrite(line[last:]))
    return "".join(pieces)


def _code_spans(line: str) -> list[tuple[int, int]]:
    """The code spans of `line` as (start, end): a run of backticks, not escaped by a backslash, up to the next run
    of exactly its length. Each run is found once and each closer by a look-up, so a line of many runs with no
    closers costs O(n log n), not one scan of the line per run."""
    runs = [(run.start(), run.end()) for run in _BACKTICK_RUN.finditer(line)]
    by_length: dict[int, list[int]] = {}
    for index, (start, end) in enumerate(runs):
        by_length.setdefault(end - start, []).append(index)
    spans = []
    index = 0
    while index < len(runs):
        start, end = runs[index]
        if _escaped(line, start):  # `\`` is a literal backtick; the rest of the run may still open a span
            start += 1
        closer = _next_run(by_length.get(end - start, []), index) if end > start else None
        if closer is None:
            index += 1
            continue
        spans.append((start, runs[closer][1]))
        index = closer + 1
    return spans


def _escaped(line: str, at: int) -> bool:
    """Whether the character at `at` follows an odd number of backslashes."""
    before = at
    while before > 0 and line[before - 1] == "\\":
        before -= 1
    return (at - before) % 2 == 1


def _next_run(indexes: list[int], after: int) -> int | None:
    """The first run index in the sorted `indexes` past `after`."""
    found = bisect.bisect_right(indexes, after)
    return indexes[found] if found < len(indexes) else None
