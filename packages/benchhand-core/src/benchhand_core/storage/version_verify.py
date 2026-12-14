# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""`version.verify`: re-hash the sealed bundles of a version on demand (spec 003, FR-009 to FR-011, FR-020;
spec 007, FR-039; ADR-0026, cut 7).

Validate and the evidence reader credit a sealed file by its manifest and don't re-hash it. A sealed file that
bit-rots or is edited by hand is found here, or by the acceptance digest at the freeze-to-release check.

`verify_versions` takes one label, or every taken label when `version` is None, and returns the findings; an empty
tuple means every file of every bundle of those versions was hashed and matched. For each label it checks:

- the version's bundle, `.benchhand/sealed/versions/<V>`, or with `legacy_record` the prototype's `hw/versions/<V>`
  when no sealed folder stands there (a sealed folder wins), through `verify_bundle`;
- each check bundle carried under it, `.benchhand/sealed/<kind>/<V>/<subject>` for every kind but `versions`,
  through `verify_bundle`;
- the label's `version.label_collision` findings.

A label that no folder and no claim holds, or a project with no version to verify, is `version.not_sealed`. A label whose claim stands and whose folder is
gone is `version.file_missing` on its `manifest.json`. Findings of `verify_bundle`, `version.bytes_absent`
(info) among them, are kept as they are, and none is a pass. A folder that can't be read raises `OSError`.
Nothing is written.
"""

from __future__ import annotations

import os
from pathlib import PurePosixPath

from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.record.bundle_manifest_schema import BundleKind
from benchhand_contracts.models.record.product_schema import SealedBinaries

from benchhand_core.record.ignore import is_junk
from benchhand_core.storage.labels import check_label_collisions, taken_labels
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.objects import escaped
from benchhand_core.storage.verify import verify_bundle

NOT_SEALED = "version.not_sealed"

_SEALED_VERSIONS = ".benchhand/sealed/versions"
_LEGACY_VERSIONS = "hw/versions"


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
            if not is_junk(PurePosixPath(name)) and (folder / name).is_dir()
        )
    return found


def _by_number(label: str) -> tuple[int, str]:
    return (int(label[1:]), label)


def verify_versions(
    layout: ProjectLayout, *, version: str | None = None, sealed_binaries: SealedBinaries | None = None
) -> tuple[Finding, ...]:
    """Verify the sealed version `version`, or every taken label when it is None, under the storage choice
    `sealed_binaries` (`None` is the default, `ignored`). The module docstring lists what is checked and found."""
    labels = sorted(set(taken_labels(layout)), key=_by_number)
    if version is not None:
        labels = [version] if version in labels else []
    if not labels:
        return (_not_sealed(version),)
    collided = check_label_collisions(layout)
    findings: list[Finding] = []
    for label in labels:
        findings.extend(finding for finding in collided if finding.subject == label)
        for bundle in (_version_path(layout, label), *_check_bundles(layout, label)):
            findings.extend(verify_bundle(layout, bundle, sealed_binaries))
    return tuple(findings)
