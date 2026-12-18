# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The built-version reader re-hashes the version folder against its manifest before anything of the version is
read (audit G3; ADR-0026, amendment of 2026-12-16). A listed file that is missing, doesn't read or differs, or a
file in the record snapshot the manifest doesn't list, refuses the version as changed. A listed binary the clone
lacks, absent or an LFS pointer to its sha256, is not assessed. Each case damages a copy of the built lamp-arm
record and reads it through the production path, with v1 sealed under `.benchhand/sealed/` (FR-012) and under the
prototype's hw/, read with legacy_record (FR-005): every refusal holds under both."""

from __future__ import annotations

import json
import os
import shutil
from collections.abc import Callable
from pathlib import Path, PurePosixPath
from typing import Any

import pytest
from benchhand_core.record import documents
from benchhand_core.record.evidence.paths import LEGACY_ROOT, SEALED_ROOT
from benchhand_core.record.evidence.reader import (
    BuiltVersionChangedError,
    BuiltVersionError,
    read_built_version,
    read_built_version_from,
)
from benchhand_core.record.evidence.source import FixedFiles, WorkingTree
from benchhand_core.record.evidence.version_folder import LINKED
from benchhand_core.record.impact.sides import NoSide, Side, version_side
from benchhand_core.record.store import load_record

from ..impact.test_guideline_staleness import guideline, put
from .conftest import build, build_legacy, seal, sha256

# The prototype's v1, for an impact side read where it lies: a side of a version sealed under .benchhand/sealed/
# is read through its published baseline (impact/test_sealed_reader.py).
LEGACY_VERSION = f"{LEGACY_ROOT}/versions/v1"
STEP = "build/parts/LMP-0001.step"
STEP_BYTES = b"ISO-10303-21; a binary export\n"


def _read(root: Path) -> str:
    """The manifest sha256 the reader gives for v1, read from the working tree."""
    return read_built_version(
        root, load_record(root), "v1", shipped_guidelines=None, legacy_record=True
    ).manifest_sha256


def _refusal(root: Path) -> tuple[str, str, str, str | None]:
    with pytest.raises(BuiltVersionChangedError) as refused:
        _read(root)
    error = refused.value
    return error.code, error.path, error.message, error.manifest_sha256


def _with_a_binary(root: Path, sealed: str) -> str:
    """Build v1 below `sealed` with a listed binary STEP under build/, resealed with the manifest's own fields; its
    sha256."""
    build(root, sealed_root=sealed)
    folder = root / sealed / "versions/v1"
    (folder / STEP).parent.mkdir(parents=True)
    (folder / STEP).write_bytes(STEP_BYTES)
    fields = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    del fields["files"]
    return seal(folder, **fields, binaries=[STEP])


@pytest.fixture(params=[SEALED_ROOT, LEGACY_ROOT], ids=["sealed", "legacy"])
def sealed(request: pytest.FixtureRequest) -> str:
    """The root v1 is sealed under: `.benchhand/sealed/`, or the prototype's hw/."""
    return request.param


def _lfs_pointer(oid: str) -> bytes:
    return f"version https://git-lfs.github.com/spec/v1\noid sha256:{oid}\nsize 30\n".encode()


def test_an_edited_snapshot_file_refuses_the_version_as_changed(lamp_arm: Path, sealed: str) -> None:
    version = f"{sealed}/versions/v1"
    sha = build(lamp_arm, sealed_root=sealed)
    requirements = lamp_arm / version / "record/requirements.yaml"
    requirements.write_text(requirements.read_text(encoding="utf-8") + "# edited\n", encoding="utf-8")

    assert _refusal(lamp_arm) == (
        "version.file_changed",
        f"{version}/record/requirements.yaml",
        f"{version}/record/requirements.yaml changed after it was sealed",
        sha,
    )


