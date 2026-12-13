# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The object store (spec 003, FR-032 to FR-036, FR-064, SC-005). Oracles:
`reference/skills/cad-model/tests/test_store.py:55` (stored once and linked), `:68` (a link is replaced, never
written through), `:81` (without hard links, a copy), `:104` (a missing object is a miss, and a put stores it again) and
`:136` (a read-only link); `reference/skills/cad-record/tests/test_store.py:103` (stored once, read-only under its
sha256) and `:185` (an object edited in place is never trusted).

The cad-record cases at `:949`, `:977` and `:984` test garbage collection, which bhn-xgdg builds on the project lock;
they are ported there. Pins are history (ADR-0026), so a put leaves no pin to test.
"""

from __future__ import annotations

import errno
import hashlib
import os
import shutil
from pathlib import Path

import pytest
from benchhand_core.storage import objects
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.objects import FilesystemObjectStore, ObjectStore, ObjectStoreRefusedError

STEP = b"ISO-10303-21; one"
STEP_SHA256 = "59ac46a7bf9821751e792109021837cdfe7a5738ba40269a24cd6d97b08252c0"


def _file(folder: Path, name: str, data: bytes) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_bytes(data)
    return path


@pytest.fixture
def layout(tmp_path: Path) -> ProjectLayout:
    return ProjectLayout(tmp_path / "project")


@pytest.fixture
def store(layout: ProjectLayout) -> FilesystemObjectStore:
    return FilesystemObjectStore(layout)


@pytest.fixture
def work(tmp_path: Path) -> Path:
    return tmp_path / "work"


def _plant(layout: ProjectLayout, digest: str, data: bytes) -> Path:
    """An object file whose bytes aren't what its name says."""
    layout.object_files.mkdir(parents=True, exist_ok=True)
    path = layout.object_file(digest)
    path.write_bytes(data)
    return path


