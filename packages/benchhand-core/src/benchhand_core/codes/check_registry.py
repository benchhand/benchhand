# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The finding codes of check: the check registry (design-v8.7 section 2; the flow loader names a check list entry that isn't in it)."""

from __future__ import annotations

from collections.abc import Mapping

CODES: Mapping[str, str] = {
    "check.unknown_id": "a check list of flow.toml names no check of the registry",
}