def test_a_deleted_snapshot_file_refuses_the_version_as_changed(lamp_arm: Path, sealed: str) -> None:
    version = f"{sealed}/versions/v1"
    sha = build(lamp_arm, sealed_root=sealed)
    (lamp_arm / version / "record/interfaces.yaml").unlink()

    assert _refusal(lamp_arm) == (
        "version.file_changed",
        f"{version}/record/interfaces.yaml",
        f"{version}/record/interfaces.yaml is listed but missing",
        sha,
    )


def test_a_file_added_to_the_snapshot_refuses_the_version_as_changed(lamp_arm: Path, sealed: str) -> None:
    """The snapshot reader lists part folders, so a part.yaml the manifest doesn't list would be read."""
    version = f"{sealed}/versions/v1"
    sha = build(lamp_arm, sealed_root=sealed)
    added = lamp_arm / version / "record/parts/LMP-9999/part.yaml"
    added.parent.mkdir(parents=True)
    added.write_text("pn: LMP-9999\n", encoding="utf-8")

    assert _refusal(lamp_arm) == (
        "version.file_changed",
        f"{version}/record/parts/LMP-9999/part.yaml",
        f"{version}/record/parts/LMP-9999/part.yaml isn't listed in the version's manifest.json",
        sha,
    )


def test_os_junk_in_the_snapshot_reads_as_built(lamp_arm: Path, sealed: str) -> None:
    version = f"{sealed}/versions/v1"
    sha = build(lamp_arm, sealed_root=sealed)
    (lamp_arm / version / "record/.DS_Store").write_bytes(b"\0\0\0\1Bud1")

    assert _read(lamp_arm) == sha


def test_a_listed_binary_the_clone_lacks_is_not_assessed(lamp_arm: Path, sealed: str) -> None:
    version = f"{sealed}/versions/v1"
    sha = _with_a_binary(lamp_arm, sealed)
    (lamp_arm / version / STEP).unlink()

    assert _read(lamp_arm) == sha


def test_a_listed_binary_held_as_an_lfs_pointer_to_its_sha256_is_not_assessed(
    lamp_arm: Path, sealed: str
) -> None:
    version = f"{sealed}/versions/v1"
    sha = _with_a_binary(lamp_arm, sealed)
    (lamp_arm / version / STEP).write_bytes(_lfs_pointer(sha256(lamp_arm / version / STEP)))

    assert _read(lamp_arm) == sha


def test_a_listed_binary_held_as_an_lfs_pointer_to_another_object_refuses_the_version(
    lamp_arm: Path, sealed: str
) -> None:
    version = f"{sealed}/versions/v1"
    sha = _with_a_binary(lamp_arm, sealed)
    (lamp_arm / version / STEP).write_bytes(_lfs_pointer("0" * 64))

    assert _refusal(lamp_arm) == (
        "version.file_changed",
        f"{version}/{STEP}",
        f"{version}/{STEP} changed after it was sealed",
        sha,
    )


def test_a_changed_listed_binary_refuses_the_version(lamp_arm: Path, sealed: str) -> None:
    version = f"{sealed}/versions/v1"
    sha = _with_a_binary(lamp_arm, sealed)
    (lamp_arm / version / STEP).write_bytes(STEP_BYTES + b"edited\n")

    assert _refusal(lamp_arm) == (
        "version.file_changed",
        f"{version}/{STEP}",
        f"{version}/{STEP} changed after it was sealed",
        sha,
    )


def _pinned(root: Path) -> FixedFiles:
    """Every file below design/, .benchhand/sealed/ and hw/ as a pinned blob, as recheck reads a staged tree."""
    return FixedFiles(
        {
            path.relative_to(root).as_posix(): path.read_bytes()
            for top in ("design", SEALED_ROOT, LEGACY_ROOT)
            for path in sorted((root / top).rglob("*"))
            if path.is_file()
        }
    )


