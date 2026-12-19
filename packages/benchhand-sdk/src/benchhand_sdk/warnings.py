# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The kernel's Boolean warnings, kept for diagnosis (spec 016, FR-046).

A Boolean can finish and still warn, such as OCCT's acquired self-intersection of an argument. :func:`record` keeps
those warnings in call order for the run, :func:`recorded` returns them and :func:`clear` forgets them (the part
runner clears them between parts). A refused safe edit also carries its own Boolean's warnings in its error text.

The warnings are for reading. Nothing in the SDK decides to accept or refuse an edit from them, and they leave the
Boolean's fuzzy tolerance as it was.
"""

from __future__ import annotations

from collections.abc import Iterable

__all__ = ["clear", "mark", "record", "recorded", "since"]

LIMIT = 200
"""The most warnings kept; later ones are dropped, so a long run stays bounded."""

_recorded: list[str] = []


def record(texts: Iterable[str]) -> None:
    """Keep ``texts``, in order, up to :data:`LIMIT` in all."""
    for text in texts:
        if len(_recorded) < LIMIT:
            _recorded.append(text)


def recorded() -> tuple[str, ...]:
    """Every warning kept since the last :func:`clear`."""
    return tuple(_recorded)


def clear() -> None:
    _recorded.clear()


def mark() -> int:
    """A position in the record, to read what is added after it with :func:`since`."""
    return len(_recorded)


def since(position: int) -> tuple[str, ...]:
    """The warnings kept after ``position``, which :func:`mark` gave."""
    return tuple(_recorded[position:])