def _refuse_links_out_of_the_store(monkeypatch: pytest.MonkeyPatch, layout: ProjectLayout, code: int) -> None:
    """Fail every `os.link` whose new name is outside the store folder, as a link across file systems fails."""
    real = os.link

    def link(source: str | os.PathLike[str], destination: str | os.PathLike[str], **kwargs: object) -> None:
        if Path(destination).parent != layout.object_files:
            raise OSError(code, os.strerror(code))
        real(source, destination, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(os, "link", link)


def test_an_object_is_stored_once_read_only_under_its_sha256_inside_the_project(
    store: FilesystemObjectStore, layout: ProjectLayout, work: Path
) -> None:
    digest = store.put(_file(work, "a.step", STEP))

    stored = layout.root / ".benchhand" / "objects" / "sha256" / STEP_SHA256
    assert digest == STEP_SHA256
    assert stored.read_bytes() == STEP
    assert stored.stat().st_mode & 0o777 == 0o444
    assert layout.object_file(STEP_SHA256) == stored


def test_three_puts_of_the_same_bytes_leave_one_object_and_no_other_file(
    store: FilesystemObjectStore, layout: ProjectLayout, work: Path
) -> None:
    digests = [store.put(_file(work, f"{name}.step", STEP)) for name in ("a", "b", "c")]

    assert digests == [STEP_SHA256] * 3
    assert os.listdir(layout.object_files) == [STEP_SHA256]
    assert layout.object_file(STEP_SHA256).stat().st_nlink == 1
    assert not layout.object_pins.exists()


def test_a_put_leaves_its_source_as_it_was(
    store: FilesystemObjectStore, layout: ProjectLayout, work: Path
) -> None:
    source = _file(work, "a.step", STEP)

    store.put(source)

    assert source.read_bytes() == STEP
    assert not os.path.samefile(source, layout.object_file(STEP_SHA256))


def test_the_filesystem_store_is_an_object_store(layout: ProjectLayout, work: Path) -> None:
    store: ObjectStore = FilesystemObjectStore(layout)  # the protocol a later `store` provider implements

    digest = store.put(_file(work, "a.step", STEP))

    assert (store.has(digest), store.verify(digest)) == (True, True)


def test_the_same_bytes_linked_into_two_bundles_share_the_one_object(
    store: FilesystemObjectStore, layout: ProjectLayout, work: Path
) -> None:
    digest = store.put(_file(work, "a.step", STEP))
    first, second = work / "one" / "TST-0001.step", work / "two" / "TST-0002.step"

    assert store.link_into(digest, first) is True
    assert store.link_into(digest, second) is True

    assert os.path.samefile(first, layout.object_file(digest))
    assert os.path.samefile(second, layout.object_file(digest))
    assert second.stat().st_mode & 0o777 == 0o444
    assert layout.object_file(digest).stat().st_nlink == 3


def test_link_into_replaces_a_link_and_never_writes_through_it(
    store: FilesystemObjectStore, layout: ProjectLayout, work: Path
) -> None:
    old = store.put(_file(work, "old.step", b"v1 bytes"))
    sealed, staged = work / "sealed" / "TST-0001.step", work / "staged" / "TST-0001.step"
    store.link_into(old, sealed)
    store.link_into(old, staged)
    new = store.put(_file(work, "new.step", b"v2 bytes"))

    assert store.link_into(new, staged) is True

    assert (staged.read_bytes(), sealed.read_bytes()) == (b"v2 bytes", b"v1 bytes")
    assert layout.object_file(old).read_bytes() == b"v1 bytes"
    assert sorted(os.listdir(staged.parent)) == ["TST-0001.step"]


@pytest.mark.skipif(os.geteuid() == 0, reason="root writes through read-only modes")
def test_a_linked_object_cannot_be_rewritten_through_its_bundle_path(
    store: FilesystemObjectStore, layout: ProjectLayout, work: Path
) -> None:
    digest = store.put(_file(work, "a.step", b"v1 geometry"))
    sealed = work / "sealed" / "TST-0001.step"
    store.link_into(digest, sealed)

    with pytest.raises(PermissionError):
        sealed.write_bytes(b"v2 geometry")

    assert layout.object_file(digest).read_bytes() == b"v1 geometry"


@pytest.mark.parametrize("code", [errno.EXDEV, errno.EPERM, errno.EMLINK, errno.ENOTSUP, errno.EOPNOTSUPP])
def test_when_a_link_fails_link_into_copies_the_bytes_and_the_copy_hashes_to_the_name(
    store: FilesystemObjectStore,
    layout: ProjectLayout,
    work: Path,
    monkeypatch: pytest.MonkeyPatch,
    code: int,
) -> None:
    digest = store.put(_file(work, "a.step", STEP))
    target = work / "bundle" / "TST-0001.step"
    _refuse_links_out_of_the_store(monkeypatch, layout, code)

    assert store.link_into(digest, target) is True

    assert hashlib.sha256(target.read_bytes()).hexdigest() == (
        "59ac46a7bf9821751e792109021837cdfe7a5738ba40269a24cd6d97b08252c0"
    )
    assert not os.path.samefile(target, layout.object_file(digest))
    assert target.stat().st_mode & 0o777 == 0o444
    assert sorted(os.listdir(target.parent)) == ["TST-0001.step"]


def test_a_link_error_that_is_not_a_missing_link_feature_is_not_swallowed(
    store: FilesystemObjectStore, layout: ProjectLayout, work: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    digest = store.put(_file(work, "a.step", STEP))
    _refuse_links_out_of_the_store(monkeypatch, layout, errno.EACCES)

    with pytest.raises(PermissionError):
        store.link_into(digest, work / "bundle" / "TST-0001.step")

    assert os.listdir(work / "bundle") == []


_EDITS = {
    "another size": (b"UNV", b"EDITED", "4172242557470abb32b4ef41a03f55b43b0c33335b3b92429d4ce1d6836090b7"),
    "the same size, mtime put back (#245)": (
        b"VNU",
        b"XYZ",
        "03b91ee992514a01ff9b0f5dd922f8d897aa3b6535be41eb00fd704261e5fa66",
    ),
}


@pytest.mark.parametrize("links", ["hard links", "copy fallback"])
@pytest.mark.parametrize("case", list(_EDITS))
def test_an_object_edited_in_place_is_never_placed_in_a_bundle(
    layout: ProjectLayout, work: Path, monkeypatch: pytest.MonkeyPatch, links: str, case: str
) -> None:
    """Oracle `reference/skills/cad-record/tests/test_store.py:185`: place refuses an object edited in place."""
    store = FilesystemObjectStore(layout, lambda _sha256: ["sealed/versions/v1"])
    data, edited, name = _EDITS[case]
    digest = store.put(_file(work, "a.unv", data))
    assert digest == name
    path = layout.object_file(digest)
    checked = path.stat()
    path.chmod(0o644)
    path.write_bytes(edited)  # an honest mistake: a tool writes through the object
    os.utime(path, ns=(checked.st_atime_ns, checked.st_mtime_ns))
    if links == "copy fallback":
        _refuse_links_out_of_the_store(monkeypatch, layout, errno.EXDEV)
    target = _file(work / "bundle", "TST-0001.unv", b"earlier bundle bytes")

    with pytest.raises(ObjectStoreRefusedError) as caught:
        store.link_into(digest, target)

    finding = caught.value.finding
    assert finding.code == "objects.changed"
    assert (
        finding.message == f"The object {name} no longer matches its name. It is named by sealed/versions/v1."
    )
    assert target.read_bytes() == b"earlier bundle bytes"
    assert os.listdir(target.parent) == ["TST-0001.unv"]


def test_a_failed_rename_into_a_bundle_leaves_the_old_target_and_removes_the_temporary_file(
    store: FilesystemObjectStore, work: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    digest = store.put(_file(work, "a.step", STEP))
    target = _file(work / "bundle", "TST-0001.step", b"old bytes")

    def fail(source: object, destination: object) -> None:
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(os, "replace", fail)

    with pytest.raises(ObjectStoreRefusedError) as caught:
        store.link_into(digest, target)

    assert caught.value.finding.code == "storage.disk_full"
    assert target.read_bytes() == b"old bytes"
    assert os.listdir(target.parent) == ["TST-0001.step"]


@pytest.mark.parametrize("code", [errno.ENOSPC, errno.EDQUOT])
def test_a_folder_sync_that_finds_the_disk_full_removes_the_object_name_this_put_made(
    store: FilesystemObjectStore,
    layout: ProjectLayout,
    work: Path,
    monkeypatch: pytest.MonkeyPatch,
    code: int,
) -> None:
    def fail(folder: Path) -> None:
        raise OSError(code, os.strerror(code))

    monkeypatch.setattr(objects, "sync_folder", fail)

    with pytest.raises(ObjectStoreRefusedError) as caught:
        store.put(_file(work, "a.step", STEP))

    assert caught.value.finding.code == "storage.disk_full"
    assert os.listdir(layout.object_files) == []


def test_a_failed_folder_sync_never_removes_an_object_that_was_already_there(
    store: FilesystemObjectStore, layout: ProjectLayout, work: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store.put(_file(work, "a.step", STEP))

    def fail(folder: Path) -> None:
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(objects, "sync_folder", fail)

    assert store.put(_file(work, "b.step", STEP)) == STEP_SHA256  # a hit syncs nothing

    assert layout.object_file(STEP_SHA256).read_bytes() == STEP


def test_a_folder_sync_failure_other_than_a_full_disk_keeps_the_object_and_raises(
    store: FilesystemObjectStore, layout: ProjectLayout, work: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(folder: Path) -> None:
        raise OSError(errno.EIO, "Input/output error")

    monkeypatch.setattr(objects, "sync_folder", fail)

    with pytest.raises(OSError, match="Input/output error"):
        store.put(_file(work, "a.step", STEP))

    assert layout.object_file(STEP_SHA256).read_bytes() == STEP


def test_an_object_and_a_bundle_copy_are_0444_under_umask_077(
    store: FilesystemObjectStore,
    layout: ProjectLayout,
    work: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    previous = os.umask(0o077)
    try:
        digest = store.put(_file(work, "a.step", STEP))
        _refuse_links_out_of_the_store(monkeypatch, layout, errno.EXDEV)
        copied = work / "bundle" / "TST-0001.step"
        store.link_into(digest, copied)
    finally:
        os.umask(previous)

    assert layout.object_file(digest).stat().st_mode & 0o777 == 0o444
    assert copied.stat().st_mode & 0o777 == 0o444


def test_a_missing_object_is_a_miss_for_link_into_and_a_put_stores_it_again(
    store: FilesystemObjectStore, layout: ProjectLayout, work: Path
) -> None:
    source = _file(work, "a.step", b"geometry")
    digest = store.put(source)
    layout.object_file(digest).unlink()
    target = work / "bundle" / "TST-0001.step"

    assert store.link_into(digest, target) is False
    assert not target.parent.exists()
    assert store.has(digest) is False

    assert store.put(source) == digest
    assert store.link_into(digest, target) is True
    assert target.read_bytes() == b"geometry"


def test_verify_rehashes_the_bytes_so_an_edit_in_place_is_never_trusted(
    store: FilesystemObjectStore, layout: ProjectLayout, work: Path
) -> None:
    edits = {"another size": (b"UNV", b"EDITED"), "same size, mtime put back": (b"VNU", b"XYZ")}
    for case, (data, edited) in edits.items():
        digest = store.put(_file(work, f"{case}.unv", data))
        assert store.verify(digest) is True
        path = layout.object_file(digest)
        checked = path.stat()
        path.chmod(0o644)
        path.write_bytes(edited)
        os.utime(path, ns=(checked.st_atime_ns, checked.st_mtime_ns))

        assert store.verify(digest) is False, case
        assert store.has(digest) is True, case


def test_has_and_verify_are_false_for_an_absent_object_and_a_malformed_digest(
    store: FilesystemObjectStore, work: Path
) -> None:
    for digest in ("0" * 64, "../sha256", "ABC", ""):
        assert store.has(digest) is False
        assert store.verify(digest) is False
        assert store.link_into(digest, work / "x.step") is False
    assert not work.exists()


def test_a_put_onto_a_planted_object_with_other_bytes_is_refused_naming_every_bundle(
    layout: ProjectLayout, work: Path
) -> None:
    store = FilesystemObjectStore(layout, lambda _sha256: ["sealed/versions/v1", "sealed/versions/v2\nx"])
    planted = _plant(layout, STEP_SHA256, b"not the step file")

    with pytest.raises(ObjectStoreRefusedError) as caught:
        store.put(_file(work, "a.step", STEP))

    finding = caught.value.finding
    assert finding.code == "objects.changed"
    assert finding.message == (
        "The object 59ac46a7bf9821751e792109021837cdfe7a5738ba40269a24cd6d97b08252c0 no longer matches its name. "
        "It is named by sealed/versions/v1, sealed/versions/v2\\x0ax."
    )
    assert planted.read_bytes() == b"not the step file"
    assert os.listdir(layout.object_files) == [STEP_SHA256]


def test_a_put_onto_a_link_to_nowhere_is_refused_as_changed(layout: ProjectLayout, work: Path) -> None:
    layout.object_files.mkdir(parents=True)
    layout.object_file(STEP_SHA256).symlink_to(work / "gone")

    with pytest.raises(ObjectStoreRefusedError) as caught:
        FilesystemObjectStore(layout).put(_file(work, "a.step", STEP))

    assert caught.value.finding.code == "objects.changed"
    assert caught.value.finding.message == (
        "The object 59ac46a7bf9821751e792109021837cdfe7a5738ba40269a24cd6d97b08252c0 no longer matches its name. "
        "It is named by no bundle."
    )


def test_a_put_that_finds_the_same_bytes_already_there_keeps_the_stored_inode(
    store: FilesystemObjectStore, layout: ProjectLayout, work: Path
) -> None:
    store.put(_file(work, "a.step", STEP))
    before = layout.object_file(STEP_SHA256).stat()

    assert store.put(_file(work, "b.step", STEP)) == STEP_SHA256

    assert layout.object_file(STEP_SHA256).stat().st_ino == before.st_ino
    assert os.listdir(layout.object_files) == [STEP_SHA256]


@pytest.mark.parametrize("code", [errno.ENOSPC, errno.EDQUOT])
def test_a_full_disk_during_a_put_gives_storage_disk_full_and_leaves_no_object_or_temporary_file(
    store: FilesystemObjectStore,
    layout: ProjectLayout,
    work: Path,
    monkeypatch: pytest.MonkeyPatch,
    code: int,
) -> None:
    source = _file(work, "a.step", STEP * 1024)

    def half_then_fail(reader: object, writer: object) -> None:
        writer.write(STEP)  # type: ignore[attr-defined]
        writer.flush()  # type: ignore[attr-defined]
        raise OSError(code, os.strerror(code))

    monkeypatch.setattr(shutil, "copyfileobj", half_then_fail)

    with pytest.raises(ObjectStoreRefusedError) as caught:
        store.put(source)

    assert caught.value.finding.code == "storage.disk_full"
    assert caught.value.finding.action == "Free disk space, then retry."
    assert os.listdir(layout.object_files) == []


def test_a_full_disk_while_copying_into_a_bundle_gives_storage_disk_full_and_leaves_nothing(
    store: FilesystemObjectStore, layout: ProjectLayout, work: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    digest = store.put(_file(work, "a.step", STEP))
    target = work / "bundle" / "TST-0001.step"
    _refuse_links_out_of_the_store(monkeypatch, layout, errno.EXDEV)

    def fail(reader: object, writer: object) -> None:
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(shutil, "copyfileobj", fail)

    with pytest.raises(ObjectStoreRefusedError) as caught:
        store.link_into(digest, target)

    assert caught.value.finding.code == "storage.disk_full"
    assert os.listdir(target.parent) == []


def test_a_source_that_is_not_a_regular_file_is_refused_and_leaves_no_temporary_file(
    store: FilesystemObjectStore, layout: ProjectLayout, work: Path
) -> None:
    work.mkdir()

    with pytest.raises(objects.NotRegularFileError):
        store.put(work)

    assert os.listdir(layout.object_files) == []
