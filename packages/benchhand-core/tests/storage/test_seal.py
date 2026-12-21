# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The seal service against real files: the latest staged build and the record sealed as the next version, its
claim and the managed files, and every refusal before the commit point leaving staging as it was (spec 003, FR-015,
FR-016, FR-019, FR-023, FR-024, FR-030, FR-059, FR-060, FR-062; research R6; ADR-0026)."""

from __future__ import annotations

import contextlib
import errno
import fcntl
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from datetime import UTC, datetime
from importlib.resources import files
from pathlib import Path
from typing import Any
from unittest import mock

import pytest
import yaml
from benchhand_contracts import Finding
from benchhand_contracts.models.jobs.job_schema import JobJournalEntry
from benchhand_contracts.models.record.bundle_manifest_schema import BundleKind, VersionPart
from benchhand_contracts.models.record.product_schema import SealedBinaries
from benchhand_core.jobs.identity import process_identity
from benchhand_core.jobs.journal import JobJournal, JobsStateDatabase, JournalOffReason, JournalUnavailable
from benchhand_core.jobs.process import SupervisedProcess
from benchhand_core.jobs.recovery import INTERRUPTED_ERROR
from benchhand_core.jobs.service import LAUNCH_FAILED
from benchhand_core.storage import bundles, carry, cleanup, recovery, seal, staged_results, staging
from benchhand_core.storage import lock as lock_module
from benchhand_core.storage.hashing import snapshot
from benchhand_core.storage.ignores import render_gitattributes, render_gitignore, restore_managed_files
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.lock import LOCK_PATH, ProjectLock
from benchhand_core.storage.objects import FilesystemObjectStore
from benchhand_core.storage.seal import SealOutcome, SealRefused
from benchhand_core.storage.staged_results import write_staged_result
from benchhand_core.storage.staging import BuildWriter, StagingError
from benchhand_core.storage.state import _SIDECAR_SUFFIXES, StateUnavailable, storage_registry
from benchhand_core.storage.verify import verify_bundle
from benchhand_core.storage.version_verify import verify_versions
from job_support import Pids, journal_row

_IDENTITY = ("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false")

STL = b"solid arm\nendsolid arm\n"
STL_SHA = hashlib.sha256(STL).hexdigest()
REPORT = b'{"mass_g": 41}'
PART = b"pn: LMP-0001\nmake_buy: make\n"
DATASHEET = b"%PDF-1.4 a datasheet\n"
RESULT = b'{"check": "static", "status": "pass"}'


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


def _build(  # noqa: PLR0913 - one build, each keyword its own variation
    layout: ProjectLayout,
    job_id: str = "job-1",
    *,
    minute: int = 0,
    note: str | None = None,
    copy: bool = False,
    result: bool = True,
    lock: ProjectLock | None = None,
) -> str:
    """A completed staged build of the record as it stands: one text output, one STL from the object store, and one
    hand-made check result in `results/`. `note` pads the part's entry in `build.json`; `copy` makes the build copy the
    STL, as it does where the file system can't link. `result` False leaves `results/` empty. `lock` is the project
    lock of a caller that holds it."""
    source = layout.root.parent / f"{job_id}.stl"
    source.write_bytes(STL)
    sha256 = FilesystemObjectStore(layout).put(source)
    writer = BuildWriter.start(layout, job_id, lock)
    writer.write_output("metrics/report.json", REPORT)
    no_link = OSError(errno.EXDEV, "Cross-device link")
    with mock.patch.object(staging.os, "link", side_effect=no_link) if copy else contextlib.nullcontext():
        writer.link_binary(sha256, "parts/LMP-0001.stl")
    part: dict[str, Any] = {"outputs": ["parts/LMP-0001.stl"]}
    if note is not None:
        part["note"] = note
    digest = writer.complete(
        snapshot(layout.root),
        {"LMP-0001": VersionPart.model_validate(part)},
        completed_at=datetime(2026, 11, 28, 9, minute, tzinfo=UTC),
        lock=lock,
    )
    if result:
        staged = layout.staged_build(job_id) / "results/checks/LMP-0001/result.json"
        staged.parent.mkdir(parents=True)
        staged.write_bytes(RESULT)
    return digest


def _result_bytes(layout: ProjectLayout, job_id: str = "job-1") -> bytes:
    """The staged check result, read from `results/`, where a refused seal hands it back."""
    return (layout.staged_build(job_id) / "results/checks/LMP-0001/result.json").read_bytes()


def _jcs_sha256(raw: bytes) -> str:
    """The RFC 8785 sha256 of `raw`, by the standard library alone: for ASCII strings and integers, sorted keys and no
    whitespace are RFC 8785."""
    return hashlib.sha256(
        json.dumps(json.loads(raw), sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    ).hexdigest()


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
    assert sorted(manifest) == [
        "binaries",
        "build_digest",
        "carried",
        "files",
        "kind",
        "parts",
        "path",
        "version",
    ]
    assert manifest["carried"] == []
    assert manifest["build_digest"] == _jcs_sha256((version / "build.json").read_bytes()) == digest
    assert sorted(manifest["files"]) == [
        "build.json",
        "build/metrics/report.json",
        "build/parts/LMP-0001.stl",
        "record/parts/LMP-0001/part.yaml",
        "record/product.yaml",
        "record/sources/datasheet.pdf",
    ]
    assert manifest["files"]["build/metrics/report.json"] == hashlib.sha256(REPORT).hexdigest()
    assert manifest["files"]["build/parts/LMP-0001.stl"] == STL_SHA
    assert manifest["files"]["record/parts/LMP-0001/part.yaml"] == hashlib.sha256(PART).hexdigest()
    assert manifest["files"]["record/sources/datasheet.pdf"] == hashlib.sha256(DATASHEET).hexdigest()
    assert (
        manifest["files"]["build.json"] == hashlib.sha256((version / "build.json").read_bytes()).hexdigest()
    )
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


def _failing_once(function: Any, error: BaseException) -> Any:
    """`function`, whose first call raises `error` and whose later calls run it."""
    calls: list[bool] = []

    def wrapped(*arguments: Any) -> Any:
        if not calls:
            calls.append(True)
            raise error
        return function(*arguments)

    return wrapped


def test_a_take_that_raises_after_its_rename_hands_the_results_back(
    layout: ProjectLayout, monkeypatch: pytest.MonkeyPatch
) -> None:
    _build(layout)
    before = _tree(layout.staging)
    monkeypatch.setattr(staging, "sync_folder", _failing_once(staging.sync_folder, OSError(errno.EIO, "I/O")))

    refused = _refused(seal.seal(layout))

    assert [(f.code, f.message) for f in refused.findings] == [
        (
            "storage.write_failed",
            "A file of the seal couldn't be read or written (EIO), so the version wasn't published.",
        )
    ]
    assert _tree(layout.staging) == before
    assert _result_bytes(layout) == RESULT


def test_a_full_disk_at_the_results_take_is_disk_full_and_hands_the_results_back(
    layout: ProjectLayout, monkeypatch: pytest.MonkeyPatch
) -> None:
    _build(layout)
    before = _tree(layout.staging)
    full = OSError(errno.ENOSPC, "No space left on device")
    monkeypatch.setattr(staging, "sync_folder", _failing_once(staging.sync_folder, full))

    refused = _refused(seal.seal(layout))

    assert [f.code for f in refused.findings] == ["storage.disk_full"]
    assert _tree(layout.staging) == before
    assert _result_bytes(layout) == RESULT
    assert _versions(layout) == []


def test_a_failed_publish_rename_is_write_failed_and_keeps_the_result_bytes(
    layout: ProjectLayout, monkeypatch: pytest.MonkeyPatch
) -> None:
    _build(layout)
    before = _tree(layout.staging)

    def broken(*_arguments: Any) -> None:
        raise OSError(errno.EIO, "Input/output error")

    monkeypatch.setattr(bundles, "rename_noreplace", broken)

    refused = _refused(seal.seal(layout))

    assert [f.code for f in refused.findings] == ["storage.write_failed"]
    assert _tree(layout.staging) == before
    assert _result_bytes(layout) == RESULT
    assert _versions(layout) == []


def test_a_hand_back_that_fails_too_is_its_own_finding_after_the_original(
    layout: ProjectLayout, monkeypatch: pytest.MonkeyPatch
) -> None:
    _build(layout)

    def broken(*_arguments: Any) -> None:
        raise OSError(errno.EIO, "Input/output error")

    monkeypatch.setattr(bundles, "rename_noreplace", broken)
    monkeypatch.setattr(seal, "hand_back", broken)

    refused = _refused(seal.seal(layout))

    assert [(f.code, f.message) for f in refused.findings] == [
        (
            "storage.write_failed",
            "A file of the seal couldn't be read or written (EIO), so the version wasn't published.",
        ),
        (
            "version.hand_back_failed",
            "The results of build job-1 couldn't be handed back (EIO); they stay in "
            ".benchhand/staging/job-1/results.taken.",
        ),
    ]
    taken = layout.staged_build("job-1") / "results.taken/checks/LMP-0001/result.json"
    assert taken.read_bytes() == RESULT
    assert sorted(path.name for path in layout.staging.iterdir()) == ["job-1"]


def test_an_interrupt_at_the_publish_rolls_back_and_is_raised_as_it_is(
    layout: ProjectLayout, monkeypatch: pytest.MonkeyPatch
) -> None:
    _build(layout)
    before = _tree(layout.staging)

    def interrupted(*_arguments: Any) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(bundles, "rename_noreplace", interrupted)

    with pytest.raises(KeyboardInterrupt):
        seal.seal(layout)

    assert _tree(layout.staging) == before
    assert _result_bytes(layout) == RESULT
    assert _versions(layout) == []


def test_a_version_manifest_over_the_reader_cap_is_refused_before_the_publish(layout: ProjectLayout) -> None:
    """A `build.json` within the 16 MiB cap whose version manifest, with its `record/` and `build/` keys, is over."""
    _build(layout, note="")
    base = len(layout.staged_build_manifest("job-1").read_bytes())
    shutil.rmtree(layout.staged_build("job-1"))
    _build(layout, note="x" * ((16 << 20) - base - 64))
    assert (16 << 20) - 128 < len(layout.staged_build_manifest("job-1").read_bytes()) <= 16 << 20
    before = _tree(layout.staging)

    refused = _refused(seal.seal(layout))

    assert [f.code for f in refused.findings] == ["storage.budget_exceeded"]
    assert _tree(layout.staging) == before
    assert _result_bytes(layout) == RESULT
    assert _versions(layout) == []


def test_a_staged_binary_replaced_by_a_rename_refuses_with_build_changed(layout: ProjectLayout) -> None:
    _build(layout)
    binary = layout.staged_build("job-1") / "build/parts/LMP-0001.stl"
    replacement = binary.with_name("replacement.tmp")
    replacement.write_bytes(b"solid other\nendsolid other\n")
    os.replace(replacement, binary)
    before = _tree(layout.staging)

    refused = _refused(seal.seal(layout))

    assert [(f.code, f.message) for f in refused.findings] == [
        (
            "version.build_changed",
            "These outputs of build job-1 differ from its build.json: parts/LMP-0001.stl.",
        )
    ]
    assert _tree(layout.staging) == before
    assert _versions(layout) == []


def test_an_edited_fallback_copy_of_a_staged_binary_refuses_with_build_changed(layout: ProjectLayout) -> None:
    """Where the file system can't link, the build copies the object; an edit of that copy leaves the object as it was."""

    _build(layout, copy=True)
    binary = layout.staged_build("job-1") / "build/parts/LMP-0001.stl"
    assert binary.stat().st_nlink == 1
    with binary.open("r+b") as copy:
        copy.write(b"S")
    before = _tree(layout.staging)

    refused = _refused(seal.seal(layout))

    assert [f.code for f in refused.findings] == ["version.build_changed"]
    assert "parts/LMP-0001.stl" in refused.findings[0].message
    assert _tree(layout.staging) == before
    assert _versions(layout) == []


def _git_project(layout: ProjectLayout, choice: SealedBinaries | None = None) -> None:
    """The project as a repository on its main line `trunk`, with the managed files restored for `choice`."""
    storage = {"main_line": "trunk"} | ({} if choice is None else {"sealed_binaries": choice.value})
    (layout.design / "product.yaml").write_bytes(_product(storage))
    _git(layout.root, "init", "-q", "-b", "trunk")
    _git(layout.root, "commit", "-q", "--allow-empty", "-m", "first")
    restore_managed_files(layout, choice)


def _choose(layout: ProjectLayout, choice: SealedBinaries) -> None:
    """Record a new storage choice in the product record, leaving the managed files as they were."""
    (layout.design / "product.yaml").write_bytes(
        _product({"main_line": "trunk", "sealed_binaries": choice.value})
    )


def test_a_seal_after_the_choice_changes_from_ignored_to_lfs_judges_the_new_managed_files(
    layout: ProjectLayout,
) -> None:
    """spec.md, the storage choice: the next seal applies a changed choice. The old `.gitignore` hides the STL."""
    _git_project(layout, SealedBinaries.ignored)
    _choose(layout, SealedBinaries.lfs)
    _build(layout)

    outcome = _sealed(seal.seal(layout))

    assert outcome.managed_files_restored == (".benchhand/.gitignore", ".benchhand/.gitattributes")
    assert (layout.machine / ".gitignore").read_bytes() == render_gitignore(SealedBinaries.lfs)
    assert verify_bundle(layout, ".benchhand/sealed/versions/v1", SealedBinaries.lfs) == ()


