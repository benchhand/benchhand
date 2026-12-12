# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Spec 013's fixed bound on the ``flow.impact`` payload (FR-041, FR-056, FR-061; ADR-0024, amendment). It is a
constant, not a setting: ``benchhand.toml`` holds no ``impact`` table. The value is an estimate that the spec's
review gate measures."""

from __future__ import annotations

IMPACT_MAX_ENTRIES = 1000
"""The most entries each list and map of the ``flow.impact`` payload keeps, after sorting by its key; the
payload's ``truncated`` counts the rest (FR-056). The in-process result is never cut. Bound for the impact
payload (B4), not built yet."""
