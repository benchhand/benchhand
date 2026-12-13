# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Baselines and the presence check (spec 003, FR-021, FR-024, FR-037; data-model.md, Baseline; ledger 003-M1).

`frozen_marker` reads `Records.Product`'s `flow.frozen` from `design/product.yaml` through the generated model.

`resolve_baseline` names the sealed version a comparison uses: `since_version` when it is given, else the version
the freeze names. A comparison reads only a sealed version, `.benchhand/sealed/versions/<V>`: a label with no
sealed folder, or a latest build, is never a baseline. With no `since_version` and no freeze the resolution holds no
baseline and one `version.no_freeze` finding (info), and the caller reports no drift: it never compares with the
latest build. A sealed version's manifest has the kind `versions`, and where it names a path, the version's own. The freeze's own
manifest digest must be the sealed manifest's digest.

`check_presence` verifies the sealed version and returns its findings. A file that the manifest cites and whose
bytes aren't here, a binary that the storage choice keeps out (`version.bytes_absent`) or a listed file that is
missing (`version.file_missing`), is one `objects.absent` finding (error) naming it. Every other finding of
`verify_bundle` (`version.file_changed`, including a wrong LFS pointer and `manifest.json` itself,
`version.file_unlisted`, `version.symlink`) is returned unchanged: none is dropped. The storage choice is the product
record's. `check_freeze_precondition` is what spec 001's freeze and Phase 4's release package call: its findings are
every unresolved label collision (`version.label_collision`, any label, FR-024), or else the absent artifacts of the
version.

A product record that is missing, malformed or past the record version, a version that isn't sealed, a manifest
that doesn't read, and a collided label each refuse with `BaselineRefusedError`, which carries the findings. None of
them reads as "no freeze" or as present. Nothing is written.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.record.bundle_manifest_schema import (
    BenchhandSealedBundleManifestManifestJson as BundleManifest,
)
from benchhand_contracts.models.record.bundle_manifest_schema import BundleKind
from benchhand_contracts.models.record.product_schema import (
    BenchhandProductRecordDesignProductYaml as Product,
)
from benchhand_contracts.models.record.product_schema import SealedBinaries

from benchhand_core.record import documents
from benchhand_core.record.errors import RecordError
from benchhand_core.record.store import read_document
from benchhand_core.storage.bundles import MANIFEST, MANIFEST_CAP
from benchhand_core.storage.inside import read_regular
from benchhand_core.storage.labels import check_label_collisions
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.verify import BYTES_ABSENT, FILE_CHANGED, FILE_MISSING, verify_bundle

NO_FREEZE = "version.no_freeze"
NOT_SEALED = "version.not_sealed"
OBJECTS_ABSENT = "objects.absent"

_SEALED_VERSIONS = ".benchhand/sealed/versions"


class BaselineRefusedError(Exception):
    """A baseline or a presence check refused: `findings` name why and the next action."""

    def __init__(self, *findings: Finding) -> None:
        super().__init__(findings[0].message)
        self.findings = findings


@dataclass(frozen=True)
class Baseline:
    """A sealed version a comparison uses: its label, project-relative folder and version digest (FR-059)."""

    version: str
    path: str
    manifest_sha256: str


@dataclass(frozen=True)
class BaselineResolution:
    """`baseline` is None when the project has no freeze; `findings` then holds `version.no_freeze`."""

    baseline: Baseline | None
    findings: tuple[Finding, ...]


def _finding(code: str, subject: str, message: str, action: str, path: str | None = None) -> Finding:
    """An error finding; `path` is left out when None."""
    fields: dict[str, object] = {
        "code": code,
        "severity": Severity.error,
        "subject": subject,
        "message": message,
        "action": action,
    }
    if path is not None:
        fields["path"] = path
    return Finding.model_validate(fields)


def _refusal(
    code: str, label: str, message: str, action: str, path: str | None = None
) -> BaselineRefusedError:
    return BaselineRefusedError(_finding(code, label, message, action, path))


def _product(layout: ProjectLayout) -> Product:
    try:
        return read_document(layout.root, documents.PRODUCT)
    except RecordError as failure:
        raise BaselineRefusedError(*failure.findings()) from None


def frozen_marker(layout: ProjectLayout) -> tuple[str, str] | None:
    """The version label and manifest sha256 that `design/product.yaml`'s `flow.frozen` names, None with no `frozen`. A
    product record that can't be read raises `BaselineRefusedError`."""
    frozen = _product(layout).flow.frozen
    return None if frozen is None else (frozen.version, frozen.manifest_sha256)


def _read_manifest(folder: Path) -> tuple[str, BundleManifest] | None:
    """The version digest (FR-059) and the parsed manifest of the version folder, None where they don't read."""
    try:
        raw = read_regular(folder / MANIFEST, MANIFEST_CAP)
        return hashlib.sha256(raw).hexdigest(), BundleManifest.model_validate_json(raw)
    except (OSError, ValueError):
        return None


