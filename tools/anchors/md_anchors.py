# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The heading anchors GitHub gives a Markdown file, shared by the catalogue and the specs checkers so that both
accept the same `path.md#anchor` pointers.

A heading's anchor comes from its rendered text, so the title is parsed before it is slugged: link targets and
inline markup drop out, code spans and escapes keep their characters. Headings inside ``` and ~~~ fences make no
anchor. A repeated slug takes the next free `-N` suffix, counted over the whole document as GitHub does, so
`Gate-1`, `Gate`, `Gate` give `gate-1`, `gate` and `gate-2`. Setext headings (underlined with `===` or `---`)
are not recognised; the docs use ATX headings."""

from __future__ import annotations

import re
from typing import NamedTuple

_HEADING = re.compile(r"^ {0,3}(?P<marks>#{1,6})[ \t]+(?P<title>.*?)(?:[ \t]+#+)?[ \t]*$")
_FENCE = re.compile(r"^ {0,3}(?P<mark>`{3,}|~{3,})(?P<info>.*)$")
_PROTECTED = re.compile(r"(?P<fence>(`+)(?P<code>.+?)(?<!`)\2(?!`))|\\(?P<escaped>[!-/:-@\[-`{-~])")
_INLINE = (
    (re.compile(r"!?\[([^\]]*)\]\((?:[^()]|\([^()]*\))*\)"), r"\1"),
    (re.compile(r"\[([^\]]*)\]\[[^\]]*\]"), r"\1"),
    (re.compile(r"<([A-Za-z][A-Za-z0-9+.-]*:[^>\s]+)>"), r"\1"),
    (re.compile(r"</?[A-Za-z][^>]*>"), ""),
    (re.compile(r"(?<!\w)_+(?=\S)(.+?)(?<=\S)_+(?!\w)"), r"\1"),
)


class Heading(NamedTuple):
    """A heading of a Markdown text: its zero-based line, its level and the anchor GitHub gives it."""

    line: int
    level: int
    anchor: str


def _fence(line: str, current: str | None) -> str | None:
    """The fence still open after ``line``: its opening mark, or None when none is open."""
    found = _FENCE.match(line)
    if not found:
        return current
    mark = found["mark"]
    if current is None:
        return None if mark[0] == "`" and "`" in found["info"] else mark
    closes = mark[0] == current[0] and len(mark) >= len(current) and not found["info"].strip()
    return None if closes else current


def plain_text(title: str) -> str:
    """The text a heading title renders to: link targets, images' targets and inline markup removed."""
    kept: list[str] = []

    def protect(found: re.Match[str]) -> str:
        kept.append(found["code"].strip() if found["code"] is not None else found["escaped"])
        return f"\ue000{len(kept) - 1}\ue001"

    text = _PROTECTED.sub(protect, title)
    for pattern, replacement in _INLINE:
        text = pattern.sub(replacement, text)
    return re.sub("\ue000([0-9]+)\ue001", lambda found: kept[int(found[1])], text)


def slug(title: str) -> str:
    """The anchor GitHub gives a heading title, before any repeat suffix: the rendered text in lower case,
    punctuation but `-` and `_` dropped, each space a `-`."""
    return re.sub(r"[^\w\- ]", "", plain_text(title).lower()).replace(" ", "-")


def headings(text: str) -> list[Heading]:
    """The headings of a Markdown text, in order, with their anchors."""
    found: list[Heading] = []
    reserved: dict[str, int] = {}
    fence: str | None = None
    for number, line in enumerate(text.splitlines()):
        inside = fence is not None
        fence = _fence(line, fence)
        heading = None if inside else _HEADING.match(line)
        if heading:
            found.append(Heading(number, len(heading["marks"]), _reserve(slug(heading["title"]), reserved)))
    return found


def _reserve(base: str, reserved: dict[str, int]) -> str:
    """``base``, or ``base-N`` for the first N that no heading before has taken, and record the one chosen."""
    name = base
    while name in reserved:
        reserved[base] = reserved.get(base, 0) + 1
        name = f"{base}-{reserved[base]}"
    reserved[name] = reserved.get(name, 0)
    return name


def anchors(text: str) -> set[str]:
    """Every anchor of a Markdown text's headings."""
    return {heading.anchor for heading in headings(text)}


def section(text: str, anchor: str) -> list[str] | None:
    """The lines of the section whose heading has ``anchor``, the heading to the next heading of the same or a
    higher level, or None when no heading has it. The first heading with the anchor is the one it names."""
    lines = text.splitlines()
    found = headings(text)
    for position, heading in enumerate(found):
        if heading.anchor == anchor:
            end = next((later.line for later in found[position + 1 :] if later.level <= heading.level), None)
            return lines[heading.line : end]
    return None
