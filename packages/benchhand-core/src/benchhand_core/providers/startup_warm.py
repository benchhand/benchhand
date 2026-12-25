# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The warm-up of the runnable provider environments that a host starts without a tool call (spec 010, FR-036,
FR-074; spec 014, FR-003, FR-054).

``env.warm`` and the server's start share it: the runnable providers are the authorized and selected ones whose
environment the host builds, so a provider that only a project's manifest names, or one ``providers.select`` leaves
out, is never warmed. With none, nothing starts. The start returns once the warm-up runs (``ProviderHost.warm``)."""

from __future__ import annotations

from benchhand_core.middleware import ToolReport
from benchhand_core.providers.environments.warmer import WarmStart
from benchhand_core.providers.host import ProviderHost
from benchhand_core.providers.inspection import ProviderInspection

__all__ = ["runnable_environments", "warm_runnable"]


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
    runnable = runnable_environments(host)
    if not runnable:
        return None
    return host.warm(host.open_inputs(report, [each.name for each in runnable]))
