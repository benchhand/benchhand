# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The finding codes of store: the version store's records and worktree state (design-v8.7 §§3, 9)."""

from __future__ import annotations

from collections.abc import Mapping

CODES: Mapping[str, str] = {
    "gc.root_unreadable": "a root of the store, the worktree list, a live worktree's id file, a ref, an object a ref names, a build tree, a live-job pin, the large files' folder or a worktree's HEAD, can't be read, so the sweep and gc deleted nothing and draft retention deleted no more drafts",
    "git.failed": "system git ran and ended with a status other than 0",
    "git.unavailable": "system git is missing, didn't end in time, wrote more than its output cap or couldn't be started",
    "store.format_unknown": "a record declares a format version this benchhand doesn't read, so nothing was changed",
    "store.write_failed": "an object or ref of a release, a delete or gc couldn't be written, as on a full disk or an I/O error, so no success is reported; published says whether the release tag or the tombstone is in place",
    "worktree.gone_cleared": "git no longer has a worktree, so benchhand cleared that worktree's state refs",
}
