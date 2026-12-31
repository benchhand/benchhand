# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The record limit a run resolved, ``assembly.max_depth``, in force for the validation inside ``in_force``. With none
set, the rule reads its registry default."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

_DEPTH: ContextVar[int | None] = ContextVar("record_max_depth", default=None)


def max_depth(default: int) -> int:
    """The nesting depth bound in force, else `default`."""
    value = _DEPTH.get()
    return default if value is None else value


@contextmanager
def in_force(*, depth: int | None = None) -> Iterator[None]:
    """Run the block with the given depth in force; None keeps the one outside."""
    token = _DEPTH.set(depth if depth is not None else _DEPTH.get())
    try:
        yield
    finally:
        _DEPTH.reset(token)