def test_a_pinned_tree_with_an_edited_snapshot_file_refuses_the_version_as_changed(
    lamp_arm: Path, sealed: str
) -> None:
    """The re-hash runs on a pinned tree too, as recheck's stamp reads one."""
    version = f"{sealed}/versions/v1"
    build(lamp_arm, sealed_root=sealed)
    record = load_record(lamp_arm)
    requirements = lamp_arm / version / "record/requirements.yaml"
    requirements.write_text(requirements.read_text(encoding="utf-8") + "# edited\n", encoding="utf-8")

    with pytest.raises(BuiltVersionChangedError) as refused:
        read_built_version_from(_pinned(lamp_arm), record, "v1", shipped_guidelines=None)
    assert refused.value.path == f"{version}/record/requirements.yaml"


def test_an_edited_snapshot_file_is_no_impact_side(lamp_arm: Path) -> None:
    build_legacy(lamp_arm)
    requirements = lamp_arm / LEGACY_VERSION / "record/requirements.yaml"
    requirements.write_text(requirements.read_text(encoding="utf-8") + "# edited\n", encoding="utf-8")

    side = version_side(lamp_arm, load_record(lamp_arm), "v1", legacy_record=True)

    assert isinstance(side, NoSide)
    assert [(found.code, found.path) for found in side.findings] == [
        ("version.file_changed", f"{LEGACY_VERSION}/record/requirements.yaml")
    ]


class _SavedAgainAfterItsFirstRead(FixedFiles):
    """A pinned tree in which the file `path` is saved again right after it is first read or hashed: each later
    read gives `saved`, as a concurrent save does."""

    def __init__(self, files: FixedFiles, path: str, saved: bytes) -> None:
        super().__init__(files._files)
        self._path, self._saved, self._seen = path, saved, False

    def _file(self, path: str) -> bytes:
        if path == self._path:
            if self._seen:
                return self._saved
            self._seen = True
        return super()._file(path)


def test_a_snapshot_file_saved_again_after_its_check_is_parsed_as_the_bytes_that_were_hashed(
    lamp_arm: Path,
    sealed: str,
) -> None:
    """The snapshot is parsed from the bytes the seal check hashed, never read again, so a save after the check
    changes nothing the reader reports (ADR-0026, amendment of 2026-12-16)."""
    version = f"{sealed}/versions/v1"
    build(lamp_arm, sealed_root=sealed)
    record = load_record(lamp_arm)
    pinned = _pinned(lamp_arm)
    requirements = f"{version}/record/requirements.yaml"
    held = pinned.read(requirements, 1 << 20)
    saved = held.replace(b"at least 45 degrees", b"at least 30 degrees")
    assert saved != held
    clean = read_built_version_from(pinned, record, "v1", shipped_guidelines=None)

    raced = _SavedAgainAfterItsFirstRead(pinned, requirements, saved)
    built = read_built_version_from(raced, record, "v1", shipped_guidelines=None)

    assert built.staleness == clean.staleness


def test_a_linked_part_folder_refuses_the_version_as_changed(lamp_arm: Path, sealed: str) -> None:
    """A linked part folder holds a part.yaml the snapshot reader would list: any link below the version is
    refused, before it is followed."""
    version = f"{sealed}/versions/v1"
    sha = build(lamp_arm, sealed_root=sealed)
    elsewhere = lamp_arm / sealed / "linked/LMP-9999"
    elsewhere.mkdir(parents=True)
    (elsewhere / "part.yaml").write_text("pn: LMP-9999\n", encoding="utf-8")
    (lamp_arm / version / "record/parts/LMP-9999").symlink_to(elsewhere, target_is_directory=True)

    assert _refusal(lamp_arm) == (
        "version.file_changed",
        f"{version}/record/parts/LMP-9999",
        f"{version}/record/parts/LMP-9999 is a symbolic link, which a sealed version never holds",
        sha,
    )


def _side(root: Path) -> Side:
    found = version_side(root, load_record(root), "v1", legacy_record=True)
    assert isinstance(found, Side), found
    return found


