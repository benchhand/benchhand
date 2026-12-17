# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The built-version reader re-hashes the version folder against its manifest before anything of the version is
read (audit G3; ADR-0026, amendment of 2026-12-16). A listed file that is missing, doesn't read or differs, or a
file in the record snapshot the manifest doesn't list, refuses the version as changed. A listed binary the clone
lacks, absent or an LFS pointer to its sha256, is not assessed. Each case damages a copy of the built lamp-arm
record and reads it through the production path."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from benchhand_core.record.evidence.reader import (
    BuiltVersionChangedError,
    read_built_version,
    read_built_version_from,
)
from benchhand_core.record.evidence.source import FixedFiles
from benchhand_core.record.impact.sides import NoSide, version_side
from benchhand_core.record.store import load_record

from .conftest import build, seal, sha256

VERSION = "hw/versions/v1"
STEP = "build/parts/LMP-0001.step"
STEP_BYTES = b"ISO-10303-21; a binary export\n"


def _read(root: Path) -> str:
    """The manifest sha256 the reader gives for v1, read from the working tree."""
    return read_built_version(
        root, load_record(root), "v1", shipped_guidelines=None, legacy_record=True
    ).manifest_sha256


def _refusal(root: Path) -> tuple[str, str, str, str]:
    with pytest.raises(BuiltVersionChangedError) as refused:
        _read(root)
    error = refused.value
    return error.code, error.path, error.message, error.manifest_sha256


def _with_a_binary(root: Path) -> str:
    """Build v1 with a listed binary STEP under build/, resealed with the manifest's own fields; its sha256."""
    build(root)
    folder = root / VERSION
    (folder / STEP).parent.mkdir(parents=True)
    (folder / STEP).write_bytes(STEP_BYTES)
    fields = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    del fields["files"]
    return seal(folder, **fields, binaries=[STEP])


def _lfs_pointer(oid: str) -> bytes:
    return f"version https://git-lfs.github.com/spec/v1\noid sha256:{oid}\nsize 30\n".encode()


def test_an_edited_snapshot_file_refuses_the_version_as_changed(lamp_arm: Path) -> None:
    sha = build(lamp_arm)
    requirements = lamp_arm / VERSION / "record/requirements.yaml"
    requirements.write_text(requirements.read_text(encoding="utf-8") + "# edited\n", encoding="utf-8")

    assert _refusal(lamp_arm) == (
        "version.file_changed",
        f"{VERSION}/record/requirements.yaml",
        f"{VERSION}/record/requirements.yaml changed after it was sealed",
        sha,
    )


def test_a_deleted_snapshot_file_refuses_the_version_as_changed(lamp_arm: Path) -> None:
    sha = build(lamp_arm)
    (lamp_arm / VERSION / "record/interfaces.yaml").unlink()

    assert _refusal(lamp_arm) == (
        "version.file_changed",
        f"{VERSION}/record/interfaces.yaml",
        f"{VERSION}/record/interfaces.yaml is listed but missing",
        sha,
    )


def test_a_file_added_to_the_snapshot_refuses_the_version_as_changed(lamp_arm: Path) -> None:
    """The snapshot reader lists part folders, so a part.yaml the manifest doesn't list would be read."""
    sha = build(lamp_arm)
    added = lamp_arm / VERSION / "record/parts/LMP-9999/part.yaml"
    added.parent.mkdir(parents=True)
    added.write_text("pn: LMP-9999\n", encoding="utf-8")

    assert _refusal(lamp_arm) == (
        "version.file_changed",
        f"{VERSION}/record/parts/LMP-9999/part.yaml",
        f"{VERSION}/record/parts/LMP-9999/part.yaml isn't listed in the version's manifest.json",
        sha,
    )


def test_os_junk_in_the_snapshot_reads_as_built(lamp_arm: Path) -> None:
    sha = build(lamp_arm)
    (lamp_arm / VERSION / "record/.DS_Store").write_bytes(b"\0\0\0\1Bud1")

    assert _read(lamp_arm) == sha


def test_a_listed_binary_the_clone_lacks_is_not_assessed(lamp_arm: Path) -> None:
    sha = _with_a_binary(lamp_arm)
    (lamp_arm / VERSION / STEP).unlink()

    assert _read(lamp_arm) == sha


def test_a_listed_binary_held_as_an_lfs_pointer_to_its_sha256_is_not_assessed(lamp_arm: Path) -> None:
    sha = _with_a_binary(lamp_arm)
    (lamp_arm / VERSION / STEP).write_bytes(_lfs_pointer(sha256(lamp_arm / VERSION / STEP)))

    assert _read(lamp_arm) == sha


def test_a_listed_binary_held_as_an_lfs_pointer_to_another_object_refuses_the_version(lamp_arm: Path) -> None:
    sha = _with_a_binary(lamp_arm)
    (lamp_arm / VERSION / STEP).write_bytes(_lfs_pointer("0" * 64))

    assert _refusal(lamp_arm) == (
        "version.file_changed",
        f"{VERSION}/{STEP}",
        f"{VERSION}/{STEP} changed after it was sealed",
        sha,
    )


def test_a_changed_listed_binary_refuses_the_version(lamp_arm: Path) -> None:
    sha = _with_a_binary(lamp_arm)
    (lamp_arm / VERSION / STEP).write_bytes(STEP_BYTES + b"edited\n")

    assert _refusal(lamp_arm) == (
        "version.file_changed",
        f"{VERSION}/{STEP}",
        f"{VERSION}/{STEP} changed after it was sealed",
        sha,
    )


def _pinned(root: Path) -> FixedFiles:
    """Every file below design/ and hw/ as a pinned blob, as recheck reads a staged tree."""
    return FixedFiles(
        {
            path.relative_to(root).as_posix(): path.read_bytes()
            for top in ("design", "hw")
            for path in sorted((root / top).rglob("*"))
            if path.is_file()
        }
    )


def test_a_pinned_tree_with_an_edited_snapshot_file_refuses_the_version_as_changed(lamp_arm: Path) -> None:
    """The re-hash runs on a pinned tree too, as recheck's stamp reads one."""
    build(lamp_arm)
    record = load_record(lamp_arm)
    requirements = lamp_arm / VERSION / "record/requirements.yaml"
    requirements.write_text(requirements.read_text(encoding="utf-8") + "# edited\n", encoding="utf-8")

    with pytest.raises(BuiltVersionChangedError) as refused:
        read_built_version_from(_pinned(lamp_arm), record, "v1", shipped_guidelines=None)
    assert refused.value.path == f"{VERSION}/record/requirements.yaml"


def test_an_edited_snapshot_file_is_no_impact_side(lamp_arm: Path) -> None:
    build(lamp_arm)
    requirements = lamp_arm / VERSION / "record/requirements.yaml"
    requirements.write_text(requirements.read_text(encoding="utf-8") + "# edited\n", encoding="utf-8")

    side = version_side(lamp_arm, load_record(lamp_arm), "v1", legacy_record=True)

    assert isinstance(side, NoSide)
    assert [(found.code, found.path) for found in side.findings] == [
        ("version.file_changed", f"{VERSION}/record/requirements.yaml")
    ]
