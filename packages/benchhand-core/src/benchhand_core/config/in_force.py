# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The limits in force for one call (spec 009, FR-072; bead bhn-04j49).

The chain sets the resolved limits of the call's project here for the length of the call (``in_force``), so code
that reads a limit deep inside a body, a loader or a job thread started from it, gets the value the run resolved,
not the registry default. Context variables are copied into a thread that starts from ``contextvars.copy_context()``,
as ``model.build``'s job does, so a job keeps the limits of the call that started it. With none in force, every
reader gets the entry's default.

A server that binds a project after start puts that project's whole binding snapshot in force
(``SettingsInForce``): its limits, and the findings and file reads of the load they came from, so a report of the
configuration, ``env.doctor``'s ``config`` check and each call's stamp, names the files the bound project's limits
were read from, and the findings about them (spec 014, FR-056)."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import TYPE_CHECKING

if (
    TYPE_CHECKING
):  # no import at run time: the readers of a limit import this module, and the registry imports them
    from benchhand_contracts import Finding

    from benchhand_core.config.limits import LimitEntry, ResolvedLimits
    from benchhand_core.config.load import ConfigRead


@dataclass(frozen=True)
class SettingsInForce:
    """One binding's settings for a call: the resolved limits and, when they were loaded for a project bound after
    start, the loader's findings and the files it read. None for either is the run's own, which a body holds from
    the start."""

    limits: ResolvedLimits
    findings: tuple[Finding, ...] | None = None
    reads: tuple[ConfigRead, ...] | None = None


_IN_FORCE: ContextVar[SettingsInForce | None] = ContextVar("settings_in_force", default=None)


def current() -> ResolvedLimits | None:
    """The limits in force, or None when no call set any."""
    held = _IN_FORCE.get()
    return None if held is None else held.limits


def resolved(default: ResolvedLimits) -> ResolvedLimits:
    """The limits in force, else ``default``: the run's own, which a body holds from the start."""
    held = current()
    return default if held is None else held


def findings(default: tuple[Finding, ...]) -> tuple[Finding, ...]:
    """The loader's findings about the files the limits in force were read from, else ``default``, the run's own."""
    held = _IN_FORCE.get()
    return default if held is None or held.findings is None else held.findings


def reads(default: tuple[ConfigRead, ...]) -> tuple[ConfigRead, ...]:
    """The files the limits in force were read from, each with the digest of its bytes, else ``default``, the
    run's own."""
    held = _IN_FORCE.get()
    return default if held is None or held.reads is None else held.reads


def value(entry: LimitEntry) -> int:
    """The value of ``entry`` in force, else its default."""
    held = current()
    found = None if held is None else held.values.get(entry.name)
    return entry.default if found is None else found.value


@contextmanager
def in_force(settings: ResolvedLimits | SettingsInForce | None) -> Iterator[None]:
    """Run the block with ``settings`` in force, a binding's limits alone or its whole snapshot; None keeps the ones
    outside."""
    if settings is None:
        yield
        return
    held = settings if isinstance(settings, SettingsInForce) else SettingsInForce(settings)
    token = _IN_FORCE.set(held)
    try:
        yield
    finally:
        _IN_FORCE.reset(token)
