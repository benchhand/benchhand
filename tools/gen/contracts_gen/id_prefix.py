# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``$id`` prefix of every published schema, read from its one hand-written copy, ``contracts/id-prefix.tsp``
(ADR-0017, amendment of 2026-12-21; bead bhn-bimk1)."""

from __future__ import annotations

import re
from pathlib import Path

# Not imported from .sources: sources loads normalise, which needs the prefix.
REPO_ROOT = Path(__file__).resolve().parents[3]
ID_PREFIX_FILE = "contracts/id-prefix.tsp"
_CONST = r'^const {name} = "([^"\n]*)";$'


class IdPrefixError(Exception):
    """``contracts/id-prefix.tsp`` doesn't hold the prefix in the form the generator reads."""


def _constant(text: str, name: str) -> str:
    match = re.search(_CONST.format(name=name), text, re.MULTILINE)
    if not match:
        raise IdPrefixError(f'{ID_PREFIX_FILE}: no line `const {name} = "...";`')
    return match.group(1)


def read_id_prefix(repo_root: Path = REPO_ROOT) -> str:
    """The prefix, such as ``https://benchhand.dev/contracts/``: an https URL that ends in a slash. Raises
    ``IdPrefixError`` when the file holds no such prefix, or its ``ID_PREFIX_PATTERN`` is not the prefix as a
    regular expression."""
    text = (repo_root / ID_PREFIX_FILE).read_text(encoding="utf-8")
    prefix = _constant(text, "ID_PREFIX")
    if not re.fullmatch(r"https://[^/\s]+/(?:[^/\s]+/)*", prefix):
        raise IdPrefixError(
            f"{ID_PREFIX_FILE}: ID_PREFIX {prefix!r} is not an https URL that ends in a slash"
        )
    pattern = _constant(text, "ID_PREFIX_PATTERN").replace("\\\\", "\\")
    if pattern != re.escape(prefix):
        raise IdPrefixError(
            f"{ID_PREFIX_FILE}: ID_PREFIX_PATTERN is {pattern!r}, not ID_PREFIX as a regular expression "
            f"({re.escape(prefix)!r})"
        )
    return prefix


ID_PREFIX = read_id_prefix()