def test_an_appledouble_guideline_file_in_the_snapshot_is_junk_to_the_check_and_the_loader(
    lamp_arm: Path,
) -> None:
    """One junk rule (`is_junk`): the check skips ._extra.yaml, so the version reads, and the loader reads no set
    from it."""
    build_legacy(lamp_arm)
    snapshot_sets = (
        lamp_arm / LEGACY_VERSION / "record" / PurePosixPath(documents.GUIDELINES_DIR).relative_to("design")
    )
    put(snapshot_sets, "._extra", guideline("fdm.extra"))

    catalog = _side(lamp_arm).guidelines
    assert catalog is not None
    assert "fdm.extra" not in catalog.sets


def test_an_appledouble_guideline_file_of_the_current_record_is_not_read(lamp_arm: Path, sealed: str) -> None:
    build(lamp_arm, sealed_root=sealed)
    put(lamp_arm / documents.GUIDELINES_DIR, "._extra", guideline("fdm.extra"))

    built = read_built_version(
        lamp_arm, load_record(lamp_arm), "v1", shipped_guidelines=None, legacy_record=True
    )

    assert "fdm.extra" not in built.guidelines.sets


def test_a_manifest_key_in_another_case_is_refused_before_the_binary_exemption(
    lamp_arm: Path, sealed: str
) -> None:
    """On a case-insensitive volume `Record/...` names `record/...`: listed as a binary the clone lacks, it would
    hide the deletion of an optional snapshot document."""
    version = f"{sealed}/versions/v1"
    build(lamp_arm, sealed_root=sealed)
    folder = lamp_arm / version
    selection = folder / "record/manufacturing/selection.yaml"
    fields = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    alias = "Record/manufacturing/selection.yaml"
    fields["files"][alias] = fields["files"].pop("record/manufacturing/selection.yaml")
    selection.unlink()
    sha = seal(folder, **fields, binaries=[alias])

    with pytest.raises(BuiltVersionChangedError) as refused:
        read_built_version_from(_pinned(lamp_arm), load_record(lamp_arm), "v1", shipped_guidelines=None)
    assert (refused.value.path, refused.value.message, refused.value.manifest_sha256) == (
        f"{version}/manifest.json",
        f"{version}/manifest.json lists {alias!r}, which names an entry of the version in another case",
        sha,
    )


def test_a_linked_snapshot_root_that_hides_an_unlisted_file_refuses_the_version_as_changed(
    lamp_arm: Path,
    sealed: str,
) -> None:
    """record/ moved elsewhere under hw/ and linked back: every listed hash still matches, but the folder it leads to
    holds a part.yaml the manifest doesn't list, which the snapshot reader would read."""
    version = f"{sealed}/versions/v1"
    sha = build(lamp_arm, sealed_root=sealed)
    snapshot = lamp_arm / version / "record"
    moved = lamp_arm / sealed / "moved-record"
    shutil.move(snapshot, moved)
    (moved / "parts/LMP-9999").mkdir()
    (moved / "parts/LMP-9999/part.yaml").write_text("pn: LMP-9999\n", encoding="utf-8")
    snapshot.symlink_to(moved, target_is_directory=True)

    assert _refusal(lamp_arm) == (
        "version.file_changed",
        f"{version}/record",
        f"{version}/record is a symbolic link, which a sealed version never holds",
        sha,
    )


def test_a_listed_part_replaced_by_a_link_to_identical_bytes_refuses_the_version_as_changed(
    lamp_arm: Path,
    sealed: str,
) -> None:
    """A link deep in the snapshot, whose target holds the sealed bytes, so its hash matches: a seal writes regular
    files only."""
    version = f"{sealed}/versions/v1"
    sha = build(lamp_arm, sealed_root=sealed)
    part = next((lamp_arm / version / "record/parts").glob("*/part.yaml"))
    copy = lamp_arm / sealed / "part-copy.yaml"
    shutil.copyfile(part, copy)
    part.unlink()
    part.symlink_to(copy)
    rel = part.relative_to(lamp_arm).as_posix()

    assert _refusal(lamp_arm) == (
        "version.file_changed",
        rel,
        f"{rel} is a symbolic link, which a sealed version never holds",
        sha,
    )


