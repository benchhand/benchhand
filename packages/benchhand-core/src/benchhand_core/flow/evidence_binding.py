# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The evidence-digest binding of an approval (spec 012, AP-6, plan B7; FR-033, FR-068; IR-060).

An approval binds to its gate, transition, version and `evidence_sha256`, the digest of the built version's evidence
when it was given. `evidence_binding` compares that stored digest with the current one, formed from the record as
read from disk, and says whether the approval still authorises the advance.

Only the highest-numbered effective gate decision with a person's approval is checked (`human_approvals`): an earlier
approval is history, and a later one that records the current digest clears the blocker (FR-064). The result is one
of four states:

- `none`: no person has approved a gate, so there is nothing to bind;
- `unchecked`: the decision stores no `evidence_sha256`, a legacy one in the 2.0.0 shape. It gives no blocker; validate
  already reports its missing transition as FR-063's warning, and it authorises no transition;
- `matched`: the stored digest equals the current one. It gives no blocker and no finding;
- `changed`: it doesn't. The blocker `approval.evidence_changed` names the decision with its stored digest, the
  refusal is a finding with a `next_actions` entry (FR-044), and the approval authorises nothing. A current digest
  that can't be formed (the version is no longer built, or a cited file doesn't read) is a mismatch too: nothing proves
  the evidence is the one approved, so the binding fails closed.

The mismatch itself changes no item's state and moves no stage. The items' fingerprints govern the item states
(`item_states`, FR-028, FR-067), and this module reads and writes nothing else, so one reread may give both.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from benchhand_contracts import Finding
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction
from benchhand_contracts.models.flow.flow_schema import GateViewEvidenceBlocker
from benchhand_contracts.models.record.decision_schema import GateDecision

from benchhand_core.flow.item_states import human_approvals
from benchhand_core.flow.transition import GUIDE_TOOL
from benchhand_core.record import documents
from benchhand_core.record.errors import RecordError
from benchhand_core.record.evidence.reader import version_digest
from benchhand_core.record.finding import error
from benchhand_core.record.model import Record

__all__ = [
    "EVIDENCE_CHANGED",
    "BindingState",
    "EvidenceBinding",
    "current_evidence_binding",
    "evidence_binding",
]

EVIDENCE_CHANGED = "approval.evidence_changed"
_CHANGED = (
    "the evidence of the approved version is no longer the evidence the approval recorded, so the approval no longer "
    "authorises the advance"
)
_UNFORMED = "the evidence digest of the approved version can't be formed now, so nothing shows the approval still covers it"
_ACTION = (
    "Approve the next human gate again; its approval records the current evidence digest and clears this."
)


class BindingState(StrEnum):
    """What the stored digest of the latest person's approval says about the evidence now."""

    none = "none"
    unchecked = "unchecked"
    matched = "matched"
    changed = "changed"


@dataclass(frozen=True)
class EvidenceBinding:
    """The check of the latest person's approval: its state, the blocker, and the finding with its next action when
    the evidence changed."""

    state: BindingState
    blocker: GateViewEvidenceBlocker | None = None
    findings: tuple[Finding, ...] = ()
    next_actions: tuple[EnvelopeNextAction, ...] = ()

    @property
    def authorises(self) -> bool:
        """False once the evidence digest no longer matches; the approval then authorises no advance (FR-033)."""
        return self.state is not BindingState.changed


def _changed(front: GateDecision, stored: str, current: str | None) -> EvidenceBinding:
    finding = error(
        EVIDENCE_CHANGED,
        documents.DECISIONS_DIR,
        _CHANGED if current else _UNFORMED,
        pointer="/evidence_sha256",
        subject=front.id,
        action=_ACTION,
    )
    action = EnvelopeNextAction(tool=GUIDE_TOOL, reason=f"{front.id}: {_ACTION}", needs_user=True)
    blocker = GateViewEvidenceBlocker(decision=front.id, evidence_sha256=stored)
    return EvidenceBinding(BindingState.changed, blocker, (finding,), (action,))


def evidence_binding(record: Record, current: str | None) -> EvidenceBinding:
    """The binding of the latest person's approval of `record` against `current`, the evidence digest of its version
    as read now; None when none forms."""
    approvals = human_approvals(record)
    if not approvals:
        return EvidenceBinding(BindingState.none)
    front = approvals[-1]
    if front.evidence_sha256 is None:
        return EvidenceBinding(BindingState.unchecked)
    if front.evidence_sha256 == current:
        return EvidenceBinding(BindingState.matched)
    return _changed(front, front.evidence_sha256, current)


def _current(root: Path, record: Record, version: str | None, *, legacy_record: bool) -> str | None:
    if version is None:
        return None
    try:
        return version_digest(root, record, version, legacy_record=legacy_record).digest
    except RecordError:
        return None


def current_evidence_binding(root: Path, record: Record, *, legacy_record: bool = False) -> EvidenceBinding:
    """The binding of `record`, the current record of the project at `root`, with the digest of the approved
    version formed from the files as they read now. A legacy decision with no digest reads nothing."""
    approvals = human_approvals(record)
    front = approvals[-1] if approvals else None
    if front is None or front.evidence_sha256 is None:
        return evidence_binding(record, None)
    return evidence_binding(record, _current(root, record, front.version, legacy_record=legacy_record))
