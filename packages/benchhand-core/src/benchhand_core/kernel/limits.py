# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Spec 016's limits (FR-018, FR-040, FR-051; research R11; ADR-0024; ADR-0026; bead bhn-unu8x): the five tunable
numbers of the build kernel, declared for spec 009's limit registry.

Each entry is a field of the ``kernel`` table (``KernelSettings``) in ``benchhand.toml``. Its default and minimum
come from the generated field in ``config/benchhand``, and its ceiling is derived (ADR-0024, decision 7): 16 times
the default, so 64 workers, 480 seconds of diff budget, 80 seconds of reply headroom and 4 GiB of source bytes, but
for the source files, whose ceiling is the protocol's bound of 10,000 (``source_budget``). Each layer overrides the
ones below it within that range (ADR-0026). The registry loads ``LIMITS``; this module registers nothing.

The fixed caps of FR-066 to FR-070 (the per-part scratch folder, the server-wide worker bound, the reply sizes)
are module constants of the code that enforces them, not entries here (ADR-0026)."""

from __future__ import annotations

from types import MappingProxyType

from benchhand_contracts.models.config.limits_schema import LimitUnit
from benchhand_contracts.models.kernel.settings_schema import KernelSettings

from benchhand_core.config.limits import LimitEntry

OWNER = "016"
SOURCE_FILES_CEILING = 10_000
"""The protocol's bound of ``KernelPartSources.files``: a request holds no more, whatever the setting."""

LIMITS: tuple[LimitEntry, ...] = (
    LimitEntry("kernel.build_workers", OWNER, KernelSettings, LimitUnit.entries),
    LimitEntry("kernel.diff_time_budget_s", OWNER, KernelSettings, LimitUnit.seconds),
    LimitEntry("kernel.diff_reply_headroom_s", OWNER, KernelSettings, LimitUnit.seconds),
    LimitEntry(
        "kernel.source_max_files",
        OWNER,
        KernelSettings,
        LimitUnit.entries,
        # A request lists each file by path and sha256, and holds no more than the protocol's bound.
        stated_ceiling=SOURCE_FILES_CEILING,
    ),
    LimitEntry("kernel.source_max_bytes", OWNER, KernelSettings, LimitUnit.bytes),
)
"""The parts built at once (FR-018), the diff's exact-partition budget (FR-040) and the headroom kept for its
reply (FR-040), in FR-051's order, then the most files and the most bytes of them that one part's request may
hold (bead bhn-unu8x). ``model.diff`` reads the budget and the headroom (M4.4, bead bhn-hdcaj.4)."""

ENTRIES = MappingProxyType({entry.name: entry for entry in LIMITS})
"""Each entry by its name."""
