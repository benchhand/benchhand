# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The finding codes of a version's delete and its tombstone (design-v8.7 §5 Delete; bead bhn-dvcjf.3, M5.3)."""

from __future__ import annotations

from collections.abc import Mapping

CODES: Mapping[str, str] = {
    "delete.pending": "a pending release of the version, or a worktree's head, running write plan or unfinished save, names it, so it isn't deleted",
    "delete.record_unreadable": "the version's manifest or a tombstone can't be read, or a tombstone under the tag object's key names another version, so the version's line edges are unknown and it isn't deleted",
    "delete.released": "the version's release tag exists, so it isn't deleted",
    "delete.tag_moved": "the version's live tag holds another tag object than the one the call names, such as a tag of the same name another clone made, so it isn't deleted",
    "delete.version_unknown": "the project has no live version of that name, so there is nothing to delete",
    "delete.worktree_unreadable": "the sweep of gone worktrees stopped on a root it can't read, or a worktree's state names no commit, so the version isn't deleted",
}
