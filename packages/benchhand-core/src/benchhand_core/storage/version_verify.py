# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""`version.verify`: re-hash the sealed bundles of a version on demand (spec 003, FR-009 to FR-011, FR-020;
spec 007, FR-039; ADR-0026, cut 7).

The evidence reader re-hashes each check bundle and version folder it reads against its manifest (ADR-0026, amendment
of 2026-12-16). This tool verifies every sealed bundle of a version on demand, its unlisted files and links included.

`verify_version_bundles` takes one label, or every taken label when `version` is None, and returns each bundle it
verified with that bundle's findings, every finding, and each file it read with its sha256 (FR-051);
`verify_versions` returns the findings alone. `latest_label` is the highest taken label, the one the `version.verify`
tool verifies when the call names none, so a synchronous call stays bounded (spec 011, FR-011). No finding means
every file of every bundle of those versions was hashed and matched. For each label it checks:

- the version's bundle, `.benchhand/sealed/versions/<V>`, or with `legacy_record` the prototype's `hw/versions/<V>`
  when no sealed folder stands there (a sealed folder wins), through `verify_bundle`;
- each check bundle carried under it, `.benchhand/sealed/<kind>/<V>/<subject>` for every kind but `versions`,
  through `verify_bundle`, a link standing there among them, which `verify_bundle` refuses as `version.symlink`; with `legacy_record` also each `hw/checks/<V>/<subject>`, read only through the
  `hw/` tree, so a bundle that resolves outside `hw/` is `storage.path_refused` and never verified;
- each check the version's own manifest lists as carried (`carried`, FR-060), whether or not a folder stands there:
  a folder that is gone or is a file is `version.file_missing` on its `manifest.json`, so a check folder removed
  from a completed version is reported, and the report outlives the seal intent that cleanup removes. The list is
  used only from manifest bytes whose sha256 is the one a sealed claim file or a seal intent of the label names,
  and the bytes hashed are the bytes parsed. A manifest of another digest, or a label with no claim file or intent,
  gives no list: the digest mismatch is `version.label_collision`. A list that breaks the published schema
  (`kind: "versions"`, a subject of `.` or `..`, a repeated check) is `version.file_changed` on `manifest.json`
  and gives no list;
- each carried check a seal intent lists for the label (`carried_inventory`, FR-060), whether or not a folder
  stands there: a folder that is gone or is a file is `version.file_missing` on its `manifest.json`, and an intent
  that can't be read is a `version.file_changed` finding, so a carried check never drops out of the verification;
- the label's `version.label_collision` findings;
- its claim: a version folder under `.benchhand/sealed/versions/` that no claim file names is a seal that stopped
  before its claim (FR-060), `version.seal_incomplete`, so it never passes.

A label that no folder and no claim holds, or a project with no version to verify, is `version.not_sealed`. A label whose claim stands and whose folder is
gone is `version.file_missing` on its `manifest.json`. Findings of `verify_bundle`, `version.bytes_absent`
(info) among them, are kept as they are, and none is a pass. A folder that can't be read raises `OSError`.
Nothing is written.
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Any

from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.record.bundle_manifest_schema import BundleKind
from benchhand_contracts.models.record.product_schema import SealedBinaries
from benchhand_contracts.validation import violations

from benchhand_core.record.ignore import is_junk
from benchhand_core.storage.bundles import MANIFEST, MANIFEST_CAP
from benchhand_core.storage.carried_inventory import carried_bundles
from benchhand_core.storage.inside import read_regular
from benchhand_core.storage.labels import (
    check_label_collisions_reading,
    claimed_manifest_digests,
    taken_labels,
    unclaimed_versions,
)
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.legacy import LegacyPathRefusedError, legacy_tree
from benchhand_core.storage.objects import escaped
from benchhand_core.storage.verify import verify_bundle_hashing

NOT_SEALED = "version.not_sealed"
FILE_CHANGED = "version.file_changed"
SEAL_INCOMPLETE = "version.seal_incomplete"

_SEALED_VERSIONS = ".benchhand/sealed/versions"
_LEGACY_VERSIONS = "hw/versions"
_LEGACY_CHECKS = "hw/checks"
_CARRIED_SCHEMA = (
    "https://benchhand.github.io/benchhand/contracts/record/bundle-manifest.schema.json#/properties/carried"
)


