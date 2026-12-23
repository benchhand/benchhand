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

import posixpath
import re
import secrets
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any
from urllib.parse import unquote

from markdown_it import MarkdownIt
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


_PATHLIKE = re.compile(r"[^\s()<>\[\]\"'`\\:]+")
"""A run of characters that can hold a relative link destination's path, its ``#fragment`` or ``?query`` included:
no space, bracket, angle bracket, quote, backtick, backslash or colon, which end one or give it a scheme."""
_SEPARATOR = re.compile(r"/|%2[fF]")
_PARSER = MarkdownIt("commonmark")


@dataclass(frozen=True)
class _Candidate:
    """A path-like run whose path, ``text[start:end]``, resolves to the old file, and the length of the folder part
    before its file name, which the rewrite keeps."""

    start: int
    end: int
    folder: int


def rewrite_links(text: str, citing_path: str, old_path: str, new_path: str) -> str:
    """`text`, the content of the project file `citing_path`, with each Markdown link destination that names the
    file `old_path` pointing at `new_path`, which is in the same folder: of an inline link `[x](path/old.md)`, an
    image, and a reference definition `[x]: path/old.md`, in a list or a block quote too. Only the file name changes:
    its folder part, with any percent-encoding and an encoded separator, its `#fragment` and its `?query` are kept,
    and so is every other byte. A destination counts only when markdown-it-py parses it as one, so text in a code
    span, a code block or raw HTML, a bracket escaped by a backslash and an autolink stay. Only a relative
    destination that resolves, percent-decoded, from the folder of `citing_path` to `old_path` changes; one with a
    scheme or a host, an absolute one, and one to a file of another folder with the same name stay."""
    old_name = PurePosixPath(old_path).name
    candidates = [
        found
        for match in _PATHLIKE.finditer(text)
        if (found := _candidate(match, posixpath.dirname(citing_path), old_path, old_name)) is not None
    ]
    if not candidates:
        return text
    new_name = PurePosixPath(new_path).name
    pieces: list[str] = []
    last = 0
    for candidate in _destinations(text, candidates):
        pieces.extend((text[last : candidate.start + candidate.folder], new_name))
        last = candidate.end
    pieces.append(text[last:])
    return "".join(pieces)


def _candidate(match: re.Match[str], folder: str, old_path: str, old_name: str) -> _Candidate | None:
    """The run ``match`` as a destination path that resolves to ``old_path`` from ``folder``, or None."""
    run = match[0]
    path = re.split(r"[#?]", run, maxsplit=1)[0]
    separators = list(_SEPARATOR.finditer(path))
    folder_part = separators[-1].end() if separators else 0
    if unquote(path[folder_part:]) != old_name:
        return None
    decoded = unquote(path)
    if decoded.startswith("/") or posixpath.normpath(posixpath.join(folder, decoded)) != old_path:
        return None
    return _Candidate(match.start(), match.start() + len(path), folder_part)


def _destinations(text: str, candidates: list[_Candidate]) -> list[_Candidate]:
    """The ``candidates`` that markdown-it-py parses as link destinations: each path is swapped for a marker no
    character of ``text`` holds, the text is parsed once, and a candidate counts when a link, an image or a
    reference definition has its marker as its whole path."""
    marker = _marker(text)
    probe: list[str] = []
    last = 0
    for index, candidate in enumerate(candidates):
        probe.extend((text[last : candidate.start], f"{marker}{index}x"))
        last = candidate.end
    probe.append(text[last:])
    env: dict[str, Any] = {}
    tokens = _PARSER.parse("".join(probe), env)
    found = {re.split(r"[#?]", href, maxsplit=1)[0] for href in _hrefs(tokens, env)}
    return [candidate for index, candidate in enumerate(candidates) if f"{marker}{index}x" in found]


def _marker(text: str) -> str:
    while True:
        marker = f"bhlink{secrets.token_hex(6)}n"
        if marker not in text:
            return marker


def _hrefs(tokens: list[Token], env: dict[str, Any]) -> list[str]:
    """Every link destination of the parsed ``tokens``: each link's and image's, nested ones included, and each
    reference definition's, a repeated one too."""
    found: list[str] = []
    stack = list(tokens)
    while stack:
        token = stack.pop()
        stack.extend(token.children or ())
        name = {"link_open": "href", "image": "src"}.get(token.type)
        if name is not None and isinstance(value := token.attrs.get(name), str):
            found.append(value)
    definitions = [*env.get("references", {}).values(), *env.get("duplicate_refs", ())]
    found.extend(definition["href"] for definition in definitions if isinstance(definition.get("href"), str))
    return found
