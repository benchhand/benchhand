# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Fixtures: a built version of the reference lamp-arm record (converted to record_version 3), sealed the way
the prototype seals one (layout.py `seal`, 412b5d9): a manifest.json listing the sha256 of every file."""

from __future__ import annotations

import hashlib
import json
import shutil
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_contracts.models.record.bundle_manifest_schema import BundleKind, VersionPart
from benchhand_core.record.evidence.fingerprints import artifacts_named
from benchhand_core.record.evidence.paths import LEGACY_ROOT, SEALED_ROOT
from benchhand_core.storage import hashing
from benchhand_core.storage import seal as storage_seal
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.objects import FilesystemObjectStore
from benchhand_core.storage.seal import SealOutcome
from benchhand_core.storage.staged_results import write_staged_result
from benchhand_core.storage.staging import BuildWriter

SNAPSHOT_DOCUMENTS = (
    "product.yaml",
    "requirements.yaml",
    "interfaces.yaml",
    "assembly.yaml",
    "manufacturing/capabilities.yaml",
    "manufacturing/materials.yaml",
    "manufacturing/selection.yaml",
)


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def seal(directory: Path, **fields: Any) -> str:
    """Write directory/manifest.json listing every file below it; returns the manifest's sha256."""
    files = {
        path.relative_to(directory).as_posix(): sha256(path)
        for path in sorted(directory.rglob("*"))
        if path.is_file() and path.name != "manifest.json"
    }
    manifest = directory / "manifest.json"
    manifest.write_text(json.dumps({"files": files, **fields}, indent=1, sort_keys=True), encoding="utf-8")
    return sha256(manifest)


def seal_check(bundle: Path, **fields: Any) -> str:
    """`seal` the check bundle folder `bundle` as the host's seal writes one it carried: below .benchhand/sealed/,
    its manifest also records the bundle's own project-relative path, its kind and its version (storage.carry
    `publish_carried`), which a carried check's manifest must name to be credited (audit G2, bhn-nshgn). Below the
    prototype's hw/ it records none of them, as the prototype's publisher wrote none."""
    marker = f"/{SEALED_ROOT}/checks/"
    posix = bundle.as_posix()
    if marker not in posix:
        return seal(bundle, **fields)
    path = f"{SEALED_ROOT}/checks/{posix.split(marker, 1)[1]}"
    return seal(bundle, **{"path": path, "kind": "checks", "version": path.split("/")[3], **fields})


def _copy_cited(source: Path, record: Path) -> None:
    """Copy to `record` each file of `source` that a document copied there cites as an artifact, as spec 003's seal
    holds every file of design/. An approval relies on a cited file only as far as the snapshot holds it (spec 012,
    FR-024)."""
    cited = artifacts_named(
        [yaml.safe_load(path.read_text(encoding="utf-8")) for path in sorted(record.rglob("*.yaml"))]
    )
    for rel in sorted(cited):
        parts = Path(rel).parts
        if Path(rel).is_absolute() or ".." in parts or not (source / rel).is_file():
            continue
        (record / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source / rel, record / rel)


def snapshot(
    source: Path, sealed: Path, version: str, shipped: Path | None = None, *, cited: bool = True
) -> Path:
    """Copy the record documents of the authored folder `source` to `sealed`/versions/<V>/record/, as a build
    does: the project's guideline sets as they are, each shipped set in `shipped` the project does not
    override as shipped--<file name> (guidelines.py:343 snapshot_files), and each file a copied document cites
    (`_copy_cited`) unless `cited` is False, as the golden digest case seals it. `sealed` is `.benchhand/sealed/`, or the prototype's hw/ for a legacy fixture (FR-005,
    FR-012); a legacy one holds the cited files too, though no prototype snapshot did, so an approval on it reaches
    the behaviour its case tests (a prototype snapshot without them: `test_scope_version`)."""
    record = sealed / "versions" / version / "record"
    for rel in SNAPSHOT_DOCUMENTS:
        if (source / rel).is_file():
            (record / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source / rel, record / rel)
    for part in sorted((source / "parts").glob("*/part.yaml")):
        target = record / "parts" / part.parent.name / "part.yaml"
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(part, target)
    guidelines = record / "manufacturing" / "guidelines"
    own = sorted((source / "manufacturing" / "guidelines").glob("*.yaml"))
    ids = {yaml.safe_load(path.read_text(encoding="utf-8")).get("id") for path in own}
    copies = [(path, path.name) for path in own]
    for path in sorted(shipped.glob("*.yaml")) if shipped is not None else []:
        if yaml.safe_load(path.read_text(encoding="utf-8")).get("id") not in ids:
            copies.append((path, f"shipped--{path.name}"))
    for path, name in copies:
        guidelines.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, guidelines / name)
    if cited:
        _copy_cited(source, record)
    return record


