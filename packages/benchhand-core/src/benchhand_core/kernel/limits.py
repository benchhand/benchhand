# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Spec 016's limits (FR-018, FR-040, FR-051; research R11; ADR-0024; ADR-0026): the three tunable numbers of
the build kernel, declared for spec 009's limit registry.

Each entry is a field of the ``kernel`` table (``KernelSettings``) in ``benchhand.toml``. Its default and minimum
come from the generated field in ``config/benchhand``, and its ceiling is derived (ADR-0024, decision 7): 16 times
the default, so 64 workers, 480 seconds of diff budget and 80 seconds of reply headroom. Each layer overrides the
ones below it within that range (ADR-0026). The registry loads ``LIMITS``; this module registers nothing.

The fixed caps of FR-066 to FR-070 (the per-part scratch folder, the server-wide worker bound, the reply sizes)
are module constants of the code that enforces them, not entries here (ADR-0026)."""

from __future__ import annotations

from benchhand_contracts.models.config.limits_schema import LimitUnit
from benchhand_contracts.models.kernel.settings_schema import KernelSettings

from benchhand_core.config.limits import LimitEntry

OWNER = "016"

LIMITS: tuple[LimitEntry, ...] = (
    LimitEntry("kernel.build_workers", OWNER, KernelSettings, LimitUnit.entries),
    LimitEntry("kernel.diff_time_budget_s", OWNER, KernelSettings, LimitUnit.seconds),
    LimitEntry("kernel.diff_reply_headroom_s", OWNER, KernelSettings, LimitUnit.seconds),
)
"""The parts built at once (FR-018), the diff's exact-partition budget (FR-040) and the headroom kept for its
reply (FR-040), in FR-051's order."""
