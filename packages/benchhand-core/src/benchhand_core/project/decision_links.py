# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A decision's slug and the rewrite of the Markdown links to a decision file that a rename moves (design-v8.7 §5
Decisions, step 4; bead bhn-gp6tx.13) [INV-1].

``slug_words`` takes a title's ASCII letters and digits in lower case, as words joined by ``-``. ``rewrite_links``
points each Markdown link destination that resolves to the old file at the new one: only a destination that
markdown-it-py's tokens show as one, of an inline link, an image or a reference definition, wherever CommonMark puts
it, in a list or a block quote too. Text that only looks like a link, such as one in a code span, a code block, raw
HTML or after an escaped bracket, an autolink, and every other byte, stays as it was. Both read and write no file.
They moved here from ``flow/decisions.py``, which keeps using them until it goes."""

from __future__ import annotations

import bisect
import posixpath
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any
from urllib.parse import unquote

from markdown_it import MarkdownIt, helpers, rules_block, rules_inline
from markdown_it.rules_block import StateBlock
from markdown_it.rules_inline import StateInline
from markdown_it.token import Token

__all__ = ["MAX_SLUG", "rewrite_links", "slug_words"]

MAX_SLUG = 100  # characters of a slug taken from a title, so a file name stays short


def slug_words(title: str) -> str:
    """The file-name slug of ``title``: its ASCII letters and digits in lower case, as words joined by ``-``, at
    most ``MAX_SLUG`` characters and ending at a whole word; empty for a title with none."""
    slug = "-".join(re.findall(r"[a-z0-9]+", title.lower()))
    if len(slug) > MAX_SLUG:
        slug = slug[: MAX_SLUG + 1].rpartition("-")[0] or slug[:MAX_SLUG]
    return slug


_SEPARATOR = re.compile(r"/|%2[fF]")
_LINE_BREAK = re.compile(r"\r\n?|\n")
"""What markdown-it-py's normalize step reads as a line break; it replaces each with ``\\n``."""


def rewrite_links(text: str, citing_path: str, old_path: str, new_path: str) -> str:
    """`text`, the content of the project file `citing_path`, with each Markdown link destination that names the
    file `old_path` pointing at `new_path`, which is in the same folder: of an inline link `[x](path/old.md)`, an
    image, and a reference definition `[x]: path/old.md`, in a list or a block quote too. Only the file name changes:
    its folder part, with any percent-encoding and an encoded separator, its `#fragment` and its `?query` are kept,
    and so is every other byte. A destination counts only when markdown-it-py, parsing `text` itself, reads it as
    one, so text in a code span, a code block or raw HTML, a bracket escaped by a backslash, an autolink and a link
    inside an image's description, which renders as text, stay. Only a relative destination that resolves,
    percent-decoded, from the folder of `citing_path` to `old_path` changes; one with a scheme or a host, an absolute
    one, one with a backslash escape, and one to a file of another folder with the same name stay."""
    old_name = PurePosixPath(old_path).name
    if old_name not in unquote(text):
        return text
    new_name = PurePosixPath(new_path).name
    folder = posixpath.dirname(citing_path)
    pieces: list[str] = []
    last = 0
    for start, path in sorted(_destination_paths(text).items()):
        kept = _folder_part(path, folder, old_path, old_name)
        if kept is not None:
            pieces.extend((text[last : start + kept], new_name))
            last = start + len(path)
    pieces.append(text[last:])
    return "".join(pieces)


def _folder_part(path: str, folder: str, old_path: str, old_name: str) -> int | None:
    """The length of the folder part before the file name of the destination path ``path``, which the rewrite
    keeps, when ``path`` resolves to ``old_path`` from ``folder``; otherwise None."""
    separators = list(_SEPARATOR.finditer(path))
    folder_part = separators[-1].end() if separators else 0
    if unquote(path[folder_part:]) != old_name:
        return None
    decoded = unquote(path)
    if decoded.startswith("/") or posixpath.normpath(posixpath.join(folder, decoded)) != old_path:
        return None
    return folder_part


