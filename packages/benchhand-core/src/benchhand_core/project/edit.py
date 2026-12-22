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

A mapping that replaces an existing assignment (``wall = 2.4  # mm`` to ``wall = {value = 2.4, min = 1.6}``) is
written inline, so the key stays where it is and keeps its trailing comment. An edit that sets a key to the value it
already holds returns the text as it was, so ``+60`` stays ``+60``.

An edit that would leave the file unrepresentable is refused with ``save.invalid``, naming the file, and the text
stays as it was: the file doesn't parse, a step of the path is a value where a table is needed, an index is past
the end of an array, the value is one TOML can't hold, such as ``None`` (TOML has no null, so an optional field
is omitted), or the path and the value together nest deeper than ``MAX_DEPTH`` levels."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import tomlkit
from benchhand_contracts import Finding
from tomlkit.exceptions import TOMLKitError
from tomlkit.items import AoT, Array, InlineTable, Table
from tomlkit.toml_document import TOMLDocument

from benchhand_core.config.lines import MAX_DEPTH, depth_over
from benchhand_core.project.toml import SAVE_INVALID, parse_toml
from benchhand_core.record.finding import error

type Step = str | int

_MISSING = object()


def set_key(path: str, text: str, keys: Sequence[Step], value: Any) -> str | Finding:
    """``text``, the TOML of the file ``path``, with the key at ``keys`` set to ``value``.

    ``keys`` walks down from the top: a string is a key of a table, an integer an index of an array, and the last
    step is the key or index to set. A missing key is added, and a missing table on the way is added."""
    parsed = parse_toml(path, text)
    if isinstance(parsed, Finding):
        return parsed
    if len(keys) + depth_over(value, MAX_DEPTH) > MAX_DEPTH:
        return error(
            SAVE_INVALID, path, f"{path} can't take {_named(keys)}: it nests deeper than {MAX_DEPTH} levels"
        )
    if keys and _same(_current(parsed, keys), value):
        return text
    try:
        document = tomlkit.parse(text)
        _assign(document, list(keys), value)
        edited = tomlkit.dumps(document)
    except (TOMLKitError, TypeError, ValueError, KeyError, IndexError, RecursionError) as refusal:
        return error(SAVE_INVALID, path, f"{path} can't take {_named(keys)}: {_reason(refusal)}")
    if isinstance(parse_toml(path, edited), Finding):
        return error(
            SAVE_INVALID, path, f"{path} can't take {_named(keys)}: the edited text isn't valid TOML"
        )
    return edited


def _current(document: Any, keys: Sequence[Step]) -> Any:
    """The value the parsed ``document`` holds at ``keys``, or ``_MISSING`` when there is none, or the path asks a
    string, a number or another value to be a table or an array: a key reaches into a table and an index into an
    array, and nothing else."""
    node = document
    for step in keys:
        if isinstance(node, dict) and isinstance(step, str):
            node = node.get(step, _MISSING)
        elif isinstance(node, list) and isinstance(step, int) and -len(node) <= step < len(node):
            node = node[step]
        else:
            return _MISSING
        if node is _MISSING:
            return _MISSING
    return node


def _same(held: Any, new: Any) -> bool:
    """Whether ``new`` is what the file holds already, down to each value's type: ``1`` isn't ``True`` or ``1.0``."""
    if held is _MISSING or type(held) is not type(new):
        return False
    if isinstance(held, dict):
        return held.keys() == new.keys() and all(_same(held[key], new[key]) for key in held)
    if isinstance(held, list):
        return len(held) == len(new) and all(_same(one, other) for one, other in zip(held, new, strict=True))
    return bool(held == new)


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
    last = _last_step(holder, keys[-1])
    new = _adds(holder, last)
    outgoing = _trailing_trivia(holder, last)
    holder[last] = _plain(value) if _is_block(holder, last) else _inline(_plain(value))
    if outgoing:
        body = holder[last].value.body
        del body[_trivia_start(body) :]
        body.extend(outgoing)
    if new and isinstance(holder, Table):
        _above_trailing_trivia(holder)


def _trailing_trivia(holder: Any, step: Step) -> list[Any]:
    """The blank lines and comments after the last key of the table at ``step`` of ``holder``, which is about to be
    replaced: they belong to whatever follows it, so the replacement keeps them."""
    if not isinstance(holder, (AoT, Table, TOMLDocument)) or isinstance(holder, InlineTable):
        return []
    members: Any = holder
    try:
        old = members[step]
    except (KeyError, IndexError):
        return []
    if not isinstance(old, Table):
        return []
    body = old.value.body
    return body[_trivia_start(body) :]


def _trivia_start(body: list[Any]) -> int:
    """The index in ``body`` of the blank lines and comments that end it."""
    start = len(body)
    while start > 0 and body[start - 1][0] is None:
        start -= 1
    return start


def _last_step(holder: Any, step: Step) -> Step:
    """``step``, when it is the kind ``holder`` takes: a key of a table, an index of an array."""
    return _index(step) if isinstance(holder, (AoT, Array, list)) else _key(step)


def _is_block(holder: Any, step: Step) -> bool:
    """Whether ``step`` of ``holder`` is, or would be, a table of its own (a ``[header]``) rather than an assignment:
    a new key of a table, an existing one that is a table or an array of tables, or an element of an array of
    tables, which tomlkit takes only as a table."""
    if isinstance(holder, AoT):
        return True
    if not isinstance(holder, (Table, dict)) or isinstance(holder, InlineTable):
        return False
    members: Any = holder
    return step not in members or isinstance(members[step], (Table, AoT))


def _inline(value: Any) -> Any:
    """``value`` with each mapping an inline table, so an assignment stays on its line."""
    if isinstance(value, dict):
        table = tomlkit.inline_table()
        for key, each in value.items():
            table[key] = _inline(each)
        return table
    if isinstance(value, (list, tuple)):
        array = tomlkit.array()
        for each in value:
            array.append(_inline(each))
        return array
    return value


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
