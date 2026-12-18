# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The lowered recheck threshold a transition applies (spec 013, FR-026, FR-043 and FR-058; ADR-0019 section 2;
lead ruling 12-18; bead `bhn-mol-g7o.18`).

Spec 013's impact only proposes a threshold, `proposed_recheck_from`, and never writes `flow.recheck_from`. The
flow engine is the one writer of the flow state: at the next transition that writes, it applies the proposal of the
latest comparison (`FactReader.change_impact`) when, and only when, it is earlier than the recorded
`flow.recheck_from`. It writes the lowered value together with a design decision that records it, in the one record
transaction of the call, so the threshold never moves without its record. An equal or later proposal, or none,
writes nothing.

The decision has status `accepted`, `decision_makers` `benchhand flow engine`, the title `Recheck from <to> (was
<from>)`, and a `recheck` scope: the recorded threshold before the change, the lowered one, and the sha256 of the RFC
8785 canonical JSON of the impact payload whose proposal was applied. Its body names the impact's changed and removed
subjects. It is a record, not an approval, and carries none of `accepts`, `confirms` or `migrated_gate`: the schema
leaves the pairing open, and every decision write refuses it and record validation reports it, both as
`decision.recheck_exclusive` (`recheck_exclusive_fields`). Every approval reader skips a decision for which
`is_recheck_record` holds: `Decision.approves` is false for it, so no citation of it commits, freezes, accepts or
waives anything (`cites_approval`), and the confirmation, migrated-gate and unscoped-acceptance readers leave it out.
"""

from __future__ import annotations

import datetime
from collections.abc import Sequence
from dataclasses import dataclass

from benchhand_contracts.models.record.change_impact_schema import ChangeImpact, TruncatedList
from benchhand_contracts.models.record.common_schema import Stage
from benchhand_contracts.models.record.decision_schema import DesignDecision, RecheckScope, Status1

from benchhand_core.middleware.digest import canonical_sha256
from benchhand_core.record.model import Decision, as_json

__all__ = ["ENGINE", "Lowered", "impact_sha256", "lowered_threshold"]

ENGINE = "benchhand flow engine"
"""The one decision maker of a recheck decision: the engine records it, no person decides it."""

_SLUG = "recheck-threshold"
# The stages in flow order, as the record's Common.stage lists them.
_STAGES: tuple[Stage, ...] = tuple(Stage)
_NOT_AN_APPROVAL = (
    "This decision records the lowered threshold only. It approves nothing: it authorises no commitment, "
    "freeze, acceptance or waiver."
)


@dataclass(frozen=True)
class Lowered:
    """The threshold a transition writes, `recheck_from`, and the decision that records the change."""

    recheck_from: Stage
    decision: Decision


def impact_sha256(impact: ChangeImpact) -> str:
    """The sha256 of the RFC 8785 canonical JSON of `impact`, the payload as its contract states it."""
    return canonical_sha256(as_json(impact))


def _subjects(names: Sequence[str], omitted: int) -> str:
    """`names` in sorted order, with the count the payload's cut left out; `none` when there are none."""
    named = ", ".join(sorted(names)) or "none"
    return named + (f" and {omitted} more" if omitted else "")


def _body(impact: ChangeImpact, scope: RecheckScope) -> str:
    since = impact.since.version or "the earlier record"
    cut = impact.truncated
    lines = (
        f"The flow engine lowered flow.recheck_from from {scope.from_.value} to {scope.to.value}, applying the "
        f"proposed_recheck_from of the change impact since {since}, sha256 {scope.impact} (spec 013, FR-043).",
        f"Changed subjects: {_subjects(list(impact.changed), cut.get(TruncatedList.changed, 0))}.",
        f"Removed subjects: {_subjects(impact.removals, cut.get(TruncatedList.removals, 0))}.",
        _NOT_AN_APPROVAL,
    )
    return "\n\n".join(lines) + "\n"


def lowered_threshold(impact: ChangeImpact | None, recorded: Stage, today: datetime.date) -> Lowered | None:
    """The threshold to write and its decision when `impact` proposes a stage earlier than the recorded
    `flow.recheck_from`, `recorded`; None for no impact, no proposal, or one equal to or later than `recorded`. The
    write boundary gives the decision its id."""
    proposed = None if impact is None else impact.proposed_recheck_from
    if impact is None or proposed is None or _STAGES.index(proposed) >= _STAGES.index(recorded):
        return None
    scope = RecheckScope(from_=recorded, to=proposed, impact=impact_sha256(impact))
    front = DesignDecision(
        id="DR-001",
        kind="design",
        title=f"Recheck from {proposed.value} (was {recorded.value})",
        date=today.isoformat(),
        status=Status1.accepted,
        decision_makers=[ENGINE],
        recheck=scope,
    )
    return Lowered(proposed, Decision(slug=_SLUG, front=front, body=_body(impact, scope)))
