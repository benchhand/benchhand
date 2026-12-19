# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What the run's steps compare: the seal's published inventory against what was staged, the paths git tracks
against the storage choice, and `version.verify`'s envelope against the storage service's own verification. Each
comparison gives counts, codes, verdicts and project paths below `.benchhand/`, never a value from the record
(constitution X)."""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from benchhand_contracts.models.envelope.envelope_schema import EnvelopeTruncation, Verdict
from benchhand_contracts.models.record.product_schema import Product, SealedBinaries
from benchhand_core.middleware import Envelope
from benchhand_core.middleware.findings import RESULT_OVER_BOUND
from benchhand_core.record import documents
from benchhand_core.record.store import document_from_text
from benchhand_core.storage.hashing import snapshot
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.verify import BYTES_ABSENT
from benchhand_core.storage.version_verify import verify_version_bundles

VERSION = ".benchhand/sealed/versions/v1"
CHECKS = ".benchhand/sealed/checks/v1"
MANIFEST = "manifest.json"

FindingKey = tuple[str, str, str]
"""A finding by code, severity and project path, `""` for none."""


def storage_choice(root: Path) -> SealedBinaries:
    """The record's `storage.sealed_binaries`, `ignored` when it sets none."""
    text = (root / documents.PRODUCT.path).read_text(encoding="utf-8")
    product: Product = document_from_text(documents.PRODUCT, text)
    choice = product.storage.sealed_binaries if product.storage else None
    return choice or SealedBinaries.ignored


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def file_digests(folder: Path, *, leave_out: Iterable[str] = ()) -> dict[str, str]:
    """The sha256 of every file below `folder`, by its POSIX path below it, without the paths `leave_out` names."""
    left_out = set(leave_out)
    found = {
        path.relative_to(folder).as_posix(): _sha256(path)
        for path in folder.rglob("*")
        if path.is_file() and path.relative_to(folder).as_posix() not in left_out
    }
    return dict(sorted(found.items()))


# --- the seal -----------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class StagedInventory:
    """What the seal must publish, read before it runs: the version bundle's files by their key in its manifest
    (the record files, the build outputs and `build.json`), and each staged result's files and inputs by subject."""

    version_files: dict[str, str]
    result_files: dict[str, dict[str, str]]
    result_inputs: dict[str, dict[str, str]]


def staged_inventory(layout: ProjectLayout, job_id: str, subjects: Iterable[str]) -> StagedInventory:
    """The staged build `job_id`'s inventory, with each of `subjects` that has a staged result."""
    staged = layout.staged_build(job_id)
    version_files = {f"record/{path}": sha256 for path, sha256 in snapshot(layout.root).items()}
    version_files |= {f"build/{path}": sha256 for path, sha256 in file_digests(staged / "build").items()}
    version_files["build.json"] = _sha256(staged / "build.json")
    results = {subject: staged / "results" / "checks" / subject for subject in subjects}
    results = {subject: folder for subject, folder in results.items() if (folder / MANIFEST).is_file()}
    return StagedInventory(
        dict(sorted(version_files.items())),
        {subject: file_digests(folder, leave_out=[MANIFEST]) for subject, folder in results.items()},
        {subject: _manifest(folder)["inputs"] for subject, folder in results.items()},
    )


def _manifest(folder: Path) -> dict[str, Any]:
    manifest: dict[str, Any] = json.loads((folder / MANIFEST).read_bytes())
    return manifest


def _differing(expected: Mapping[str, str], published: Mapping[str, str]) -> int:
    """How many paths are missing, added or changed between `expected` and `published`."""
    return sum(1 for path in expected.keys() | published.keys() if expected.get(path) != published.get(path))


def seal_differences(root: Path, staged: StagedInventory, build_digest: str) -> list[str]:
    """How the published v1 differs from what was staged: the version manifest's files against the staged
    inventory, and each carried result's manifest and published bytes against the staged result."""
    differences: list[str] = []
    version = _manifest(root / VERSION)
    if differing := _differing(staged.version_files, version.get("files") or {}):
        differences.append(f"the version manifest differs from the staged inventory on {differing} paths")
    for subject, files in staged.result_files.items():
        folder = root / CHECKS / subject
        if not (folder / MANIFEST).is_file():
            differences.append(f"checks/{subject} isn't published")
            continue
        manifest = _manifest(folder)
        listed = _differing(files, manifest.get("files") or {})
        published = _differing(files, file_digests(folder, leave_out=[MANIFEST]))
        inputs = manifest.get("inputs") != staged.result_inputs[subject]
        if listed or published or inputs or manifest.get("build_digest") != build_digest:
            differences.append(
                f"checks/{subject} differs from its staged result: {listed} listed and {published} published "
                f"files, inputs changed: {inputs}"
            )
    return differences


# --- the commit ---------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class SealedPaths:
    """The project paths of v1 and its carried results, as their manifests list them: the record snapshot files,
    the generated binaries, and the other sealed text, the manifests among them."""

    snapshots: frozenset[str]
    binaries: frozenset[str]
    text: frozenset[str]


