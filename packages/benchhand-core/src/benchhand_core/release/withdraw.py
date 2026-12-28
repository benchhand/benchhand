# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``release.withdraw``: clear a pending release that the user doesn't want composed (design-v8.7 §5 Delete; bead
bhn-dvcjf.3, M5.3).

Under the project lock, a matching delete of ``<P>/release-pending/<semver>``, then B2. A version with no pending
release is ``release.not_pending``; one whose release tag exists is ``release.released``, and its pending ref, if a
kill left one, is the open's to settle. A zip already composed from the withdrawn approval stays untagged in
``exports/``, and ``benchhand verify`` lists it. The version can then be approved again, or deleted."""

from __future__ import annotations

from dataclasses import dataclass

import pygit2
from benchhand_contracts import Finding

from benchhand_core.project.open import Opened, handle_site
from benchhand_core.project.refs import RefMovedError, RefSyncError, delete_ref
from benchhand_core.project.store import Store
from benchhand_core.record.finding import error
from benchhand_core.release.pending import pending_ref, release_tag
from benchhand_core.release.view import version_tree
from benchhand_core.storage.lock import StorageBusyError, hold_store_lock

__all__ = ["NOT_PENDING", "Withdrawn", "withdraw"]

NOT_PENDING = "release.not_pending"
RELEASED = "release.released"
SYNC_FAILED = "store.sync_failed"


@dataclass(frozen=True)
class Withdrawn:
    """The withdrawn release: its version, and the pending ref and commit that held its approval."""

    version: str
    pending_ref: str
    pending_commit: pygit2.Oid


def _withdraw_locked(store: Store, opened: Opened, version: str) -> Withdrawn | Finding:
    pinned = version_tree(store, opened, version)
    if isinstance(pinned, Finding):
        return pinned
    tag, _ = pinned
    ref = pending_ref(opened.project_id, tag.version)
    if store.repo.references.get(release_tag(tag.name)) is not None:
        message = (
            f"{tag.version} is released already ({release_tag(tag.name)} exists), so nothing is withdrawn"
        )
        return error(RELEASED, ".", message, subject=tag.version)
    reference = store.repo.references.get(ref)
    commit = None if reference is None else reference.target
    if not isinstance(commit, pygit2.Oid):
        message = (
            f"{tag.version} has no pending release ({ref} doesn't exist), so there is nothing to withdraw"
        )
        return error(NOT_PENDING, ".", message, subject=tag.version)
    delete_ref(store, ref, commit)
    return Withdrawn(tag.version, ref, commit)


def withdraw(opened: Opened, version: str) -> Withdrawn | Finding:
    """Withdraw the pending release of ``opened``'s version ``version`` (the module's rules), or the finding that
    stops it."""
    site = handle_site(opened)
    if isinstance(site, Finding):
        return site
    try:
        with hold_store_lock(site.store.common_dir, opened.project_id):
            return _withdraw_locked(site.store, opened, version)
    except StorageBusyError as busy:
        return busy.finding()
    except RefMovedError:
        message = f"the pending release of {version} moved while it was being withdrawn; withdraw it again"
        return error(NOT_PENDING, ".", message, subject=version)
    except RefSyncError as failed:
        message = (
            f"{failed.ref} was deleted and couldn't be synced to disk ({failed.strerror}); the release of {version} "
            "is withdrawn, though it may not be on disk yet"
        )
        return error(SYNC_FAILED, ".", message, subject=version)