def test_a_seal_after_the_choice_changes_from_lfs_to_git_judges_the_new_managed_files(
    layout: ProjectLayout,
) -> None:
    """The old `.gitattributes` puts the STL through `filter=lfs`, which plain git doesn't."""
    _git_project(layout, SealedBinaries.lfs)
    _choose(layout, SealedBinaries.git)
    _build(layout)

    outcome = _sealed(seal.seal(layout))

    assert outcome.managed_files_restored == (".benchhand/.gitattributes",)  # both choices track the binaries
    assert (layout.machine / ".gitattributes").read_bytes() == render_gitattributes(SealedBinaries.git)
    assert verify_bundle(layout, ".benchhand/sealed/versions/v1", SealedBinaries.git) == ()


def test_a_user_rule_in_info_attributes_still_refuses_after_the_choice_changes(layout: ProjectLayout) -> None:
    _git_project(layout, SealedBinaries.ignored)
    _choose(layout, SealedBinaries.lfs)
    (layout.root / ".git/info/attributes").write_text("*.stl text\n")
    _build(layout)
    before = _tree(layout.machine)

    refused = _refused(seal.seal(layout))

    assert [(f.code, f.message) for f in refused.findings] == [
        (
            "ignores.converted",
            "Git would convert files the version would track at checkout: "
            ".benchhand/sealed/versions/v1/build/parts/LMP-0001.stl (text=set). Nothing was written.",
        )
    ]
    assert _tree(layout.machine) == before


def test_a_user_rule_in_info_exclude_still_refuses_after_the_choice_changes(layout: ProjectLayout) -> None:
    _git_project(layout, SealedBinaries.lfs)
    _choose(layout, SealedBinaries.git)
    (layout.root / ".git/info/exclude").write_text(".benchhand/\n")
    _build(layout)
    before = _tree(layout.machine)

    refused = _refused(seal.seal(layout))

    assert [f.code for f in refused.findings] == ["ignores.shadowed"]
    assert _tree(layout.machine) == before


def test_a_relative_core_excludes_file_is_read_from_the_real_work_tree(layout: ProjectLayout) -> None:
    """`core.excludesFile` relative to the work tree names the real one, not the scratch tree's."""
    _git_project(layout)
    (layout.root / ".git/local-ignore").write_text("/.benchhand/\n")
    _git(layout.root, "config", "core.excludesFile", ".git/local-ignore")
    _build(layout)
    before = _tree(layout.machine)

    refused = _refused(seal.seal(layout))

    assert [f.code for f in refused.findings] == ["ignores.shadowed"]
    assert _tree(layout.machine) == before


def test_a_user_gitattributes_below_benchhand_still_refuses_the_seal(layout: ProjectLayout) -> None:
    """A rule file the seal doesn't manage, deeper than the managed one, outranks it and is judged as it stands."""
    _git_project(layout)
    (layout.sealed_root / "versions").mkdir(parents=True)
    (layout.sealed_root / "versions/.gitattributes").write_text("*.json eol=crlf\n")
    _build(layout)

    refused = _refused(seal.seal(layout))

    assert [f.code for f in refused.findings] == ["ignores.converted"]
    assert "manifest.json (eol=crlf)" in refused.findings[0].message


def test_a_checkout_conversion_from_info_attributes_refuses_the_seal_before_any_write(
    layout: ProjectLayout,
) -> None:
    _git_project(layout)
    (layout.root / ".git/info/attributes").write_text("*.yaml text eol=crlf\n")
    _build(layout)
    before = _tree(layout.root / ".benchhand")

    refused = _refused(seal.seal(layout))

    assert [f.code for f in refused.findings] == ["ignores.converted"]
    assert refused.findings[0].message == (
        "Git would convert files the version would track at checkout: "
        ".benchhand/sealed/versions/v1/record/parts/LMP-0001/part.yaml (text=set), "
        ".benchhand/sealed/versions/v1/record/parts/LMP-0001/part.yaml (eol=crlf), "
        ".benchhand/sealed/versions/v1/record/product.yaml (text=set), "
        ".benchhand/sealed/versions/v1/record/product.yaml (eol=crlf). Nothing was written."
    )
    assert _tree(layout.root / ".benchhand") == before
    assert _result_bytes(layout) == RESULT


def test_a_sealed_file_git_ignores_despite_the_managed_exceptions_refuses_the_seal(
    layout: ProjectLayout,
) -> None:
    _git_project(layout)
    (layout.root / ".git/info/exclude").write_text(".benchhand/\n")
    _build(layout)
    before = _tree(layout.root / ".benchhand")

    refused = _refused(seal.seal(layout))

    assert [f.code for f in refused.findings] == ["ignores.shadowed"]
    assert refused.findings[0].message.startswith(
        "Git ignores files the version would track, despite the managed exceptions: "
        ".benchhand/sealed/versions/v1/manifest.json, .benchhand/sealed/versions/v1/build.json, "
    )
    assert _tree(layout.root / ".benchhand") == before


_LAYOUT_RECORD = ["parts/LMP-0001/part.yaml", "product.yaml", "sources/datasheet.pdf"]  # the fixture's record


def _sealed_record(layout: ProjectLayout) -> list[str]:
    """The record files the manifest of v1 lists, by their path below `record/`."""
    manifest = json.loads((layout.sealed_version("v1") / "manifest.json").read_bytes())
    return sorted(key.removeprefix("record/") for key in manifest["files"] if key.startswith("record/"))


def test_a_record_gitignore_leaves_the_files_it_excludes_out_of_the_seal_at_any_depth(
    layout: ProjectLayout,
) -> None:
    """FR-071 and option A (bhn-nsrm): a file that the record's own `.gitignore`, at any depth in `design/`, excludes
    isn't part of the record. The seal leaves it out of the snapshot and its inputs, and seals the rest, rule files
    included."""
    _git_project(layout)
    (layout.design / ".gitignore").write_text("*.pdf\n")
    (layout.design / "parts/LMP-0001/.gitignore").write_text("*.stl\n")
    (layout.design / "parts/LMP-0001/old.stl").write_bytes(STL)
    _build(layout)

    outcome = _sealed(seal.seal(layout))

    kept = [".gitignore", "parts/LMP-0001/.gitignore", "parts/LMP-0001/part.yaml", "product.yaml"]
    assert _sealed_record(layout) == kept
    assert outcome.inputs == tuple(f"design/{path}" for path in kept)
    assert verify_bundle(layout, ".benchhand/sealed/versions/v1") == ()


def test_a_rule_outside_the_record_that_hides_benchhand_still_refuses_the_seal(
    layout: ProjectLayout,
) -> None:
    """FR-071 still applies to a rule from outside the record: a project-level `/.benchhand/` hides every sealed copy
    and refuses the seal, naming the snapshot files, while the file the record's own rule excludes isn't named."""
    _git_project(layout)
    (layout.root / ".gitignore").write_text("/.benchhand/\n")
    (layout.design / ".gitignore").write_text("/drawings/\n")
    (layout.design / "drawings").mkdir()
    (layout.design / "drawings/bracket.dwg").write_bytes(b"AC1032\n")
    _build(layout)
    before = _tree(layout.root / ".benchhand")

    refused = _refused(seal.seal(layout))

    v1 = ".benchhand/sealed/versions/v1"
    assert [(f.code, f.message) for f in refused.findings] == [
        (
            "ignores.shadowed",
            "Git ignores files the version would track, despite the managed exceptions: "
            f"{v1}/manifest.json, {v1}/build.json, {v1}/record/.gitignore, {v1}/record/parts/LMP-0001/part.yaml, "
            f"{v1}/record/product.yaml and 2 more. Nothing was written.",
        )
    ]
    assert _tree(layout.root / ".benchhand") == before


def test_an_edit_of_a_record_ignored_file_after_the_build_is_no_record_change_but_a_record_edit_is(
    layout: ProjectLayout,
) -> None:
    """The build's inputs may list a record-ignored file; the seal leaves it out of every comparison. An edit, a
    removal or an addition below an ignored folder seals; an edit of a record file still refuses."""
    _git_project(layout)
    (layout.design / ".gitignore").write_text("/drawings/\n")
    (layout.design / "drawings").mkdir()
    (layout.design / "drawings/bracket.dwg").write_bytes(b"AC1032\n")
    (layout.design / "drawings/plate.dwg").write_bytes(b"AC1032\n")
    _build(layout)
    (layout.design / "drawings/bracket.dwg").write_bytes(b"AC1032 edited\n")
    (layout.design / "drawings/plate.dwg").unlink()
    (layout.design / "drawings/frame.dwg").write_bytes(b"AC1032\n")

    assert _sealed(seal.seal(layout)).version == "v1"

    _build(layout, "job-2", minute=1)
    (layout.design / "drawings/bracket.dwg").write_bytes(b"AC1032 edited again\n")
    (layout.design / "parts/LMP-0001/part.yaml").write_bytes(b"pn: LMP-0001\nmake_buy: buy\n")

    refused = _refused(seal.seal(layout))

    assert [(f.code, f.subject) for f in refused.findings] == [("version.record_changed", "design/")]
    assert "changed: parts/LMP-0001/part.yaml" in refused.findings[0].message
    assert "drawings" not in refused.findings[0].message


def test_a_record_gitattributes_that_converts_snapshot_files_refuses_the_seal(layout: ProjectLayout) -> None:
    """The record's own `.gitattributes` is placed where the snapshot puts it too."""
    _git_project(layout)
    (layout.design / "parts/.gitattributes").write_text("*.yaml eol=crlf\n")
    _build(layout)

    refused = _refused(seal.seal(layout))

    assert [(f.code, f.message) for f in refused.findings] == [
        (
            "ignores.converted",
            "Git would convert files the version would track at checkout: "
            ".benchhand/sealed/versions/v1/record/parts/LMP-0001/part.yaml (eol=crlf). Nothing was written.",
        )
    ]
    assert _versions(layout) == []


def test_a_record_gitignore_folder_rule_leaves_every_file_below_it_out_of_the_seal(
    layout: ProjectLayout,
) -> None:
    """The Phase 2 gate's case: `design/.gitignore` names `/drawings/`, so nothing below `design/drawings/` is
    sealed, hashed or checked, and the seal goes on."""
    _git_project(layout)
    (layout.design / ".gitignore").write_text("/drawings/\n")
    (layout.design / "drawings/sub").mkdir(parents=True)
    (layout.design / "drawings/sub/bracket.dwg").write_bytes(b"AC1032\n")
    _build(layout)

    _sealed(seal.seal(layout))

    assert _sealed_record(layout) == [
        ".gitignore",
        "parts/LMP-0001/part.yaml",
        "product.yaml",
        "sources/datasheet.pdf",
    ]
    assert not (layout.sealed_version("v1") / "record/drawings").exists()
    assert verify_bundle(layout, ".benchhand/sealed/versions/v1") == ()


def test_a_record_gitignore_gives_the_same_sealed_snapshot_in_and_outside_git(
    layout: ProjectLayout, tmp_path: Path
) -> None:
    """FR-017: outside git, git judges the record's own `.gitignore` alone, so a record whose `/drawings/` rule
    excludes a folder seals the same files, byte for byte, as the same record in git."""
    (layout.design / "product.yaml").write_bytes(_product({"main_line": "trunk"}))
    (layout.design / ".gitignore").write_text("/drawings/\n")
    (layout.design / "drawings").mkdir()
    (layout.design / "drawings/bracket.dwg").write_bytes(b"AC1032\n")
    in_git = ProjectLayout((tmp_path / "in-git").resolve())
    shutil.copytree(layout.root, in_git.root)
    _git_project(in_git)
    sealed: list[dict[str, str]] = []
    for each in (layout, in_git):
        _build(each)
        _sealed(seal.seal(each))
        manifest = json.loads((each.sealed_version("v1") / "manifest.json").read_bytes())
        sealed.append({key: sha for key, sha in manifest["files"].items() if key.startswith("record/")})

    assert sealed[0] == sealed[1]
    assert "record/drawings/bracket.dwg" not in sealed[0]


def test_a_negated_record_rule_keeps_its_file_in_the_seal(layout: ProjectLayout) -> None:
    """`!keep.step` reopens the file a `*.step` line excluded: it stays part of the record and is sealed."""
    _git_project(layout)
    (layout.design / "sources/.gitignore").write_text("*.step\n!keep.step\n")
    (layout.design / "sources/keep.step").write_text("ISO-10303-21;\n")
    (layout.design / "sources/drop.step").write_text("ISO-10303-21;\n")
    _build(layout)

    _sealed(seal.seal(layout))

    record = _sealed_record(layout)
    assert "sources/keep.step" in record
    assert "sources/drop.step" not in record
    assert verify_bundle(layout, ".benchhand/sealed/versions/v1") == ()


@pytest.mark.parametrize(
    ("rules", "sealed"),
    [
        ("*.pdf\n!datasheet.pdf\n", [".gitignore", *_LAYOUT_RECORD]),  # reopened
        ("!datasheet.pdf\n*.pdf\n", [".gitignore", *_LAYOUT_RECORD[:2]]),  # the later rule wins
    ],
)
def test_a_record_gitignore_s_negation_reopens_a_file_only_after_the_rule_it_undoes(
    layout: ProjectLayout, rules: str, sealed: list[str]
) -> None:
    """Git reads the record's rules in their order, the last match winning: a `!` line reopens only what an earlier
    line excluded, and only a reopened file is sealed."""
    _git_project(layout)
    (layout.design / ".gitignore").write_text(rules)
    _build(layout)

    _sealed(seal.seal(layout))

    assert _sealed_record(layout) == sealed


