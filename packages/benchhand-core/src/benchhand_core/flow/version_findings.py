# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The findings of each sealed version, routed (spec 001, FR-070, FR-071).

`version_findings` reads the findings of each version's check packets, gives each the effective disposition the
record's findings document holds for it (the latest one that names the same finding id, producer bundle and
manifest sha256; none reads open), and runs them through `routing.route_findings`: each gets the activity the
profile's route table names.

A disposition's status counts only when what backs it stands, as the evidence assessor judges it. A `resolved` one
with replacement evidence stands on that evidence. Any other needs its decision to approve (`cites_approval`), and an
`accepted_waiver` one its waiver's decision too. A recheck record, or any decision that approves nothing, leaves the
finding open, so it clears no requirement that reads the findings (spec 013, FR-043).

A version with a stale check bundle has no findings given: its packets are not read, so its findings are not known.
It is left out of the attempts too, and `VersionFacts.findings` stays absent, so a requirement that reads it through
`has()` fails closed. A version whose bundles all read and gave no finding has an empty list.

`attempts` stays absent, so a finding never escalates on its count yet. STUB(bhn-2pbd): an attempt is a run on
changed inputs (`routing.count_attempts`), and counting one needs the sha256 of the inputs each finding depends on
(the geometry and parameters of its subject and the run's own inputs) and every version's runs, resets included.
No producer derives the digests from the sealed manifests, and the caller reads only the versions a decision or the
call names, so a count would take an unchanged rerun for an attempt and miss the versions it didn't read.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from benchhand_contracts.models.flow.activation_schema import FindingFacts, VersionFindings
from benchhand_contracts.models.record.manufacturing_findings_schema import (
    Disposition,
    FindingStatus,
    ProducerBundle,
    Status,
)

from benchhand_core.flow.definition import Flow
from benchhand_core.flow.routing import route_findings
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


def _stands(disposition: Disposition, decisions: Mapping[str, Decision]) -> bool:
    """Whether what backs the disposition's status stands: replacement evidence for a `resolved` one that cites
    it, else each decision it cites approves (`cites_approval`), the waiver's too for an `accepted_waiver` one."""
    if disposition.status is Status.resolved and disposition.replacement_evidence:
        return True
    cited = [disposition.decision]
    if disposition.status is Status.accepted_waiver:
        cited.append(getattr(disposition.waiver, "decision", None))
    return all(cites_approval(ref, decisions) for ref in cited)


def _fact(
    found: Sequence[Disposition],
    decisions: Mapping[str, Decision],
    packet: Packet,
    finding: Mapping[str, Any],
) -> FindingFacts:
    producer = ProducerBundle(bundle=packet.bundle, manifest_sha256=packet.manifest_sha256)
    disposition = _disposition(found, finding, producer)
    if disposition is not None and not _stands(disposition, decisions):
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
    found: Sequence[Disposition], decisions: Mapping[str, Decision], packets: Sequence[Packet]
) -> VersionFindings:
    """Each finding the packets of one version give, in packet order."""
    return VersionFindings(
        items=[
            _fact(found, decisions, packet, finding)
            for packet in packets
            for finding in packet.data.get("findings", [])
        ]
    )


def version_findings(
    flow: Flow, record: Record, packets: Mapping[str, Sequence[Packet]]
) -> dict[str, VersionFindings]:
    """The routed findings of each version in `packets`, by label: the packets of each version whose check
    bundles all read. No finding has `attempts` (see the module's STUB)."""
    found = _dispositions(record)
    decisions = record.decisions
    return {
        label: route_findings(flow, _read(found, decisions, given), {}).findings
        for label, given in packets.items()
    }