def _is_version_manifest(manifest: BundleManifest, label: str, path: str) -> bool:
    """Whether `manifest` is a sealed version's: its kind is `versions`, its version is `label`, it has a build digest,
    and it names no path but the version's own."""
    return (
        manifest.kind is BundleKind.versions
        and manifest.version == label
        and manifest.build_digest is not None
        and manifest.path in (None, path)
    )


def _sealed(layout: ProjectLayout, label: str) -> Baseline:
    """The sealed version `label`, refused when it is collided, not sealed or has a manifest that doesn't read."""
    try:
        folder = layout.sealed_version(label)
    except ValueError:
        folder = None
    if folder is None or not folder.is_dir():
        raise _refusal(
            NOT_SEALED,
            label,
            f"The version {label} isn't sealed in this project, so it is no baseline.",
            "Name a sealed version, or seal the build first.",
        )
    if collided := [found for found in check_label_collisions(layout) if found.subject == label]:
        raise BaselineRefusedError(*collided)
    path = f"{_SEALED_VERSIONS}/{label}"
    read = _read_manifest(folder)
    if read is None or not _is_version_manifest(read[1], label, path):
        raise _refusal(
            FILE_CHANGED,
            label,
            f"{path}/{MANIFEST} is missing or isn't the manifest of the sealed version {label}, so {label} is "
            "no baseline.",
            "Restore the version from a copy or a Git checkout.",
            f"{path}/{MANIFEST}",
        )
    return Baseline(label, path, read[0])


def resolve_baseline(layout: ProjectLayout, since_version: str | None = None) -> BaselineResolution:
    """The baseline of a comparison: the sealed `since_version`, else the sealed version the freeze names, else none
    with `version.no_freeze`. A refusal raises `BaselineRefusedError`; the module docstring lists them."""
    if since_version is not None:
        return BaselineResolution(_sealed(layout, since_version), ())
    if (marker := frozen_marker(layout)) is None:
        return BaselineResolution(
            None,
            (
                Finding.model_validate(
                    {
                        "code": NO_FREEZE,
                        "severity": Severity.info,
                        "subject": "freeze",
                        "path": "design/product.yaml",
                        "message": "The project has no freeze, so there is no baseline to compare with and no "
                        "drift to report.",
                        "action": "Freeze a sealed version to get a baseline, or compare with --since-version.",
                    }
                ),
            ),
        )
    label, manifest_sha256 = marker
    baseline = _sealed(layout, label)
    if baseline.manifest_sha256 != manifest_sha256:
        raise _refusal(
            FILE_CHANGED,
            label,
            f"The freeze names {label} with the manifest sha256 {manifest_sha256}, but {baseline.path}/{MANIFEST} "
            f"has {baseline.manifest_sha256}, so {label} isn't the version that was frozen.",
            "Restore the frozen version from a copy or a Git checkout, or freeze again.",
            f"{baseline.path}/{MANIFEST}",
        )
    return BaselineResolution(baseline, ())


def _absent(label: str, finding: Finding) -> Finding:
    where = finding.path or label
    return _finding(
        OBJECTS_ABSENT,
        label,
        f"{where} is cited by {label} but its bytes are absent.",
        "Fetch the binaries, or build the version again, before the freeze or release.",
        finding.path,
    )


def check_presence(layout: ProjectLayout, label: str) -> tuple[Finding, ...]:
    """The findings that refuse a freeze or release of the sealed version `label`, empty when it verifies in full.
    A cited file whose bytes aren't here (`version.bytes_absent`, `version.file_missing`) is one `objects.absent`
    finding naming it. Every other `verify_bundle` finding, `version.file_changed` on a member or on `manifest.json`
    included, is kept as it is: none is dropped. A version that isn't sealed raises `BaselineRefusedError`."""
    baseline = _sealed(layout, label)
    storage = _product(layout).storage
    choice: SealedBinaries | None = None if storage is None else storage.sealed_binaries
    found = verify_bundle(layout, baseline.path, choice)
    return tuple(
        _absent(label, finding) if finding.code in (BYTES_ABSENT, FILE_MISSING) else finding
        for finding in found
    )


def check_freeze_precondition(layout: ProjectLayout, label: str) -> tuple[Finding, ...]:
    """The findings that refuse a freeze or a release of `label`: every unresolved label collision, else the findings of
    `check_presence`, else a refusal to name why `label` can't be checked. Empty when the freeze may go on."""
    if collisions := check_label_collisions(layout):
        return tuple(collisions)
    try:
        return check_presence(layout, label)
    except BaselineRefusedError as refused:
        return refused.findings
