# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What a part sheet lays out, shared by the drawing provider, which draws by these tables, and the core's record
checks, which refuse before any build what the provider can't draw, naming the values it can (design-v8.7 §10 Part
sheets; bead bhn-tokcz).

The record's contract names more than the layer draws yet: portrait sheets and the ANSI sizes among them. The save
refuses those with ``drawing.unsupported`` and the values below, so a table the save accepts is never one the build
then leaves undrawn for them. What a dimension measures on its features' kinds is judged once the part's
``features.json`` is known, by the provider, whose refusal names the kinds it measures."""

from __future__ import annotations

from types import MappingProxyType

SHEET_SIZES_MM = MappingProxyType(
    {
        "A4": (297.0, 210.0),
        "A3": (420.0, 297.0),
        "A2": (594.0, 420.0),
        "A1": (841.0, 594.0),
        "A0": (1189.0, 841.0),
    }
)
"""The sheet sizes the layer draws, ISO 216's A sizes, each as its width and height in landscape."""
ORIENTATIONS = ("landscape",)
"""The sheet orientations the layer draws."""
