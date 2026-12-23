# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The finding codes of cache: the user cache folder of provider environments (spec 010, A-3).

The summaries were written from the messages at the emission sites, and no owner has reviewed them."""

from __future__ import annotations

from collections.abc import Mapping

CODES: Mapping[str, str] = {
    "cache.dir_not_absolute": "BENCHHAND_CACHE_DIR isn't an absolute path, so it names no cache folder",
}
