# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Edit one key of a project TOML file and leave every other byte as it was (design-v8.4 §1, Formats: ``tomlkit``
writes; bead bhn-yxm1r.4).

``set_key`` takes the file's text and gives the edited text. It writes nothing: the one-path write (M2.2b)
installs the bytes. An existing key keeps its place, its spacing and its trailing comment, and a new key goes at
the end of its table, so a diff of the two texts shows the one key. A table that the path needs and the file lacks
is added at the end of the file. A new key goes above the blank lines and comments that follow its table's last
key, so a comment above the next table stays with it.

An edit that would leave the file unrepresentable is refused with ``save.invalid``, naming the file, and the text
stays as it was: the file doesn't parse, a step of the path is a value where a table is needed, an index is past
the end of an array, or the value is one TOML can't hold, such as ``None`` (TOML has no null, so an optional field
is omitted)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import tomlkit
from benchhand_contracts import Finding
from tomlkit.exceptions import TOMLKitError
from tomlkit.items import AoT, Array, InlineTable, Table

from benchhand_core.project.toml import SAVE_INVALID, parse_toml
from benchhand_core.record.finding import error

type Step = str | int


def set_key(path: str, text: str, keys: Sequence[Step], value: Any) -> str | Finding:
    """``text``, the TOML of the file ``path``, with the key at ``keys`` set to ``value``.

    ``keys`` walks down from the top: a string is a key of a table, an integer an index of an array, and the last
    step is the key or index to set. A missing key is added, and a missing table on the way is added."""
    parsed = parse_toml(path, text)
    if isinstance(parsed, Finding):
        return parsed
    try:
        document = tomlkit.parse(text)
        _assign(document, list(keys), value)
        return tomlkit.dumps(document)
    except (TOMLKitError, TypeError, ValueError, KeyError, IndexError) as refusal:
        return error(SAVE_INVALID, path, f"{path} can't take {_named(keys)}: {_reason(refusal)}")


def _named(keys: Sequence[Step]) -> str:
    return ".".join(str(step) for step in keys) or "an empty key path"


def _reason(refusal: Exception) -> str:
    if isinstance(refusal, (KeyError, IndexError)):
        return "a step of the path isn't in the file"
    if isinstance(refusal, TypeError):
        return "a step of the path is a value, not a table or an array"
    return type(refusal).__name__


def _assign(document: Any, keys: list[Step], value: Any) -> None:
    if not keys:
        raise ValueError("no key to set")
    holder = document
    for step in keys[:-1]:
        holder = _step_into(holder, step)
    new = _adds(holder, keys[-1])
    holder[keys[-1]] = _plain(value)
    if new and isinstance(holder, Table):
        _above_trailing_trivia(holder)


def _adds(holder: Any, step: Step) -> bool:
    """Whether setting ``step`` adds a key to the table ``holder``, not replacing a value."""
    return isinstance(holder, (Table, dict)) and step not in holder


def _above_trailing_trivia(table: Table) -> None:
    """Move the key just added to the end of ``table`` above the blank lines and comments that follow its last key,
    which belong to whatever comes next. The container's own index of keys is stale afterwards, and the caller only
    renders it."""
    body = table.value.body
    last = len(body) - 1
    start = last
    while start > 0 and body[start - 1][0] is None:
        start -= 1
    if start < last:
        body.insert(start, body.pop())


def _step_into(holder: Any, step: Step) -> Any:
    """The table or array at ``step`` of ``holder``, added as a table when ``holder`` is a table without it."""
    if isinstance(holder, (AoT, Array, list)):
        child = holder[_index(step)]
    elif isinstance(holder, (Table, InlineTable, dict)):
        child = _member(holder, _key(step))
    else:
        raise TypeError("not a container")
    if not isinstance(child, (dict, list)):
        raise TypeError("not a container")
    return child


def _member(table: Any, key: str) -> Any:
    if key not in table:
        table[key] = tomlkit.table()
    return table[key]


def _key(step: Step) -> str:
    if not isinstance(step, str):
        raise TypeError("a table takes a key")
    return step


def _index(step: Step) -> int:
    if not isinstance(step, int):
        raise TypeError("an array takes an index")
    return step


def _plain(value: Any) -> Any:
    """``value`` for tomlkit, which has no representation for None."""
    if value is None:
        raise ValueError("TOML has no null")
    return value
