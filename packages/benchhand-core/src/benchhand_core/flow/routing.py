# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Finding routing and the owner's questions (spec 001, FR-070, as the owner amended it on 2026-12-20).

Each finding on a version goes to the activity that the profile's route table names for its code. For 0.3.0 every
open finding that fails or reads unknown goes to chat for the owner, once per distinct finding: its id and code in
its producer bundle and manifest. Benchhand counts no attempts across versions in 0.3.0, so no finding has
`attempts`, and `flow.escalate_after_attempts` is read by nothing here. Counting moves to bead `bhn-mol-g7o.25`. An
unknown is never a pass and never credit. The view groups findings by the `activity` filled here and does no
routing of its own. Nothing here is written, and no value of a finding is quoted.
"""

from __future__ import annotations

from dataclasses import dataclass

from benchhand_contracts.models.flow.activation_schema import FindingFacts, VersionFindings
from benchhand_contracts.models.record.common_schema import Outcome
from benchhand_contracts.models.record.manufacturing_findings_schema import FindingStatus

from benchhand_core.flow.definition import Flow
from benchhand_core.flow.findings import OBLIGATION_OUT_OF_SCOPE

__all__ = ["RoutedFindings", "finding_activity", "route_findings"]

_UNRESOLVED = frozenset({Outcome.fail, Outcome.unknown})
"""The outcomes of a finding that asks the owner while it is open."""


@dataclass(frozen=True)
class RoutedFindings:
    """A version's findings with `activity` filled, and the ones that go to chat for the owner."""

    findings: VersionFindings
    escalated: tuple[FindingFacts, ...]
    """The open findings, failing or unknown, in the order of `findings`. Each keeps its activity, so the view still
    groups it under its route."""


def finding_activity(flow: Flow, code: str) -> str | None:
    """The activity that owns a finding with `code`, or None when no route matches or the flow has no route table,
    as under the legacy profile. FR-070 doesn't say which route wins when several prefixes start the code, so the
    first match in the profile's order wins, as the activation contract (`FindingFacts.activity`) and the phase
    replay read the table."""
    for route in flow.finding_routes or ():
        if code.startswith(route.prefix):
            return route.activity
    return None


def _asks_owner(finding: FindingFacts) -> bool:
    """Whether `finding` goes to chat for the owner: it is open, and it fails or reads unknown (FR-070). The
    engine's out-of-scope finding (FR-020) is no run's finding and blocks nothing, so it asks nothing, whatever the
    outcome of the row it names."""
    if finding.code == OBLIGATION_OUT_OF_SCOPE:
        return False
    return finding.status is FindingStatus.open and finding.outcome in _UNRESOLVED


def route_findings(flow: Flow, findings: VersionFindings) -> RoutedFindings:
    """Copies of `findings`, each with the activity the route table gives it and `attempts` absent, as 0.3.0 counts
    none. Every open finding, failing or unknown, goes to chat for the owner (FR-070, amended 2026-12-20). Each copy
    is checked against its contract and holds only the fields that are set, so an absent `activity` stays absent on
    the wire. `findings` is left as it is."""
    routed = [_routed(flow, finding) for finding in findings.items]
    return RoutedFindings(VersionFindings(items=routed), _escalated(routed))


def _escalated(routed: list[FindingFacts]) -> tuple[FindingFacts, ...]:
    """Copies of the findings of `routed` that ask the owner, one per finding identity (FR-070): its id and code in
    its producer bundle and manifest. When one packet gives the same identity twice, with a different outcome, the
    first row asks, so a finding that fails on one row and reads unknown on another is one question."""
    asking: dict[tuple[str, str, str, str], FindingFacts] = {}
    for finding in routed:
        if _asks_owner(finding):
            identity = (finding.id, finding.code, finding.producer.bundle, finding.producer.manifest_sha256)
            asking.setdefault(identity, finding.model_copy(deep=True))
    return tuple(asking.values())


def _routed(flow: Flow, finding: FindingFacts) -> FindingFacts:
    """A copy of `finding` with its set fields, and `activity` only where it has a value."""
    data = finding.model_dump(exclude_unset=True, exclude={"activity", "attempts"})
    activity = finding_activity(flow, finding.code)
    if activity is not None:
        data["activity"] = activity
    return FindingFacts.model_validate(data)
