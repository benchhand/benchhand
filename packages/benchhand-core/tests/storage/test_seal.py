# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The seal service against real files: the latest staged build and the record sealed as the next version, its
claim and the managed files, and every refusal before the commit point leaving staging as it was (spec 003, FR-015,
FR-016, FR-019, FR-023, FR-024, FR-030, FR-059, FR-060, FR-062; research R6; ADR-0026)."""

from __future__ import annotations

import errno
import hashlib
import json
import subprocess
from datetime import UTC, datetime
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_contracts.models.record.bundle_manifest_schema import VersionPart
from benchhand_core.middleware.digest import canonical_sha256
from benchhand_core.storage import bundles, seal, staging
from benchhand_core.storage.hashing import snapshot
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.objects import FilesystemObjectStore
from benchhand_core.storage.seal import SealOutcome, SealRefused
from benchhand_core.storage.staging import BuildWriter
from benchhand_core.storage.verify import verify_bundle

_IDENTITY = ("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false")

STL = b"solid arm\nendsolid arm\n"
STL_SHA = hashlib.sha256(STL).hexdigest()
REPORT = b'{"mass_g": 41}'
PART = b"pn: LMP-0001\nmake_buy: make\n"
DATASHEET = b"%PDF-1.4 a datasheet\n"


@pytest.fixture(autouse=True)
def _plain_git_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Git reads its repository from the environment first; a developer's own settings must not leak in."""
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE"):
        monkeypatch.delenv(name, raising=False)


def _git(folder: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(folder), *_IDENTITY, *args], capture_output=True, check=True)


def _product(storage: dict[str, Any] | None = None) -> bytes:
    """The contract's first valid product example, with `storage` as given."""
    text = (files("benchhand_contracts") / "examples/record/product.examples.json").read_text()
    product: dict[str, Any] = json.loads(text)["cases"][0]["valid"][0]
    product.pop("storage", None)
    if storage is not None:
        product["storage"] = storage
    return yaml.safe_dump(product, sort_keys=False).encode()


@pytest.fixture
def layout(tmp_path: Path) -> ProjectLayout:
    """A project outside git with a product record, a part record and a source datasheet."""
    project = tmp_path / "project"
    (project / "design/parts/LMP-0001").mkdir(parents=True)
    (project / "design/product.yaml").write_bytes(_product())
    (project / "design/parts/LMP-0001/part.yaml").write_bytes(PART)
    (project / "design/sources").mkdir()
    (project / "design/sources/datasheet.pdf").write_bytes(DATASHEET)
    return ProjectLayout(project.resolve())


def _build(layout: ProjectLayout, job_id: str = "job-1", *, minute: int = 0) -> str:
    """A completed staged build of the record as it stands: one text output and one STL from the object store."""
    source = layout.root.parent / f"{job_id}.stl"
    source.write_bytes(STL)
    sha256 = FilesystemObjectStore(layout).put(source)
    writer = BuildWriter.start(layout, job_id)
    writer.write_output("metrics/report.json", REPORT)
    writer.link_binary(sha256, "parts/LMP-0001.stl")
    return writer.complete(
        snapshot(layout.root),
        {"LMP-0001": VersionPart(outputs=["parts/LMP-0001.stl"])},
        completed_at=datetime(2026, 11, 28, 9, minute, tzinfo=UTC),
    )


def _sealed(outcome: SealOutcome | SealRefused) -> SealOutcome:
    assert isinstance(outcome, SealOutcome), outcome
    return outcome


def _refused(outcome: SealOutcome | SealRefused) -> SealRefused:
    assert isinstance(outcome, SealRefused), outcome
    return outcome


def _tree(folder: Path) -> dict[str, bytes | None]:
    """Every entry below `folder` by relative path: a file's bytes, None for a folder."""
    if not folder.exists():
        return {}
    return {
        path.relative_to(folder).as_posix(): (path.read_bytes() if path.is_file() else None)
        for path in sorted(folder.rglob("*"))
    }


def _versions(layout: ProjectLayout) -> list[str]:
    folder = layout.sealed_root / "versions"
    return sorted(entry.name for entry in folder.iterdir()) if folder.exists() else []