def test_a_listed_export_outside_the_snapshot_replaced_by_a_link_to_identical_bytes_refuses_the_version(
    lamp_arm: Path,
    sealed: str,
) -> None:
    """The link lies under build/, outside record/, and its target holds the sealed bytes, so its hash matches: a
    seal writes regular files only, anywhere in the version folder."""
    version = f"{sealed}/versions/v1"
    sha = _with_a_binary(lamp_arm, sealed)
    step = lamp_arm / version / STEP
    copy = lamp_arm / sealed / "step-copy.step"
    shutil.copyfile(step, copy)
    step.unlink()
    step.symlink_to(copy)

    assert _refusal(lamp_arm) == (
        "version.file_changed",
        f"{version}/{STEP}",
        f"{version}/{STEP} is a symbolic link, which a sealed version never holds",
        sha,
    )


def link_manifest_to_a_copy(folder: Path) -> Path:
    """The manifest.json of version folder `folder` replaced by a link to a copy of its bytes two levels up."""
    manifest = folder / "manifest.json"
    copy = folder.parent.parent / "manifest-copy.json"
    shutil.copyfile(manifest, copy)
    manifest.unlink()
    manifest.symlink_to(copy)
    return manifest


def link_manifest_to_nothing(folder: Path) -> Path:
    """The manifest.json of version folder `folder` replaced by a dangling link."""
    manifest = folder / "manifest.json"
    manifest.unlink()
    manifest.symlink_to(folder.parent.parent / "no-manifest.json")
    return manifest


def link_the_version_folder(folder: Path) -> Path:
    """Version folder `folder` moved two levels up, intact, and linked back."""
    moved = folder.parent.parent / f"moved-{folder.name}"
    shutil.move(folder, moved)
    folder.symlink_to(moved, target_is_directory=True)
    return folder


VERSION_LINKS = (link_manifest_to_a_copy, link_manifest_to_nothing, link_the_version_folder)


@pytest.mark.parametrize("parent", [".benchhand", ".benchhand/sealed", ".benchhand/sealed/versions"])
def test_a_linked_parent_of_the_new_version_folder_is_refused_and_never_falls_back_to_hw(
    lamp_arm: Path, parent: str
) -> None:
    """Review r1 of #595, P0: `.benchhand`, `sealed` or `versions` moved elsewhere in the project, intact, and
    linked back. Every listed hash still matches through the link, but the path is no folder the seal wrote: the
    link claims `.benchhand/sealed/` and refuses the version as changed, though a valid v1 lies under hw/."""
    build_legacy(lamp_arm)
    build(lamp_arm)
    linked = lamp_arm / parent
    moved = lamp_arm / f"moved-{linked.name}"
    shutil.move(linked, moved)
    linked.symlink_to(moved, target_is_directory=True)

    assert _refusal(lamp_arm) == ("version.file_changed", parent, f"{parent} {LINKED}", None)


def opened_for_the_version(seen: list[str]) -> list[str]:
    """The paths of `seen` (`hw_opens`) that lie in or lead to v1's folder or its manifest, or name a manifest."""
    marks = ("versions/v1", "moved-v1", "manifest-copy", "no-manifest")
    return [path for path in seen if any(mark in path for mark in marks) or path == "manifest.json"]


