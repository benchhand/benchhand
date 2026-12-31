# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The level-two sections of an archived history page, as a reader would see them (bhn-dvcjf.7).

The bump gate reads ``## <version>`` and ``## Removed`` headings off these pages. A heading inside a fenced or
indented code block, or inside an HTML comment, isn't a heading, and neither is text there part of a section's
visible content, so the gate parses the Markdown (CommonMark) instead of matching lines.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from markdown_it import MarkdownIt
from markdown_it.token import Token

_PARSER = MarkdownIt("commonmark")
_HEADING_TAGS = ("h1", "h2")


@dataclass
class Section:
    """A ``## title`` heading at the top level of the page, with the text and code spans visible under it."""

    title: str
    text: list[str] = field(default_factory=list)
    code_spans: list[str] = field(default_factory=list)

    @property
    def visible(self) -> str:
        return "\n".join(self.text + self.code_spans)


def level_two_sections(markdown: str) -> list[Section]:
    """The ``##`` sections of ``markdown``, in order. A section ends at the next heading of level one or two.
    Its content is the text and the code spans of its paragraphs, lists and quotes: code blocks and HTML, comments
    included, aren't rendered as text and don't count."""
    tokens = _PARSER.parse(markdown)
    sections: list[Section] = []
    current: Section | None = None
    for index, token in enumerate(tokens):
        if _is_top_heading(token):
            current = Section(_inline_text(tokens[index + 1])) if token.tag == "h2" else None
            if current is not None:
                sections.append(current)
        elif token.type == "inline" and current is not None and not _is_top_heading(tokens[index - 1]):
            _collect(token, current)
    return sections


def _is_top_heading(token: Token) -> bool:
    return token.type == "heading_open" and token.level == 0 and token.tag in _HEADING_TAGS


def _inline_text(token: Token) -> str:
    return "".join(child.content for child in token.children or () if child.type in ("text", "code_inline"))


def _collect(token: Token, section: Section) -> None:
    for child in token.children or ():
        if child.type == "text":
            section.text.append(child.content)
        elif child.type == "code_inline":
            section.code_spans.append(child.content)