def test_a_seal_publishes_the_version_with_its_record_build_build_json_and_manifest(
    layout: ProjectLayout,
) -> None:
    digest = _build(layout)

    outcome = _sealed(seal.seal(layout))

    version = layout.root / ".benchhand/sealed/versions/v1"
    assert sorted(p.relative_to(version).as_posix() for p in version.rglob("*") if p.is_file()) == [
        "build.json",
        "build/metrics/report.json",
        "build/parts/LMP-0001.stl",
        "manifest.json",
        "record/parts/LMP-0001/part.yaml",
        "record/product.yaml",
        "record/sources/datasheet.pdf",
    ]
    raw = (version / "manifest.json").read_bytes()
    manifest = json.loads(raw)
    assert (
        manifest["build_digest"]
        == canonical_sha256(json.loads((version / "build.json").read_bytes()))
        == digest
    )
    assert manifest["files"] == {
        key: hashlib.sha256((version / key).read_bytes()).hexdigest() for key in manifest["files"]
    }
    assert (manifest["path"], manifest["kind"], manifest["version"]) == (
        ".benchhand/sealed/versions/v1",
        "versions",
        "v1",
    )
    assert manifest["binaries"] == ["build/parts/LMP-0001.stl"]
    assert manifest["parts"] == {"LMP-0001": {"outputs": ["parts/LMP-0001.stl"]}}
    assert (outcome.version, outcome.path, outcome.build_digest) == (
        "v1",
        ".benchhand/sealed/versions/v1",
        digest,
    )
    assert outcome.manifest_sha256 == hashlib.sha256(raw).hexdigest()
    assert outcome.inputs == (
        "design/parts/LMP-0001/part.yaml",
        "design/product.yaml",
        "design/sources/datasheet.pdf",
    )
    assert verify_bundle(layout, ".benchhand/sealed/versions/v1") == ()


def test_a_seal_writes_the_label_claim_of_its_version(layout: ProjectLayout) -> None:
    digest = _build(layout)

    outcome = _sealed(seal.seal(layout))

    claim = layout.label_claim("v1", outcome.manifest_sha256[:12])
    assert json.loads(claim.read_bytes()) == {
        "version": "v1",
        "manifest_sha256": outcome.manifest_sha256,
        "build_digest": digest,
    }
    assert _versions(layout) == ["v1", f"v1.{outcome.manifest_sha256[:12]}.claim.json"]


def test_a_seal_restores_the_managed_files_and_reports_each(layout: ProjectLayout) -> None:
    _build(layout)

    outcome = _sealed(seal.seal(layout))

    assert outcome.managed_files_restored == (".benchhand/.gitignore", ".benchhand/.gitattributes")
    assert [(finding.code, finding.path) for finding in outcome.findings] == [
        ("ignores.restored", ".benchhand/.gitignore"),
        ("ignores.restored", ".benchhand/.gitattributes"),
    ]


def test_a_version_keeps_the_record_it_was_built_from_after_the_record_changes(layout: ProjectLayout) -> None:
    """Oracle: reference/skills/cad-model/tests/test_cad_model.py:545, the snapshot keeps the old state."""
    _build(layout, "job-1", minute=0)
    _sealed(seal.seal(layout))
    (layout.design / "parts/LMP-0001/part.yaml").write_bytes(b"pn: LMP-0001\nmake_buy: buy\n")
    _build(layout, "job-2", minute=1)

    _sealed(seal.seal(layout))

    versions = layout.root / ".benchhand/sealed/versions"
    assert (versions / "v1/record/parts/LMP-0001/part.yaml").read_bytes() == PART
    assert (versions / "v2/record/parts/LMP-0001/part.yaml").read_bytes() == b"pn: LMP-0001\nmake_buy: buy\n"


def test_a_version_snapshots_every_record_file_with_source_bytes_and_no_junk(layout: ProjectLayout) -> None:
    """Oracle: reference/skills/cad-model/tests/test_cad_model.py:2213, without its ledger part."""
    (layout.design / ".DS_Store").write_bytes(b"junk")
    (layout.design / "requirements.yaml").write_bytes(b"requirements: []\n")
    _build(layout)

    _sealed(seal.seal(layout))

    version = layout.root / ".benchhand/sealed/versions/v1"
    record = sorted(p.relative_to(version).as_posix() for p in (version / "record").rglob("*") if p.is_file())
    assert record == [
        "record/parts/LMP-0001/part.yaml",
        "record/product.yaml",
        "record/requirements.yaml",
        "record/sources/datasheet.pdf",
    ]
    assert (version / "record/sources/datasheet.pdf").read_bytes() == DATASHEET