@dataclass(frozen=True)
class _Found:
    """A link destination markdown-it-py parsed: ``source[start:end]``, where ``source`` is the string a rule read
    it from, whose first line is line ``line`` of the document."""

    source: str
    start: int
    end: int
    line: int


def _destination_paths(text: str) -> dict[int, str]:
    """The path of each link destination markdown-it-py parses in ``text`` itself, by its offset in ``text``: the
    destination's raw text before any ``#fragment`` or ``?query``, inside its angle brackets."""
    finder = _Finder()
    parser = finder.parser()
    env: dict[str, Any] = {}
    for token in parser.parse(text, env):
        if token.type == "inline" and token.map is not None:
            finder.parse_inline(parser, token, env)
    return _Lines(text).locate(finder.found)


class _Finder:
    """A commonmark parser whose link, image and reference-definition rules note the span each destination they
    accept has in the string they read, through markdown-it-py's own ``parseLinkDestination``; the parse runs the
    unmodified rules over the unmodified text."""

    def __init__(self) -> None:
        self.found: list[_Found] = []
        self._frames: list[list[tuple[str, int, Any]]] = []
        self._inline: tuple[str, int] | None = None

    def parser(self) -> MarkdownIt:
        """The parser, with the core step that parses inline content left to ``parse_inline``."""
        parser = MarkdownIt("commonmark").disable("inline")
        parser.helpers = _Helpers(self._destination)  # type: ignore[assignment]  # pyright: ignore[reportAttributeAccessIssue]
        parser.inline.ruler.at("link", self._inline_rule(rules_inline.link, ("link_open", "href")))
        parser.inline.ruler.at("image", self._inline_rule(rules_inline.image, ("image", "src")))
        parser.block.ruler.at("reference", self._reference)
        return parser

    def parse_inline(self, parser: MarkdownIt, token: Token, env: dict[str, Any]) -> None:
        """Parse the inline ``token``'s content as the core step would, noting its first line."""
        assert token.map is not None
        self._inline = (token.content, token.map[0])
        try:
            parser.inline.parse(
                token.content, parser, env, token.children if token.children is not None else []
            )
        finally:
            self._inline = None

    def _destination(self, source: str, pos: int, maximum: int) -> Any:
        result = helpers.parseLinkDestination(source, pos, maximum)
        if self._frames:
            self._frames[-1].append((source, pos, result))
        return result

    def _run(self, rule: Callable[..., bool], *arguments: Any) -> tuple[bool, list[tuple[str, int, Any]]]:
        """``rule`` run on ``arguments``, with the destinations it read itself, not those of a rule it ran."""
        self._frames.append([])
        try:
            matched = rule(*arguments)
        finally:
            calls = self._frames.pop()
        return matched, calls

    def _inline_rule(self, rule: Callable[[StateInline, bool], bool], pushes: tuple[str, str]) -> Any:
        def run(state: StateInline, silent: bool) -> bool:
            first = len(state.tokens)
            matched, calls = self._run(rule, state, silent)
            if matched and not silent and self._inline is not None and state.src is self._inline[0]:
                self._take_inline(state, calls, first, pushes)
            return matched

        return run

    def _take_inline(
        self, state: StateInline, calls: list[tuple[str, int, Any]], first: int, pushes: tuple[str, str]
    ) -> None:
        """Note the destination of the link or image the rule just pushed after ``first``, the pending text before
        it aside, when it has one of its own rather than a reference definition's: the rule went past the
        destination it read, and its href is it. ``pushes`` names the token's type and its href attribute."""
        kind, attribute = pushes
        token = next((token for token in state.tokens[first:] if token.type == kind), None)
        if len(calls) != 1 or token is None or self._inline is None:
            return
        source, start, result = calls[0]
        href = token.attrs.get(attribute)
        if result.ok and state.pos > result.pos and href == state.md.normalizeLink(result.str):
            self.found.append(_Found(source, start, result.pos, self._inline[1]))

    def _reference(self, state: StateBlock, start: int, end: int, silent: bool) -> bool:
        matched, calls = self._run(rules_block.reference, state, start, end, silent)
        if matched and not silent and len(calls) == 1 and calls[0][2].ok:
            source, begin, result = calls[0]
            self.found.append(_Found(source, begin, result.pos, start))
        return matched


