# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Bundles (spec 003, FR-007, FR-008, FR-067; research R2): assembled in staging, published by one no-replace
rename, never over an existing target. Ports the oracles `Publication.test_publish_seals_a_bundle_and_reuses_an_
identical_one`, `test_publish_refuses_foreign_names_missing_files_and_staging_outside_scratch`,
`test_publish_never_clobbers_an_existing_directory` and `TreeAudit.test_sealed_directories_neither_gain_nor_lose_
files` of `reference/skills/cad-record/tests/test_layout.py`."""

from __future__ import annotations

import ctypes
import errno
import fcntl
import hashlib
import json
import os
import signal
import subprocess
import sys
import textwrap
import threading
import time
from collections.abc import Callable
from pathlib import Path

import pytest
from benchhand_contracts.models.record.bundle_manifest_schema import BundleKind
from benchhand_core.storage import atomic, bundles
from benchhand_core.storage.bundles import (
    BundleRefusedError,
    PublishUnsupportedError,
    StagedBundle,
    assemble_bundle,
    bundles_naming,
    publish_bundle,
    rename_noreplace,
)
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.objects import FilesystemObjectStore, ObjectStoreRefusedError

PNG = b"png\n"
PNG_SHA = hashlib.sha256(PNG).hexdigest()
STEP = b"ISO-10303-21;\n"
STEP_SHA = hashlib.sha256(STEP).hexdigest()
CHECK_PATH = ".benchhand/sealed/checks/v1/LMP-0001"
RENDER_PATH = ".benchhand/sealed/renders/v1/assembly"
VERSION_PATH = ".benchhand/sealed/versions/v1"


@pytest.fixture
def layout(tmp_path: Path) -> ProjectLayout:
    return ProjectLayout(tmp_path.resolve())


@pytest.fixture
def store(layout: ProjectLayout) -> FilesystemObjectStore:
    return FilesystemObjectStore(layout)


def stage(
    layout: ProjectLayout,
    store: FilesystemObjectStore,
    path: str = RENDER_PATH,
    kind: BundleKind = BundleKind.renders,
    files: dict[str, bytes] | None = None,
    **more: object,
) -> StagedBundle:
    return assemble_bundle(layout, store, path=path, kind=kind, files=files or {"iso.png": PNG}, **more)  # type: ignore[arg-type]


def tree(folder: Path) -> dict[str, bytes]:
    return {
        p.relative_to(folder).as_posix(): p.read_bytes() for p in sorted(folder.rglob("*")) if p.is_file()
    }


def refusal(call: Callable[[], object]) -> str:
    with pytest.raises(BundleRefusedError) as raised:
        call()
    return raised.value.code


def test_publish_seals_a_bundle_whole_and_manifest_lists_it(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    """Oracle test_layout.py:281: the manifest names the bundle's path and the sha256 of its files."""
    staged = stage(layout, store, fields={"version": "v1", "version_manifest_sha256": "b" * 64})
    published = publish_bundle(layout, staged)
    assert published == layout.root / RENDER_PATH
    manifest = json.loads((published / "manifest.json").read_text(encoding="utf-8"))
    assert manifest == {
        "files": {"iso.png": PNG_SHA},
        "kind": "renders",
        "path": RENDER_PATH,
        "version": "v1",
        "version_manifest_sha256": "b" * 64,
    }
    assert (published / "iso.png").read_bytes() == PNG
    assert list(layout.staging.iterdir()) == []


