# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Named fault points of benchhand's own writes, for the kill and pause tests (design-v8.7 §14, Kill tests; bead
bhn-gp6tx.3) [FI-1].

A write calls :func:`fault_point` with the name of each boundary it crosses, such as ``displaced`` after it has
renamed a path into its slot. With no hook installed the call does nothing. A test installs a hook with
:func:`fault_hook` for the block: the hook can run an editor's action at that exact point, pause the process until
the test releases it, or stop the process with ``SIGKILL``, so a race test has no timing in it."""

from __future__ import annotations

import contextlib
from collections.abc import Callable, Iterator
from contextvars import ContextVar

__all__ = ["fault_hook", "fault_point"]

_hook: ContextVar[Callable[[str], None] | None] = ContextVar("benchhand_fault_hook", default=None)


def fault_point(name: str) -> None:
    """Cross the fault point ``name``: call the installed hook with it, or do nothing when none is installed."""
    hook = _hook.get()
    if hook is not None:
        hook(name)


@contextlib.contextmanager
def fault_hook(hook: Callable[[str], None]) -> Iterator[None]:
    """Call ``hook`` with the name of every fault point the block crosses."""
    token = _hook.set(hook)
    try:
        yield
    finally:
        _hook.reset(token)
