# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A project mutator's admission: what every mutator runs right after it takes the project lock and before it
writes anything (design-v8.7 §5, Mutators settle first and Write plans; bead bhn-gp6tx.9) [FI-7].

1. **An interrupted write plan refuses.** While ``<W>/intent`` exists, every mutator refuses with
   ``write.interrupted`` (an error here), and an intent this benchhand doesn't read with ``store.format_unknown``.
2. **A pending save is settled** (:func:`~benchhand_core.project.pending_save.settle_pending`), and each stray
   benchhand token in this worktree's git locks unlinked, so a server that was already open when a save was killed
   finishes or clears it before its own write, as a reopen would.

The named save, a draft, a CEL bundle's publication and the clear of recovered slots each call :func:`admit`; a
write plan's begin and replay settle the save themselves, since their own rules for an intent come first. The
machine library's one-path writes are scoped to the library, not a project, and settle nothing."""

from __future__ import annotations

from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity

from benchhand_core.project.pending_save import settle_pending
from benchhand_core.project.plan import interrupted
from benchhand_core.project.plan_records import PlanSite

__all__ = ["admit"]


def admit(site: PlanSite) -> tuple[Finding, ...] | Finding:
    """Admit a mutator of ``site``, whose project lock the caller holds: the refusal, or the findings of the
    settlement for its reply."""
    pending = interrupted(site)
    if pending is not None:
        return pending.model_copy(update={"severity": Severity.error})
    settled = settle_pending(site)
    return settled if isinstance(settled, Finding) else tuple(settled)
