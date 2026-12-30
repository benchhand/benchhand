# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The finding codes of evidence and intent: a sealed version's record snapshot as storage reads it, and the facts of
manufacturing intent. The evidence assessment's own codes went with record/evidence/ (M5.7 slice (e)).

The summaries were written from the messages at the emission sites, and no owner has reviewed them."""

from __future__ import annotations

from collections.abc import Mapping

CODES: Mapping[str, str] = {
    "evidence.prototype_sealed": "a version was sealed at the prototype's record version, which is no longer read or upgraded, so it forms no evidence digest and lists no parts",
    "evidence.snapshot_unreadable": "a version lists a record snapshot whose product.yaml is missing, past the text cap or not YAML, so whether the prototype sealed it can't be told; it forms no evidence digest and lists no parts",
    "intent.dual_authority": "the operations of an assembly are declared in both assembly.yaml and drawing.operations",
    "intent.schema": "manufacturing intent breaks its contract, such as an interval that is reversed",
}
