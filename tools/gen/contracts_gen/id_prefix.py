# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``$id`` prefix of every published schema, read from its one hand-written copy, ``id-prefix.tsp`` in the
contracts directory being compiled (ADR-0017, amendment of 2026-12-21; bead bhn-bimk1).

The prefix is read from the tree the generator compiles, never from the checkout the generator runs in, so a
second source tree with its own prefix compiles under it. Every later step takes the prefix from what the compile
produced: the published schemas' ``$id`` (``sources.id_prefix_of``)."""

from __future__ import annotations

import re
from pathlib import Path

ID_PREFIX_FILE = "id-prefix.tsp"
"""The file's name in the contracts directory."""
_CONST = r'^const {name} = "([^"\n]*)";$'
# An https URL that ends in a slash, of characters that need no escape in a URL path or in a TypeSpec string.
_PREFIX = re.compile(r"https://[A-Za-z0-9.-]+(?::[0-9]+)?/(?:[A-Za-z0-9._~-]+/)*")
# The ECMAScript syntax characters (`/` and `-` aside, which a pattern writes as they are).
_ECMA_SPECIAL = re.compile(r"[\\^$.*+?()\[\]{}|]")


class IdPrefixError(Exception):
    """``id-prefix.tsp`` doesn't hold the prefix in the form the generator reads."""


def ecma_pattern(prefix: str) -> str:
    """``prefix`` as a regular expression that JSON Schema's dialect, ECMAScript in Unicode mode, and Python's
    ``re`` both read as the literal prefix. Only the syntax characters are escaped: in Unicode mode ``\\-`` is a
    syntax error outside a character class, so ``re.escape``'s spelling of a hyphen would not compile in Ajv."""
    return _ECMA_SPECIAL.sub(lambda match: f"\\{match.group()}", prefix)


def _constant(text: str, name: str) -> str:
    match = re.search(_CONST.format(name=name), text, re.MULTILINE)
    if not match:
        raise IdPrefixError(f'{ID_PREFIX_FILE}: no line `const {name} = "...";`')
    return match.group(1)


def read_id_prefix(contracts_dir: Path) -> str:
    """The prefix of the contracts in ``contracts_dir``, such as ``https://example.org/contracts/``: an https
    URL that ends in a slash. Raises ``IdPrefixError`` when the file holds no such prefix, or its
    ``ID_PREFIX_PATTERN`` is not the prefix as an ECMAScript regular expression (``ecma_pattern``)."""
    text = (contracts_dir / ID_PREFIX_FILE).read_text(encoding="utf-8")
    prefix = _constant(text, "ID_PREFIX")
    if not _PREFIX.fullmatch(prefix):
        raise IdPrefixError(
            f"{ID_PREFIX_FILE}: ID_PREFIX {prefix!r} is not an https URL that ends in a slash, of letters, "
            "digits and . _ ~ - only"
        )
    pattern = _constant(text, "ID_PREFIX_PATTERN").replace("\\\\", "\\")
    if pattern != ecma_pattern(prefix):
        raise IdPrefixError(
            f"{ID_PREFIX_FILE}: ID_PREFIX_PATTERN is {pattern!r}, not ID_PREFIX as a regular expression "
            f"({ecma_pattern(prefix)!r}: a `.` is `\\\\.` and a `-` is written as it is)"
        )
    return prefix
