# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The check of an environment marker in a lock line (PEP 508, spec 010 FR-030).

The key holds a marker as the lock writes it, so a marker must be one the installer reads the same way: an
expression of PEP 508's variables and quoted strings, compared and joined by ``and``, ``or`` and parentheses. An
empty marker, an unknown variable, an unclosed string or parenthesis, or a dangling operator is refused. The check
says nothing of what the marker evaluates to.
"""

from __future__ import annotations

import re

VARIABLES = frozenset(
    {
        "implementation_name",
        "implementation_version",
        "os_name",
        "platform_machine",
        "platform_python_implementation",
        "platform_release",
        "platform_system",
        "platform_version",
        "python_full_version",
        "python_version",
        "sys_platform",
        "extra",
    }
)
_TOKEN = re.compile(
    r"""\s*(?:(?P<string>'[^']*'|"[^"]*")|(?P<op>===|==|!=|<=|>=|~=|<|>)|(?P<paren>[()])|(?P<word>[A-Za-z_][A-Za-z0-9_.]*))"""
)


class MarkerError(ValueError):
    """A marker the lock can't be keyed by."""


def _tokens(marker: str) -> list[tuple[str, str]]:
    tokens: list[tuple[str, str]] = []
    at = 0
    while marker[at:].strip():
        found = _TOKEN.match(marker, at)
        if not found or found.lastgroup is None:
            raise MarkerError("the marker has a character PEP 508 doesn't allow")
        tokens.append((found.lastgroup, found.group(found.lastgroup)))
        at = found.end()
    return tokens


class _Reader:
    def __init__(self, tokens: list[tuple[str, str]]) -> None:
        self.tokens = tokens
        self.at = 0

    def peek(self) -> tuple[str, str] | None:
        return self.tokens[self.at] if self.at < len(self.tokens) else None

    def take(self) -> tuple[str, str]:
        token = self.peek()
        if token is None:
            raise MarkerError("the marker ends where it needs more")
        self.at += 1
        return token

    def expression(self) -> None:
        self.conjunction()
        while self.peek() == ("word", "or"):
            self.take()
            self.conjunction()

    def conjunction(self) -> None:
        self.atom()
        while self.peek() == ("word", "and"):
            self.take()
            self.atom()

    def atom(self) -> None:
        if self.peek() == ("paren", "("):
            self.take()
            self.expression()
            if self.take() != ("paren", ")"):
                raise MarkerError("the marker has an unclosed parenthesis")
            return
        self.value()
        self.operator()
        self.value()

    def value(self) -> None:
        kind, text = self.take()
        if kind != "string" and not (kind == "word" and text in VARIABLES):
            raise MarkerError("the marker compares something that is neither a PEP 508 variable nor a string")

    def operator(self) -> None:
        kind, text = self.take()
        if kind == "op" or (kind, text) == ("word", "in"):
            return
        if (kind, text) == ("word", "not") and self.take() == ("word", "in"):
            return
        raise MarkerError("the marker has no comparison where it needs one")


def check_marker(marker: str) -> None:
    """Refuse ``marker`` unless it is one whole PEP 508 marker expression."""
    tokens = _tokens(marker)
    if not tokens:
        raise MarkerError("the marker is empty")
    reader = _Reader(tokens)
    reader.expression()
    if reader.peek() is not None:
        raise MarkerError("the marker has more after its expression")


def marker_variables(marker: str) -> frozenset[str]:
    """The PEP 508 variables ``marker`` reads. A marker ``check_marker`` refuses is a ``MarkerError``."""
    check_marker(marker)
    return frozenset(text for kind, text in _tokens(marker) if kind == "word" and text in VARIABLES)