# The build digest a version `build` seals under .benchhand/sealed/ names: no staged build stands behind it.
BUILD_DIGEST = "b" * 64


def build(
    root: Path,
    version: str = "v1",
    shipped: Path | None = None,
    *,
    sealed_root: str = SEALED_ROOT,
    carried: tuple[str, ...] = (),
) -> str:
    """Snapshot and seal `version` of the project at `root`; returns the version manifest's sha256. The
    snapshot is of design/, sealed at .benchhand/sealed/versions/<V>/ (FR-012), whose manifest lists the check
    subjects `carried` as carried, or below `sealed_root`, as the prototype sealed it, with no such list. The
    caller seals each carried check under checks/<V>/ (`seal_check`): the list is the authority, so one it names
    that is gone is stale, and only one it names is credited (audit G2, bhn-nshgn)."""
    design, sealed = root / "design", root / sealed_root
    snapshot(design, sealed, version, shipped)
    models = sorted((design / "parts").glob("*/model.py"))
    parts = {path.parent.name: {"source_sha256": sha256(path)} for path in models}
    folder = f"{sealed_root}/versions/{version}"
    published = {
        "kind": "versions",
        "path": folder,
        "build_digest": BUILD_DIGEST,
        "carried": [{"kind": "checks", "subject": name} for name in sorted(carried)],
    }
    fields = published if sealed_root == SEALED_ROOT else {}
    return seal(root / folder, version=version, parts=parts, **fields)


def stage_results(root: Path, results: dict[str, bytes], job_id: str = "job-1") -> dict[str, str]:
    """Stage a build of the project at `root` as the host does, a staged build of design/ with each part's model
    source, and each of `results` (check subject -> result.json bytes) beside it through benchhand's staged-result
    writer, with no seal (spec 003, FR-060). Returns each staged bundle folder, project-relative, by subject."""
    layout = ProjectLayout(root)
    models = sorted((root / "design" / "parts").glob("*/model.py"))
    parts = {path.parent.name: VersionPart(source_sha256=sha256(path), outputs=[]) for path in models}
    writer = BuildWriter.start(layout, job_id)
    digest = writer.complete(hashing.snapshot(root), parts, completed_at=datetime(2026, 12, 1, 9, tzinfo=UTC))
    folders = {}
    for subject, result in results.items():
        staged = write_staged_result(
            layout,
            FilesystemObjectStore(layout),
            job_id=job_id,
            build_digest=digest,
            kind=BundleKind.checks,
            subject=subject,
            files={"result.json": result},
            inputs={},
        )
        assert staged.carried
        folders[subject] = staged.folder.relative_to(root).as_posix()
    return folders


def host_seal(root: Path, results: dict[str, bytes], job_id: str = "job-1") -> SealOutcome:
    """Seal the project at `root` as the host does: `stage_results`, and the seal that carries them into the next
    version (spec 003, FR-057, FR-060). Returns what the seal answered."""
    stage_results(root, results, job_id)
    outcome = storage_seal.seal(ProjectLayout(root))
    assert isinstance(outcome, SealOutcome), outcome
    return outcome


def build_legacy(root: Path, version: str = "v1", shipped: Path | None = None) -> str:
    """`build`, sealed at the prototype's hw/versions/<V>/, where a legacy read finds it (FR-005)."""
    return build(root, version, shipped, sealed_root=LEGACY_ROOT)


def write_yaml(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")


@pytest.fixture
def built(lamp_arm: Path) -> tuple[Path, str]:
    """The lamp-arm project with v1 built and sealed: (root, version manifest sha256)."""
    return lamp_arm, build(lamp_arm)


def sealed_root_of(root: Path) -> str:
    """The sealed root the project at `root` built v1 under: the prototype's hw/ for `build_legacy`, else
    `.benchhand/sealed/`. A check bundle written for the build is sealed beside it."""
    return LEGACY_ROOT if (root / LEGACY_ROOT / "versions/v1").is_dir() else SEALED_ROOT


WritePacket = Callable[..., Path]


@pytest.fixture
def write_packet() -> WritePacket:
    def write(root: Path, name: str, data: dict[str, Any], version_sha: str, version: str = "v1") -> Path:
        bundle = root / sealed_root_of(root) / "checks" / version / name
        bundle.mkdir(parents=True, exist_ok=True)
        (bundle / "result.json").write_text(json.dumps(data, indent=1), encoding="utf-8")
        seal_check(bundle, version_manifest_sha256=version_sha)
        return bundle

    return write