def test_a_record_edit_during_the_seal_refuses_it_and_publishes_nothing(layout: ProjectLayout) -> None:
    """Oracle: reference/skills/cad-model/tests/test_cad_model.py:3504, a sources edit during the build. The edit
    lands while the version is assembled, after the record was read."""
    _build(layout)
    before = _tree(layout.staging)
    edited: list[bool] = []

    def edit_once() -> bool:
        if not edited:
            (layout.design / "sources/datasheet.pdf").write_bytes(b"%PDF-1.4 another revision\n")
            edited.append(True)
        return False

    refused = _refused(seal.seal(layout, cancelled=edit_once))

    assert [(f.code, f.subject) for f in refused.findings] == [("version.record_changed", "design/")]
    assert "changed: sources/datasheet.pdf" in refused.findings[0].message
    assert _versions(layout) == []
    assert _tree(layout.staging) == before


def test_a_record_edit_between_build_and_seal_refuses_and_leaves_staging_byte_identical(
    layout: ProjectLayout,
) -> None:
    _build(layout)
    (layout.design / "parts/LMP-0001/part.yaml").write_bytes(b"pn: LMP-0001\nmake_buy: buy\n")
    before = _tree(layout.staging)

    refused = _refused(seal.seal(layout))

    assert [(f.code, f.subject) for f in refused.findings] == [("version.record_changed", "design/")]
    assert "changed: parts/LMP-0001/part.yaml" in refused.findings[0].message
    assert _tree(layout.staging) == before
    assert _versions(layout) == []


def test_an_output_changed_after_the_build_refuses_with_build_changed_and_publishes_nothing(
    layout: ProjectLayout,
) -> None:
    _build(layout)
    (layout.staged_build("job-1") / "build/metrics/report.json").write_bytes(b'{"mass_g": 42}')
    before = _tree(layout.staging)

    refused = _refused(seal.seal(layout))

    assert [(f.code, f.action) for f in refused.findings] == [
        ("version.build_changed", "Run the build again, then seal again.")
    ]
    assert "metrics/report.json" in refused.findings[0].message
    assert _tree(layout.staging) == before
    assert _versions(layout) == []


def test_no_staged_build_refuses_with_a_build_as_the_next_action(layout: ProjectLayout) -> None:
    refused = _refused(seal.seal(layout))

    assert [(f.code, f.action) for f in refused.findings] == [
        ("version.no_staged_build", "Run a build, then seal it.")
    ]
    assert _versions(layout) == []


def test_a_build_a_label_claim_names_is_never_sealed_again(layout: ProjectLayout) -> None:
    _build(layout)
    _sealed(seal.seal(layout))

    refused = _refused(seal.seal(layout))

    assert [f.code for f in refused.findings] == ["version.no_staged_build"]
    assert [name for name in _versions(layout) if not name.endswith(".claim.json")] == ["v1"]


def test_a_label_collision_refuses_before_any_write(layout: ProjectLayout) -> None:
    _build(layout)
    versions = layout.sealed_root / "versions"
    versions.mkdir(parents=True)
    for digest, build in (("a" * 64, "b" * 64), ("c" * 64, "d" * 64)):
        claim = {"version": "v1", "manifest_sha256": digest, "build_digest": build}
        (versions / f"v1.{digest[:12]}.claim.json").write_text(json.dumps(claim))
    before = _tree(layout.root)

    refused = _refused(seal.seal(layout))

    assert [(f.code, f.subject) for f in refused.findings] == [("version.label_collision", "v1")]
    assert _tree(layout.root) == before


def test_a_seal_off_the_main_line_refuses_before_any_write(layout: ProjectLayout) -> None:
    (layout.design / "product.yaml").write_bytes(_product({"main_line": "trunk"}))
    _git(layout.root, "init", "-q", "-b", "feature")
    _git(layout.root, "commit", "-q", "--allow-empty", "-m", "first")
    _build(layout)
    before = _tree(layout.staging)

    refused = _refused(seal.seal(layout))

    assert [f.code for f in refused.findings] == ["version.not_main_line"]
    assert _tree(layout.staging) == before
    assert not layout.sealed_root.exists()


