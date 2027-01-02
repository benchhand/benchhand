# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The process plugins this release ships, which a build runs (``tools.model_build``) and the flow seed and the save's
``check.unlisted`` warning read, so the checks a flow is told to list are the ones the build expects (review of PR
#1819 r1, P1 3)."""

from __future__ import annotations

from benchhand_core.process.fdm.plugin import FdmPlugin
from benchhand_core.process.registry import ProcessRegistry
from benchhand_core.process.sheet import SheetPlugin


def shipped_processes() -> ProcessRegistry:
    """The registry of the shipped process plugins: FDM and sheet metal."""
    return ProcessRegistry.of(FdmPlugin(), SheetPlugin())