def _not_sealed(version: str | None) -> Finding:
    named = "No version is" if version is None else f"The version {escaped(version)} isn't"
    return Finding.model_validate(
        {
            "code": NOT_SEALED,
            "severity": Severity.error,
            "subject": "versions" if version is None else escaped(version),
            "message": f"{named} sealed in this project, so nothing was verified.",
            "action": "Seal a version first, or name a sealed one.",
        }
    )


def _claim_missing(label: str) -> Finding:
    return Finding.model_validate(
        {
            "code": SEAL_INCOMPLETE,
            "severity": Severity.error,
            "subject": label,
            "path": f"{_SEALED_VERSIONS}/{label}",
            "message": f"The version {label} stands, but its label claim is missing, so its seal is incomplete.",
            "action": "Restore its claim from a copy or a Git checkout.",
        }
    )


def _version_path(layout: ProjectLayout, label: str) -> str:
    """The project-relative folder of the version `label`: the sealed one, else the prototype's when it is read."""
    sealed = f"{_SEALED_VERSIONS}/{label}"
    if os.path.lexists(layout.root / sealed) or not layout.legacy_record:
        return sealed
    legacy = f"{_LEGACY_VERSIONS}/{label}"
    return legacy if os.path.lexists(layout.root / legacy) else sealed


def _check_bundles(layout: ProjectLayout, label: str) -> list[str]:
    """The project-relative folders of the check bundles carried under `label`, in path order."""
    found: list[str] = []
    for kind in sorted((k for k in BundleKind if k is not BundleKind.versions), key=lambda k: k.value):
        folder = layout.sealed(kind) / label
        try:
            names = sorted(os.listdir(folder))
        except (FileNotFoundError, NotADirectoryError):
            continue
        found.extend(
            f".benchhand/sealed/{kind.value}/{label}/{name}"
            for name in names
            if not is_junk(PurePosixPath(name)) and ((folder / name).is_dir() or (folder / name).is_symlink())
        )
    return found


def _legacy_check_bundles(layout: ProjectLayout, label: str) -> tuple[list[str], list[Finding]]:
    """The folders of the prototype's check bundles of `label`, `hw/checks/<V>/<subject>`, in path order, and the
    refusal of each path that resolves outside `hw/`. Nothing with `legacy_record` off or no such folder."""
    folder = f"{_LEGACY_CHECKS}/{label}"
    found: list[str] = []
    refused: list[Finding] = []
    with legacy_tree(layout) as tree:
        if tree is None:
            return found, refused
        if tree.unopened is not None:
            raise tree.unopened
        try:
            for name in tree.names(folder):
                if not is_junk(PurePosixPath(name)) and tree.kind(f"{folder}/{name}") == "folder":
                    found.append(f"{folder}/{name}")
        except FileNotFoundError:
            pass
        except LegacyPathRefusedError as error:
            refused.append(error.finding)
    return found, refused


def _invalid_list(label: str) -> Finding:
    path = f"{_SEALED_VERSIONS}/{label}/{MANIFEST}"
    return Finding.model_validate(
        {
            "code": FILE_CHANGED,
            "severity": Severity.error,
            "subject": f"{_SEALED_VERSIONS}/{label}",
            "path": path,
            "message": f"{MANIFEST} lists carried checks that break the bundle manifest contract, so none is used.",
            "action": "Restore the bundle from a copy or a Git checkout.",
        }
    )


def _authentic_list(layout: ProjectLayout, label: str, sealed: frozenset[str]) -> Any:
    """The `carried` value of the manifest of `label` when the bytes read hash to a digest in `sealed`, else None
    (also where the bytes aren't a JSON object): the hashed bytes are the parsed bytes."""
    try:
        raw = read_regular(layout.sealed_version(label) / MANIFEST, MANIFEST_CAP)
    except (OSError, ValueError):
        return None
    if hashlib.sha256(raw).hexdigest() not in sealed:
        return None
    try:
        body = json.loads(raw)
    except ValueError:
        return None
    return body.get("carried") if isinstance(body, dict) else None


