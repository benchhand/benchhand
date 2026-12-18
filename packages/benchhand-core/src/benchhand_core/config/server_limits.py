# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Spec 014's limits, declared for the limit registry (FR-006, FR-026, FR-038 to FR-040; data-model.md,
``ServerSettings``; ADR-0024): the MCP server's request, concurrency, shutdown and root-discovery bounds, fields
of the ``server`` table in ``benchhand.toml``. The server isn't built yet, so its owner module sits beside the
loader, like spec 010's ``provider_limits``.

Each entry's default and minimum come from its generated field in ``config/benchhand``, and each ceiling is
derived (ADR-0024, decision 7): 16 times the default. The one stated ceiling is ``server.max_in_flight_calls``'s,
64, the spec's number in place of the derived 128. Each layer overrides the ones below it within that range
(spec 009 FR-074; ADR-0024, amendment; ADR-0026). The config package doesn't import this module; the registry
loads it."""

from __future__ import annotations

from benchhand_contracts.models.config.benchhand_schema import ServerSettings
from benchhand_contracts.models.config.limits_schema import LimitUnit

from benchhand_core.config.limits import LimitEntry

OWNER = "014"

MAX_IN_FLIGHT_CEILING = 64
"""The most calls the server may run at once, whatever a file or ``--limit`` sets (FR-039): the spec states 64,
below the derived 128."""

LIMITS: tuple[LimitEntry, ...] = (
    LimitEntry("server.max_request_bytes", OWNER, ServerSettings, LimitUnit.bytes),
    LimitEntry(
        "server.max_in_flight_calls",
        OWNER,
        ServerSettings,
        LimitUnit.entries,
        stated_ceiling=MAX_IN_FLIGHT_CEILING,
    ),
    LimitEntry("server.max_waiting_calls", OWNER, ServerSettings, LimitUnit.entries),
    LimitEntry("server.shutdown_grace_s", OWNER, ServerSettings, LimitUnit.seconds),
    LimitEntry("server.roots_discovery_timeout_s", OWNER, ServerSettings, LimitUnit.seconds),
)
"""The five entries of data-model.md's ``ServerSettings`` table, in its order. The registry loads them; this
module registers nothing."""
