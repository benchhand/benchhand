# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The finding codes of envelope: the result envelope.

The summaries were written from the messages at the emission sites, and no owner has reviewed them."""

from __future__ import annotations

from collections.abc import Mapping

CODES: Mapping[str, str] = {
    "envelope.handle_expired": "a result handle belongs to an ended session, or its saved result was dropped",
    "envelope.handle_not_saved": "a result handle's result wasn't kept, because it was over the store's size or saving it failed",
    "envelope.handle_unknown": "a result handle names no saved result",
    "envelope.items_left_out": "a result left items out, so its verdict is held at not assessed or weaker",
    "envelope.part_unshowable": "an item is too large for an empty retrieved part, so a stand-in finding takes its place and the part is lossy",
}