@pytest.mark.parametrize("link", VERSION_LINKS, ids=lambda link: link.__name__)
def test_a_linked_version_folder_or_manifest_is_refused_as_changed_before_the_manifest_is_opened(
    lamp_arm: Path, sealed: str, hw_opens: list[str], link: Callable[[Path], Path]
) -> None:
    """The link is refused by lstat before the manifest is probed or read, so no manifest digest is known; a
    dangling manifest link is changed, never not built (ADR-0026, amendment of 2026-12-16)."""
    version = f"{sealed}/versions/v1"
    build(lamp_arm, sealed_root=sealed)
    rel = link(lamp_arm / version).relative_to(lamp_arm).as_posix()
    record = load_record(lamp_arm)
    hw_opens.clear()

    assert _refusal(lamp_arm) == ("version.file_changed", rel, f"{rel} {LINKED}", None)
    found = version_side(lamp_arm, record, "v1", legacy_record=True)
    assert isinstance(found, NoSide)
    assert (found.since, [(f.code, f.path) for f in found.findings]) == (
        None,
        [("version.file_changed", rel)],
    )
    assert opened_for_the_version(hw_opens) == []


def test_a_failed_link_probe_refuses_the_version_as_changed(
    lamp_arm: Path, sealed: str, monkeypatch: pytest.MonkeyPatch, hw_opens: list[str]
) -> None:
    """An lstat that fails below the version folder, as a folder without search permission gives, is the version
    changed at that path, never an uncaught error, and nothing below the probed entry is opened."""
    version = f"{sealed}/versions/v1"
    sha = build(lamp_arm, sealed_root=sealed)
    blocked = f"{version}/record/parts"
    probe = WorkingTree.is_symlink

    def is_symlink(tree: WorkingTree, path: str) -> bool:
        if path.startswith(f"{blocked}/"):
            raise PermissionError(13, "Permission denied", path)
        return probe(tree, path)

    monkeypatch.setattr(WorkingTree, "is_symlink", is_symlink)
    hw_opens.clear()
    code, path, message, digest = _refusal(lamp_arm)

    assert (code, digest) == ("version.file_changed", sha)
    assert path.startswith(f"{blocked}/")
    assert message.startswith(f"{path} does not read: ")
    assert [opened for opened in hw_opens if f"{blocked}/" in opened] == []


def test_a_version_that_is_no_label_is_refused_before_any_path_is_built_from_it(
    lamp_arm: Path, sealed: str, monkeypatch: pytest.MonkeyPatch, hw_opens: list[str]
) -> None:
    """`../../../peer` would lead out of the project to a link beside it: the reader refuses it as unbuilt, and the
    impact side as unknown, before anything there is probed or opened."""
    version = f"{sealed}/versions/v1"
    build(lamp_arm, sealed_root=sealed)
    peer = lamp_arm.parent / "peer"
    peer.symlink_to(lamp_arm / version, target_is_directory=True)
    record = load_record(lamp_arm)
    probed: list[str] = []
    stat, lstat = os.stat, os.lstat

    def stat_spy(path: Any, *args: Any, **kwargs: Any) -> os.stat_result:
        probed.append(os.fsdecode(path) if isinstance(path, (str, bytes, os.PathLike)) else str(path))
        return stat(path, *args, **kwargs)

    def lstat_spy(path: Any, *args: Any, **kwargs: Any) -> os.stat_result:
        probed.append(os.fsdecode(path) if isinstance(path, (str, bytes, os.PathLike)) else str(path))
        return lstat(path, *args, **kwargs)

    monkeypatch.setattr(os, "stat", stat_spy)
    monkeypatch.setattr(os, "lstat", lstat_spy)
    hw_opens.clear()
    with pytest.raises(BuiltVersionError) as refused:
        read_built_version(lamp_arm, record, "../../../peer", shipped_guidelines=None, legacy_record=True)
    found = version_side(lamp_arm, record, "../../../peer", legacy_record=True)
    monkeypatch.undo()

    assert (refused.value.code, refused.value.path) == ("evidence.version_unbuilt", f"{SEALED_ROOT}/versions")
    assert isinstance(found, NoSide)
    assert [(f.code, f.path) for f in found.findings] == [
        ("impact.version_unknown", f"{LEGACY_ROOT}/versions")
    ]
    assert [path for path in [*probed, *hw_opens] if path.endswith("peer") or "peer/" in path] == []