def _case_insensitive(folder: Path) -> bool:
    """Whether the file system of `folder` finds a name whatever its case: a probe file, looked up in capitals."""
    probe = folder / "case-probe"
    probe.write_bytes(b"")
    try:
        return (folder / "CASE-PROBE").exists()
    finally:
        probe.unlink()


def _case_variant_gitignore(layout: ProjectLayout) -> None:
    """A record with a STEP source and, beside it, a `.GitIgnore` that ignores `*.step`."""
    _git_project(layout)
    (layout.design / "sources/bracket.step").write_text("ISO-10303-21;\n")
    (layout.design / "sources/.GitIgnore").write_text("*.step\n")
    _build(layout)


def test_a_case_variant_gitignore_on_a_case_insensitive_volume_leaves_its_files_out_of_the_seal(
    layout: ProjectLayout,
) -> None:
    """P1 (hbkqab r1): on a case-insensitive volume git finds `sources/.GitIgnore` as `sources/.gitignore`, so its
    rule is the record's own and the STEP it excludes isn't sealed; the rule file itself is."""
    if not _case_insensitive(layout.root):
        pytest.skip("the project's file system is case-sensitive")
    _case_variant_gitignore(layout)

    _sealed(seal.seal(layout))

    assert _sealed_record(layout) == [
        "parts/LMP-0001/part.yaml",
        "product.yaml",
        "sources/.GitIgnore",
        "sources/datasheet.pdf",
    ]
    assert verify_bundle(layout, ".benchhand/sealed/versions/v1") == ()


def test_a_case_variant_gitignore_on_a_case_sensitive_volume_is_no_rule_file_and_the_seal_goes_on(
    layout: ProjectLayout,
) -> None:
    """On a case-sensitive volume git never reads `sources/.GitIgnore` as rules: it is a record file like any
    other, so the seal neither refuses nor takes its `*.step` rule."""
    if _case_insensitive(layout.root):
        pytest.skip("the project's file system is case-insensitive")
    _case_variant_gitignore(layout)

    outcome = _sealed(seal.seal(layout))

    assert outcome.version == "v1"
    assert (layout.sealed_root / "versions/v1/record/sources/.GitIgnore").read_text() == "*.step\n"
    assert verify_bundle(layout, ".benchhand/sealed/versions/v1") == ()


def test_a_record_gitignore_that_ignores_no_snapshot_file_seals(layout: ProjectLayout) -> None:
    _git_project(layout)
    (layout.design / "sources/.gitignore").write_text("*.FCBak\n")
    _build(layout)

    outcome = _sealed(seal.seal(layout))

    assert outcome.version == "v1"
    assert verify_bundle(layout, ".benchhand/sealed/versions/v1") == ()


@pytest.mark.parametrize("in_git", [True, False])
def test_a_build_input_file_replaced_by_a_record_ignored_folder_is_a_record_change(
    layout: ProjectLayout, in_git: bool
) -> None:
    """P1 (delta3): `/fixture/` ignores only a folder, so the file `design/fixture` is a build input. Replaced by a
    folder before the seal, with a rule file of its own, the input is still judged as the file it was: its removal
    is a record change, not a record-ignored path."""
    if in_git:
        _git_project(layout)
    (layout.design / ".gitignore").write_text("/fixture/\n")
    (layout.design / "fixture").write_bytes(b"jig\n")
    _build(layout)
    (layout.design / "fixture").unlink()
    (layout.design / "fixture").mkdir()
    (layout.design / "fixture/.gitignore").write_text("*.bak\n")
    (layout.design / "fixture/jig.step").write_text("ISO-10303-21;\n")

    refused = _refused(seal.seal(layout))

    assert [(f.code, f.subject) for f in refused.findings] == [("version.record_changed", "design/")]
    assert "removed: fixture" in refused.findings[0].message
    assert "jig.step" not in refused.findings[0].message
    assert _versions(layout) == []


@pytest.mark.parametrize("in_git", [True, False])
def test_a_build_input_file_replaced_by_a_folder_spelled_in_another_case_is_a_case_collision(
    layout: ProjectLayout, in_git: bool
) -> None:
    """P1 (delta4): the input `design/fixture` replaced by a folder `design/Fixture` with a rule file of its own. A
    case-insensitive scratch repository would find that folder as `fixture` and drop the input under `/fixture/`,
    so the seal refuses before it judges any rule, whatever the file system."""
    if in_git:
        _git_project(layout)
    (layout.design / ".gitignore").write_text("/fixture/\n")
    (layout.design / "fixture").write_bytes(b"jig\n")
    _build(layout)
    (layout.design / "fixture").unlink()
    (layout.design / "Fixture").mkdir()
    (layout.design / "Fixture/.gitignore").write_text("*.bak\n")
    (layout.design / "Fixture/jig.step").write_text("ISO-10303-21;\n")

    refused = _refused(seal.seal(layout))

    assert [(f.code, f.message) for f in refused.findings] == [
        (
            "ignores.case_collision",
            "Two record paths differ only in case, so their ignore rules can't be judged apart: "
            "design/fixture. Nothing was written.",
        )
    ]
    assert _versions(layout) == []


def test_a_record_gitignore_that_excludes_a_record_document_refuses_the_seal(layout: ProjectLayout) -> None:
    """P1 (delta3): a record rule that excludes `requirements.yaml`, a document the record reader opens, would seal
    a snapshot without it, so the seal refuses before it writes anything."""
    _git_project(layout)
    (layout.design / "requirements.yaml").write_text("requirements: []\n")
    (layout.design / ".gitignore").write_text("requirements.yaml\n")
    _build(layout)
    before = _tree(layout.root / ".benchhand")

    refused = _refused(seal.seal(layout))

    assert [(f.code, f.message) for f in refused.findings] == [
        (
            "ignores.record_document_ignored",
            "The record's own ignore rules exclude record documents that the record reader opens: "
            "design/requirements.yaml. Nothing was written.",
        )
    ]
    assert _tree(layout.root / ".benchhand") == before


def test_a_record_gitignore_that_excludes_a_mixed_case_record_document_refuses_the_seal(
    layout: ProjectLayout,
) -> None:
    """P1 (delta4): on a case-insensitive volume the record reader opens `design/Requirements.yaml` as
    `requirements.yaml`, so a rule that excludes it refuses the seal as the canonical spelling does."""
    _git_project(layout)
    (layout.design / "Requirements.yaml").write_text("requirements: []\n")
    (layout.design / ".gitignore").write_text("Requirements.yaml\n")
    _build(layout)
    before = _tree(layout.root / ".benchhand")

    refused = _refused(seal.seal(layout))

    assert [(f.code, f.message) for f in refused.findings] == [
        (
            "ignores.record_document_ignored",
            "The record's own ignore rules exclude record documents that the record reader opens: "
            "design/Requirements.yaml. Nothing was written.",
        )
    ]
    assert _tree(layout.root / ".benchhand") == before


def _add_input(layout: ProjectLayout, key: str) -> None:
    """Rewrite job-1's `build.json` with one more input, `key`, as a hand-edited or foreign `build.json` holds."""
    path = layout.staged_build_manifest("job-1")
    document = json.loads(path.read_bytes())
    document["inputs"][key] = STL_SHA
    path.write_bytes(json.dumps(document, sort_keys=True, separators=(",", ":")).encode())


def test_a_build_json_whose_input_key_is_absolute_refuses_the_seal_and_writes_nothing_outside(
    layout: ProjectLayout, tmp_path: Path
) -> None:
    """P1 (delta3): an absolute input key is no record path. The seal refuses it with `storage.path_refused` before
    anything is judged, so the folder it names, another checkout's with a `.gitignore`, is never written."""
    other = tmp_path / "other-checkout"
    other.mkdir()
    (other / ".gitignore").write_text("*.log\n")
    os.utime(other / ".gitignore", ns=(0, 0))
    _build(layout)
    _add_input(layout, f"{other}/part.yaml")
    before = _tree(layout.root / ".benchhand")

    refused = _refused(seal.seal(layout))

    assert [(f.code, f.path) for f in refused.findings] == [
        ("storage.path_refused", ".benchhand/staging/job-1/build.json")
    ]
    assert f"{other}/part.yaml" in refused.findings[0].message
    assert (other / ".gitignore").stat().st_mtime_ns == 0
    assert _tree(layout.root / ".benchhand") == before


def test_a_record_gitattributes_that_a_record_rule_excludes_is_never_placed_and_the_seal_goes_on(
    layout: ProjectLayout,
) -> None:
    """P2 (delta3): `parts/LMP-0001/.gitattributes`, beside a kept part, is record-ignored, so the version won't hold
    it, and its conversion can't refuse the seal; the rule file the record keeps is placed as before."""
    _git_project(layout)
    (layout.design / ".gitignore").write_text("parts/LMP-0001/.gitattributes\n")
    (layout.design / "parts/LMP-0001/.gitattributes").write_text("*.yaml eol=crlf\n")
    _build(layout)

    _sealed(seal.seal(layout))

    assert _sealed_record(layout) == [".gitignore", *_LAYOUT_RECORD]


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads a file whatever its mode")
def test_an_unreadable_record_ignored_file_doesn_t_block_the_seal(layout: ProjectLayout) -> None:
    """P2 (delta3): step 7 leaves the record-ignored files out before it hashes, so one that can't be read is
    never opened."""
    _git_project(layout)
    (layout.design / ".gitignore").write_text("/drawings/\n")
    (layout.design / "drawings").mkdir()
    locked_file = layout.design / "drawings/bracket.dwg"
    locked_file.write_bytes(b"AC1032\n")
    _build(layout)
    locked_file.chmod(0)
    try:
        outcome = _sealed(seal.seal(layout))
    finally:
        locked_file.chmod(0o644)

    assert outcome.version == "v1"
    assert "drawings/bracket.dwg" not in _sealed_record(layout)


def test_a_git_project_with_the_managed_files_seals_and_its_version_verifies(layout: ProjectLayout) -> None:
    """The tracking check passes on the managed rules alone, with a top-level rule that ignores `*.json`."""
    _git_project(layout)
    (layout.root / ".gitignore").write_text("*.json\n*.stl\n")
    _build(layout)

    outcome = _sealed(seal.seal(layout))

    assert outcome.version == "v1"
    assert verify_bundle(layout, ".benchhand/sealed/versions/v1") == ()


