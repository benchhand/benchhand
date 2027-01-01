# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The warm-up of the runnable provider environments that a host starts without a tool call (spec 010, FR-036,
FR-074; spec 014, FR-003, FR-054).

``env.warm`` and the server's start share it: the runnable providers are the authorized and selected ones whose
environment the host builds, so a provider that only a project's manifest names, or one ``providers.select`` leaves
out, is never warmed. With none, nothing starts. The start returns once the warm-up runs (``ProviderHost.warm``).

``opened_runnable`` takes any change first (the host's input check), then chooses the providers, opens their files and
checks that the opened bytes are of the snapshot the choice was made from, so the locks opened and the uses reported
are of one snapshot (bead bhn-krsec)."""

from __future__ import annotations

from benchhand_core.middleware import ToolReport
from benchhand_core.providers.environments.warmer import WarmStart
from benchhand_core.providers.host import ProviderHost
from benchhand_core.providers.inputs import OpenedInputs
from benchhand_core.providers.inspection import ProviderInspection
from benchhand_core.providers.reload import snapshot_moved

__all__ = ["opened_runnable", "runnable_environments", "warm_runnable"]


def runnable_environments(host: ProviderHost) -> list[ProviderInspection]:
    """The runnable providers whose environments the host builds, read without starting anything."""
    return [
        each
        for each in host.inspect().providers
        if each.authorization == "runnable" and each.builds_environment
    ]


def warm_runnable(host: ProviderHost, report: ToolReport) -> WarmStart | None:
    """Start the warm-up of the runnable environments, or reuse the one that runs, and return at once; None, with
    nothing started, when no runnable provider builds an environment. The files the warm-up builds from are opened
    through ``report``. Raises ``ProviderFailure`` for a settings file, manifest or lock that changed or can't be
    opened."""
    runnable, opened = opened_runnable(host, report)
    if not runnable:
        return None
    return host.warm(opened)


def opened_runnable(host: ProviderHost, report: ToolReport) -> tuple[list[ProviderInspection], OpenedInputs]:
    """The runnable providers whose environments the host builds and their files opened through ``report``, both of
    one snapshot of the host: a change is taken first, and a snapshot taken while the files were opened refuses
    with ``infra.provider.manifest_changed``. Raises ``ProviderFailure`` as ``open_inputs`` does."""
    if (refused := host.check_inputs()) is not None:
        raise refused
    generation = host.generation
    runnable = runnable_environments(host)
    opened = host.open_inputs(report, [each.name for each in runnable])
    if opened.snapshot is None or opened.snapshot.generation != generation:
        raise snapshot_moved()
    return runnable, opened
