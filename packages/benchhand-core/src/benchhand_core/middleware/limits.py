# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Spec 011's limits, declared for the limit registry (research R21; ADR-0024): the bounds on a call's arguments
(FR-069), fields of the ``chain`` table in ``benchhand.toml``, and the audit log's bounds (FR-047, FR-071; R9),
fields of the ``audit`` table.

Each entry's default and minimum come from its generated field (``config/benchhand`` for ``chain``, ``tool/audit``
for ``audit``). Each ceiling is derived (ADR-0024, decision 7): 16 times the default, or ``DEPTH_CEILING`` for the
arguments' depth. Each
layer overrides the ones below it within that range (ADR-0026)."""

from __future__ import annotations

from types import MappingProxyType

from benchhand_contracts.models.config.benchhand_schema import ChainSettings
from benchhand_contracts.models.config.limits_schema import LimitUnit
from benchhand_contracts.models.tool.audit_schema import AuditSettings

from benchhand_core.config.limits import LimitEntry

OWNER = "011"

LIMITS: tuple[LimitEntry, ...] = (
    LimitEntry("chain.max_arguments_bytes", OWNER, ChainSettings, LimitUnit.bytes),
    LimitEntry("chain.max_arguments_depth", OWNER, ChainSettings, LimitUnit.levels),
    LimitEntry("audit.retention_days", OWNER, AuditSettings, LimitUnit.days),
    LimitEntry("audit.rotate_bytes", OWNER, AuditSettings, LimitUnit.bytes),
)
"""The four entries of research R21, in its order. The registry loads them; this module registers nothing."""

ENTRIES = MappingProxyType({entry.name: entry for entry in LIMITS})
"""Each entry by its name."""
