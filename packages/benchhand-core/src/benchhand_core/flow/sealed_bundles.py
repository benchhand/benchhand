# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The sealed check bundles and outputs of one version, as the gate facts read them (spec 001, FR-017, FR-072; spec
003, FR-016, FR-054).

`version_bundles` reads, for each check packet the evidence reader collected on a built version (only those bound
to its sealed manifest), the bundle's `manifest.json` again, takes it only when its raw bytes have the sha256 the
packet was collected under and it validates as a bundle manifest, and builds the bundle's `SealedBundle` through
`SealedBundle.with_manifest`, so the check its run ran as and whether it was expected then are the manifest's.
The bundle's `top` is its manifest's kind (a prototype manifest names none, and a packet is only collected from a
check folder), its `kind` the folder under `checks/<V>/`, its producer and status the packet's. It is complete only
when the packet claims so and gives an outcome for every obligation its `expected` list names. Its seal verified,
as the reader re-hashed its listed files before it collected the packet. Each outcome of the packet is a row, but a
`not_applicable` one, which the packet's own status leaves aside: `not_assessed` reads unknown and says so. A row
is in scope by the service-class table (`scope.in_scope`, IR-049; spec 007, FR-032) for the class of the record
the version was sealed from, judged on the obligation as the packet's `expected` list gives it, so a known
out-of-scope failure blocks nothing (FR-072). A class not known, a sealed record that doesn't read, or an
obligation the packet doesn't give as a valid obligation, or gives more than once, keeps the row in scope (fail
closed). A packet that gives an obligation two outcomes is refused as the evidence assessor refuses it
(`packets.repeated_outcomes`), before any row is scoped: which outcome answers the obligation can't be told, so the
bundle is incomplete and never passes. No table says yet which obligation is due at the version's stage, so every
row is due. No row carries an accepted_not_verified acceptance.

`scope_notices` gives, for each row out of scope, the engine's information finding `flow.obligation.out_of_scope`
on the bundle's result.json, whose subject is the row's obligation and whose message names the class and the row's
outcome as the packet gives it, so no result is rewritten (FR-020, FR-021). It is no run's finding: it never joins
the producer findings that `version_findings` routes, which the gates read as `version.findings` and the owner's
questions come from, and no disposition applies to it. Two rows out of scope are two notices, one per obligation.

A manifest that doesn't read, has other bytes now or doesn't validate gives None for the whole version, so nothing
on it is attributed, and `read_sealed_version` makes every kind of its bundles stale, its full check's included.

`version_outputs` gives each output spec 003's sealed-version reader lists for the version's parts and assembly,
by its manifest `files` key, sealed when its bytes in the clone hash to the manifest's sha256; one the storage
choice keeps out of the clone is not.
"""

from __future__ import annotations

import hashlib
from collections import Counter
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from benchhand_contracts.models.flow.activation_schema import OutputFacts, ResultOutcome
from benchhand_contracts.models.record.bundle_manifest_schema import BundleKind, BundleManifest
from benchhand_contracts.models.record.common_schema import Obligation
from benchhand_contracts.models.version.parts_schema import VersionPartsPayload
from pydantic import ValidationError

from benchhand_core.flow.expected import BundleRow, SealedBundle
from benchhand_core.flow.findings import OBLIGATION_OUT_OF_SCOPE
from benchhand_core.record.evidence import scope
from benchhand_core.record.evidence.built import Packet
from benchhand_core.record.evidence.packets import repeated_outcomes
from benchhand_core.record.finding import Finding, info
from benchhand_core.storage.bundles import MANIFEST, MANIFEST_CAP
from benchhand_core.storage.inside import read_regular

__all__ = ["scope_notices", "version_bundles", "version_outputs"]

_ROW_OUTCOMES: Mapping[str, ResultOutcome] = {
    "pass": ResultOutcome.pass_,
    "fail": ResultOutcome.fail,
    "unknown": ResultOutcome.unknown,
    "not_assessed": ResultOutcome.unknown,
}


def _obligations(data: Mapping[str, Any]) -> dict[str, Obligation]:
    """The obligations a packet's `expected` list gives, by id. One that isn't a valid obligation is left out, and
    so is an id the list gives more than once, whatever its entries say, as which entry its outcome answers can't
    be told: the rows of both stay in scope."""
    expected = data.get("expected")
    entries = expected if isinstance(expected, list) else []
    ids = Counter(entry.get("id") for entry in entries if isinstance(entry, Mapping))
    found: dict[str, Obligation] = {}
    for entry in entries:
        try:
            obligation = Obligation.model_validate(entry)
        except ValidationError:
            continue
        if ids[obligation.id] == 1:
            found[obligation.id] = obligation
    return found


def _in_scope(obligation: Obligation | None, service_class: str | None) -> bool:
    """Whether a release of `service_class` must resolve `obligation` (`scope.in_scope`); an obligation not given
    stays in scope."""
    return obligation is None or scope.in_scope(obligation, service_class)


def _row(
    outcome: object, obligations: Mapping[str, Obligation], service_class: str | None
) -> BundleRow | None:
    """The row of one packet outcome; None when it names no obligation or gives an outcome no row reads."""
    if not isinstance(outcome, Mapping):
        return None
    found, obligation = outcome.get("outcome"), outcome.get("obligation")
    if not isinstance(obligation, str) or not isinstance(found, str) or found not in _ROW_OUTCOMES:
        return None
    return BundleRow(
        obligation=obligation,
        outcome=_ROW_OUTCOMES[found],
        due=True,
        in_scope=_in_scope(obligations.get(obligation), service_class),
        accepted_not_verified=False,
        not_assessed=found == "not_assessed",
    )


def _rows(data: Mapping[str, Any], service_class: str | None) -> tuple[BundleRow, ...] | None:
    """The rows of a packet's outcomes, a `not_applicable` one left aside, each in scope for `service_class` as the
    packet's `expected` list gives its obligation; None when any other doesn't read."""
    outcomes = data.get("outcomes")
    obligations = _obligations(data)
    rows = []
    for outcome in outcomes if isinstance(outcomes, list) else ():
        if isinstance(outcome, Mapping) and outcome.get("outcome") == "not_applicable":
            continue
        row = _row(outcome, obligations, service_class)
        if row is None:
            return None
        rows.append(row)
    return tuple(rows)


def _manifest(root: Path, packet: Packet) -> BundleManifest | None:
    """The manifest of the packet's bundle, when its raw bytes have the sha256 the packet was collected under."""
    try:
        raw = read_regular(root / packet.bundle / MANIFEST, MANIFEST_CAP)
        manifest = BundleManifest.model_validate_json(raw)
    except (OSError, ValueError):
        return None
    return manifest if hashlib.sha256(raw).hexdigest() == packet.manifest_sha256 else None


