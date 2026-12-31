# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The finding codes of intent: the facts of manufacturing intent. The evidence assessment's own codes went with
record/evidence/ (M5.7 slice (e)), and those of a sealed version's record snapshot with the old storage (slice (f)).

The summaries were written from the messages at the emission sites, and no owner has reviewed them."""

from __future__ import annotations

from collections.abc import Mapping

CODES: Mapping[str, str] = {
    "intent.dual_authority": "the operations of an assembly are declared in both assembly.yaml and drawing.operations",
    "intent.schema": "manufacturing intent breaks its contract, such as an interval that is reversed",
}
