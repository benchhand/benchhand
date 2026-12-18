# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The findings of each sealed version, routed and counted (spec 001, FR-070, FR-071).

`version_findings` reads the findings of each version's check packets, gives each the effective disposition the
record's findings document holds for it (the latest one that names the same finding id, producer bundle and
manifest sha256; none reads open), and runs them through `routing.route_findings`: each gets the activity the
profile's route table names, and the attempts in a row counted over the versions in order (`routing.count_attempts`).

A version with a stale check bundle has no findings given: its packets are not read, so its findings are not known.
It is left out of the attempts too, and `VersionFacts.findings` stays absent, so a requirement that reads it through
`has()` fails closed. A version whose bundles all read and gave no finding has an empty list.

STUB(bhn-2pbd): no producer derives the sha256 of the inputs a finding depends on (the geometry and parameters of
its subject and the run's own inputs) from the sealed manifests, so each finding's digest is unknown, and an unknown
digest always counts as a changed one: a rerun on unchanged inputs counts as an attempt until it does.
"""

from __future__ import annotations

import json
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
from benchhand_core.flow.routing import (
    FindingKey,
    FindingObservation,
    VersionObservation,
    count_attempts,
    finding_ref,
    route_findings,
)
from benchhand_core.record.evidence.built import Packet
from benchhand_core.record.model import Record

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


def _fact(found: Sequence[Disposition], packet: Packet, finding: Mapping[str, Any]) -> FindingFacts:
    producer = ProducerBundle(bundle=packet.bundle, manifest_sha256=packet.manifest_sha256)
    disposition = _disposition(found, finding, producer)
    fields = {
        key: finding[key] for key in ("id", "code", "obligation", "severity", "outcome") if key in finding
    }
    fields["producer"] = producer.model_dump(mode="json")
    fields["status"] = FindingStatus.open.value if disposition is None else disposition.status.value
    if disposition is not None and disposition.decision is not None:
        fields["decision"] = disposition.decision
    return FindingFacts.model_validate(fields)


def _run(packet: Packet) -> str:
    return packet.bundle.rsplit("/", 1)[-1]


def _read(found: Sequence[Disposition], packets: Sequence[Packet]) -> list[tuple[FindingKey, FindingFacts]]:
    """Each finding the packets of one version give, with the key that identifies it across versions: its run (the
    bundle name), code and subject."""
    return [
        (FindingKey(_run(packet), finding["code"], json.dumps(finding["subject"], sort_keys=True)), fact)
        for packet in packets
        for finding in packet.data.get("findings", [])
        for fact in (_fact(found, packet, finding),)
    ]


def _number(label: str) -> int:
    return int(label.removeprefix("v"))


def version_findings(
    flow: Flow, record: Record, packets: Mapping[str, Sequence[Packet]]
) -> dict[str, VersionFindings]:
    """The routed findings of each version in `packets`, by label: the packets of each version whose check
    bundles all read. Attempts count over those versions in order, oldest first."""
    found = _dispositions(record)
    history: list[VersionObservation] = []
    routed: dict[str, VersionFindings] = {}
    for label in sorted(packets, key=_number):
        read = _read(found, packets[label])
        runs = frozenset(_run(packet) for packet in packets[label])
        history.append(
            VersionObservation(runs, tuple(FindingObservation(key, fact.outcome, None) for key, fact in read))
        )
        attempts = count_attempts(history)
        counted = {finding_ref(fact): attempts[key] for key, fact in read if key in attempts}
        items = VersionFindings(items=[fact for _, fact in read])
        routed[label] = route_findings(flow, items, counted).findings
    return routed