def test_three_versions_sharing_one_stl_each_verify_and_the_store_holds_it_once(
    layout: ProjectLayout,
) -> None:
    """SC-005: the binary is linked from the object store into each version, never stored twice."""
    for minute, job_id in enumerate(("job-1", "job-2", "job-3")):
        (layout.design / "product.yaml").write_bytes(_product() + f"# edit {minute}\n".encode())
        _build(layout, job_id, minute=minute)
        _sealed(seal.seal(layout))

    for label in ("v1", "v2", "v3"):
        assert verify_bundle(layout, f".benchhand/sealed/versions/{label}") == ()
    assert sorted(path.name for path in layout.object_files.iterdir()) == [STL_SHA]


def test_a_cancellation_before_the_commit_point_publishes_nothing_and_leaves_staging_byte_identical(
    layout: ProjectLayout,
) -> None:
    _build(layout)
    before = _tree(layout.staging)

    refused = _refused(seal.seal(layout, cancelled=lambda: True))

    assert [f.code for f in refused.findings] == ["storage.cancelled"]
    assert _tree(layout.staging) == before
    assert _versions(layout) == []


def test_a_full_disk_during_the_snapshot_publishes_nothing_and_leaves_staging_byte_identical(
    layout: ProjectLayout, monkeypatch: pytest.MonkeyPatch
) -> None:
    _build(layout)
    before = _tree(layout.staging)

    def full(_path: Path, _data: bytes) -> None:
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(bundles, "write_new", full)

    refused = _refused(seal.seal(layout))

    assert [f.code for f in refused.findings] == ["storage.disk_full"]
    assert _tree(layout.staging) == before
    assert _versions(layout) == []


def test_a_take_that_raises_after_its_rename_hands_the_results_back(
    layout: ProjectLayout, monkeypatch: pytest.MonkeyPatch
) -> None:
    _build(layout)
    before = _tree(layout.staging)

    def unsynced(_folder: Path) -> None:
        raise OSError(errno.EIO, "Input/output error")

    monkeypatch.setattr(staging, "sync_folder", unsynced)

    with pytest.raises(OSError, match="Input/output error"):
        seal.seal(layout)

    monkeypatch.undo()
    assert _tree(layout.staging) == before


def test_a_failure_after_the_commit_point_answers_seal_incomplete_and_the_version_stands(
    layout: ProjectLayout, monkeypatch: pytest.MonkeyPatch
) -> None:
    _build(layout)

    def no_claim(_layout: ProjectLayout, _label: str) -> Path:
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(seal, "write_label_claim", no_claim)

    refused = _refused(seal.seal(layout))

    assert [(f.code, f.subject) for f in refused.findings] == [("version.seal_incomplete", "v1")]
    assert refused.findings[0].message == (
        "The version v1 is published and stands, but these steps are left: claim, managed_files."
    )
    assert _versions(layout) == ["v1"]
    assert verify_bundle(layout, ".benchhand/sealed/versions/v1") == ()


def test_a_failed_sync_after_the_publish_is_a_warning_and_the_seal_succeeds(
    layout: ProjectLayout, monkeypatch: pytest.MonkeyPatch
) -> None:
    _build(layout)
    synced = bundles.sync_folder

    def unsynced_versions(folder: Path) -> None:
        if folder == layout.sealed_root / "versions":
            raise OSError(errno.EIO, "Input/output error")
        synced(folder)

    monkeypatch.setattr(bundles, "sync_folder", unsynced_versions)

    outcome = _sealed(seal.seal(layout))

    assert [(f.code, f.severity.value) for f in outcome.findings][0] == (
        "storage.durability_unconfirmed",
        "warning",
    )
    assert verify_bundle(layout, ".benchhand/sealed/versions/v1") == ()


def test_a_seal_adds_no_file_to_design_and_no_lock_or_pid_file_to_the_project(layout: ProjectLayout) -> None:
    """FR-049: the project lock is `.benchhand/lock`, and nothing else marks a seal on disk."""
    _build(layout)
    design = _tree(layout.design)

    _sealed(seal.seal(layout))

    assert _tree(layout.design) == design
    assert (
        sorted(
            path.relative_to(layout.root).as_posix()
            for path in layout.root.rglob("*")
            if path.suffix in {".lock", ".pid"}
        )
        == []
    )
