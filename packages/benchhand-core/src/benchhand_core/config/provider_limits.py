# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Spec 010's hook deadlines, declared for the limit registry (010 FR-019; research R9; ADR-0024), fields of the
``providers`` table in ``benchhand.toml``. Spec 010's runtime isn't built yet, so this spec's loader, which reads
that table, declares them for it.

Each entry's default and minimum come from its generated field in ``provider/settings``, and each ceiling is
derived (ADR-0024, decision 7): 16 times the default. Each layer overrides the ones below it within that range
(ADR-0026). The config package doesn't import this module; the registry loads it."""

from __future__ import annotations

from types import MappingProxyType

from benchhand_contracts.models.config.limits_schema import LimitUnit
from benchhand_contracts.models.provider.settings_schema import (
    BenchhandProviderSettingsProvisional as ProviderSettings,
)

from benchhand_core.config.limits import LimitEntry

OWNER = "010"

LIMITS: tuple[LimitEntry, ...] = (
    LimitEntry("providers.hook_timeout_s", OWNER, ProviderSettings, LimitUnit.seconds),
    LimitEntry("providers.long_hook_timeout_s", OWNER, ProviderSettings, LimitUnit.seconds),
)
"""Spec 010's two hook deadlines. The registry loads them; this module registers nothing."""

# STUB(bhn-348m): the provider runtime's deadlines (`deadlines.py`) will read a hook's deadline here: a
# `providers.timeouts` override, `<provider>:<method>` then `<method>`, before the class deadlines above. Nothing
# reads the overrides yet. When the runtime does, an override the loader refused refuses the call with the
# loader's settings finding, naming the file and the parent key only, before any deadline is picked; it never
# falls back to the class deadline (spec 009, FR-073, owner ruling REFUSE of 2026-12-05).

ENTRIES = MappingProxyType({entry.name: entry for entry in LIMITS})
"""Each entry by its name."""
