# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The finding codes of store: the version store's records and worktree state (design-v8.7 §§3, 9)."""

from __future__ import annotations

from collections.abc import Mapping

CODES: Mapping[str, str] = {
    "gc.root_unreadable": "a root of the store, the worktree list, a live worktree's id file, a ref, an object a ref names or a worktree's HEAD, can't be read, so the sweep deleted nothing and draft retention deleted no more drafts",
    "store.format_unknown": "a record declares a format version this benchhand doesn't read, so nothing was changed",
    "worktree.gone_cleared": "git no longer has a worktree, so benchhand cleared that worktree's state refs",
}
