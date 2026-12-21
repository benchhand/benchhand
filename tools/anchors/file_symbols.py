# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A pointer into a file that is not Markdown cites a symbol, `path#Qualified.name`, because a line number goes
stale when the file gains a line. Shared by the catalogue and the specs checkers so that both read it alike.

The name is a code symbol (`Class.method`, a constant, a TypeSpec model), or, in a YAML or JSON file, the id or
path that keys the entry (`IR-044`, `skills/cad-record/scripts/emit.py`). It resolves when each of its
dot-separated parts appears in the file as a whole word: it does not parse the file or check that the parts nest."""

from __future__ import annotations

import re


def names_symbol(text: str, name: str) -> bool:
    """Whether every dot-separated part of ``name`` appears in ``text`` as a whole word."""
    return all(re.search(rf"(?<!\w){re.escape(part)}(?!\w)", text) for part in name.split(".") if part)
