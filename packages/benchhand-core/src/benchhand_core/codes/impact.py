# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The finding codes of impact: the impact comparison of two versions.

The summaries were written from the messages at the emission sites, and no owner has reviewed them."""

from __future__ import annotations

from collections.abc import Mapping

CODES: Mapping[str, str] = {
    "impact.affected_parts_unresolved": "an affected part names no part of the side that is compared",
    "impact.version_unknown": "a version named for a comparison isn't a sealed version or a version label",
}
