# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The legacy checks M5.7 slice (e) retired, named as not assessed wherever the record makes a claim they judged.

The old validate checked a `pass` row's evidence file, the freeze's evidence anchor, and a gate decision's approval
and declared edge, against the old gate flow and record evidence. Both went, so a record that makes such a claim is
not judged on it: one `record.check_skipped` names each retired check that applies, so the verdict is
`not_assessed`, never `pass`. A record with no such claim passes as before. Nothing is reloaded to judge the claim:
the old flow and the evidence service stay gone, so every test here reads the record as `read_record` returned it.
"""

from __future__ import annotations

from benchhand_core.record import documents
from benchhand_core.record.finding import Finding, info
from benchhand_core.record.model import cites_approval
from benchhand_core.record.rules.stage_documents import CHECK_SKIPPED
from benchhand_core.record.store import RecordRead

NAMED = 5
"""The most rows or decisions a skipped finding names."""


def _passing_with_evidence(read: RecordRead) -> list[int]:
    """The data-row indexes of the rows that state `pass` with an evidence cell."""
    if read.matrix is None:
        return []
    return [
        row.index
        for row in read.matrix.rows
        if row.cells.get("result") == "pass" and str(row.cells.get("evidence") or "").strip()
    ]


def _skipped_evidence(read: RecordRead) -> Finding | None:
    rows = _passing_with_evidence(read)
    if not rows:
        return None
    shown = ", ".join(str(index) for index in rows[:NAMED]) + (
        f" and {len(rows) - NAMED} more" if len(rows) > NAMED else ""
    )
    return info(
        CHECK_SKIPPED,
        documents.VERIFICATION.path,
        f"evidence check not assessed: whether the evidence of the pass rows exists is no longer checked (M5.7); "
        f"rows {shown} name evidence",
    )


def _skipped_freeze(read: RecordRead) -> Finding | None:
    frozen = read.product.flow.frozen if read.product is not None else None
    if (
        frozen is None
        or frozen.evidence_sha256 is None
        or not cites_approval(frozen.decision, read.decisions)
    ):
        return None
    return info(
        CHECK_SKIPPED,
        documents.PRODUCT.path,
        f"freeze anchor check not assessed: the evidence digest of the freeze of {frozen.version}, approved by "
        f"{frozen.decision}, is no longer checked against a built version (M5.7)",
    )


def _skipped_transitions(read: RecordRead) -> Finding | None:
    named = sorted(
        found.id
        for found in read.decisions.values()
        if found.approves and getattr(found.front, "transition", None) is not None
    )
    if not named:
        return None
    shown = ", ".join(named[:NAMED]) + (f" and {len(named) - NAMED} more" if len(named) > NAMED else "")
    return info(
        CHECK_SKIPPED,
        f"{documents.DECISIONS_DIR}/{read.decisions[named[0]].file_name}",
        f"gate transition check not assessed: whether the flow declares the edge an approved gate decision names "
        f"is no longer checked (M5.7); {shown}",
    )


def check(read: RecordRead) -> list[Finding]:
    """One `record.check_skipped` for each retired check whose claim `read` holds: a `pass` row that names evidence,
    a freeze that anchors an evidence digest under an approving decision, an approved decision that names a gate
    transition."""
    skipped = (_skipped_evidence(read), _skipped_freeze(read), _skipped_transitions(read))
    return [found for found in skipped if found is not None]