def _manifest_carried(
    layout: ProjectLayout, label: str, sealed: frozenset[str]
) -> tuple[list[str], list[Finding]]:
    """The folders of the check bundles the version `label` lists as carried in its manifest, from the bytes that a
    sealed claim or seal intent digest vouches for and the contract accepts; none when it lists none, or the
    manifest isn't vouched for or can't be read (the collision check and `verify_bundle` report those), and the
    finding of a list that breaks the contract."""
    carried = _authentic_list(layout, label, sealed)
    if carried is None:
        return [], []
    if violations(_CARRIED_SCHEMA, carried):
        return [], [_invalid_list(label)]
    return [f".benchhand/sealed/{item['kind']}/{label}/{item['subject']}" for item in carried], []


def _label_bundles(
    layout: ProjectLayout, label: str, carried: list[str], sealed: frozenset[str]
) -> tuple[list[str], list[Finding]]:
    """Every bundle to verify for `label`: its version, the check bundles that stand, those its manifest or a seal
    intent lists and, with `legacy_record`, the prototype's; with the findings of the legacy discovery and of a
    manifest list that breaks the contract."""
    legacy, refused = _legacy_check_bundles(layout, label)
    listed, invalid = _manifest_carried(layout, label, sealed)
    sealed_paths = sorted({*_check_bundles(layout, label), *listed, *carried})
    return [_version_path(layout, label), *sealed_paths, *legacy], [*refused, *invalid]


def _by_number(label: str) -> tuple[int, str]:
    return (int(label[1:]), label)


@dataclass(frozen=True)
class BundleVerification:
    """One bundle `verify_bundle` verified: its project-relative folder and its findings, none of them a pass."""

    path: str
    findings: tuple[Finding, ...]


@dataclass(frozen=True)
class VersionVerification:
    """What `verify_version_bundles` found: each bundle it verified, by version and then in path order, and every
    finding, those of no bundle (a label collision, an unreadable seal intent, a refused prototype path) among them.
    No bundle means nothing was verified: the findings then hold `version.not_sealed`. `reads` holds each file
    read, by project-relative path, with its sha256: the claim files and version manifests of the collision check
    and each manifest and listed file the bundles' verification hashed."""

    bundles: tuple[BundleVerification, ...]
    findings: tuple[Finding, ...]
    reads: dict[str, str] = field(default_factory=dict)


def verify_version_bundles(
    layout: ProjectLayout, *, version: str | None = None, sealed_binaries: SealedBinaries | None = None
) -> VersionVerification:
    """Verify the sealed version `version`, or every taken label when it is None, under the storage choice
    `sealed_binaries` (`None` is the default, `ignored`). The module docstring lists what is checked and found."""
    labels = sorted(set(taken_labels(layout)), key=_by_number)
    if version is not None:
        labels = [version] if version in labels else []
    if not labels:
        return VersionVerification((), (_not_sealed(version),))
    collided = check_label_collisions_reading(layout)
    unclaimed = unclaimed_versions(layout)
    expected, intended, unlisted = carried_bundles(layout)
    claimed = claimed_manifest_digests(layout)
    findings: list[Finding] = list(unlisted)
    bundles: list[BundleVerification] = []
    reads = dict(collided.reads)
    for label in labels:
        findings.extend(finding for finding in collided.findings if finding.subject == label)
        vouched = claimed.get(label, frozenset()) | intended.get(label, set())
        paths, refused = _label_bundles(layout, label, expected.get(label, []), vouched)
        if label in unclaimed and paths[0] == f"{_SEALED_VERSIONS}/{label}":
            findings.append(_claim_missing(label))
        findings.extend(refused)
        for path in paths:
            hashing = verify_bundle_hashing(layout, path, sealed_binaries)
            bundles.append(BundleVerification(path, hashing.findings))
            findings.extend(hashing.findings)
            reads.update(hashing.hashed)
    return VersionVerification(tuple(bundles), tuple(findings), reads)


def latest_label(layout: ProjectLayout) -> str | None:
    """The highest taken label, None when no label is taken."""
    return max(taken_labels(layout), key=_by_number, default=None)


def verify_versions(
    layout: ProjectLayout, *, version: str | None = None, sealed_binaries: SealedBinaries | None = None
) -> tuple[Finding, ...]:
    """The findings of `verify_version_bundles`; an empty tuple means every bundle verified in full."""
    return verify_version_bundles(layout, version=version, sealed_binaries=sealed_binaries).findings
