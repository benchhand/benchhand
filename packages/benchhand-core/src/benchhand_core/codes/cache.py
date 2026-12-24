# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The finding codes of cache: the user cache folder of provider environments (spec 010, A-3), and the part cache
of a project's local store (design-v8.7 §9 Part cache).

The summaries were written from the messages at the emission sites, and no owner has reviewed them."""

from __future__ import annotations

from collections.abc import Mapping

CODES: Mapping[str, str] = {
    "cache.dir_not_absolute": "BENCHHAND_CACHE_DIR isn't an absolute path, so it names no cache folder",
    "cache.entry_damaged": "a part-cache entry of a part's key is unreadable, isn't the entry of that key document, or holds an output or measurements.json that is missing or no longer its recorded sha256 and size, so the part is built again",
    "cache.evict_failed": "the part cache's eviction after a build couldn't run, such as when the store lock wasn't free in time, or couldn't remove a folder it evicted whole, so the cache holds more than five entries of a part number, or that folder's bytes, until a later eviction; the build itself goes on",
    "cache.source_changed": "a part's staged source no longer gave its key once its kernel built it, so the kernel may have read other bytes than the key names, and its result is stored in the part cache under no key",
    "cache.store_conflict": "a part a build built has a part-cache entry, stored first by another build of its key, that holds other outputs or measurements, so that entry is kept and marked not reusable, the build uses its own results, and a later build of the key builds the part",
    "cache.store_failed": "a part a build built couldn't be stored in the part cache, such as when a folder on the way is a link or the store lock wasn't free in time, so a later build builds it again; the build itself goes on",
}