@dataclass(frozen=True)
class _Helpers:
    """markdown-it-py's link helpers, with ``parseLinkDestination`` noting what it parses."""

    parseLinkDestination: Callable[[str, int, int], Any]  # noqa: N815 - the name markdown-it-py's rules call
    parseLinkLabel: Callable[..., int] = helpers.parseLinkLabel  # noqa: N815
    parseLinkTitle: Callable[..., Any] = helpers.parseLinkTitle  # noqa: N815


class _Lines:
    """The lines of a document as markdown-it-py reads them, to find the offset in the document of a destination a
    rule read from a string it built of some of them."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.starts = [0, *(match.end() for match in _LINE_BREAK.finditer(text))]
        self._places: dict[tuple[int, int], list[int]] = {}
        self._breaks: dict[int, list[int]] = {}

    def locate(self, found: list[_Found]) -> dict[int, str]:
        """The path of each of ``found`` by its offset in the text; a destination whose place is not certain is
        left out, so the rewrite never changes what might not be it."""
        paths: dict[int, str] = {}
        for destination in found:
            located = self._locate(destination)
            if located is not None:
                paths[located[0]] = located[1]
        return paths

    def _locate(self, destination: _Found) -> tuple[int, str] | None:
        source, start = destination.source, destination.start
        raw = source[start : destination.end]
        inner = 1 if raw.startswith("<") else 0
        path = re.split(r"[#?]", raw[inner : len(raw) - inner], maxsplit=1)[0]
        line, begin = self._line_of(source, start)
        index = destination.line + line
        offsets = {
            place + start - begin + inner
            for place in self._places_of(source, begin, index)
            if self.text.startswith(path, place + start - begin + inner)
        }
        return (offsets.pop(), path) if len(offsets) == 1 and path else None

    def _line_of(self, source: str, offset: int) -> tuple[int, int]:
        """How many lines of ``source`` come before ``offset``, and where the line that holds it starts."""
        breaks = self._breaks.get(id(source))
        if breaks is None:
            breaks = self._breaks[id(source)] = [match.start() for match in re.finditer("\n", source)]
        line = bisect.bisect_left(breaks, offset)
        return line, breaks[line - 1] + 1 if line else 0

    def _places_of(self, source: str, begin: int, index: int) -> list[int]:
        """Where in the text the line of ``source`` that starts at ``begin`` may start, given that it is line
        ``index`` of the document less its indentation and container markers, with any padding a tab left: each
        offset at which the line's text after its leading spaces is found in that line of the document, less those
        spaces."""
        key = (id(source), begin)
        if key not in self._places:
            end = source.find("\n", begin)
            line = source[begin : end if end >= 0 else len(source)]
            padding = len(line) - len(line.lstrip(" "))
            self._places[key] = self._found_in(index, line[padding:], padding)
        return self._places[key]

    def _found_in(self, index: int, piece: str, padding: int) -> list[int]:
        if index >= len(self.starts) or not piece:
            return []
        line_start = self.starts[index]
        line_end = self.starts[index + 1] if index + 1 < len(self.starts) else len(self.text)
        document_line = self.text[line_start:line_end].replace("\0", "\ufffd")
        places: list[int] = []
        at = document_line.find(piece)
        while at >= 0:
            places.append(line_start + at - padding)
            at = document_line.find(piece, at + 1)
        return places
