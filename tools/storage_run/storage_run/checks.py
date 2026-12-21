# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What the run's steps compare: the seal's published inventory against what was staged, the paths git tracks
against the `ignored` storage choice, and `version.verify`'s envelope against the storage service's own verification.
Each comparison gives counts, codes, verdicts and project paths below `.benchhand/`, never a value from the record
(constitution X)."""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus, Verdict
from benchhand_contracts.models.record.bundle_manifest_schema import BundleKind
from benchhand_contracts.models.record.product_schema import Product, SealedBinaries
from benchhand_core.envelope.verdict import weakest
from benchhand_core.middleware import Envelope
from benchhand_core.middleware.findings import RESULT_OVER_BOUND
from benchhand_core.record import documents
from benchhand_core.record.store import document_from_text
from benchhand_core.storage.hashing import record_paths, snapshot
from benchhand_core.storage.ignores import record_ignored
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
    (the record files but those the record's own `.gitignore` excludes, the build outputs and `build.json`), and
    each staged result's files and inputs by subject."""

    version_files: dict[str, str]
    result_files: dict[str, dict[str, str]]
    result_inputs: dict[str, dict[str, str]]


def staged_inventory(layout: ProjectLayout, job_id: str, subjects: Iterable[str]) -> StagedInventory:
    """The staged build `job_id`'s inventory, with each of `subjects` that has a staged result."""
    staged = layout.staged_build(job_id)
    walked = record_paths(layout.root)
    ignored = record_ignored(layout, walked)
    left_out = (
        ignored if isinstance(ignored, frozenset) else frozenset()
    )  # a git that can't answer, or an excluded record document, refuses the seal
    record = snapshot(layout.root, leave_out=left_out)
    version_files = {f"record/{path}": sha256 for path, sha256 in record.items()}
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


def _carried_differences(version: Mapping[str, Any], staged: StagedInventory) -> list[str]:
    """How the version manifest's `carried` list differs from the staged results, by kind and subject and sorted
    (FR-072)."""
    expected = [
        {"kind": BundleKind.checks.value, "subject": subject} for subject in sorted(staged.result_files)
    ]
    if version.get("carried") != expected:
        return ["the version manifest's carried list differs from the staged results"]
    return []


def seal_differences(root: Path, staged: StagedInventory, build_digest: str) -> list[str]:
    """How the published v1 differs from what was staged: the version manifest's files and `carried` list against
    the staged inventory, and each carried result's manifest and published bytes against the staged result, its
    manifest bound to the published version manifest's sha256."""
    version = _manifest(root / VERSION)
    version_sha256 = _sha256(root / VERSION / MANIFEST)
    differences = _carried_differences(version, staged)
    if differing := _differing(staged.version_files, version.get("files") or {}):
        differences.append(f"the version manifest differs from the staged inventory on {differing} paths")
    for subject, files in staged.result_files.items():
        folder = root / CHECKS / subject
        if not (folder / MANIFEST).is_file():
            differences.append(f"checks/{subject} isn't published")
            continue
        manifest = _manifest(folder)
        if manifest.get("version_manifest_sha256") != version_sha256:
            differences.append(f"checks/{subject} is bound to another version manifest")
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


def tracking_differences(sealed: SealedPaths, tracked: frozenset[str]) -> list[str]:
    """How the paths git tracks break the `ignored` storage choice: every record snapshot file and all the other
    sealed text are tracked, and no generated binary is."""
    differences: list[str] = []
    if untracked := len(sealed.snapshots - tracked):
        differences.append(f"{untracked} record snapshot files untracked")
    if untracked := len(sealed.text - tracked):
        differences.append(f"{untracked} other sealed text files untracked")
    if binaries := len(sealed.binaries & tracked):
        differences.append(f"{binaries} generated binaries tracked under ignored")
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
    """v1's verification by the storage service itself: each bundle's path and verdict, in its order, every finding
    by code, severity and path, and the status and verdict `version.verify` gives for them."""

    bundles: tuple[tuple[str, str], ...]
    findings: Counter[FindingKey]
    status: EnvelopeStatus
    verdict: Verdict | None

    @property
    def identities(self) -> Counter[tuple[str, str]]:
        return Counter({(code, path): n for (code, _severity, path), n in self.findings.items()})


def direct_verification(root: Path) -> DirectVerification:
    """The storage service's verification of v1, with the tool's rule for the envelope (tools/version_verify.py):
    `ok` with the weakest bundle's verdict, `fail` when a finding belongs to no bundle, and `error` with no verdict
    when there is no bundle."""
    found = verify_version_bundles(ProjectLayout(root), version="v1", sealed_binaries=storage_choice(root))
    bundles = tuple(
        (bundle.path, bundle_verdict(f.code for f in bundle.findings)) for bundle in found.bundles
    )
    verdicts = [Verdict(verdict) for _path, verdict in bundles]
    if len(found.findings) > sum(len(bundle.findings) for bundle in found.bundles):
        verdicts.append(Verdict.fail)
    return DirectVerification(
        bundles,
        Counter((f.code, f.severity.value, f.path or "") for f in found.findings),
        EnvelopeStatus.ok if bundles else EnvelopeStatus.error,
        weakest(verdicts) if bundles else None,
    )


def _shown_bundles(shown: Envelope) -> tuple[tuple[str, str], ...]:
    bundles = (shown.payload or {}).get("bundles") or ()
    return tuple((bundle["path"], bundle["verdict"]) for bundle in bundles)


def _listed(shown: Envelope) -> Counter[tuple[str, str]]:
    """The payload's findings by code and path."""
    return Counter((f["code"], f.get("path") or "") for f in (shown.payload or {}).get("findings") or ())


def _whole_disagreement(shown: Envelope, direct: DirectVerification) -> str:
    tool = Counter((f.code, f.path or "") for f in shown.findings if not f.synthetic)
    if _shown_bundles(shown) != direct.bundles:
        return "the envelope's bundles or their verdicts differ from the storage service's"
    if tool != direct.identities or _listed(shown) != direct.identities:
        return "the envelope's findings differ from the storage service's"
    return ""


def _cut_disagreement(shown: Envelope, direct: DirectVerification) -> str:
    """A reply cut to the bound is credited with its status and verdict only, which must be the storage service's;
    the bundles and findings are judged by the service's result alone. Any payload finding it shows must still be
    one the service gives."""
    if shown.status is not direct.status or shown.verdict is not direct.verdict:
        return "the cut envelope's status or verdict differs from the storage service's"
    if _listed(shown) - direct.identities:
        return "the cut envelope's payload shows a finding the storage service doesn't give"
    return ""


def disagreement(shown: Envelope, direct: DirectVerification) -> str:
    """How `version.verify`'s envelope differs from the storage service's own verification, `""` when it doesn't.
    An envelope that holds `chain.result.over_bound` is judged as a cut reply, any other as a whole one."""
    if any(f.code == RESULT_OVER_BOUND for f in shown.findings):
        return _cut_disagreement(shown, direct)
    return _whole_disagreement(shown, direct)