def test_a_second_publish_of_identical_bytes_is_refused_and_the_first_stays(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    """Oracle test_layout.py:281, reuse half: the prototype reused an identical bundle; a publish never touches
    one that stands."""
    publish_bundle(layout, stage(layout, store))
    before = tree(layout.root / RENDER_PATH)
    assert refusal(lambda: publish_bundle(layout, stage(layout, store))) == "bundle.exists"
    assert tree(layout.root / RENDER_PATH) == before


def test_binaries_are_linked_from_the_object_store_and_listed(
    layout: ProjectLayout, store: FilesystemObjectStore, tmp_path: Path
) -> None:
    source = tmp_path / "arm.step"
    source.write_bytes(STEP)
    sha256 = store.put(source)
    staged = stage(layout, store, files={"result.json": b"{}"}, binaries={"build/arm.step": sha256})
    published = publish_bundle(layout, staged)
    manifest = json.loads((published / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["files"] == {"build/arm.step": STEP_SHA, "result.json": hashlib.sha256(b"{}").hexdigest()}
    assert manifest["binaries"] == ["build/arm.step"]
    assert os.stat(published / "build/arm.step").st_ino == os.stat(layout.object_file(sha256)).st_ino


def test_a_binary_missing_from_the_store_publishes_nothing(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    code = refusal(lambda: stage(layout, store, binaries={"build/arm.step": STEP_SHA}))
    assert code == "storage.object_unusable"
    assert list(layout.staging.iterdir()) == []


def test_a_reader_never_sees_a_target_without_a_manifest(
    layout: ProjectLayout, store: FilesystemObjectStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[tuple[bool, bool]] = []
    real = bundles.rename_noreplace
    staged = stage(layout, store)

    def spy(src_fd: int, src: str, dst_fd: int, dst: str) -> None:
        seen.append(
            ((layout.staging / src / "manifest.json").is_file(), (layout.root / RENDER_PATH).exists())
        )
        real(src_fd, src, dst_fd, dst)

    monkeypatch.setattr(bundles, "rename_noreplace", spy)
    publish_bundle(layout, staged)
    assert seen == [(True, False)]
    assert (layout.root / RENDER_PATH / "manifest.json").is_file()


def test_publish_onto_a_non_empty_target_is_refused_and_leaves_it(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    """Oracle test_layout.py:466: another writer's folder at the target stays, and the staged files stay too."""
    target = layout.root / RENDER_PATH
    target.mkdir(parents=True)
    (target / "other.png").write_bytes(b"other")
    staged = stage(layout, store)
    assert refusal(lambda: publish_bundle(layout, staged)) == "bundle.exists"
    assert tree(target) == {"other.png": b"other"}
    assert sorted(tree(staged.folder)) == ["iso.png", "manifest.json"]


def test_publish_onto_an_existing_empty_folder_is_refused_and_leaves_it(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    """The case POSIX rename(2) would replace (plan-review S9)."""
    target = layout.root / RENDER_PATH
    target.mkdir(parents=True)
    staged = stage(layout, store)
    assert refusal(lambda: publish_bundle(layout, staged)) == "bundle.exists"
    assert target.is_dir()
    assert list(target.iterdir()) == []
    assert staged.folder.is_dir()


def test_a_version_target_taken_gives_label_taken(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    target = layout.root / ".benchhand/sealed/versions/v1"
    target.mkdir(parents=True)
    staged = stage(layout, store, path=".benchhand/sealed/versions/v1", kind=BundleKind.versions)
    assert refusal(lambda: publish_bundle(layout, staged)) == "version.label_taken"
    assert list(target.iterdir()) == []


def test_a_check_of_a_sealed_version_publishes_under_it_and_a_second_is_refused(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    """FR-067: the version-bound bundle goes to sealed/checks/v1/<S>/, bound to the version by its label and its
    manifest digest; the one standing there stays."""
    sealed = publish_bundle(
        layout, stage(layout, store, VERSION_PATH, BundleKind.versions, fields={"version": "v1"})
    )
    digest = hashlib.sha256((sealed / "manifest.json").read_bytes()).hexdigest()
    first = publish_bundle(
        layout,
        stage(
            layout,
            store,
            CHECK_PATH,
            BundleKind.checks,
            fields={"version": "v1", "version_manifest_sha256": digest},
        ),
    )
    manifest = json.loads((first / "manifest.json").read_text(encoding="utf-8"))
    assert (manifest["version"], manifest["version_manifest_sha256"]) == ("v1", digest)
    before = tree(first)
    sealed_before = tree(sealed)
    second = stage(layout, store, CHECK_PATH, BundleKind.checks, files={"result.json": b"{}"})
    assert refusal(lambda: publish_bundle(layout, second)) == "bundle.exists"
    assert first == layout.root / CHECK_PATH
    assert tree(first) == before
    assert tree(sealed) == sealed_before


def make_unsupported(
    monkeypatch: pytest.MonkeyPatch, target: Path, code: int, calls: list[tuple[object, ...]]
) -> None:
    def failing(src_fd: int, src: bytes, dst_fd: int, dst: bytes) -> int:
        calls.append((src_fd, src, dst_fd, dst))
        (target).mkdir()  # an empty folder made at the target during the attempt
        ctypes.set_errno(code)
        return -1

    monkeypatch.setattr(bundles, "_load", lambda: failing)


@pytest.mark.parametrize("code", [errno.EINVAL, errno.ENOTSUP])
def test_a_file_system_without_the_no_replace_rename_refuses_the_publish(
    layout: ProjectLayout,
    store: FilesystemObjectStore,
    monkeypatch: pytest.MonkeyPatch,
    code: int,
) -> None:
    staged = stage(layout, store)
    target = layout.root / RENDER_PATH
    target.parent.mkdir(parents=True)
    calls: list[tuple[object, ...]] = []
    make_unsupported(monkeypatch, target, code, calls)
    plain: list[str] = []
    for name in ("rename", "replace"):
        monkeypatch.setattr(os, name, lambda *a, **k: plain.append("plain rename"))
    assert refusal(lambda: publish_bundle(layout, staged)) == "storage.publish_unsupported"
    assert plain == []
    assert len(calls) == 1
    assert all(isinstance(calls[0][i], int) for i in (0, 2)), "the rename takes folder handles, never a path"
    assert calls[0][1] == staged.folder.name.encode()
    assert [p.name for p in target.parent.iterdir()] == ["assembly"]
    assert list(target.iterdir()) == []
    assert not list(layout.root.rglob("*.publishing"))
    assert staged.folder.is_dir()


def test_no_call_at_all_refuses_the_publish(
    layout: ProjectLayout, store: FilesystemObjectStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    staged = stage(layout, store)
    monkeypatch.setattr(bundles, "_load", lambda: None)
    with pytest.raises(PublishUnsupportedError) as raised:
        rename_noreplace(0, "a", 0, "b")
    assert raised.value.code == "storage.publish_unsupported"
    assert refusal(lambda: publish_bundle(layout, staged)) == "storage.publish_unsupported"
    assert not (layout.root / RENDER_PATH).exists()


def test_the_primitive_publishes_a_name_once_and_refuses_a_taken_one(tmp_path: Path) -> None:
    """The flow write boundary's use: flow/commits/DR-001/ outside sealed/, and a design/ name only when free."""
    root = tmp_path / "project"
    (root / ".benchhand/flow/commits").mkdir(parents=True)
    (root / "design").mkdir()
    for name, text in (("a", b"first"), ("b", b"second")):
        (root / ".benchhand/flow" / name).mkdir()
        (root / ".benchhand/flow" / name / "decision.json").write_bytes(text)
    source = os.open(root / ".benchhand/flow", os.O_RDONLY | os.O_DIRECTORY)
    commits = os.open(root / ".benchhand/flow/commits", os.O_RDONLY | os.O_DIRECTORY)
    design = os.open(root / "design", os.O_RDONLY | os.O_DIRECTORY)
    try:
        rename_noreplace(source, "a", commits, "DR-001")
        with pytest.raises(FileExistsError):
            rename_noreplace(source, "b", commits, "DR-001")
        (root / "design/free.txt").write_bytes(b"x")
        with pytest.raises(FileExistsError):
            rename_noreplace(source, "b", design, "free.txt")
        rename_noreplace(source, "b", design, "second")
    finally:
        for fd in (source, commits, design):
            os.close(fd)
    assert (root / ".benchhand/flow/commits/DR-001/decision.json").read_bytes() == b"first"
    assert (root / "design/free.txt").read_bytes() == b"x"
    assert (root / "design/second/decision.json").read_bytes() == b"second"


def test_the_primitive_is_called_with_the_platform_rename_and_folder_handles(
    layout: ProjectLayout, store: FilesystemObjectStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[object, ...]] = []
    real = bundles._load()
    assert real is not None

    def spy(src_fd: int, src: bytes, dst_fd: int, dst: bytes) -> int:
        calls.append((type(src_fd), src, type(dst_fd), dst))
        return real(src_fd, src, dst_fd, dst)

    monkeypatch.setattr(bundles, "_load", lambda: spy)
    staged = stage(layout, store)
    publish_bundle(layout, staged)
    assert calls == [(int, staged.folder.name.encode(), int, b"assembly")]


@pytest.mark.parametrize("name", ["manifest.json", "../escape.png"])
def test_a_file_that_is_the_manifest_or_leaves_its_bundle_is_refused_and_nothing_stays(
    layout: ProjectLayout, store: FilesystemObjectStore, name: str
) -> None:
    """Oracle test_layout.py:444: a name that isn't a plain path inside the bundle is refused."""
    assert refusal(lambda: stage(layout, store, files={name: b"x"})) == "storage.path_refused"
    assert list(layout.staging.iterdir()) == []


def test_a_target_outside_sealed_or_a_staged_folder_outside_staging_is_refused(
    layout: ProjectLayout, store: FilesystemObjectStore, tmp_path: Path
) -> None:
    """Oracle test_layout.py:444: staging must be under scratch, and the target under sealed/."""
    assert refusal(lambda: stage(layout, store, path="design/renders/v1/x")) == "storage.path_refused"
    assert (
        refusal(lambda: stage(layout, store, path=".benchhand/sealed/checks/v1/x")) == "storage.path_refused"
    )
    elsewhere = layout.root / "elsewhere"
    elsewhere.mkdir()
    staged = stage(layout, store)
    moved = StagedBundle(elsewhere, staged.path, staged.kind)
    assert refusal(lambda: publish_bundle(layout, moved)) == "storage.path_refused"
    assert not (layout.root / RENDER_PATH).exists()


def test_a_destination_linked_to_a_folder_outside_the_project_is_refused_and_nothing_is_written_there(
    layout: ProjectLayout, store: FilesystemObjectStore, tmp_path: Path
) -> None:
    """FR-063: a renders folder linked to a shared folder outside the project is refused by name."""
    outside = tmp_path.parent / f"{tmp_path.name}-shared"
    outside.mkdir()
    layout.sealed_root.mkdir(parents=True)
    (layout.sealed_root / "renders").symlink_to(outside)
    assert refusal(lambda: stage(layout, store)) == "storage.path_refused"
    assert list(outside.iterdir()) == []
    assert not layout.staging.exists()


def test_assembly_writes_the_manifest_last(
    layout: ProjectLayout, store: FilesystemObjectStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each file is written and synced, then its folder, and the manifest comes last (bhn-ze7o9)."""
    order: list[str] = []
    real_new, real_sync, real_folder = bundles.write_new, atomic._sync, bundles.sync_folder  # noqa: SLF001

    def sync(fd: int) -> None:
        name = _assembly_name(layout, fd)
        real_sync(fd)
        if name is not None and name.endswith(".png"):
            order.append(name)

    monkeypatch.setattr(atomic, "_sync", sync)
    monkeypatch.setattr(bundles, "write_new", lambda p, d: (order.append(p.name), real_new(p, d))[1])
    monkeypatch.setattr(
        bundles, "sync_folder", lambda p: (order.append(f"sync {p.name}/"), real_folder(p))[1]
    )
    stage(layout, store, files={"a.png": b"a", "b.png": b"b"})
    [folder] = [path.name for path in layout.staging.iterdir()]
    synced = sorted(order[1:3])  # the files are synced several at once, in any order
    assert [order[0], *synced, *order[3:]] == [
        "sync staging/",
        "a.png",
        "b.png",
        f"sync {folder}/",
        f"sync {folder}/",
        "manifest.json",
    ]


_WRITE_BACK = "an earlier write-back of this file failed"


def _assembly_name(layout: ProjectLayout, fd: int) -> str | None:
    """The path below its assembly folder of the file or folder open as `fd`, found by its inode; None for one
    outside an assembly."""
    inode = os.fstat(fd).st_ino
    for entry in layout.staging.rglob("*") if layout.staging.is_dir() else ():
        if entry.lstat().st_ino == inode:
            return "/".join(entry.relative_to(layout.staging).parts[1:])
    return None


def _wrote(fd: int) -> bool:
    """Whether `fd` is open for writing."""
    return fcntl.fcntl(fd, fcntl.F_GETFL) & os.O_ACCMODE != os.O_RDONLY


def _write_back_fails(
    layout: ProjectLayout, monkeypatch: pytest.MonkeyPatch, failing: dict[str, Callable[[], None]]
) -> None:
    """Make the sync of each assembly file named in `failing` call its entry, which raises, as a write-back error
    does: on the descriptor that wrote the file. A descriptor opened later syncs without the error, as on Linux,
    where an error already reported, or one from before the open, is never reported to it."""
    real = atomic._sync  # noqa: SLF001 - the one flush every sync goes through

    def sync(fd: int) -> None:
        name = _assembly_name(layout, fd)
        if name in failing and _wrote(fd):
            failing[name]()
        real(fd)

    monkeypatch.setattr(atomic, "_sync", sync)


def test_a_write_back_error_on_one_file_publishes_nothing(
    layout: ProjectLayout, store: FilesystemObjectStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P1 (hbkqab r1): each file is synced on the descriptor that wrote it, where a write-back error is reported,
    so the failure of one leaves no manifest and no bundle."""

    def eio() -> None:
        raise OSError(errno.EIO, _WRITE_BACK)

    _write_back_fails(layout, monkeypatch, {"b.png": eio})
    files = {f"{n}.png": bytes([n]) for n in range(5)} | {"b.png": b"b"}

    with pytest.raises(OSError, match=_WRITE_BACK) as raised:
        publish_bundle(layout, stage(layout, store, files=files))

    assert raised.value.errno == errno.EIO
    assert list(layout.staging.iterdir()) == []
    assert not (layout.root / RENDER_PATH).exists()


def test_of_two_files_that_fail_their_sync_the_first_one_s_failure_raises(
    layout: ProjectLayout, store: FilesystemObjectStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The failure that raises is the first file's in the assembly's order, though the second file fails first."""
    second_failed = threading.Event()

    def first() -> None:
        assert second_failed.wait(10)
        raise OSError(errno.EIO, "the first file's write-back failed")

    def second() -> None:
        second_failed.set()
        raise OSError(errno.EROFS, "the second file's write-back failed")

    _write_back_fails(layout, monkeypatch, {"a.png": first, "b.png": second})

    with pytest.raises(OSError, match="the first file's") as raised:
        stage(layout, store, files={"a.png": b"a", "b.png": b"b"})

    assert raised.value.errno == errno.EIO
    assert list(layout.staging.iterdir()) == []


def test_each_file_in_nested_folders_is_synced_on_its_writer_before_the_manifest_is_written(
    layout: ProjectLayout, store: FilesystemObjectStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every file's sync has returned, and then its folder's, before the manifest is written; the deepest file's
    sync is the slowest. Each event is recorded when the sync returns, not when it starts."""
    done: list[tuple[str, str | None, bool]] = []
    real, real_new = atomic._sync, bundles.write_new  # noqa: SLF001 - the one flush every sync goes through

    def sync(fd: int) -> None:
        name, wrote = _assembly_name(layout, fd), _wrote(fd)
        if name == "x/y/deep.png":
            time.sleep(0.2)  # real time: makes this the slowest sync, so the order of events is under test
        real(fd)
        done.append(("synced", name, wrote))

    monkeypatch.setattr(atomic, "_sync", sync)
    monkeypatch.setattr(
        bundles, "write_new", lambda p, d: (done.append(("manifest", None, True)), real_new(p, d))[1]
    )
    files = {"top.png": b"t", "x/mid.png": b"m", "x/y/deep.png": b"d", "x/y/z.png": b"z"}

    stage(layout, store, files=files)

    manifest = done.index(("manifest", None, True))
    before = done[:manifest]
    for name in files:
        assert ("synced", name, True) in before, name
    for folder, members in {
        "x/y": ("x/y/deep.png", "x/y/z.png"),
        "x": ("x/mid.png",),
        "": ("top.png",),
    }.items():
        synced = [i for i, event in enumerate(before) if event[:2] == ("synced", folder) and not event[2]]
        assert synced, folder
        assert all(before.index(("synced", m, True)) < synced[-1] for m in members), folder


def test_a_full_disk_during_assembly_publishes_nothing(
    layout: ProjectLayout, store: FilesystemObjectStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    sealed = layout.root / ".benchhand/sealed/versions/v1"
    sealed.mkdir(parents=True)
    (sealed / "manifest.json").write_bytes(b"{}")
    before = tree(layout.sealed_root)
    real = atomic._write_all  # noqa: SLF001 - the one write every file goes through
    written: list[int] = []

    def full(fd: int, data: bytes) -> None:
        written.append(fd)
        if len(written) == 2:
            raise OSError(errno.ENOSPC, "No space left on device")
        real(fd, data)

    monkeypatch.setattr(atomic, "_write_all", full)
    assert refusal(lambda: stage(layout, store, files={"a.png": b"a", "b.png": b"b"})) == "storage.disk_full"
    assert list(layout.staging.iterdir()) == []
    assert not (layout.root / RENDER_PATH).exists()
    assert tree(layout.sealed_root) == before


def test_a_cancellation_during_assembly_publishes_nothing(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    asked: list[bool] = []

    def cancelled() -> bool:
        asked.append(True)
        return len(asked) == 2

    code = refusal(lambda: stage(layout, store, files={"a.png": b"a", "b.png": b"b"}, cancelled=cancelled))
    assert code == "storage.cancelled"
    assert list(layout.staging.iterdir()) == []
    assert not layout.sealed_root.exists()


def test_a_process_killed_before_the_rename_leaves_no_target(layout: ProjectLayout) -> None:
    script = textwrap.dedent(
        """
        import os, signal, sys
        from pathlib import Path
        from benchhand_contracts.models.record.bundle_manifest_schema import BundleKind
        from benchhand_core.storage import bundles
        from benchhand_core.storage.layout import ProjectLayout
        from benchhand_core.storage.objects import FilesystemObjectStore

        layout = ProjectLayout(Path(sys.argv[1]))
        staged = bundles.assemble_bundle(
            layout, FilesystemObjectStore(layout), path=sys.argv[2], kind=BundleKind.renders,
            files={"iso.png": b"png\\n"},
        )
        def die(*_args):
            os.kill(os.getpid(), signal.SIGKILL)
        bundles.rename_noreplace = die
        bundles.publish_bundle(layout, staged)
        """
    )
    done = subprocess.run(  # noqa: S603 - the interpreter running these tests, a fixed script
        [sys.executable, "-c", script, str(layout.root), RENDER_PATH],
        capture_output=True,
        timeout=60,
        check=False,
    )
    assert done.returncode == -signal.SIGKILL, done.stderr.decode()
    assert not (layout.root / RENDER_PATH).exists()
    [staged] = list(layout.staging.iterdir())
    assert sorted(tree(staged)) == ["iso.png", "manifest.json"]


def test_bundles_naming_lists_the_bundles_that_name_an_object(
    layout: ProjectLayout, store: FilesystemObjectStore
) -> None:
    publish_bundle(layout, stage(layout, store, CHECK_PATH, BundleKind.checks))
    publish_bundle(layout, stage(layout, store, files={"other.png": b"other"}))
    broken = layout.sealed_root / "motion/v1/x"
    broken.mkdir(parents=True)
    (broken / "manifest.json").write_bytes(b"not json")
    naming = bundles_naming(layout)
    assert naming(PNG_SHA) == [CHECK_PATH]
    assert naming("0" * 64) == []


@pytest.mark.parametrize(
    "manifest",
    [b"not json", b'{"files": {"iso.png": "%s"}, "kind": "nonsense"}' % PNG_SHA.encode(), b'{"files": []}'],
)
def test_a_folder_with_an_invalid_manifest_neither_matches_nor_hides_the_bundles_below_it(
    layout: ProjectLayout, store: FilesystemObjectStore, manifest: bytes
) -> None:
    parent = layout.root / ".benchhand/sealed/renders/v1/outer"
    parent.mkdir(parents=True)
    (parent / "manifest.json").write_bytes(manifest)
    publish_bundle(layout, stage(layout, store, ".benchhand/sealed/renders/v1/outer/inner"))
    assert bundles_naming(layout)(PNG_SHA) == [".benchhand/sealed/renders/v1/outer/inner"]


def test_a_publish_asks_for_a_cancellation_right_before_the_rename(
    layout: ProjectLayout, store: FilesystemObjectStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A cancellation that arrives after assembly publishes nothing and removes the staged folder."""
    staged = stage(layout, store)
    renamed: list[str] = []
    monkeypatch.setattr(bundles, "rename_noreplace", lambda *args: renamed.append("renamed"))
    assert refusal(lambda: publish_bundle(layout, staged, cancelled=lambda: True)) == "storage.cancelled"
    assert renamed == []
    assert not (layout.root / RENDER_PATH).exists()
    assert list(layout.staging.iterdir()) == []


def test_a_cancellation_during_the_manifest_write_publishes_nothing(
    layout: ProjectLayout, store: FilesystemObjectStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    flag: list[bool] = []
    real = bundles.write_new

    def write(path: Path, data: bytes) -> None:
        real(path, data)
        if path.name == "manifest.json":
            flag.append(True)

    monkeypatch.setattr(bundles, "write_new", write)
    assert refusal(lambda: stage(layout, store, cancelled=lambda: bool(flag))) == "storage.cancelled"
    assert list(layout.staging.iterdir()) == []


def test_a_full_disk_creating_the_destination_publishes_nothing_and_removes_staging(
    layout: ProjectLayout, store: FilesystemObjectStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    staged = stage(layout, store)
    real = bundles.make_dirs

    def full(path: Path) -> None:
        if path == layout.root / ".benchhand/sealed/renders/v1":
            raise OSError(errno.ENOSPC, "No space left on device")
        real(path)

    monkeypatch.setattr(bundles, "make_dirs", full)
    assert refusal(lambda: publish_bundle(layout, staged)) == "storage.disk_full"
    assert list(layout.staging.iterdir()) == []


def test_a_full_disk_at_the_rename_publishes_nothing_and_removes_staging(
    layout: ProjectLayout, store: FilesystemObjectStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    staged = stage(layout, store)

    def full(*_args: object) -> None:
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(bundles, "rename_noreplace", full)
    assert refusal(lambda: publish_bundle(layout, staged)) == "storage.disk_full"
    assert not (layout.root / RENDER_PATH).exists()
    assert list(layout.staging.iterdir()) == []


def test_a_linked_binary_is_synced_before_its_folder_and_both_before_the_rename(
    layout: ProjectLayout, store: FilesystemObjectStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "arm.step"
    source.write_bytes(STEP)
    sha256 = store.put(source)
    events: list[tuple[str, str]] = []
    real_file, real_folder, real_rename = bundles.sync_file, bundles.sync_folder, bundles.rename_noreplace
    monkeypatch.setattr(bundles, "sync_file", lambda p: (events.append(("file", p.name)), real_file(p))[1])
    monkeypatch.setattr(
        bundles, "sync_folder", lambda p: (events.append(("folder", p.name)), real_folder(p))[1]
    )
    monkeypatch.setattr(
        bundles, "rename_noreplace", lambda *a: (events.append(("rename", "")), real_rename(*a))[1]
    )
    publish_bundle(layout, stage(layout, store, files={"r.json": b"{}"}, binaries={"build/arm.step": sha256}))
    assert (
        events.index(("file", "arm.step")) < events.index(("folder", "build")) < events.index(("rename", ""))
    )


def test_objects_changed_names_the_bundles_from_the_real_naming(
    layout: ProjectLayout, tmp_path: Path
) -> None:
    source = tmp_path / "iso.png"
    source.write_bytes(PNG)
    store = FilesystemObjectStore(layout, bundles_naming(layout))
    sha256 = store.put(source)
    publish_bundle(layout, stage(layout, store, binaries={"iso.png": sha256}, files={"r.json": b"{}"}))
    layout.object_file(sha256).chmod(0o644)
    layout.object_file(sha256).write_bytes(b"edited")
    with pytest.raises(ObjectStoreRefusedError) as raised:
        store.link_into(sha256, tmp_path / "again.png")
    assert raised.value.finding.code == "objects.changed"
    assert RENDER_PATH in raised.value.finding.message


def test_an_unsealed_bundle_names_no_path_and_sits_in_its_assembly_folder(tmp_path: Path) -> None:
    layout = ProjectLayout(tmp_path.resolve())
    folder = bundles.assemble_unsealed_bundle(
        layout, FilesystemObjectStore(layout), kind=BundleKind.checks, files={"a.txt": b"a"}
    )

    assert folder.parent == layout.staging
    assert json.loads((folder / "manifest.json").read_bytes()) == {
        "files": {"a.txt": "ca978112ca1bbdcafac231b39a23dc4da786eff8147c4e72b9807785afee48bb"},
        "kind": "checks",
    }
