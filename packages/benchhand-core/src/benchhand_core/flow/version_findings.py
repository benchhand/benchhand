# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The findings of each sealed version, routed (spec 001, FR-070, FR-071).

`version_findings` reads the findings of each version's check packets, gives each the effective disposition the
record's findings document holds for it (the latest one that names the same finding id, producer bundle and
manifest sha256; none reads open), and runs them through `routing.route_findings`: each gets the activity the
profile's route table names.

A disposition's status counts only when what backs it stands, as the evidence assessor judges it. A `resolved` one
that cites replacement evidence stands only when every id it cites is one the assessor takes as replacement evidence
on the version (`assess.replacement_evidence`, the judgment `assess._dispose` applies): a missing id, or an entry
that doesn't pass, leaves the finding open. Any other needs its decision to approve (`cites_approval`), and an
`accepted_waiver` one its waiver's decision too. A recheck record, or any decision that approves nothing, leaves the
finding open, so it clears no requirement that reads the findings (spec 013, FR-043).

The caller routes every version's verified packets. A version with a stale check bundle has no findings given in
`VersionFacts`: its findings are not all known, so `VersionFacts.findings` stays absent, and a requirement that
reads it through `has()` fails closed (`activation.routed_versions`). Its verified packets still count in the
attempts of later versions (`finding_inputs`), and their findings still go to chat for the owner. A version whose bundles all read and gave no finding has an empty list.

`attempts` is given by the caller, who counts the runs on changed inputs over every sealed version
(`finding_inputs.attempts_by_version`, FR-070); a finding it has no count for, such as one whose count rests on a
stale bundle of its run, keeps `attempts` absent, and goes to chat for the owner when it is open and failing or
unknown, as one at K attempts does. The caller carries `RoutedFindings.escalated` into the next actions.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence, Set
from typing import Any

from benchhand_contracts.models.flow.activation_schema import FindingFacts, VersionFindings
from benchhand_contracts.models.record.manufacturing_findings_schema import (
    Disposition,
    FindingStatus,
    ProducerBundle,
    Status,
)

from benchhand_core.flow.definition import Flow
from benchhand_core.flow.limits import DEFAULT_LIMITS, FlowLimits
from benchhand_core.flow.routing import FindingRef, RoutedFindings, route_findings
from benchhand_core.record.evidence.built import Packet
from benchhand_core.record.model import Decision, Record, cites_approval

__all__ = ["version_findings"]


def _dispositions(record: Record) -> list[Disposition]:
    document = record.manufacturing.get("findings")
    return list(getattr(document, "dispositions", None) or [])


def _disposition(found: Sequence[Disposition], finding: Mapping[str, Any], producer: ProducerBundle) -> Any:
    """The latest disposition that names the finding, by id and producer bundle with its manifest sha256. An
    `accepted_not_verified` one names a result row, never a finding."""
    named = [
        entry
        for entry in found
        if entry.finding == finding["id"]
        and entry.producer == producer
        and entry.status is not Status.accepted_not_verified
    ]
    return named[-1] if named else None


def _stands(disposition: Disposition, decisions: Mapping[str, Decision], replacements: Set[str]) -> bool:
    """Whether what backs the disposition's status stands: for a `resolved` one that cites replacement evidence,
    every id it cites is among `replacements`; else each decision it cites approves (`cites_approval`), the
    waiver's too for an `accepted_waiver` one."""
    if disposition.status is Status.resolved and disposition.replacement_evidence:
        return all(ident in replacements for ident in disposition.replacement_evidence)
    cited = [disposition.decision]
    if disposition.status is Status.accepted_waiver:
        cited.append(getattr(disposition.waiver, "decision", None))
    return all(cites_approval(ref, decisions) for ref in cited)


def _fact(
    found: Sequence[Disposition],
    backing: tuple[Mapping[str, Decision], Set[str]],
    packet: Packet,
    finding: Mapping[str, Any],
) -> FindingFacts:
    producer = ProducerBundle(bundle=packet.bundle, manifest_sha256=packet.manifest_sha256)
    disposition = _disposition(found, finding, producer)
    if disposition is not None and not _stands(disposition, *backing):
        disposition = None
    fields = {
        key: finding[key] for key in ("id", "code", "obligation", "severity", "outcome") if key in finding
    }
    fields["producer"] = producer.model_dump(mode="json")
    fields["status"] = FindingStatus.open.value if disposition is None else disposition.status.value
    if disposition is not None and disposition.decision is not None:
        fields["decision"] = disposition.decision
    return FindingFacts.model_validate(fields)


def _read(
    found: Sequence[Disposition], backing: tuple[Mapping[str, Decision], Set[str]], packets: Sequence[Packet]
) -> VersionFindings:
    """Each finding the packets of one version give, in packet order; `backing` is the record's decisions and the
    version's replacement evidence ids."""
    return VersionFindings(
        items=[
            _fact(found, backing, packet, finding)
            for packet in packets
            for finding in packet.data.get("findings", [])
        ]
    )


def version_findings(  # noqa: PLR0913 - the flow, the record, the three per-version inputs and K
    flow: Flow,
    record: Record,
    packets: Mapping[str, Sequence[Packet]],
    replacements: Mapping[str, Set[str]],
    attempts: Mapping[str, Mapping[FindingRef, int]],
    limits: FlowLimits = DEFAULT_LIMITS,
) -> dict[str, RoutedFindings]:
    """The routed findings of each version in `packets`, by label, with the ones that go to chat for the owner
    (`RoutedFindings.escalated`): the verified packets of each version. `replacements` holds,
    by label, the ledger entry ids the evidence assessor takes as replacement evidence on that version; a label it
    lacks has none. `attempts` holds, by label, each finding's attempts by `finding_ref`; a label or a finding it
    lacks has none, and an open failing or unknown one goes to chat (`routing.route_findings`). `limits` is the
    project's resolved flow limits, whose `escalate_after_attempts` is K."""
    found = _dispositions(record)
    return {
        label: route_findings(
            flow,
            _read(found, (record.decisions, replacements.get(label, frozenset())), given),
            attempts.get(label, {}),
            limits,
        )
        for label, given in packets.items()
    }
