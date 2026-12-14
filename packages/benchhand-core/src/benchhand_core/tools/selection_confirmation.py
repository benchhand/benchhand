# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The confirming call of ``record.write_decision`` (spec 013, FR-046, FR-049 and FR-051; bead ``bhn-zqzeo``).

A new design decision that carries a ``confirm`` argument confirms a selection candidate. The session reads every
file the selection assessment takes as input, and ``selection.yaml``, while it holds the project lock. Under that
lock ``SelectionRefresh.confirm`` re-runs the assessment and checks the reviewed ``report_sha256`` and the
candidate, and the decision and the confirmed ``selection.yaml`` go to the boundary in one commit with
``expect_id`` set to the id the confirmation cited. A stale digest or an ineligible candidate is refused before
anything is written. An input that changed between the confirmation and the commit, or a part added or
removed since the listing, is ``flow.write.conflict``.
"""

from __future__ import annotations

import datetime
import os
from pathlib import Path

from benchhand_contracts.models.record.write_decision_schema import SelectionConfirmation

from benchhand_core.flow.boundary import WriteBoundary, WriteOutcome
from benchhand_core.flow.files import ProjectAnchor
from benchhand_core.record import documents
from benchhand_core.record.model import Decision
from benchhand_core.record.selection.refresh import SelectionRefresh

__all__ = ["confirm_and_commit", "selection_paths"]

_DOCUMENTS = (
    documents.PRODUCT,
    documents.REQUIREMENTS,
    documents.INTERFACES,
    documents.ASSEMBLY,
    documents.manufacturing("capabilities"),
    documents.manufacturing("materials"),
    documents.manufacturing("selection"),
)


def selection_paths(at: ProjectAnchor) -> list[str]:
    """Every project file the selection digest reads, and ``selection.yaml``, which the confirmation rewrites:
    the product, requirements, interfaces and assembly documents, each part's ``part.yaml``, and the
    manufacturing capabilities, materials and selection documents. A file that is absent is listed all the same,
    so one that appears before the commit is a change."""
    try:
        folder = at.path / documents.PARTS_DIR
        parts = sorted(name for name in os.listdir(folder) if (folder / name).is_dir())
    except (FileNotFoundError, NotADirectoryError):
        parts = []
    return [spec.path for spec in _DOCUMENTS] + [documents.part(name).path for name in parts]


def confirm_and_commit(
    boundary: WriteBoundary,
    root: Path,
    decision: Decision,
    confirm: SelectionConfirmation,
    today: datetime.date,
) -> WriteOutcome:
    """The decision and the confirmed ``selection.yaml``, written in one commit; or the findings that refused
    them, with nothing written."""
    with boundary.write(selection_paths) as session:
        confirmation = SelectionRefresh(root, lambda: today).confirm(
            decision, confirm.report_sha256, part=confirm.part, candidate=confirm.candidate, lock=session.lock
        )
        if confirmation.decision is None:
            return WriteOutcome(None, confirmation.findings)
        outcome = session.commit(
            confirmation.decision,
            confirmation.effects,
            expect_id=confirmation.decision.id,
            relist=selection_paths,
        )
    return WriteOutcome(outcome.decision_id, (*confirmation.findings, *outcome.findings), outcome.committed)