def test_a_failure_after_the_commit_point_answers_seal_incomplete_and_the_version_stands(
    layout: ProjectLayout, monkeypatch: pytest.MonkeyPatch
) -> None:
    _build(layout)

    def no_claim(_layout: ProjectLayout, _label: str, _manifest: bytes) -> Path:
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(seal, "write_label_claim", no_claim)

    refused = _refused(seal.seal(layout))

    assert [(f.code, f.subject) for f in refused.findings] == [("version.seal_incomplete", "v1")]
    assert refused.findings[0].message == (
        "The version v1 is published and stands, but these steps are left: claim, carried_checks, managed_files."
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


# Carry-forward (bhn-9fx2; FR-056, FR-057, FR-059, FR-062; research R7; SC-011).

PRODUCT_SHA = hashlib.sha256(_product()).hexdigest()
PART_SHA = hashlib.sha256(PART).hexdigest()


def _check(  # noqa: PLR0913 - one staged result, each argument its own field
    layout: ProjectLayout,
    digest: str,
    subject: str,
    *,
    job_id: str = "job-1",
    kind: BundleKind = BundleKind.checks,
    inputs: dict[str, str] | None = None,
    binaries: dict[str, str] | None = None,
) -> str:
    """A check result written by benchhand's staged-result writer; the sha256 of its staged manifest."""
    written = write_staged_result(
        layout,
        FilesystemObjectStore(layout),
        job_id=job_id,
        build_digest=digest,
        kind=kind,
        subject=subject,
        files={"result.json": RESULT},
        inputs={"design/product.yaml": PRODUCT_SHA} if inputs is None else inputs,
        binaries=binaries,
    )
    assert written.carried
    return written.manifest_sha256


def _staged_rows(layout: ProjectLayout) -> list[tuple[str, str]]:
    connection = sqlite3.connect(layout.state_database)
    try:
        return connection.execute(
            "SELECT kind, subject FROM staged_results ORDER BY kind, subject"
        ).fetchall()
    finally:
        connection.close()


def _listed(outcome: SealOutcome) -> list[tuple[str, str, str]]:
    return [(entry.kind.value, entry.subject, entry.reason.value) for entry in outcome.not_carried]


def test_the_carry_forward_listing_reports_the_build_json_of_every_build_but_the_one_sealed(
    layout: ProjectLayout,
) -> None:
    """FR-051: step 6 lists the other builds' results, so it reports their `build.json`. The sealed build's own one
    is the one step 2 chose, so a reread of it here, which can't change the winning entry, isn't reported."""
    _build(layout, "job-0", minute=0, result=False)
    _build(layout, "job-1", minute=1, result=False)
    chosen = staging.latest_staged_build(layout)
    assert chosen is not None
    older = (layout.staged_build("job-0") / "build.json").read_bytes()
    marker = layout.staged_build("job-1") / "build.json"
    marker.write_bytes(marker.read_bytes() + b"\n")  # an edit seen only by a reread after step 2

    with ProjectLock.hold(layout.root) as lock:
        judgement = carry.judge_results(layout, chosen, "v1", {}, lock)

    assert {path: sha256 for path, sha256 in judgement.reads.items() if path.endswith("/build.json")} == {
        ".benchhand/staging/job-0/build.json": hashlib.sha256(older).hexdigest()
    }


def test_a_build_json_linked_inside_the_project_is_listed_by_the_path_it_was_read_at(
    layout: ProjectLayout,
) -> None:
    """FR-051: a `build.json` that is a link to a file inside the project is read at the path it resolves to, and
    reported by that path, which the chain's containment accepts; one that resolves outside it isn't listed."""
    _build(layout, "job-1")
    marker = layout.staged_build("job-1") / "build.json"
    kept = layout.root / "kept.json"
    marker.rename(kept)
    marker.symlink_to(kept)

    listed = staging.completed_builds(layout)

    assert staging.build_json_reads(layout, listed) == {
        "kept.json": hashlib.sha256(kept.read_bytes()).hexdigest()
    }


def test_a_build_json_linked_outside_the_project_is_refused_by_name_never_listed_silently(
    layout: ProjectLayout,
) -> None:
    """FR-063: a `build.json` that resolves outside the project isn't read, and a listing names it
    (`storage.path_refused`) where it once skipped it; the seal that meets it is refused the same way."""
    _build(layout, "job-1")
    marker = layout.staged_build("job-1") / "build.json"
    outside = layout.root.parent / "outside.json"
    marker.rename(outside)
    marker.symlink_to(outside)

    with pytest.raises(StagingError) as raised:
        staging.completed_builds(layout)
    refused = seal.seal(layout)

    assert (raised.value.code, raised.value.path) == (
        "storage.path_refused",
        ".benchhand/staging/job-1/build.json",
    )
    assert isinstance(refused, SealRefused)
    assert [(f.code, f.path) for f in refused.findings] == [
        ("storage.path_refused", ".benchhand/staging/job-1/build.json")
    ]
    assert not staging.is_complete(layout, "job-1")


def _link_outside(layout: ProjectLayout, job_id: str) -> str:
    """Move the `build.json` of `job_id` outside the project and link it back; the project-relative path of the link."""
    link = layout.staged_build(job_id) / "build.json"
    outside = layout.root.parent / f"{job_id}-outside.json"
    link.rename(outside)
    link.symlink_to(outside)
    return link.relative_to(layout.root).as_posix()


def _build_json_sha(layout: ProjectLayout, job_id: str) -> str:
    return hashlib.sha256((layout.staged_build(job_id) / "build.json").read_bytes()).hexdigest()


def _after(real: Callable[..., Any], then: Callable[[], None], *, before: bool = False) -> Callable[..., Any]:
    """`real`, with `then` run after it returns, or before it with `before`: a change that lands between two steps."""

    def wrapped(*args: Any, **kwargs: Any) -> Any:
        if before:
            then()
        found = real(*args, **kwargs)
        if not before:
            then()
        return found

    return wrapped


def test_a_refused_listing_keeps_the_digests_of_the_builds_it_read_before_it_refused(
    layout: ProjectLayout,
) -> None:
    """FR-051, FR-063: the listing that meets a `build.json` outside the project has read the earlier ones, and the
    estimate, which the tool makes before the seal, and the seal's own recovery and listing report them."""
    _build(layout, "job-0", minute=0, result=False)
    _build(layout, "job-1", minute=1, result=False)
    first = {".benchhand/staging/job-0/build.json": _build_json_sha(layout, "job-0")}
    path = _link_outside(layout, "job-1")
    estimated: dict[str, str] = {}
    sealed: dict[str, str] = {}

    with pytest.raises(StagingError) as raised:
        seal.estimate(layout, estimated.update)
    refused = _refused(seal.seal(layout, reads=sealed.update))

    assert (raised.value.code, raised.value.path) == ("storage.path_refused", path)
    assert estimated == first
    assert [(f.code, f.path) for f in refused.findings] == [("storage.path_refused", path)]
    assert {key: value for key, value in sealed.items() if key.endswith("/build.json")} == first


def test_a_refusal_of_step_6_s_listing_keeps_the_digests_of_the_builds_it_read_before(
    layout: ProjectLayout,
) -> None:
    """FR-051, FR-063: a `build.json` that leaves the project after step 2's listing is refused by step 6's, and the
    other build it read before that is still reported, as is the staged result of the sealed build it hashed before
    the listing, while it still stands in `results.taken`. The seal rolls back."""
    _build(layout, "job-0", minute=0, result=False)
    _build(layout, "job-1", minute=1, result=False)
    digest = _build(
        layout, "job-2", minute=2, result=False
    )  # the build the seal judges; step 6 lists job-0, job-1
    check = _check(layout, digest, "LMP-0001", job_id="job-2")
    taken = ".benchhand/staging/job-2/results.taken/checks/LMP-0001"
    paths: list[str] = []
    reads: dict[str, str] = {}
    standing: list[str] = []
    edited = layout.staged_build("job-0") / "build.json"

    def report(found: Mapping[str, str]) -> None:
        reads.update(found)
        standing.extend(path for path in found if (layout.root / path).is_file())

    def change() -> None:
        """After step 2 listed them: job-0 gains a byte step 6 reads, and job-1 leaves the project."""
        edited.write_bytes(edited.read_bytes() + b"\n")
        paths.append(_link_outside(layout, "job-1"))

    with mock.patch.object(seal, "_eligible_build", _after(seal._eligible_build, change)):
        refused = _refused(seal.seal(layout, reads=report))

    assert [(f.code, f.path) for f in refused.findings] == [("storage.path_refused", paths[0])]
    assert reads[".benchhand/staging/job-0/build.json"] == hashlib.sha256(edited.read_bytes()).hexdigest()
    assert reads[f"{taken}/manifest.json"] == check
    assert reads[f"{taken}/result.json"] == hashlib.sha256(RESULT).hexdigest()
    assert {f"{taken}/manifest.json", f"{taken}/result.json"} <= set(standing)
    assert not layout.sealed_version("v1").exists()
    assert layout.staged_build("job-2").is_dir()


def test_a_path_first_refused_in_the_cleanup_keeps_the_seal_published_with_a_cleanup_warning(
    layout: ProjectLayout,
) -> None:
    """FR-060, FR-063: a `build.json` that leaves the project after the seal's earlier listings and is met by step 13's
    keeps the version published; the seal succeeds with `storage.cleanup_failed`, naming the path."""
    _build(layout, "job-0", minute=0, result=False)
    _build(layout, "job-1", minute=2, result=False)  # sealed; job-2 sorts after it and is the one that leaves
    _build(layout, "job-2", minute=1, result=False)
    paths: list[str] = []
    cleaning = _after(seal.clean_staging, lambda: paths.append(_link_outside(layout, "job-2")), before=True)

    with mock.patch.object(seal, "clean_staging", cleaning):
        outcome = _sealed(seal.seal(layout))

    failed = [finding for finding in outcome.findings if finding.code == "storage.cleanup_failed"]
    assert [(f.severity.value, f.path) for f in failed] == [("warning", paths[0])]
    assert paths[0] in failed[0].message
    assert outcome.version == "v1"
    assert (layout.sealed_version("v1") / "manifest.json").is_file()
    assert outcome.staging_removed == ()


def test_the_cleanup_reports_the_builds_it_read_before_it_refused_a_path(layout: ProjectLayout) -> None:
    """FR-051: the listing of step 13 has read job-0 and job-1 when it refuses job-2, and reports both."""
    for index, job_id in enumerate(("job-0", "job-1", "job-2")):
        _build(layout, job_id, minute=index, result=False)
    read = {
        f".benchhand/staging/{job}/build.json": _build_json_sha(layout, job) for job in ("job-0", "job-1")
    }
    path = _link_outside(layout, "job-2")
    claim = layout.root / "claim"
    claim.write_bytes(b"claim")
    reported: dict[str, str] = {}

    done = cleanup.clean_staging(layout, "job-1", claim, [], reads=reported.update)

    assert reported == read
    assert [(f.code, f.path) for f in done.findings] == [("storage.cleanup_failed", path)]
    assert done.removed == ()


def test_step_6_never_reads_the_build_json_of_the_build_it_judges(layout: ProjectLayout) -> None:
    """FR-051: the sealed build's `build.json` was read by step 2, so step 6's listing of the other builds skips its
    folder before it opens the file; only the other build's `build.json` is opened."""
    _build(layout, "job-0", minute=0, result=False)
    _build(layout, "job-1", minute=1, result=False)
    chosen = staging.latest_staged_build(layout)
    assert chosen is not None
    opened: list[str] = []
    real = os.open

    def recording(path: Any, *args: Any, **kwargs: Any) -> int:
        if os.fsdecode(path).endswith("/build.json"):
            opened.append(Path(os.fsdecode(path)).parent.name)
        return real(path, *args, **kwargs)

    with ProjectLock.hold(layout.root) as lock, mock.patch.object(os, "open", recording):
        carry.judge_results(layout, chosen, "v1", {}, lock)

    assert opened == ["job-0"]


def test_carry_seals_the_checks_of_the_latest_build_byte_for_byte_and_none_of_another(
    layout: ProjectLayout,
) -> None:
    older = _build(layout, "job-0", minute=0, result=False)
    digest = _build(layout, "job-1", minute=1, result=False)
    check = _check(layout, digest, "LMP-0001")
    analysis = _check(
        layout, digest, "assembly", kind=BundleKind.analysis, binaries={"mesh/arm.stl": STL_SHA}
    )
    other = _check(layout, older, "LMP-0002", job_id="job-0")

    outcome = _sealed(seal.seal(layout))

    assert [(e.kind.value, e.subject, e.staged_manifest_sha256, e.sealed_path) for e in outcome.carried] == [
        ("analysis", "assembly", analysis, ".benchhand/sealed/analysis/v1/assembly"),
        ("checks", "LMP-0001", check, ".benchhand/sealed/checks/v1/LMP-0001"),
    ]
    assert [
        (e.kind.value, e.subject, e.staged_manifest_sha256, e.reason.value) for e in outcome.not_carried
    ] == [("checks", "LMP-0002", other, "other_build")]
    assert (layout.sealed(BundleKind.checks) / "v1/LMP-0001/result.json").read_bytes() == RESULT
    assert (layout.sealed(BundleKind.analysis) / "v1/assembly/result.json").read_bytes() == RESULT
    assert (layout.sealed(BundleKind.analysis) / "v1/assembly/mesh/arm.stl").read_bytes() == STL
    assert sorted(path.name for path in layout.sealed(BundleKind.checks).iterdir()) == ["v1"]
    assert sorted(path.name for path in (layout.sealed(BundleKind.checks) / "v1").iterdir()) == ["LMP-0001"]
    assert verify_bundle(layout, ".benchhand/sealed/checks/v1/LMP-0001") == ()
    assert verify_bundle(layout, ".benchhand/sealed/analysis/v1/assembly") == ()


def test_carry_writes_the_sealed_manifest_of_a_result_with_its_path_kind_version_and_version_digest(
    layout: ProjectLayout,
) -> None:
    digest = _build(layout, result=False)
    _check(
        layout,
        digest,
        "LMP-0001",
        inputs={"design/product.yaml": PRODUCT_SHA, "design/parts/LMP-0001/part.yaml": PART_SHA},
    )

    outcome = _sealed(seal.seal(layout))

    version_bytes = (layout.sealed_version("v1") / "manifest.json").read_bytes()
    assert outcome.manifest_sha256 == hashlib.sha256(version_bytes).hexdigest()
    sealed = json.loads((layout.sealed(BundleKind.checks) / "v1/LMP-0001/manifest.json").read_bytes())
    assert sealed == {
        "files": {"result.json": hashlib.sha256(RESULT).hexdigest()},
        "kind": "checks",
        "build_digest": digest,
        "inputs": {"design/product.yaml": PRODUCT_SHA, "design/parts/LMP-0001/part.yaml": PART_SHA},
        "path": ".benchhand/sealed/checks/v1/LMP-0001",
        "version": "v1",
        "version_manifest_sha256": hashlib.sha256(version_bytes).hexdigest(),
    }


def test_carry_lists_an_edited_input_as_changed_input_with_each_changed_path(layout: ProjectLayout) -> None:
    digest = _build(layout, result=False)
    stale = hashlib.sha256(b"pn: LMP-0001\nmake_buy: buy\n").hexdigest()
    staged = _check(
        layout,
        digest,
        "LMP-0001",
        inputs={
            "design/product.yaml": PRODUCT_SHA,
            "design/parts/LMP-0001/part.yaml": stale,
            "design/removed.yaml": stale,
        },
    )

    outcome = _sealed(seal.seal(layout))

    assert outcome.carried == ()
    assert [(e.staged_manifest_sha256, e.reason.value, e.changed_inputs) for e in outcome.not_carried] == [
        (staged, "changed_input", ["design/parts/LMP-0001/part.yaml", "design/removed.yaml"])
    ]
    assert not (layout.sealed(BundleKind.checks) / "v1").exists()


def test_carry_lists_a_tampered_result_as_manifest_unverified(layout: ProjectLayout) -> None:
    digest = _build(layout, result=False)
    staged = _check(layout, digest, "LMP-0001")
    (layout.staged_results("job-1") / "checks/LMP-0001/result.json").write_bytes(b'{"status": "pass!"}')

    outcome = _sealed(seal.seal(layout))

    assert outcome.carried == ()
    assert [(e.staged_manifest_sha256, e.reason.value, e.changed_inputs) for e in outcome.not_carried] == [
        (staged, "manifest_unverified", None)
    ]
    assert not (layout.sealed(BundleKind.checks) / "v1").exists()


def test_carry_lists_a_result_with_an_edited_manifest_as_manifest_unverified(layout: ProjectLayout) -> None:
    digest = _build(layout, result=False)
    _check(layout, digest, "LMP-0001")
    manifest = layout.staged_results("job-1") / "checks/LMP-0001/manifest.json"
    document = json.loads(manifest.read_bytes())
    document["files"]["result.json"] = "0" * 64
    manifest.write_bytes(json.dumps(document).encode())
    edited = hashlib.sha256(manifest.read_bytes()).hexdigest()

    outcome = _sealed(seal.seal(layout))

    assert outcome.carried == ()
    assert [(e.staged_manifest_sha256, e.reason.value) for e in outcome.not_carried] == [
        (edited, "manifest_unverified")
    ]
    assert not (layout.sealed(BundleKind.checks) / "v1").exists()


def test_carry_lists_a_result_dropped_into_results_by_hand_as_writer_unverified(
    layout: ProjectLayout,
) -> None:
    digest = _build(layout, result=False)
    assembled = bundles.assemble_unsealed_bundle(
        layout,
        FilesystemObjectStore(layout),
        kind=BundleKind.checks,
        files={"result.json": RESULT},
        fields={"build_digest": digest, "inputs": {"design/product.yaml": PRODUCT_SHA}},
    )
    folder = layout.staged_results("job-1") / "checks/LMP-0001"
    folder.parent.mkdir()
    assembled.rename(folder)
    staged = hashlib.sha256((folder / "manifest.json").read_bytes()).hexdigest()

    outcome = _sealed(seal.seal(layout))

    assert outcome.carried == ()
    assert [(e.staged_manifest_sha256, e.reason.value) for e in outcome.not_carried] == [
        (staged, "writer_unverified")
    ]
    assert not (layout.sealed(BundleKind.checks) / "v1").exists()


def test_carry_lists_a_result_whose_row_was_lost_with_the_database_as_writer_unverified(
    layout: ProjectLayout,
) -> None:
    digest = _build(layout, result=False)
    staged = _check(layout, digest, "LMP-0001")
    for name in ("state.sqlite", "state.sqlite-wal", "state.sqlite-shm"):
        (layout.machine / name).unlink(missing_ok=True)

    outcome = _sealed(seal.seal(layout))

    assert outcome.carried == ()
    assert [(e.staged_manifest_sha256, e.reason.value) for e in outcome.not_carried] == [
        (staged, "writer_unverified")
    ]
    assert not (layout.sealed(BundleKind.checks) / "v1").exists()


def test_carry_credits_nothing_for_a_row_whose_result_never_landed(layout: ProjectLayout) -> None:
    digest = _build(layout, result=False)
    _check(layout, digest, "GHOST")
    shutil.rmtree(layout.staged_results("job-1") / "checks/GHOST")
    assert _staged_rows(layout) == [("checks", "GHOST")]

    outcome = _sealed(seal.seal(layout))

    assert (outcome.carried, outcome.not_carried) == ((), ())
    assert not (layout.sealed(BundleKind.checks) / "v1").exists()


def test_carry_publishes_exactly_the_set_the_seal_returns(layout: ProjectLayout) -> None:
    older = _build(layout, "job-0", minute=0, result=False)
    digest = _build(layout, "job-1", minute=1, result=False)
    _check(layout, digest, "LMP-0001")
    _check(layout, digest, "LMP-0003", inputs={"design/product.yaml": "0" * 64})
    _check(layout, digest, "LMP-0002", kind=BundleKind.analysis)
    _check(layout, older, "LMP-0004", job_id="job-0")

    outcome = _sealed(seal.seal(layout))

    published = sorted(
        folder.relative_to(layout.root).as_posix()
        for kind in BundleKind
        if kind is not BundleKind.versions
        for folder in (layout.sealed(kind) / "v1").glob("*")
    )
    assert (
        published
        == [entry.sealed_path for entry in outcome.carried]
        == [
            ".benchhand/sealed/analysis/v1/LMP-0002",
            ".benchhand/sealed/checks/v1/LMP-0001",
        ]
    )
    assert _listed(outcome) == [
        ("checks", "LMP-0003", "changed_input"),
        ("checks", "LMP-0004", "other_build"),
    ]


def test_carry_lists_a_kind_and_subject_once_with_the_sealed_build_first(layout: ProjectLayout) -> None:
    older = _build(layout, "job-0", minute=0, result=False)
    digest = _build(layout, "job-1", minute=1, result=False)
    _check(layout, older, "LMP-0001", job_id="job-0")
    _check(layout, digest, "LMP-0001")

    outcome = _sealed(seal.seal(layout))

    assert [entry.sealed_path for entry in outcome.carried] == [".benchhand/sealed/checks/v1/LMP-0001"]
    assert outcome.not_carried == ()


def test_the_version_manifest_lists_each_carried_check_by_kind_and_subject_and_no_other(
    layout: ProjectLayout,
) -> None:
    older = _build(layout, "job-0", minute=0, result=False)
    digest = _build(layout, "job-1", minute=1, result=False)
    _check(layout, digest, "LMP-0001")
    _check(layout, digest, "assembly", kind=BundleKind.analysis)
    _check(layout, older, "LMP-0002", job_id="job-0")

    outcome = _sealed(seal.seal(layout))

    manifest = json.loads((layout.sealed_version("v1") / "manifest.json").read_bytes())
    assert manifest["carried"] == [
        {"kind": "analysis", "subject": "assembly"},
        {"kind": "checks", "subject": "LMP-0001"},
    ]
    assert [(e.kind.value, e.subject) for e in outcome.carried] == [
        ("analysis", "assembly"),
        ("checks", "LMP-0001"),
    ]


def test_version_verify_reports_a_check_folder_removed_from_a_completed_version(
    layout: ProjectLayout,
) -> None:
    digest = _build(layout, result=False)
    _check(layout, digest, "LMP-0001")
    _sealed(seal.seal(layout))
    assert verify_versions(layout) == ()

    shutil.rmtree(layout.sealed(BundleKind.checks) / "v1/LMP-0001")

    assert [(f.code, f.severity.value, f.path) for f in verify_versions(layout)] == [
        ("version.file_missing", "error", ".benchhand/sealed/checks/v1/LMP-0001/manifest.json")
    ]


def test_carry_reruns_no_check_and_adds_no_staged_result(
    layout: ProjectLayout, monkeypatch: pytest.MonkeyPatch
) -> None:
    digest = _build(layout, result=False)
    _check(layout, digest, "LMP-0001")
    before = _tree(layout.staged_build("job-1") / "results")
    rows = _staged_rows(layout)

    def no_check(*_arguments: object, **_keywords: object) -> None:
        raise AssertionError("the seal ran a check")

    monkeypatch.setattr(staged_results, "write_staged_result", no_check)
    monkeypatch.setattr(seal.carry, "write_staged_result", no_check, raising=False)

    outcome = _sealed(seal.seal(layout))

    assert [entry.subject for entry in outcome.carried] == ["LMP-0001"]
    sealed_result = layout.root / outcome.carried[0].sealed_path / "result.json"
    assert sealed_result.read_bytes() == before["checks/LMP-0001/result.json"]
    assert _staged_rows(layout) == rows


def test_carry_that_fails_after_the_claim_answers_seal_incomplete_naming_the_carried_checks(
    layout: ProjectLayout, monkeypatch: pytest.MonkeyPatch
) -> None:
    digest = _build(layout, result=False)
    _check(layout, digest, "LMP-0001")

    def no_publish(*_arguments: object) -> None:
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(seal.carry, "publish_carried", no_publish)

    refused = _refused(seal.seal(layout))

    assert [(f.code, f.subject, f.message) for f in refused.findings] == [
        (
            "version.seal_incomplete",
            "v1",
            "The version v1 is published and stands, but these steps are left: carried_checks, managed_files.",
        )
    ]
    assert _versions(layout) == [
        "v1",
        f"v1.{hashlib.sha256((layout.sealed_version('v1') / 'manifest.json').read_bytes()).hexdigest()[:12]}.claim.json",
    ]


def test_carry_refuses_a_result_git_would_ignore_before_anything_is_published(layout: ProjectLayout) -> None:
    _git_project(layout)
    (layout.sealed_root).mkdir(parents=True, exist_ok=True)
    (layout.sealed_root / ".gitignore").write_text("/checks/\n")
    digest = _build(layout, result=False)
    product = hashlib.sha256((layout.design / "product.yaml").read_bytes()).hexdigest()
    _check(layout, digest, "LMP-0001", inputs={"design/product.yaml": product})
    before = (_tree(layout.sealed_root), _tree(layout.staging))

    refused = _refused(seal.seal(layout))

    assert [f.code for f in refused.findings] == ["ignores.shadowed"]
    assert refused.findings[0].message.startswith(
        "Git ignores files the version would track, despite the managed exceptions: "
        ".benchhand/sealed/checks/v1/LMP-0001/manifest.json, .benchhand/sealed/checks/v1/LMP-0001/result.json"
    )
    assert (_tree(layout.sealed_root), _tree(layout.staging)) == before
    assert _versions(layout) == []


def test_carry_refuses_a_result_whose_sealed_manifest_would_pass_the_reader_cap_before_the_commit_point(
    layout: ProjectLayout,
) -> None:
    digest = _build(layout, result=False)
    sizes = []
    for subject, note in (("LMP-0001", ""), ("LMP-0002", "x" * 1000)):
        written = write_staged_result(
            layout,
            FilesystemObjectStore(layout),
            job_id="job-1",
            build_digest=digest,
            kind=BundleKind.checks,
            subject=subject,
            files={"result.json": RESULT},
            inputs={"design/product.yaml": PRODUCT_SHA},
            fields={"note": note},
        )
        sizes.append(len((written.folder / "manifest.json").read_bytes()))
    shutil.rmtree(layout.staged_results("job-1") / "checks")
    padding = bundles.MANIFEST_CAP - 20 - (sizes[0] - len('"note":""'))  # room left in the staged manifest
    write_staged_result(
        layout,
        FilesystemObjectStore(layout),
        job_id="job-1",
        build_digest=digest,
        kind=BundleKind.checks,
        subject="LMP-0001",
        files={"result.json": RESULT},
        inputs={"design/product.yaml": PRODUCT_SHA},
        fields={"note": "x" * (padding)},
    )
    staged = len((layout.staged_results("job-1") / "checks/LMP-0001/manifest.json").read_bytes())
    assert bundles.MANIFEST_CAP - 128 < staged <= bundles.MANIFEST_CAP
    before = _tree(layout.staging)

    refused = _refused(seal.seal(layout))

    assert [f.code for f in refused.findings] == ["storage.budget_exceeded"]
    assert _tree(layout.staging) == before
    assert _versions(layout) == []


def _outcome_codes(outcome: SealOutcome) -> list[str]:
    return [finding.code for finding in outcome.findings]


def _seal_with_a_build_completing_after_the_claim(layout: ProjectLayout) -> SealOutcome:
    """Seal under one project lock, with a build `job-3` that completes right after the claim is written: the one
    way a build sorts after the sealed one, since the seal chooses the latest build and the lock keeps others out."""
    claim = seal.write_label_claim
    with ProjectLock.hold(layout.root) as lock:

        def claim_then_build(*arguments: Any) -> Path:
            path = claim(*arguments)
            _build(layout, "job-3", minute=9, lock=lock)
            return path

        with mock.patch.object(seal, "write_label_claim", claim_then_build):
            return _sealed(seal.seal(layout, lock=lock))


def test_cleanup_removes_the_sealed_and_earlier_builds_and_keeps_a_later_build(
    layout: ProjectLayout,
) -> None:
    """SC-012, FR-058, FR-064."""
    _build(layout, "job-0", minute=0)
    _build(layout, "job-1", minute=1)

    outcome = _seal_with_a_build_completing_after_the_claim(layout)

    assert outcome.staging_removed == ("job-0", "job-1")
    assert sorted(path.name for path in layout.staging.iterdir()) == ["job-3"]
    assert "storage.cleanup_failed" not in _outcome_codes(outcome)


def test_cleanup_keeps_a_running_job_folder(layout: ProjectLayout) -> None:
    """FR-058: a folder without `build.json` is a running job's, and the cleanup keeps it."""
    BuildWriter.start(layout, "job-0")
    _build(layout, "job-1", minute=1)

    outcome = _sealed(seal.seal(layout))

    assert outcome.staging_removed == ("job-1",)
    assert sorted(path.name for path in layout.staging.iterdir()) == ["job-0"]


def _lock_is_free(layout: ProjectLayout) -> bool:
    """Whether a new open of the lock file can take the project lock at once; an `flock` on a second open file is
    refused while the seal holds the first, in this process too."""
    fd = os.open(layout.root / LOCK_PATH, os.O_RDWR)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    else:
        fcntl.flock(fd, fcntl.LOCK_UN)
        return True
    finally:
        os.close(fd)


def test_cleanup_and_collection_run_under_the_seal_lock_which_is_released_after_them(
    layout: ProjectLayout,
) -> None:
    """FR-060, FR-068, FR-069: the seal holds the project lock through its staging cleanup and its collection."""
    _build(layout, "job-1")
    free: list[tuple[str, bool]] = []
    real_remove, real_collect = cleanup.remove_staged_build, cleanup.collect

    def remove(*arguments: Any, **options: Any) -> None:
        free.append(("remove", _lock_is_free(layout)))
        real_remove(*arguments, **options)

    def collect(*arguments: Any) -> Any:
        free.append(("collect", _lock_is_free(layout)))
        return real_collect(*arguments)

    with (
        mock.patch.object(cleanup, "remove_staged_build", remove),
        mock.patch.object(cleanup, "collect", collect),
    ):
        _sealed(seal.seal(layout))

    assert free == [("remove", False), ("collect", False)]
    assert _lock_is_free(layout)


def test_cleanup_reports_a_state_database_the_seal_found_unavailable_once(layout: ProjectLayout) -> None:
    """FR-068: the carry judgement and then the collection open the state database; an unavailable database is
    reported once, as the judgement found it."""
    digest = _build(layout, "job-1", result=False)
    _check(layout, digest, "LMP-0001")
    for name in STATE_FILES:
        (layout.machine / name).unlink(missing_ok=True)
    layout.state_database.mkdir()

    outcome = _sealed(seal.seal(layout))

    assert [(f.code, f.severity.value, f.path) for f in outcome.findings if f.code.startswith("state.")] == [
        ("state.unavailable", "info", ".benchhand/state.sqlite")
    ]


def test_cleanup_reports_the_output_bytes_that_the_build_left_in_staging_records(
    layout: ProjectLayout,
) -> None:
    """FR-064: the seal reports the bytes staging still holds from the sizes that each build left there records in
    its `build.json`: the later build's 23-byte STL and 14-byte report."""
    _build(layout, "job-1", minute=1)

    outcome = _seal_with_a_build_completing_after_the_claim(layout)

    assert outcome.staging_retained_bytes == 37
    assert [path.name for path in layout.staging.iterdir()] == ["job-3"]


def test_cleanup_reports_no_bytes_retained_once_staging_is_empty(layout: ProjectLayout) -> None:
    """FR-064: with every build removed, staging holds nothing, which the seal knows."""
    _build(layout, "job-1")

    outcome = _sealed(seal.seal(layout))

    assert (outcome.staging_removed, outcome.staging_retained_bytes) == (("job-1",), 0)


def test_cleanup_leaves_out_the_bytes_retained_while_a_folder_left_in_staging_records_no_size(
    layout: ProjectLayout,
) -> None:
    """FR-064: a folder without `build.json` records no size, and the seal never walks it to count, so the bytes
    staging holds are not known and the field is left out, never a partial sum."""
    BuildWriter.start(layout, "job-0").write_output("metrics/report.json", REPORT)
    _build(layout, "job-1", minute=1)

    outcome = _seal_with_a_build_completing_after_the_claim(layout)

    assert outcome.staging_retained_bytes is None
    assert sorted(path.name for path in layout.staging.iterdir()) == ["job-0", "job-3"]


def test_cleanup_keeps_an_interrupted_earlier_seal_build_with_its_intent_and_taken_results(
    layout: ProjectLayout,
) -> None:
    """FR-060: a seal interrupted after its claim and before its carried check is published leaves its build for
    recovery; a cleanup that finds it keeps it, and names it. Step 1 is left out here, so that step 13 meets it."""
    first = _build(layout, "job-1", minute=1, result=False)
    _check(layout, first, "LMP-0001")
    with mock.patch.object(seal.carry, "publish_carried", side_effect=OSError(errno.EIO, "I/O error")):
        interrupted = _refused(seal.seal(layout))
    assert [f.code for f in interrupted.findings] == ["version.seal_incomplete"]
    intent = layout.seal_intent("job-1").read_bytes()
    second = _build(layout, "job-2", minute=2, result=False)
    _check(layout, second, "LMP-0001", job_id="job-2")

    with mock.patch.object(seal, "recover", return_value=recovery.Recovery(())):
        outcome = _sealed(seal.seal(layout))

    assert (outcome.version, outcome.staging_removed) == ("v2", ("job-2",))
    assert layout.seal_intent("job-1").read_bytes() == intent
    assert sorted(path.name for path in layout.taken_results("job-1").rglob("*")) == [
        "LMP-0001",
        "checks",
        "manifest.json",
        "result.json",
    ]
    assert [
        (f.code, f.severity.value, f.message) for f in outcome.findings if f.code == "storage.build_kept"
    ] == [
        (
            "storage.build_kept",
            "info",
            "Kept for the recovery of an interrupted seal, with its intent or taken results: job-1.",
        )
    ]


def test_cleanup_removes_a_later_build_that_a_label_claim_names(layout: ProjectLayout) -> None:
    """FR-060: a build a claim names is sealed already, whatever its place in the order."""
    _build(layout, "job-1", minute=1)
    _sealed(seal.seal(layout))
    digest = _build(layout, "job-2", minute=2)
    claim = layout.label_claim("v9", "0" * 12)
    claim.parent.mkdir(parents=True, exist_ok=True)
    claim.write_bytes(b"{}")
    sealed = next(build for build in staging.completed_builds(layout) if build.digest == digest)

    with mock.patch.object(cleanup, "claimed_build_digests", return_value=frozenset({digest})):
        result = cleanup.clean_staging(layout, sealed.job_id, claim, [])

    assert result.removed == ("job-2",)
    assert not layout.staged_build("job-2").exists()


def test_cleanup_keeps_the_intent_of_the_sealed_build_until_the_claim_and_bundles_are_synced(
    layout: ProjectLayout,
) -> None:
    """FR-060: the claim, each carried bundle and their folders are synced before the intent goes, and the intent
    goes before the build's results and folder."""
    digest = _build(layout, "job-1", minute=1, result=False)
    _check(layout, digest, "LMP-0001")
    intent = layout.seal_intent("job-1")  # step 8 writes it
    events: list[str] = []
    real_sync_file, real_sync_folder, real_rename = cleanup.sync_file, cleanup.sync_folder, cleanup.os.rename

    def note(kind: str, path: Path, real: Any) -> None:
        events.append(f"{kind} {path.relative_to(layout.root).as_posix()} intent={intent.exists()}")
        real(path)

    def renamed(source: Path, target: Path) -> None:
        if Path(source).parent == layout.staging:
            events.append(f"rename {Path(source).name} intent={intent.exists()}")
        real_rename(source, target)

    with (
        mock.patch.object(cleanup, "sync_file", lambda path: note("file", path, real_sync_file)),
        mock.patch.object(cleanup, "sync_folder", lambda path: note("folder", path, real_sync_folder)),
        mock.patch.object(cleanup.os, "rename", renamed),
    ):
        outcome = _sealed(seal.seal(layout))

    claim = (
        next(layout.sealed(BundleKind.versions).glob("v1.*.claim.json")).relative_to(layout.root).as_posix()
    )
    bundle = outcome.carried[0].sealed_path
    assert events == [
        f"file {claim} intent=True",
        "folder .benchhand/sealed/versions intent=True",
        f"file {bundle}/manifest.json intent=True",
        f"folder {bundle} intent=True",
        f"folder {Path(bundle).parent.as_posix()} intent=True",
        "folder .benchhand/staging/job-1 intent=False",
        "rename job-1 intent=False",
        "folder .benchhand/staging intent=False",
    ]
    assert not layout.staged_build("job-1").exists()


def _warnings(outcome: SealOutcome) -> list[tuple[str, str]]:
    return [(finding.code, "warning") for finding in outcome.findings if finding.severity.value == "warning"]


def _objects_index(layout: ProjectLayout) -> list[str]:
    connection = sqlite3.connect(layout.state_database)
    try:
        return [row[0] for row in connection.execute("SELECT sha256 FROM objects_index ORDER BY sha256")]
    finally:
        connection.close()


def test_cleanup_runs_the_collection_which_removes_an_old_orphan_and_keeps_what_the_version_names(
    layout: ProjectLayout,
) -> None:
    """FR-068, FR-035: the seal collects; every object the new version cites stays, and `objects_index` is refreshed."""
    orphan = layout.root.parent / "orphan.bin"
    orphan.write_bytes(b"orphan")
    orphan_sha = FilesystemObjectStore(layout).put(orphan)
    two_days_ago = datetime.now(UTC).timestamp() - 2 * 24 * 60 * 60
    os.utime(layout.object_file(orphan_sha), (two_days_ago, two_days_ago))
    _build(layout, "job-1")

    outcome = _sealed(seal.seal(layout))

    assert not layout.object_file(orphan_sha).exists()
    assert layout.object_file(STL_SHA).is_file()
    assert verify_bundle(layout, outcome.path) == ()
    assert _objects_index(layout) == [STL_SHA]


def _old_orphan(layout: ProjectLayout) -> str:
    """An object that no manifest names, two days old: one the collection removes."""
    orphan = layout.root.parent / "orphan.bin"
    orphan.write_bytes(b"orphan")
    orphan_sha = FilesystemObjectStore(layout).put(orphan)
    two_days_ago = datetime.now(UTC).timestamp() - 2 * 24 * 60 * 60
    os.utime(layout.object_file(orphan_sha), (two_days_ago, two_days_ago))
    return orphan_sha


def test_cleanup_defers_the_collection_while_a_running_build_holds_a_copy_of_an_old_orphan(
    layout: ProjectLayout,
) -> None:
    """FR-068: a running build that copied an object, where the file system can't link, names it in no manifest
    yet; the seal doesn't collect, so the object stays for the build's own seal."""
    orphan_sha = _old_orphan(layout)
    running = BuildWriter.start(layout, "job-0")
    with mock.patch.object(staging.os, "link", side_effect=OSError(errno.EXDEV, "Cross-device link")):
        running.link_binary(orphan_sha, "parts/LMP-0001.stl")
    two_days_ago = datetime.now(UTC).timestamp() - 2 * 24 * 60 * 60
    os.utime(layout.object_file(orphan_sha), (two_days_ago, two_days_ago))
    assert os.lstat(layout.object_file(orphan_sha)).st_nlink == 1
    _build(layout, "job-1", minute=1)

    outcome = _sealed(seal.seal(layout))

    assert layout.object_file(orphan_sha).is_file()
    assert [
        (f.code, f.severity.value, f.message) for f in outcome.findings if f.code.startswith("objects.")
    ] == [
        (
            "objects.collection_deferred",
            "info",
            "Garbage collection deferred: a job is running (job-0).",
        )
    ]


def _journal_row(layout: ProjectLayout, pids: Pids, job_id: str, status: str, *, owner_runs: bool) -> None:
    """Commit a journal row for `job_id` with `status`, through the job service's own journal: its owner a live
    process when `owner_runs`, else one that ended, with a supervisor that ended too."""
    owner: dict[str, Any] = {}
    if owner_runs:
        sleeper = pids.sleeper()
        owner = {"owner": {"pid": sleeper.pid, "identity": process_identity(sleeper.pid)}}
    entry = journal_row(layout.root, pids, job_id, **owner)
    if status == "running":
        return
    ended = entry | {"status": status, "finishedAt": entry["startedAt"], "exitCode": 1}
    journal = JobJournal(JobsStateDatabase(layout.root))
    try:
        journal.write(JobJournalEntry.model_validate(ended))
    finally:
        journal.close()


def _abandoned_build_with_a_copy_of_an_old_orphan(layout: ProjectLayout, job_id: str) -> str:
    """A build `job_id` that copied an old orphan, where the file system can't link, and stopped without
    `build.json`: its folder stays in staging. Returns the orphan's sha256."""
    orphan_sha = _old_orphan(layout)
    writer = BuildWriter.start(layout, job_id)
    with mock.patch.object(staging.os, "link", side_effect=OSError(errno.EXDEV, "Cross-device link")):
        writer.link_binary(orphan_sha, "parts/LMP-0001.stl")
    two_days_ago = datetime.now(UTC).timestamp() - 2 * 24 * 60 * 60
    os.utime(layout.object_file(orphan_sha), (two_days_ago, two_days_ago))
    return orphan_sha


def _collection_codes(outcome: SealOutcome) -> list[str]:
    return [finding.code for finding in outcome.findings if finding.code.startswith("objects.")]


def test_cleanup_collects_despite_a_staging_folder_whose_job_the_journal_shows_failed(
    layout: ProjectLayout, pids: Pids
) -> None:
    """FR-022, FR-068: the seal asks the job service's journal, not the folder: a job that ended `failed` without
    `build.json` runs no more, even while its service still runs, so its leftover folder doesn't defer the
    collection, which removes the old orphan and refreshes `objects_index`."""
    orphan_sha = _abandoned_build_with_a_copy_of_an_old_orphan(layout, "job-0")
    _journal_row(layout, pids, "job-0", "failed", owner_runs=True)
    _build(layout, "job-1", minute=1)

    outcome = _sealed(seal.seal(layout))

    assert _collection_codes(outcome) == []
    assert not layout.object_file(orphan_sha).exists()
    assert _objects_index(layout) == [STL_SHA]
    assert sorted(path.name for path in layout.staging.iterdir()) == ["job-0"]


def test_cleanup_collects_despite_a_staging_folder_whose_job_owner_and_supervisor_are_gone(
    layout: ProjectLayout, pids: Pids
) -> None:
    """FR-022, FR-068: a job the journal still shows `running`, whose owner and recorded supervisor both ended, has
    ended: its folder doesn't defer the collection."""
    orphan_sha = _abandoned_build_with_a_copy_of_an_old_orphan(layout, "job-0")
    _journal_row(layout, pids, "job-0", "running", owner_runs=False)
    _build(layout, "job-1", minute=1)

    outcome = _sealed(seal.seal(layout))

    assert _collection_codes(outcome) == []
    assert not layout.object_file(orphan_sha).exists()


def test_cleanup_defers_the_collection_while_the_journal_shows_the_job_of_a_staging_folder_running(
    layout: ProjectLayout, pids: Pids
) -> None:
    """FR-068: a job whose journal row is `running` with an owner that runs is live, so the seal doesn't collect
    and the object it copied stays."""
    orphan_sha = _abandoned_build_with_a_copy_of_an_old_orphan(layout, "job-0")
    _journal_row(layout, pids, "job-0", "running", owner_runs=True)
    _build(layout, "job-1", minute=1)

    outcome = _sealed(seal.seal(layout))

    assert _collection_codes(outcome) == ["objects.collection_deferred"]
    assert layout.object_file(orphan_sha).is_file()


@pytest.fixture
def live_supervisor(tmp_path: Path) -> Iterator[dict[str, Any]]:
    """A real job supervisor that still runs its command: the `process` a row records, as the job service starts
    one. Stopped at the end whatever the test did."""
    supervisor = SupervisedProcess(
        [sys.executable, "-c", "import time; time.sleep(600)"],
        cwd=tmp_path,
        env=os.environ,
        output=None,
        grace_seconds=1,
    )
    try:
        yield {"pid": supervisor.identity.pid, "identity": supervisor.identity.identity}
    finally:
        supervisor.terminate()


def _final_row(
    layout: ProjectLayout, pids: Pids, job_id: str, process: dict[str, Any] | None = None, **changes: Any
) -> None:
    """Commit a `running` row for `job_id` whose owner ended, its supervisor `process` (one that ended when None),
    then the final row `changes` make of it, through the job service's own journal: a row recovery or a failed
    launch left."""
    recorded = {} if process is None else {"process": process}
    running = journal_row(layout.root, pids, job_id, **recorded)
    journal = JobJournal(JobsStateDatabase(layout.root))
    try:
        journal.write(
            JobJournalEntry.model_validate(running | {"finishedAt": running["startedAt"], **changes})
        )
    finally:
        journal.close()


@pytest.mark.parametrize(
    "ended",
    [
        {"status": "interrupted", "error": INTERRUPTED_ERROR},
        {"status": "failed", "error": LAUNCH_FAILED},
    ],
    ids=["interrupted", "launch_failed"],
)
def test_cleanup_defers_the_collection_while_the_supervisor_of_a_final_row_still_runs(
    layout: ProjectLayout, pids: Pids, live_supervisor: dict[str, Any], ended: dict[str, str]
) -> None:
    """Review r1 of #608, P2: recovery writes `interrupted` once the owner is gone, while its supervisor may still
    run and end the job's group, and a failed launch may not have stopped its work. Either final row, whose recorded
    supervisor still runs, is no proof that the build stopped, so the seal doesn't collect the old object it copied
    and has not yet named in `build.json`."""
    orphan_sha = _abandoned_build_with_a_copy_of_an_old_orphan(layout, "job-0")
    _final_row(layout, pids, "job-0", process=live_supervisor, **ended)
    _build(layout, "job-1", minute=1)

    outcome = _sealed(seal.seal(layout))

    assert _collection_codes(outcome) == ["objects.collection_deferred"]
    assert layout.object_file(orphan_sha).is_file()


@pytest.mark.parametrize("supervisor", ["unrecorded", "of_another_host"])
def test_cleanup_defers_the_collection_for_an_interrupted_row_whose_supervisor_cant_be_confirmed_gone(
    layout: ProjectLayout, pids: Pids, supervisor: str
) -> None:
    """An `interrupted` row whose owner died before it recorded the supervisor, or whose supervisor runs on another
    host and can't be checked from here, may still have a build running: the seal defers the collection."""
    orphan_sha = _abandoned_build_with_a_copy_of_an_old_orphan(layout, "job-0")
    if supervisor == "unrecorded":
        row = journal_row(layout.root, pids, "job-0", status="queued")
        row |= {"finishedAt": row["createdAt"]}
    else:
        row = journal_row(layout.root, pids, "job-0", host="another-host.invalid")
        row |= {"finishedAt": row["startedAt"]}
    journal = JobJournal(JobsStateDatabase(layout.root))
    try:
        journal.write(
            JobJournalEntry.model_validate(row | {"status": "interrupted", "error": INTERRUPTED_ERROR})
        )
    finally:
        journal.close()
    _build(layout, "job-1", minute=1)

    outcome = _sealed(seal.seal(layout))

    assert _collection_codes(outcome) == ["objects.collection_deferred"]
    assert layout.object_file(orphan_sha).is_file()


def test_cleanup_collects_despite_an_interrupted_row_whose_supervisor_is_gone(
    layout: ProjectLayout, pids: Pids
) -> None:
    """FR-022, FR-068: an `interrupted` row whose recorded supervisor ended is a job that runs no more."""
    orphan_sha = _abandoned_build_with_a_copy_of_an_old_orphan(layout, "job-0")
    _final_row(layout, pids, "job-0", status="interrupted", error=INTERRUPTED_ERROR)
    _build(layout, "job-1", minute=1)

    outcome = _sealed(seal.seal(layout))

    assert _collection_codes(outcome) == []
    assert not layout.object_file(orphan_sha).exists()


def test_cleanup_resets_a_damaged_journal_under_the_seals_own_lock(
    layout: ProjectLayout, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review r1 of #608, P2: the journal is opened under the seal's project lock, so a confirmed reset of a damaged
    database runs under that lock rather than waiting on it until it times out. The fresh journal has no row of the
    folder's job, so the collection is still deferred."""
    orphan_sha = _abandoned_build_with_a_copy_of_an_old_orphan(layout, "job-0")
    _build(layout, "job-1", minute=1)
    monkeypatch.setattr(lock_module, "LOCK_WAIT_SECONDS", 0.2)
    incomplete = cleanup._incomplete_jobs

    def torn_then_listed(layout: ProjectLayout) -> list[str]:
        (layout.machine / "state.sqlite").write_bytes(b"not a database, torn mid-write " * 64)
        return incomplete(layout)

    with mock.patch.object(cleanup, "_incomplete_jobs", torn_then_listed):
        outcome = _sealed(seal.seal(layout))

    assert _collection_codes(outcome) == ["objects.collection_deferred"]
    assert layout.object_file(orphan_sha).is_file()
    assert [
        entry.name for entry in layout.machine.iterdir() if entry.name.startswith("state.sqlite.corrupt-")
    ]


def test_cleanup_defers_the_collection_when_the_journal_is_unavailable(layout: ProjectLayout) -> None:
    """FR-068, fail closed: with no journal to ask, a staging folder without `build.json` counts as running."""
    orphan_sha = _abandoned_build_with_a_copy_of_an_old_orphan(layout, "job-0")
    _build(layout, "job-1", minute=1)

    with mock.patch.object(
        cleanup.JobsStateDatabase, "connect", side_effect=JournalUnavailable(JournalOffReason.cannot_open)
    ):
        outcome = _sealed(seal.seal(layout))

    assert [
        (f.code, f.severity.value, f.message) for f in outcome.findings if f.code.startswith("objects.")
    ] == [("objects.collection_deferred", "info", "Garbage collection deferred: a job is running (job-0).")]
    assert layout.object_file(orphan_sha).is_file()


def test_cleanup_reports_an_index_refresh_failure_as_a_collection_warning_and_the_seal_succeeds(
    layout: ProjectLayout,
) -> None:
    """FR-068: the collection removed an object and then couldn't rewrite `objects_index`; that is a warning."""
    orphan_sha = _old_orphan(layout)
    _build(layout, "job-1")

    with mock.patch(
        "benchhand_core.storage.collection._write_index",
        side_effect=sqlite3.OperationalError("disk I/O error"),
    ):
        outcome = _sealed(seal.seal(layout))

    assert not layout.object_file(orphan_sha).exists()
    assert [
        (f.code, f.severity.value, f.message) for f in outcome.findings if f.code.startswith("objects.")
    ] == [
        (
            "objects.collection_failed",
            "warning",
            "Garbage collection couldn't refresh objects_index (OperationalError); it lists what it listed before.",
        )
    ]
    assert outcome.staging_removed == ("job-1",)


def test_seal_findings_keep_two_of_one_code_and_path_whose_messages_differ() -> None:
    """Only an exact repeat is dropped: the same code, subject and path with another message is another failure."""
    locked, timed_out, again = (
        Finding.model_validate(
            {
                "code": "state.unavailable",
                "severity": "info",
                "path": ".benchhand/state.sqlite",
                "message": message,
            }
        )
        for message in ("the database is locked", "the integrity check timed out", "the database is locked")
    )

    assert seal._once((locked, timed_out, again)) == (locked, timed_out)


def test_cleanup_reports_a_collection_failure_as_a_warning_and_the_seal_succeeds(
    layout: ProjectLayout,
) -> None:
    """FR-068: a failed collection is reported, not raised."""
    _build(layout, "job-1")

    with mock.patch.object(cleanup, "collect", side_effect=OSError(errno.EIO, "I/O error")):
        outcome = _sealed(seal.seal(layout))

    assert _warnings(outcome) == [("objects.collection_failed", "warning")]
    assert outcome.staging_removed == ("job-1",)
    assert not layout.staged_build("job-1").exists()


def test_cleanup_reports_a_staging_failure_as_its_own_warning_apart_from_a_collection_failure(
    layout: ProjectLayout,
) -> None:
    """FR-060: `storage.cleanup_failed` and the collection's warning are two findings, and the seal succeeds."""
    _build(layout, "job-1")
    real_rename = os.rename

    def broken_rename(source: Path, target: Path) -> None:
        if Path(source) == layout.staged_build("job-1"):
            raise OSError(errno.EIO, "I/O error")
        real_rename(source, target)

    with (
        mock.patch.object(cleanup.os, "rename", broken_rename),
        mock.patch.object(cleanup, "collect", side_effect=OSError(errno.EIO, "I/O error")),
    ):
        outcome = _sealed(seal.seal(layout))

    assert _warnings(outcome) == [
        ("storage.cleanup_failed", "warning"),
        ("objects.collection_failed", "warning"),
    ]
    assert outcome.staging_removed == ()
    assert layout.staged_build("job-1").is_dir()
    assert [path.name for path in layout.sealed_version("v1").iterdir() if path.name == "manifest.json"] == [
        "manifest.json"
    ]


def test_cleanup_failure_leaves_the_intent_when_the_claim_cannot_be_synced(layout: ProjectLayout) -> None:
    """FR-060: with the claim not durable, the intent stays, and so does every build."""
    _build(layout, "job-1")
    intent = layout.seal_intent("job-1")  # step 8 writes it

    with mock.patch.object(cleanup, "sync_file", side_effect=OSError(errno.EIO, "I/O error")):
        outcome = _sealed(seal.seal(layout))

    assert _warnings(outcome) == [("storage.cleanup_failed", "warning")]
    assert json.loads(intent.read_bytes())["version"] == "v1"
    assert outcome.staging_removed == ()


# A seal and a check result's admission, in the two orders the project lock allows (bhn-4ryy0; SC-014). Each runs
# the real `seal()` and the real writer against one lock. The first operation pauses while it holds the lock, the
# second starts and is seen to contend for it (`_Contention`), and only then does the first go on.

LOCK_HELD_SECONDS = 30.0
"""Both a lock wait and a handshake wait: long, so that a test never times out on a slow host, short enough to end."""


class _Contention:
    """Stands in for the `time` of `lock.py`: `_take` sleeps only after a failed nonblocking `flock`, so `contended`
    is set only when some step really found the lock held."""

    monotonic = staticmethod(time.monotonic)

    def __init__(self) -> None:
        self.contended = threading.Event()

    def sleep(self, seconds: float) -> None:
        self.contended.set()
        time.sleep(seconds)


class _Run(threading.Thread):
    """`work()` on a thread of its own: its `answer`, or the `error` it raised."""

    def __init__(self, work: Callable[[], Any]) -> None:
        super().__init__(daemon=True)
        self._work = work
        self.answer: Any = None
        self.error: BaseException | None = None

    def run(self) -> None:
        try:
            self.answer = self._work()
        except BaseException as error:  # noqa: BLE001 - handed to the test thread by `join`
            self.error = error


def _finish(*runs: _Run) -> None:
    """Wait for every run, failing the test should one not end, or end with an unexpected error."""
    for run in runs:
        run.join(timeout=LOCK_HELD_SECONDS)
        assert not run.is_alive(), "a run did not end"


@pytest.fixture
def contention(monkeypatch: pytest.MonkeyPatch) -> _Contention:
    probe = _Contention()
    monkeypatch.setattr(lock_module, "LOCK_WAIT_SECONDS", LOCK_HELD_SECONDS)
    monkeypatch.setattr(lock_module, "time", probe)
    return probe


def test_a_seal_contending_with_a_writer_between_its_row_and_its_rename_carries_the_result(
    layout: ProjectLayout, monkeypatch: pytest.MonkeyPatch, contention: _Contention
) -> None:
    """SC-014, the writer first: the writer holds the lock between inserting the result's row and renaming its
    folder into place; the seal contends for the lock, and takes the build only after the rename, so the version
    carries the result."""
    digest = _build(layout, "job-1", result=False)
    inserted, release = threading.Event(), threading.Event()
    real = staged_results.rename_noreplace

    def paused(*arguments: Any) -> None:
        inserted.set()  # the row is in, the result isn't
        assert release.wait(timeout=LOCK_HELD_SECONDS)
        real(*arguments)

    monkeypatch.setattr(staged_results, "rename_noreplace", paused)
    writer = _Run(lambda: _check(layout, digest, "LMP-0001"))
    sealer = _Run(lambda: seal.seal(layout))
    try:
        writer.start()
        assert inserted.wait(timeout=LOCK_HELD_SECONDS)
        sealer.start()
        assert contention.contended.wait(timeout=LOCK_HELD_SECONDS), "the seal never met the held lock"
        assert sealer.is_alive(), "the seal ended while the writer held the lock"
    finally:
        release.set()
    _finish(writer, sealer)

    assert (writer.error, sealer.error) == (None, None)
    outcome = _sealed(sealer.answer)
    assert [(entry.subject, entry.staged_manifest_sha256) for entry in outcome.carried] == [
        ("LMP-0001", writer.answer)
    ]
    assert outcome.not_carried == ()
    assert (layout.sealed(BundleKind.checks) / "v1" / "LMP-0001").is_dir()


def test_a_writer_contending_with_a_seal_that_took_the_build_is_refused_build_taken(
    layout: ProjectLayout, monkeypatch: pytest.MonkeyPatch, contention: _Contention
) -> None:
    """SC-014, the seal first: the seal holds the lock after taking the build's results; the writer contends for
    the lock, and is refused `staging.build_taken` once the seal is done, so the version carries only what was
    admitted before the take."""
    digest = _build(layout, "job-1", result=False)
    admitted = _check(layout, digest, "LMP-0001")
    taken, release = threading.Event(), threading.Event()
    real = seal.take_results

    def paused(*arguments: Any) -> Any:
        taken_results = real(*arguments)
        taken.set()  # the results are taken, and the seal holds the lock still
        assert release.wait(timeout=LOCK_HELD_SECONDS)
        return taken_results

    monkeypatch.setattr(seal, "take_results", paused)
    sealer = _Run(lambda: seal.seal(layout))
    writer = _Run(lambda: _check(layout, digest, "LMP-0002"))
    try:
        sealer.start()
        assert taken.wait(timeout=LOCK_HELD_SECONDS)
        writer.start()
        assert contention.contended.wait(timeout=LOCK_HELD_SECONDS), "the writer never met the held lock"
        assert writer.is_alive()
        assert writer.error is None, "the writer was refused while the seal held the lock"
    finally:
        release.set()
    _finish(sealer, writer)

    assert sealer.error is None
    assert isinstance(writer.error, StagingError)
    assert writer.error.code == "staging.build_taken"
    outcome = _sealed(sealer.answer)
    assert [(entry.subject, entry.staged_manifest_sha256) for entry in outcome.carried] == [
        ("LMP-0001", admitted)
    ]
    assert not (layout.sealed(BundleKind.checks) / "v1" / "LMP-0002").exists()
    assert _staged_rows(layout) == [("checks", "LMP-0001")]


# Seal races (bhn-phpm; SC-008, FR-008, FR-069), each seal in a process of its own. There are no leases: the project
# lock alone decides which seal publishes. The holder pauses its seal at the version's publish, still under the
# lock, and the contender seals then, so the two always overlap. Each of the two outcomes SC-008 names runs once,
# with the state database present and with it unavailable (bhn-4ryy0): the contender's wait for the lock runs out
# while the holder holds it, or the contender gets the lock after the holder's cleanup.

SEAL_IN_PROCESS = Path(__file__).parent.parent / "fixtures/seal_in_process.py"
ROUND = 1
OUTWAIT_LOCK_SECONDS = 30.0
"""A contender's lock wait long enough to outlast the holder, which releases the lock within a second or two."""
RACE_WAIT_SECONDS = 60.0
REAP_SECONDS = 10.0
HOLDER = "holder"
CONTENDER = "contender"
CONTENDER_POLLED_SECONDS = 0.4
"""Most of the 0.5 s lock wait `seal_in_process.py` gives the contender: it polled the flock while the holder held."""
WINNER_WARNINGS = frozenset({"ignores.restored", "storage.durability_unconfirmed"})
"""What a winner may also report: each managed file restored at the first seal, and a folder sync that failed."""
STATE_FILES = ("state.sqlite", *("state.sqlite" + suffix for suffix in _SIDECAR_SUFFIXES))


@contextlib.contextmanager
def _sealers(
    layout: ProjectLayout, folder: Path, lock_wait_seconds: float | None = None
) -> Iterator[dict[str, subprocess.Popen[bytes]]]:
    """The holder and the contender, two processes of `seal_in_process.py` on `layout`, stopped on leaving. The
    contender waits `lock_wait_seconds` for the lock when given, else the fixture's short wait."""
    children: dict[str, subprocess.Popen[bytes]] = {}
    try:
        for name in (HOLDER, CONTENDER):
            config = {
                "root": str(layout.root),
                "folder": str(folder),
                "name": name,
                "rounds": ROUND,
                "role": name,
            }
            if lock_wait_seconds is not None:
                config["lock_wait_seconds"] = lock_wait_seconds
            children[name] = subprocess.Popen([sys.executable, str(SEAL_IN_PROCESS), json.dumps(config)])
        yield children
    finally:
        _stop(children)


def _stop(children: dict[str, subprocess.Popen[bytes]]) -> None:
    """Kill every child started, then reap each within `REAP_SECONDS`; any left unreaped fails the test after the
    last wait. A child already reaped is left as it is."""
    for child in children.values():
        child.kill()
    unreaped: list[str] = []
    for name, child in children.items():
        try:
            child.wait(timeout=REAP_SECONDS)
        except subprocess.TimeoutExpired:
            unreaped.append(name)
    assert unreaped == [], f"not reaped within {REAP_SECONDS} s: {unreaped}"


def _wait_for(marker: Path, child: subprocess.Popen[bytes], name: str, number: int) -> None:
    """Wait for the `marker` the `name` process makes in round `number`, failing at once should that process exit."""
    deadline = time.monotonic() + RACE_WAIT_SECONDS
    while not marker.exists():
        if child.poll() is not None:
            assert marker.exists(), (
                f"round {number}: the {name} exited ({child.returncode}) before {marker.name}"
            )
        assert time.monotonic() < deadline, f"round {number}: no {marker.name} within {RACE_WAIT_SECONDS} s"
        time.sleep(0.005)


def _answer(
    folder: Path, children: dict[str, subprocess.Popen[bytes]], name: str, number: int
) -> dict[str, Any]:
    result = folder / f"result-{name}-{number}.json"
    _wait_for(result, children[name], name, number)
    return json.loads(result.read_text())


def _race(folder: Path, children: dict[str, subprocess.Popen[bytes]], number: int) -> tuple[Any, Any]:
    """Round `number`: the holder seals and pauses at its publish, holding the project lock; the contender seals
    then, and the holder goes on once the contender has answered. What the holder and the contender answered."""
    for name in (HOLDER, CONTENDER):
        _wait_for(folder / f"ready-{name}-{number}", children[name], name, number)
    (folder / f"go-{HOLDER}-{number}").touch()
    _wait_for(folder / f"holding-{number}", children[HOLDER], HOLDER, number)
    (folder / f"go-{CONTENDER}-{number}").touch()
    contender = _answer(folder, children, CONTENDER, number)
    assert (folder / f"contending-{number}").exists()
    assert not (folder / f"result-{HOLDER}-{number}.json").exists()
    (folder / f"release-{number}").touch()
    return _answer(folder, children, HOLDER, number), contender


def _race_through_cleanup(
    folder: Path, children: dict[str, subprocess.Popen[bytes]], number: int
) -> tuple[Any, Any]:
    """Round `number` as in `_race`, but the contender, which waits for the lock as long as it takes, is seen
    waiting for it before the holder goes on, and gets it after the holder's cleanup. What the holder and the
    contender answered."""
    for name in (HOLDER, CONTENDER):
        _wait_for(folder / f"ready-{name}-{number}", children[name], name, number)
    (folder / f"go-{HOLDER}-{number}").touch()
    _wait_for(folder / f"holding-{number}", children[HOLDER], HOLDER, number)
    (folder / f"go-{CONTENDER}-{number}").touch()
    _wait_for(folder / f"contending-{number}", children[CONTENDER], CONTENDER, number)
    assert not (folder / f"result-{CONTENDER}-{number}.json").exists()
    (folder / f"release-{number}").touch()
    return _answer(folder, children, HOLDER, number), _answer(folder, children, CONTENDER, number)


def _assert_refused_busy_while_held(contender: dict[str, Any]) -> None:
    assert contender["refused"] == ["storage.busy"]
    assert contender["elapsed"] >= CONTENDER_POLLED_SECONDS


def _codes(winner: dict[str, Any]) -> list[str]:
    """The winner's finding codes but the `WINNER_WARNINGS`."""
    return [code for code in winner["findings"] if code not in WINNER_WARNINGS]


@contextlib.contextmanager
def _state_database_unavailable(
    layout: ProjectLayout, children: dict[str, subprocess.Popen[bytes]]
) -> Iterator[None]:
    """`state.sqlite` and its sidecars moved aside and a folder at its path, so that no process can open the
    database, whoever it runs as; the opening is checked to say so. On leaving, each file moved goes back; on a
    failure the `children` are stopped first, so that none sees the database come back."""
    aside = layout.machine / "state-aside"
    aside.mkdir()
    moved: list[str] = []
    try:
        for name in STATE_FILES:
            if (layout.machine / name).exists():
                (layout.machine / name).rename(aside / name)
                moved.append(name)
        layout.state_database.mkdir()
        assert isinstance(storage_registry().open(layout).state, StateUnavailable)
        yield
    except BaseException:
        _stop(children)
        raise
    finally:
        if layout.state_database.is_dir():
            layout.state_database.rmdir()
        for name in moved:
            (aside / name).rename(layout.machine / name)
        aside.rmdir()


def _assert_no_version_overwritten_or_unverified(layout: ProjectLayout, published: dict[str, str]) -> None:
    """Label `v1` holds the manifest its one winner published, and every version verifies."""
    labels = [f"v{ROUND}"]
    assert sorted(published) == sorted(labels)
    assert [entry for entry in _versions(layout) if not entry.endswith(".claim.json")] == sorted(labels)
    assert {
        label: hashlib.sha256(
            (layout.sealed_root / "versions" / label / "manifest.json").read_bytes()
        ).hexdigest()
        for label in labels
    } == published
    assert verify_versions(layout) == ()


def _stage_one_build_with_a_check(layout: ProjectLayout) -> None:
    digest = _build(layout, f"job-{ROUND}", minute=ROUND, result=False)
    _check(layout, digest, "LMP-0001", job_id=f"job-{ROUND}")


def test_race_a_seal_while_another_holds_the_lock_is_refused_busy_and_the_label_is_published_once(
    layout: ProjectLayout, tmp_path: Path
) -> None:
    """SC-008: the contender's wait runs out while the holder holds the lock: `storage.busy`, one version."""
    folder = tmp_path / "race"
    folder.mkdir()
    _stage_one_build_with_a_check(layout)
    with _sealers(layout, folder) as children:
        winner, contender = _race(folder, children, ROUND)

    _assert_refused_busy_while_held(contender)
    assert (winner["version"], winner["carried"], winner["not_carried"], _codes(winner)) == (
        "v1",
        ["LMP-0001"],
        [],
        [],
    )
    _assert_no_version_overwritten_or_unverified(layout, {winner["version"]: winner["manifest_sha256"]})


def test_race_a_seal_while_another_holds_the_lock_with_the_state_database_unavailable_publishes_the_label_once(
    layout: ProjectLayout, tmp_path: Path
) -> None:
    """SC-008 with the state database unavailable to both: the wait runs out, `storage.busy`, one version."""
    folder = tmp_path / "race"
    folder.mkdir()
    _stage_one_build_with_a_check(layout)
    with _sealers(layout, folder) as children, _state_database_unavailable(layout, children):
        winner, contender = _race(folder, children, ROUND)

    _assert_refused_busy_while_held(contender)
    assert (winner["version"], winner["carried"], winner["not_carried"], _codes(winner)) == (
        "v1",
        [],
        [["LMP-0001", "writer_unverified"]],
        ["state.unavailable"],
    )
    _assert_no_version_overwritten_or_unverified(layout, {winner["version"]: winner["manifest_sha256"]})


def test_race_a_seal_that_gets_the_lock_after_the_cleanup_is_refused_with_no_staged_build(
    layout: ProjectLayout, tmp_path: Path
) -> None:
    """SC-008: the contender gets the lock after the holder's cleanup: `version.no_staged_build`, never
    `version.label_taken`, and one version."""
    folder = tmp_path / "race"
    folder.mkdir()
    _stage_one_build_with_a_check(layout)
    with _sealers(layout, folder, OUTWAIT_LOCK_SECONDS) as children:
        winner, contender = _race_through_cleanup(folder, children, ROUND)

    assert contender["refused"] == ["version.no_staged_build"]
    assert (winner["version"], winner["carried"], winner["not_carried"], _codes(winner)) == (
        "v1",
        ["LMP-0001"],
        [],
        [],
    )
    _assert_no_version_overwritten_or_unverified(layout, {winner["version"]: winner["manifest_sha256"]})


def test_race_a_seal_that_gets_the_lock_after_the_cleanup_with_the_state_database_unavailable_is_refused(
    layout: ProjectLayout, tmp_path: Path
) -> None:
    """SC-008 with the state database unavailable to both: `version.no_staged_build`, one version."""
    folder = tmp_path / "race"
    folder.mkdir()
    _stage_one_build_with_a_check(layout)
    with (
        _sealers(layout, folder, OUTWAIT_LOCK_SECONDS) as children,
        _state_database_unavailable(layout, children),
    ):
        winner, contender = _race_through_cleanup(folder, children, ROUND)

    assert contender["refused"] == ["version.no_staged_build"]
    assert (winner["version"], winner["carried"], winner["not_carried"], _codes(winner)) == (
        "v1",
        [],
        [["LMP-0001", "writer_unverified"]],
        ["state.unavailable"],
    )
    _assert_no_version_overwritten_or_unverified(layout, {winner["version"]: winner["manifest_sha256"]})
