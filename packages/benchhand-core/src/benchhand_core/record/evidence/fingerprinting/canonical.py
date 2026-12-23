# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The canonical JSON of a fingerprint and its digest, with the one shared hash state for the text of a large value (see `record.evidence.fingerprints`)."""

from __future__ import annotations

import hashlib
import json
from typing import Any


class Canonical:
    """A value already written as canonical JSON (`canonical_json`), to stand where the value would in one that
    `digest` forms. The text is the same as the value's own, so a digest does not change: a large value that many
    digests share is serialized once, and hashed once for each cached prefix that leads up to it (`hashed_after`)."""

    __slots__ = ("_states", "text")

    def __init__(self, value: Any) -> None:
        self.text = canonical_json(value)
        self._states: dict[str, Any] = {}

    def hashed_after(self, prefix: str) -> Any:
        """A sha256 that has hashed `prefix` and then this text, as UTF-8. The state after a prefix is kept, for a
        bounded number of prefixes (`_KEPT_STATES`), and each call is given a copy of it, so the text is hashed once per
        cached prefix. Once all the slots are full, a prefix that is not cached is hashed with the text again on every
        call: the bound limits memory, not the work for an uncached prefix."""
        state = self._states.get(prefix)
        if state is None:
            state = hashlib.sha256((prefix + self.text).encode("utf-8"))
            if len(self._states) < _KEPT_STATES:
                self._states[prefix] = state
        return state.copy()


_KEPT_STATES = 16  # the texts a Canonical keeps a hash state after; the fingerprints write it after one


_JSON: dict[str, Any] = {
    "sort_keys": True,
    "separators": (",", ":"),
    "ensure_ascii": False,
    "allow_nan": False,
}


class _HoldsCanonical(Exception):
    """A value being written holds a Canonical, so it is written around it (`_chunks`)."""


def _plain(other: Any) -> str:
    if isinstance(other, Canonical):
        raise _HoldsCanonical
    return str(other)


def _key(key: Any) -> str:
    """A mapping key as `json.dumps` writes it, by its own encoder, so a key it would refuse is refused."""
    return json.dumps({key: None}, **_JSON)[1 : -len(":null}")]


def _chunks(value: Any) -> list[str | Canonical]:
    """`value` as canonical JSON, in pieces: each Canonical stands as itself, each other piece is written by
    `json.dumps`. A value that holds no Canonical is one piece. One that does is a dict, list or tuple (`json.dumps`
    reaches a Canonical only through those), written as `json.dumps` writes it: the items of a dict sorted, then
    each key and value with no whitespace. No data value can stand for a Canonical: none is spliced in by text."""
    if isinstance(value, Canonical):
        return [value]
    try:
        return [json.dumps(value, default=_plain, **_JSON)]
    except _HoldsCanonical:
        pass
    if isinstance(value, dict):
        pairs = [(f"{_key(key)}:", child) for key, child in sorted(value.items())]
        return _joined("{", pairs, "}")
    return _joined("[", [("", child) for child in value], "]")


def _joined(opening: str, pairs: list[tuple[str, Any]], closing: str) -> list[str | Canonical]:
    found: list[str | Canonical] = [opening]
    for index, (label, child) in enumerate(pairs):
        found.append(("," if index else "") + label)
        found.extend(_chunks(child))
    found.append(closing)
    return found


def _text(chunk: str | Canonical) -> str:
    return chunk.text if isinstance(chunk, Canonical) else chunk


def canonical_json(value: Any) -> str:
    """`value` as canonical JSON: sorted keys, no whitespace, not ASCII-escaped. A `Canonical` inside it is
    written as its own text; any other value JSON can't hold is written as its `str`."""
    return "".join(_text(chunk) for chunk in _chunks(value))


def digest(value: Any) -> str:
    """sha256 of `value` as canonical JSON: sorted keys, no whitespace, UTF-8 (impact.py:172). The one canonical
    JSON of record evidence: the acceptance digest and every fingerprint go through it. NaN and Infinity raise
    ValueError (layout.py:767); any other value JSON can't hold is written as its `str`. The first `Canonical` in
    the text starts from the hash state it keeps after the text before it, so its own text is not hashed again."""
    chunks = _chunks(value)
    first = next((index for index, chunk in enumerate(chunks) if isinstance(chunk, Canonical)), None)
    if first is None:
        return hashlib.sha256("".join(map(_text, chunks)).encode("utf-8")).hexdigest()
    shared = chunks[first]
    assert isinstance(shared, Canonical)
    hashed = shared.hashed_after("".join(map(_text, chunks[:first])))
    hashed.update("".join(map(_text, chunks[first + 1 :])).encode("utf-8"))
    return str(hashed.hexdigest())
