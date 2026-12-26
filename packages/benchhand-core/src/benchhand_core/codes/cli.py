# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The finding codes of cli: the CLI's own findings about providers (spec 009, FR-053) and the port of ``benchhand
serve`` (FR-003)."""

from __future__ import annotations

from collections.abc import Mapping

CODES: Mapping[str, str] = {
    "cli.port_unavailable": "benchhand serve can't listen on the loopback port it was given, so it serves nothing",
    "cli.provider_name_reserved": "a provider is named like a core command of the CLI, so its cli entries aren't mounted and the core command keeps the name",
}
