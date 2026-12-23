# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The seal service against real files: the latest staged build and the record sealed as the next version, its claim and the managed files, and every refusal or failure before the commit point leaving staging as it was (spec 003, FR-015, FR-016, FR-019, FR-023, FR-024, FR-030)."""

from __future__ import annotations

import errno
import hashlib
import json
import os
import shutil
from pathlib import Path
from typing import Any

import pytest
from benchhand_core.storage import bundles, seal, staging
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.verify import verify_bundle

from .support import (
    DATASHEET,
    PART,
    REPORT,
    RESULT,
    STL_SHA,
    _build,
    _git,
    _jcs_sha256,
    _product,
    _refused,
    _result_bytes,
    _sealed,
    _tree,
    _versions,
)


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