def sealed_paths(root: Path, subjects: Iterable[str]) -> SealedPaths:
    version = _manifest(root / VERSION)
    keys = set(version.get("files") or ())
    binaries = {key for key in version.get("binaries") or () if not key.startswith("record/")}
    snapshots = {key for key in keys if key.startswith("record/")}
    text = {f"{VERSION}/{key}" for key in keys - binaries - snapshots} | {f"{VERSION}/{MANIFEST}"}
    for subject in subjects:
        folder = f"{CHECKS}/{subject}"
        text |= {f"{folder}/{key}" for key in _manifest(root / folder).get("files") or ()}
        text.add(f"{folder}/{MANIFEST}")
    return SealedPaths(
        frozenset(f"{VERSION}/{key}" for key in snapshots),
        frozenset(f"{VERSION}/{key}" for key in binaries),
        frozenset(text),
    )


def tracking_differences(sealed: SealedPaths, tracked: frozenset[str], choice: SealedBinaries) -> list[str]:
    """How the paths git tracks break the storage choice: every record snapshot file and all the other sealed text
    are tracked whatever the choice; the generated binaries are tracked under `lfs` and `git`, and never under
    `ignored`."""
    differences: list[str] = []
    if untracked := len(sealed.snapshots - tracked):
        differences.append(f"{untracked} record snapshot files untracked")
    if untracked := len(sealed.text - tracked):
        differences.append(f"{untracked} other sealed text files untracked")
    binaries = len(sealed.binaries & tracked)
    if choice is SealedBinaries.ignored and binaries:
        differences.append(f"{binaries} generated binaries tracked under ignored")
    if choice is not SealedBinaries.ignored and binaries != len(sealed.binaries):
        differences.append(
            f"{len(sealed.binaries) - binaries} generated binaries untracked under {choice.value}"
        )
    return differences


# --- the verification ---------------------------------------------------------------------------------------------


def bundle_verdict(codes: Iterable[str]) -> str:
    """A bundle's verdict by the contract's rule (contracts/version/verify.tsp, bundle_verdict): no finding passes,
    only absent bytes is not assessed, any other finding fails."""
    found = set(codes)
    if not found:
        return Verdict.pass_.value
    return Verdict.not_assessed.value if found == {BYTES_ABSENT} else Verdict.fail.value


@dataclass(frozen=True)
class DirectVerification:
    """v1's verification by the storage service itself: each bundle's path and verdict, in its order, and every
    finding by code, severity and path."""

    bundles: tuple[tuple[str, str], ...]
    findings: Counter[FindingKey]

    @property
    def identities(self) -> Counter[tuple[str, str]]:
        return Counter({(code, path): n for (code, _severity, path), n in self.findings.items()})

    @property
    def severities(self) -> Counter[str]:
        counted: Counter[str] = Counter()
        for (_code, severity, _path), n in self.findings.items():
            counted[severity] += n
        return counted


def direct_verification(root: Path) -> DirectVerification:
    found = verify_version_bundles(ProjectLayout(root), version="v1", sealed_binaries=storage_choice(root))
    return DirectVerification(
        tuple((bundle.path, bundle_verdict(f.code for f in bundle.findings)) for bundle in found.bundles),
        Counter((f.code, f.severity.value, f.path or "") for f in found.findings),
    )


def _shown_bundles(shown: Envelope) -> tuple[tuple[str, str], ...]:
    bundles = (shown.payload or {}).get("bundles") or ()
    return tuple((bundle["path"], bundle["verdict"]) for bundle in bundles)


def _whole_disagreement(shown: Envelope, direct: DirectVerification) -> str:
    tool = Counter((f.code, f.path or "") for f in shown.findings if not f.synthetic)
    listed = Counter((f["code"], f.get("path") or "") for f in (shown.payload or {}).get("findings") or ())
    if _shown_bundles(shown) != direct.bundles:
        return "the envelope's bundles or their verdicts differ from the storage service's"
    if tool != direct.identities or listed != direct.identities:
        return "the envelope's findings differ from the storage service's"
    return ""


def _cut_disagreement(shown: Envelope, truncated: EnvelopeTruncation, direct: DirectVerification) -> str:
    """A reply cut to the bound shows part of the result: what it shows must be the storage service's, and its
    truncation counts, with the findings it shows, must add up to the service's findings by severity."""
    tool = [f for f in shown.findings if not f.synthetic]
    if not any(f.code == RESULT_OVER_BOUND for f in shown.findings):
        return "the cut envelope holds no chain.result.over_bound"
    if any(bundle not in direct.bundles for bundle in _shown_bundles(shown)):
        return "the cut envelope shows a bundle or verdict the storage service doesn't give"
    if Counter((f.code, f.path or "") for f in tool) - direct.identities:
        return "the cut envelope shows a finding the storage service doesn't give"
    left = truncated.left_out.findings
    counted = Counter(f.severity.value for f in tool) + Counter(
        {"error": left.error, "warning": left.warning, "info": left.info}
    )
    if counted != direct.severities:
        return "the cut envelope's truncation counts differ from the storage service's findings"
    return ""


def disagreement(shown: Envelope, direct: DirectVerification) -> str:
    """How `version.verify`'s envelope differs from the storage service's own verification, `""` when it doesn't."""
    if shown.truncated is None:
        return _whole_disagreement(shown, direct)
    return _cut_disagreement(shown, shown.truncated, direct)
