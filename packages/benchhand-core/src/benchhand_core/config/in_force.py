# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The limits in force for one call (spec 009, FR-072; bead bhn-04j49).

The chain sets the resolved limits of the call's project here for the length of the call (``in_force``), so code
that reads a limit deep inside a body, a loader or a job thread started from it, gets the value the run resolved,
not the registry default. Context variables are copied into a thread that starts from ``contextvars.copy_context()``,
as ``model.build``'s job does, so a job keeps the limits of the call that started it. With none in force, every
reader gets the entry's default."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import TYPE_CHECKING

if (
    TYPE_CHECKING
):  # no import at run time: the readers of a limit import this module, and the registry imports them
    from benchhand_core.config.limits import LimitEntry, ResolvedLimits

_LIMITS: ContextVar[ResolvedLimits | None] = ContextVar("limits_in_force", default=None)


def current() -> ResolvedLimits | None:
    """The limits in force, or None when no call set any."""
    return _LIMITS.get()


def resolved(default: ResolvedLimits) -> ResolvedLimits:
    """The limits in force, else ``default``: the run's own, which a body holds from the start."""
    held = _LIMITS.get()
    return default if held is None else held


def value(entry: LimitEntry) -> int:
    """The value of ``entry`` in force, else its default."""
    held = _LIMITS.get()
    found = None if held is None else held.values.get(entry.name)
    return entry.default if found is None else found.value


@contextmanager
def in_force(limits: ResolvedLimits | None) -> Iterator[None]:
    """Run the block with ``limits`` in force; None keeps the ones outside."""
    if limits is None:
        yield
        return
    token = _LIMITS.set(limits)
    try:
        yield
    finally:
        _LIMITS.reset(token)
