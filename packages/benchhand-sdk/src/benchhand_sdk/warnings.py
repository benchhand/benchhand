# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The kernel's Boolean warnings, kept for diagnosis (spec 016, FR-046).

A Boolean can finish and still warn, such as OCCT's acquired self-intersection of an argument. :func:`record` keeps
those warnings in call order for the run, :func:`recorded` returns them and :func:`clear` forgets them (the part
runner clears them between parts). A refused safe edit also carries its own Boolean's warnings in its error text: it
reads them from its own buffer, :func:`collecting`, which the run-wide cap of :data:`LIMIT` doesn't empty, so a long
run still diagnoses the edit that fails.

The warnings are for reading. Nothing in the SDK decides to accept or refuse an edit from them, and they leave the
Boolean's fuzzy tolerance as it was.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from contextlib import contextmanager

__all__ = ["clear", "collecting", "record", "recorded"]

LIMIT = 200
"""The most warnings kept for the run; later ones are dropped, so a long run stays bounded."""

EDIT_LIMIT = 50
"""The most warnings one edit's buffer keeps, whatever the run has kept."""

_recorded: list[str] = []
_buffers: list[list[str]] = []


def record(texts: Iterable[str]) -> None:
    """Keep ``texts``, in order, up to :data:`LIMIT` in all for the run, and up to :data:`EDIT_LIMIT` in each open
    :func:`collecting` buffer."""
    for text in texts:
        if len(_recorded) < LIMIT:
            _recorded.append(text)
        for buffer in _buffers:
            if len(buffer) < EDIT_LIMIT:
                buffer.append(text)


def recorded() -> tuple[str, ...]:
    """Every warning kept since the last :func:`clear`."""
    return tuple(_recorded)


def clear() -> None:
    _recorded.clear()


@contextmanager
def collecting() -> Iterator[list[str]]:
    """A buffer of the warnings recorded while the block runs, apart from the run's history: :func:`clear` and the
    run's :data:`LIMIT` don't touch it. Read it inside the block, or after it."""
    buffer: list[str] = []
    _buffers.append(buffer)
    try:
        yield buffer
    finally:
        _buffers.pop()