def _text(data: Mapping[str, Any], key: str) -> str | None:
    value = data.get(key)
    return value if isinstance(value, str) else None


def _covered(data: Mapping[str, Any]) -> bool:
    """Whether the packet claims `complete` and gives an outcome, `not_applicable` included, for every obligation
    its `expected` list names: an omitted one makes it incomplete whatever it claims (manufacturing-check-result),
    and so does an `expected` entry that names no obligation id, or an obligation given two outcomes, which the
    evidence assessor refuses (`packets.repeated_outcomes`) without reading the record."""
    expected, outcomes = data.get("expected"), data.get("outcomes")
    if data.get("complete") is not True or not isinstance(expected, list) or not isinstance(outcomes, list):
        return False
    if repeated_outcomes(data):
        return False
    ids = [entry.get("id") if isinstance(entry, Mapping) else None for entry in expected]
    given = {outcome.get("obligation") for outcome in outcomes if isinstance(outcome, Mapping)}
    return all(isinstance(found, str) and found in given for found in ids)


def _bundle(root: Path, packet: Packet, service_class: str | None) -> SealedBundle | None:
    manifest = _manifest(root, packet)
    rows = _rows(packet.data, service_class)
    if manifest is None or rows is None:
        return None
    bundle = SealedBundle(
        path=packet.bundle,
        top=manifest.kind or BundleKind.checks,
        version_manifest_sha256=None,
        seal_verified=True,
        complete=_covered(packet.data),
        rows=rows,
        kind=packet.bundle.rsplit("/", 1)[-1],
        producer=_text(packet.data, "producer"),
        result=_text(packet.data, "result"),
    )
    return bundle.with_manifest(manifest)


def version_bundles(
    root: Path, packets: tuple[Packet, ...], service_class: str | None
) -> tuple[SealedBundle, ...] | None:
    """The sealed bundle of each of `packets`, the check packets collected on one version of the project at `root`,
    in their order, each row in scope for `service_class`, the known class of the record the version was sealed
    from (None when it isn't known: every row in scope); None when any bundle's manifest doesn't read as the one
    the packet was collected under."""
    bundles = []
    for packet in packets:
        found = _bundle(root, packet, service_class)
        if found is None:
            return None
        bundles.append(found)
    return tuple(bundles)


def scope_notices(bundles: Sequence[SealedBundle] | None, service_class: str | None) -> tuple[Finding, ...]:
    """The engine's information finding `flow.obligation.out_of_scope` for each row of `bundles` out of scope for
    `service_class`, the class its rows were scoped by (FR-020, FR-021), in bundle and row order: on the bundle's
    result.json, with the row's obligation as its subject, so each obligation is its own notice, and the class and
    the row's outcome as the packet gives it in its message. None when the class isn't known, as every row is then
    in scope."""
    return tuple(
        _notice(f"{bundle.path}/result.json", row, service_class)
        for bundle in bundles or ()
        for row in bundle.rows
        if not row.in_scope
    )


def _notice(path: str, row: BundleRow, service_class: str | None) -> Finding:
    outcome = "not_assessed" if row.not_assessed else row.outcome.value
    return info(
        OBLIGATION_OUT_OF_SCOPE,
        path,
        f"the obligation is out of scope for the service class {service_class}, so its outcome {outcome} blocks no "
        "gate and asks the owner nothing",
        subject=row.obligation,
    )


def version_outputs(payload: VersionPartsPayload) -> tuple[OutputFacts, ...]:
    """Each output spec 003's sealed-version reader lists for the version, each part's in part order and then the
    assembly's, sealed when its bytes are present and hash to the manifest's sha256."""
    found = [
        OutputFacts(part=part.pn, path=output.path, sha256=output.sha256, sealed=output.present)
        for part in payload.parts
        for output in part.outputs
    ]
    found += [
        OutputFacts(path=output.path, sha256=output.sha256, sealed=output.present)
        for output in payload.assembly_outputs or ()
    ]
    return tuple(found)
