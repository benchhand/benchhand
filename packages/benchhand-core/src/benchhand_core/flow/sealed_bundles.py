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
check folder), its `kind` the folder under `checks/<V>/`, its producer and status the packet's. Its seal verified,
as the reader re-hashed its listed files before it collected the packet. Each outcome of the packet is a row, but a
`not_applicable` one, which the packet's own status leaves aside: `not_assessed` reads unknown and says so. No
table says yet which obligation is due at the version's stage or in scope for its service class (spec 007,
IR-049), so every row is due and in scope, and a failed row always counts (fail closed). No row carries an
accepted_not_verified acceptance. A manifest that doesn't read, has other bytes now or doesn't validate gives None
for the whole version, so nothing on it is attributed.

`version_outputs` gives each output spec 003's sealed-version reader lists for the version's parts and assembly,
by its manifest `files` key, sealed when its bytes in the clone hash to the manifest's sha256; one the storage
choice keeps out of the clone is not.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from benchhand_contracts.models.flow.activation_schema import OutputFacts, ResultOutcome
from benchhand_contracts.models.record.bundle_manifest_schema import BundleKind, BundleManifest
from benchhand_contracts.models.version.parts_schema import VersionPartsPayload

from benchhand_core.flow.expected import BundleRow, SealedBundle
from benchhand_core.record.evidence.built import Packet
from benchhand_core.storage.bundles import MANIFEST, MANIFEST_CAP
from benchhand_core.storage.inside import read_regular

__all__ = ["version_bundles", "version_outputs"]

_ROW_OUTCOMES: Mapping[str, ResultOutcome] = {
    "pass": ResultOutcome.pass_,
    "fail": ResultOutcome.fail,
    "unknown": ResultOutcome.unknown,
    "not_assessed": ResultOutcome.unknown,
}


def _row(outcome: object) -> BundleRow | None:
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
        in_scope=True,
        accepted_not_verified=False,
        not_assessed=found == "not_assessed",
    )


def _rows(data: Mapping[str, Any]) -> tuple[BundleRow, ...] | None:
    """The rows of a packet's outcomes, a `not_applicable` one left aside; None when any other doesn't read."""
    outcomes = data.get("outcomes")
    rows = []
    for outcome in outcomes if isinstance(outcomes, list) else ():
        if isinstance(outcome, Mapping) and outcome.get("outcome") == "not_applicable":
            continue
        row = _row(outcome)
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


def _bundle(root: Path, packet: Packet) -> SealedBundle | None:
    manifest = _manifest(root, packet)
    rows = _rows(packet.data)
    if manifest is None or rows is None:
        return None
    bundle = SealedBundle(
        path=packet.bundle,
        top=manifest.kind or BundleKind.checks,
        version_manifest_sha256=None,
        seal_verified=True,
        complete=packet.data.get("complete") is True,
        rows=rows,
        kind=packet.bundle.rsplit("/", 1)[-1],
        producer=_text(packet.data, "producer"),
        result=_text(packet.data, "result"),
    )
    return bundle.with_manifest(manifest)


def version_bundles(root: Path, packets: tuple[Packet, ...]) -> tuple[SealedBundle, ...] | None:
    """The sealed bundle of each of `packets`, the check packets collected on one version of the project at `root`,
    in their order; None when any bundle's manifest doesn't read as the one the packet was collected under."""
    bundles = []
    for packet in packets:
        found = _bundle(root, packet)
        if found is None:
            return None
        bundles.append(found)
    return tuple(bundles)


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
