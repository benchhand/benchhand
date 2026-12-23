# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The finding codes of bom: the bill of materials.

The summaries were written from the messages at the emission sites, and no owner has reviewed them."""

from __future__ import annotations

from collections.abc import Mapping

CODES: Mapping[str, str] = {
    "bom.level": "a bill of materials line's level doesn't start at 0 or 1, or skips a parent depth",
    "bom.mismatch": "a bill of materials cell doesn't match its part record",
    "bom.missing_part": "a part has no bill of materials row",
    "bom.quantity": "a bill of materials quantity differs from the number of times assembly.yaml places the part",
    "bom.unknown_part": "a bill of materials line names a part number that has no part record and isn't an assembly",
}
