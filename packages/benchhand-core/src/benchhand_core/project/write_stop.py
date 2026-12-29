# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A write that a full disk, an I/O error or a failed sync stopped, and whether its commit point is in place
(design-v8.7 §3 Durability, What ``published`` means; §14 M5.5; bead bhn-dvcjf.5) [VI-RI5].

``published`` says whether the user-visible commit point is in place: the release tag for ``release.compose``, the
tombstone for ``version.delete``. It is read from that ref once the failure is caught, under the lock the write
holds, never from the step that failed, so a failure after the commit point, such as the B2 of the pending ref's
delete after the release tag, is ``published: true``. A gc sweep publishes nothing, so its failures are always
``published: false``. A sync failure is ``store.sync_failed``; any other ``OSError`` of the write, such as ENOSPC on
an object or a libgit2 write failure (:class:`~benchhand_core.project.refs.GitWriteError`), is
``store.write_failed``.

``published`` is ``None`` when that read itself failed (a libgit2 error from the recheck): the write stopped, and
whether its commit point is in place is unknown. The tools say so with ``publication: unknown``, never
``not_published``: a read that failed proves nothing, and the rerun that settles either state is the same call. A
record read and found malformed is no commit point, so that stays ``not_published``."""

from __future__ import annotations

from dataclasses import dataclass

from benchhand_contracts import Finding

from benchhand_core.project.refs import RefSyncError
from benchhand_core.record.finding import error

__all__ = ["SYNC_FAILED", "WRITE_FAILED", "WriteStopped", "write_stopped"]

SYNC_FAILED = "store.sync_failed"
WRITE_FAILED = "store.write_failed"


@dataclass(frozen=True)
class WriteStopped:
    """A write that stopped on ``finding``; ``published`` is true when its commit point is in place, false when it
    isn't, and ``None`` when the read that decides it failed."""

    finding: Finding
    published: bool | None

    def payload(self) -> dict[str, str]:
        """The ``publication`` of the ``ReleaseComposeStopped`` and ``VersionDeleteStopped`` payloads."""
        if self.published is None:
            return {"publication": "unknown"}
        return {"publication": "published" if self.published else "not_published"}


def write_stopped(failed: OSError, subject: str, published: bool | None, outcome: str) -> WriteStopped:
    """``failed`` as the finding of the write on ``subject``: ``store.sync_failed`` for a ref that couldn't be
    synced, else ``store.write_failed``, its message ending with ``outcome``, what it means for the caller."""
    reason = failed.strerror or str(failed)
    if isinstance(failed, RefSyncError):  # its reason: the sync after the write of <ref> failed: <why>
        finding = error("store.sync_failed", ".", f"{reason}; {outcome}"[:4000], subject=subject)
    else:
        finding = error(
            "store.write_failed", ".", f"a write failed ({reason}); {outcome}"[:4000], subject=subject
        )
    return WriteStopped(finding, published)
