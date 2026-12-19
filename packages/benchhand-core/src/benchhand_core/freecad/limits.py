# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Spec 015's limits (FR-040; research R12; ADR-0024; ADR-0026): the three waits it declares for spec 009's limit
registry, and the addon fetch's fixed byte cap.

Each entry is a field of the ``freecad`` table (``FreecadSettings``) in ``benchhand.toml``. Its default and minimum
come from the generated field in ``config/benchhand``, and its ceiling is derived (ADR-0024, decision 7): 16 times
the default, so 240, 1,920 and 9,600 seconds. Each layer overrides the ones below it within that range (ADR-0026).
The registry loads ``LIMITS``; this module registers nothing.

The managed download's transfer and extraction bounds are not here: they are spec 009's fixed constants in
``benchhand_core.env.limits`` (FR-017; security cut S24)."""

from __future__ import annotations

from typing import Final

from benchhand_contracts.models.config.benchhand_schema import FreecadSettings
from benchhand_contracts.models.config.limits_schema import LimitUnit

from benchhand_core.config.limits import LimitEntry

OWNER = "015"

LIMITS: tuple[LimitEntry, ...] = (
    LimitEntry("freecad.version_read_timeout_s", OWNER, FreecadSettings, LimitUnit.seconds),
    LimitEntry("freecad.probe_timeout_s", OWNER, FreecadSettings, LimitUnit.seconds),
    LimitEntry("freecad.addon_fetch_timeout_s", OWNER, FreecadSettings, LimitUnit.seconds),
)
"""The version read (FR-007), the probe (FR-036 to FR-038) and one addon's fetch (FR-021), in FR-040's order."""

ADDON_FETCH_MAX_BYTES: Final = 536_870_912
"""The most bytes one addon's commit archive may fetch: 512 MiB (FR-021). A fixed constant, not a setting
(ADR-0026, decisions 3 and 6), so ``benchhand.toml`` has no ``freecad.addon_fetch_max_bytes``."""
