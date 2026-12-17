# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Accepted, not verified: which unknown result rows an owner's decision lets a gate pass over (spec 001, FR-071).

An `accepted_not_verified` disposition of design/manufacturing/findings.yaml names one requirement, one version, one
result bundle with its manifest sha256 and one obligation in it, and the owner's decision. It counts only when:

- the bundle is a sealed packet the assessment accepted, and its manifest is the one the disposition names;
- that packet's row for the obligation reads unknown. A row that reads pass, fail or not_assessed is refused, so no
  disposition turns a fail into a pass;
- the disposition names the built version;
- the requirement it names governs the obligation: the obligation's own requirement or one its subject names;
- its decision exists, is an accepted design decision, and its `accepts` scope names the same requirement,
  obligation, version and bundle, and the sha256 of that bundle's manifest as its result.

A refusal is one fixed text. The row still reads unknown whether the disposition counts or not.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping

from benchhand_core.record.evidence.built import Packet
from benchhand_core.record.evidence.view import JsonMap, items, mapping

__all__ = ["ACCEPTED_NOT_VERIFIED", "REFUSED", "label", "refusal"]

ACCEPTED_NOT_VERIFIED = "accepted_not_verified"
REFUSED = "evidence.acceptance_refused"
NO_PACKET = "no accepted result bundle of that name and manifest sha256 is sealed on this version"
NO_ROW = "the bundle gives no outcome for that obligation"
NOT_UNKNOWN = "the row doesn't read unknown, and only an unknown row can be accepted as not verified"
OTHER_VERSION = "the disposition names another version than the one built"
OTHER_REQUIREMENT = "the requirement it names doesn't govern that obligation"
NO_DECISION = (
    "its decision is missing, isn't an accepted design decision, or its scope names another requirement, "
    "obligation, version, bundle or result"
)


def label(disposition: JsonMap) -> str:
    """What names `disposition` in a message: its finding, or, for one that names a result row, its bundle and
    obligation. An accepted_not_verified disposition has no finding id, so it is never named by one."""
    producer = mapping(disposition.get("producer"))
    finding = disposition.get("finding")
    if finding is not None:
        return f"finding {finding}"
    return f"bundle {producer.get('bundle')}, obligation {disposition.get('obligation')}"


def _packet(disposition: JsonMap, packets: Iterable[Packet]) -> Packet | None:
    producer = mapping(disposition.get("producer"))
    for packet in packets:
        if (packet.bundle, packet.manifest_sha256) == (
            producer.get("bundle"),
            producer.get("manifest_sha256"),
        ):
            return packet
    return None


def _scope_matches(scope: JsonMap, disposition: JsonMap, packet: Packet, version: str) -> bool:
    return dict(scope) == {
        "requirement": disposition.get("requirement"),
        "obligation": disposition.get("obligation"),
        "version": version,
        "bundle": packet.bundle,
        "result": packet.manifest_sha256,
    }


def refusal(
    disposition: JsonMap,
    packets: Iterable[Packet],
    acceptances: Mapping[str, JsonMap],
    version: str,
    governing: Collection[str],
) -> str | None:
    """Why the `accepted_not_verified` disposition doesn't count, as one fixed text, or None when it counts.
    `acceptances` holds the `accepts` scope of each accepted design decision (RecordView.acceptances), and
    `governing` the requirements that govern the obligation it names, none for an obligation the record doesn't
    expect."""
    packet = _packet(disposition, packets)
    if packet is None:
        return NO_PACKET
    rows = [mapping(row) for row in items(packet.data.get("outcomes"))]
    row = next((r for r in rows if r.get("obligation") == disposition.get("obligation")), None)
    if row is None:
        return NO_ROW
    if row.get("outcome") != "unknown":
        return NOT_UNKNOWN
    if disposition.get("version") != version:
        return OTHER_VERSION
    if disposition.get("requirement") not in governing:
        return OTHER_REQUIREMENT
    decision = disposition.get("decision")
    scope = acceptances.get(decision) if isinstance(decision, str) else None
    if scope is None or not _scope_matches(scope, disposition, packet, version):
        return NO_DECISION
    return None
