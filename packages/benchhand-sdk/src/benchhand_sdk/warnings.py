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

An edit that goes on after a problem, such as a cosmetic fillet the kernel refused (FR-047), logs a warning on a logger
under ``benchhand_sdk``. :func:`carry_warnings` runs a part's build and adds every such warning, in order, to the
result's ``warnings`` list, for diagnosis only.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from typing import Any

__all__ = ["carry_warnings", "clear", "collect_warnings", "collecting", "record", "recorded"]

LOGGER = "benchhand_sdk"
"""The logger whose records :func:`collect_warnings` takes: the SDK's own, which every SDK module's logger is under."""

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


class _Collector(logging.Handler):
    def __init__(self) -> None:
        super().__init__(level=logging.WARNING)
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.messages.append(record.getMessage())


@contextmanager
def collect_warnings() -> Iterator[list[str]]:
    """The messages of every warning the SDK logs inside the block, in order. The list fills as they are logged."""
    collector = _Collector()
    logger = logging.getLogger(LOGGER)
    logger.addHandler(collector)
    try:
        yield collector.messages
    finally:
        logger.removeHandler(collector)


def carry_warnings(build: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    """``build()``'s result, with a ``warnings`` list of the SDK's warnings logged while it ran. A result with none
    has no ``warnings`` key."""
    with collect_warnings() as messages:
        result = build()
    if messages:
        result = {**result, "warnings": [*result.get("warnings", []), *messages]}
    return result
