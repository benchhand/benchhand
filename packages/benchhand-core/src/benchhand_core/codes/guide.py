# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The finding codes of guide: the guide tool.

The summaries were written from the messages at the emission sites, and no owner has reviewed them."""

from __future__ import annotations

from collections.abc import Mapping

CODES: Mapping[str, str] = {
    "guide.fragment_invalid": "a guide fragment or tool-notes path is outside the guide folder, or its heading is missing",
    "guide.role_unknown": "the flow names no such role",
    "guide.topic_unknown": "the guide holds no topic of the name asked for",
    "guide.unit_ambiguous": "a unit names more than one item of the record",
    "guide.unit_nothing_open": "no open gate or next action concerns a unit's item",
    "guide.unit_unknown": "the record holds no item of the unit's name",
}
