# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The one resolver of an acceptance of a version's unproved between-sample sweep intervals (spec 012, FR-011,
FR-051). Fresh credit and the replay read it alike: the human step of a staged gate cites only a decision it
resolves, and the replay counts a gate decision that cites one in `accepts_intervals` only while that citation still
resolves on the gate decision's own version. A gate decision whose acceptance was later rejected or superseded loses
its credit, and its file stays as history."""

from __future__ import annotations

__all__ = ["accepted_interval_version", "credits_intervals"]

from benchhand_contracts.models.record.decision_schema import DesignDecision, GateDecision
from benchhand_contracts.models.record.decision_schema import IntervalAcceptance as IntervalScope

from benchhand_core.record.model import Decision, Record


def accepted_interval_version(decision: Decision | None) -> str | None:
    """The version whose unproved intervals `decision` accepts: the version of the `accepts_unproved_intervals` scope
    of a design decision that approves (`Decision.approves`: an accepted one). None for no decision, a gate decision,
    one without the scope, and a proposed, rejected or superseded one."""
    front = None if decision is None else decision.front
    scope = front.accepts_unproved_intervals if isinstance(front, DesignDecision) else None
    if decision is None or not isinstance(scope, IntervalScope) or not decision.approves:
        return None
    return scope.version


def credits_intervals(record: Record, front: GateDecision) -> bool:
    """Whether the gate decision `front` keeps the credit its `accepts_intervals` citation gave: it cites none, or the
    decision of `record` it cites accepts the unproved intervals of `front`'s own known version
    (`accepted_interval_version`)."""
    cited = front.accepts_intervals
    if cited is None:
        return True
    version = accepted_interval_version(record.decisions.get(cited))
    return version is not None and version == front.version
