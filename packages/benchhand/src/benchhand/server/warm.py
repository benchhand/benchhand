# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The warm-up of a provider host that ``benchhand mcp`` starts without a tool call (spec 014, FR-003, FR-054; bead
bhn-qmn20): the start host's, when the server starts in a project, and the host of a project ``project.open`` or
the root discovery bound after start, when it is made. Both start the same warm-up of the host's runnable provider
selection (``warm_runnable``), on a thread of their own, and never wait for it."""

from __future__ import annotations

import logging

from benchhand_core.middleware import InputOutsideRoots, ToolReport
from benchhand_core.providers import ProviderHost
from benchhand_core.providers.diagnostics import ProviderFailure
from benchhand_core.providers.startup_warm import warm_runnable

__all__ = ["warm_host"]

log = logging.getLogger("benchhand.server")


def warm_host(host: ProviderHost, report: ToolReport) -> None:
    """Start the warm-up of ``host``'s runnable provider selection, as ``env.warm`` does, with the files it builds
    from opened through ``report``. A warm-up that can't start, because a file it builds from changed or lies outside
    the allowed roots, is logged and leaves the server as it is: no call depends on it. The log names the finding's
    code and its fixed message, never a resolved path."""
    try:
        warm_runnable(host, report)
    except ProviderFailure as failure:
        log.warning("the provider warm-up didn't start: %s (%s)", failure.code, failure.message)
    except InputOutsideRoots as refused:
        log.warning(
            "the provider warm-up didn't start: %s (%s)", refused.finding.code, refused.finding.message
        )
