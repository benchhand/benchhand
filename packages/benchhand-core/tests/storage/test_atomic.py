# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Atomic writes and durable folder creation (spec 003, FR-064; ADR-0026 decision 2): a crash or a full disk before
the rename leaves the old bytes and no temporary file, and every folder made is synced into its parent."""

from __future__ import annotations

import errno
import os
import subprocess
import sys
from pathlib import Path

import pytest
from benchhand_core.storage import atomic

Event = tuple[str, tuple[int, int]]


def _traced(monkeypatch: pytest.MonkeyPatch) -> list[Event]:
    """One trace, in order, of every sync `atomic` makes from now on and every rename into place, each with the
    (device, inode) of the file or folder synced or the file renamed."""
    trace: list[Event] = []
    real_sync, real_replace = atomic._sync, os.replace

    def sync(fd: int) -> None:
        status = os.fstat(fd)
        trace.append(("sync", (status.st_dev, status.st_ino)))
        real_sync(fd)

    def replace(source: Path, destination: Path) -> None:
        trace.append(("rename", _identity(Path(source))))
        real_replace(source, destination)

    monkeypatch.setattr(atomic, "_sync", sync)
    monkeypatch.setattr(atomic.os, "replace", replace)
    return trace


def _identity(path: Path) -> tuple[int, int]:
    status = path.stat()
    return status.st_dev, status.st_ino


def _failing_write(monkeypatch: pytest.MonkeyPatch, failure: BaseException) -> None:
    """Make the next write land half its bytes in the temporary file, then fail with `failure`."""
    real = atomic._write_all

    def half_then_fail(fd: int, data: bytes) -> None:
        real(fd, data[: len(data) // 2])
        raise failure

    monkeypatch.setattr(atomic, "_write_all", half_then_fail)


def test_a_write_replaces_the_file_whole_and_keeps_its_mode(tmp_path: Path) -> None:
    target = tmp_path / "product.yaml"
    target.write_bytes(b"old\n")
    target.chmod(0o640)

    atomic.write_atomic(target, b"new\n")

    assert target.read_bytes() == b"new\n"
    assert target.stat().st_mode & 0o777 == 0o640
    assert sorted(os.listdir(tmp_path)) == ["product.yaml"]


_DIES_MID_WRITE = """
import os, sys
from pathlib import Path

from benchhand_core.storage import atomic

real = atomic._write_all


def half_then_die(fd, data):
    real(fd, data[: len(data) // 2])
    os._exit(9)  # the process dies here: no cleanup runs


atomic._write_all = half_then_die
atomic.write_atomic(Path(sys.argv[1]), b"new bytes that never land whole\\n" * 64)
"""
"""A writer process that dies, without unwinding, once half the new bytes are in the temporary file."""


def test_a_crash_before_the_rename_keeps_the_old_bytes(tmp_path: Path) -> None:
    """The writer process dies with half the new bytes in the temporary file: the target still holds every old
    byte, and only the temporary file is left beside it."""
    target = tmp_path / "product.yaml"
    target.write_bytes(b"old bytes that must survive\n")

    died = subprocess.run([sys.executable, "-c", _DIES_MID_WRITE, str(target)], check=False, timeout=60)

    assert died.returncode == 9
    assert target.read_bytes() == b"old bytes that must survive\n"
    [left] = [name for name in os.listdir(tmp_path) if name != target.name]
    assert left.startswith(".product.yaml.") and left.endswith(".tmp")


@pytest.mark.parametrize("existing", [True, False], ids=["replace", "create"])
def test_a_full_disk_publishes_nothing_and_removes_the_temporary_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, existing: bool
) -> None:
    target = tmp_path / "build.json"
    if existing:
        target.write_bytes(b"{}\n")
    _failing_write(monkeypatch, OSError(errno.ENOSPC, "No space left on device"))

    with pytest.raises(OSError) as caught:
        atomic.write_atomic(target, b'{"big": true}\n' * 1024)

    assert caught.value.errno == errno.ENOSPC
    assert sorted(os.listdir(tmp_path)) == (["build.json"] if existing else [])
    assert not existing or target.read_bytes() == b"{}\n"


def test_a_write_syncs_the_file_before_the_rename_and_the_folder_after(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "manifest.json"
    target.write_bytes(b"old\n")
    trace = _traced(monkeypatch)

    atomic.write_atomic(target, b"new\n")

    written = _identity(target)  # the temporary file, now at the target's name
    assert trace == [("sync", written), ("rename", written), ("sync", _identity(tmp_path))]


def test_make_dirs_syncs_the_parent_of_each_folder_it_creates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Three missing levels below an existing folder: each is created top down, and its parent is synced before
    the next level goes into it, so no crash keeps a deeper folder and loses the entry of one above it."""
    trace = _traced(monkeypatch)
    made = tmp_path / "staging" / "job-1" / "results"

    atomic.make_dirs(made)

    assert made.is_dir()
    assert trace == [
        ("sync", _identity(tmp_path)),
        ("sync", _identity(tmp_path / "staging")),
        ("sync", _identity(tmp_path / "staging" / "job-1")),
    ]


def test_make_dirs_syncs_nothing_when_the_folder_exists(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    trace = _traced(monkeypatch)

    atomic.make_dirs(tmp_path)

    assert trace == []


def test_make_dirs_refuses_a_file_at_the_folder_s_name(tmp_path: Path) -> None:
    """PR #226 review r1, P2: a file where the folder goes is no folder, so it raises, and the file stands."""
    leaf = tmp_path / "staging"
    leaf.write_bytes(b"not a folder\n")

    with pytest.raises(FileExistsError):
        atomic.make_dirs(leaf / "job-1")
    with pytest.raises(FileExistsError):
        atomic.make_dirs(leaf)

    assert leaf.read_bytes() == b"not a folder\n"


def test_make_dirs_accepts_a_folder_another_process_made_first(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Another process makes the folder between the check and the mkdir: the folder it made is taken as is."""
    made = tmp_path / "staging"
    real_mkdir = Path.mkdir

    def raced(path: Path, *args: object, **kwargs: object) -> None:
        real_mkdir(path)
        raise FileExistsError(errno.EEXIST, "File exists", str(path))

    monkeypatch.setattr(Path, "mkdir", raced)
    atomic.make_dirs(made)

    assert made.is_dir()


def test_a_before_replace_hook_that_raises_publishes_nothing_and_removes_the_temporary_file(
    tmp_path: Path,
) -> None:
    target = tmp_path / "target.txt"
    target.write_bytes(b"old\n")

    def refuse() -> None:
        raise RuntimeError("refused")

    with pytest.raises(RuntimeError, match="refused"):
        atomic.write_atomic(target, b"new\n", before_replace=refuse)
    assert target.read_bytes() == b"old\n"
    assert [entry.name for entry in tmp_path.iterdir()] == ["target.txt"]


def test_the_before_replace_hook_runs_after_the_temporary_file_is_synced_and_before_the_rename(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "target.txt"
    target.write_bytes(b"old\n")
    seen: list[bytes] = []

    def hook() -> None:
        (temporary,) = [entry for entry in tmp_path.iterdir() if entry.name.endswith(".tmp")]
        seen.extend([temporary.read_bytes(), target.read_bytes()])

    atomic.write_atomic(target, b"new\n", before_replace=hook)
    assert seen == [b"new\n", b"old\n"]
    assert target.read_bytes() == b"new\n"


def test_a_failed_folder_sync_after_the_rename_raises_the_published_sync_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "target.txt"
    target.write_bytes(b"old\n")

    def failing(folder: Path) -> None:
        raise OSError(errno.EIO, "I/O error")

    monkeypatch.setattr(atomic, "sync_folder", failing)
    with pytest.raises(atomic.PublishedSyncError) as caught:
        atomic.write_atomic(target, b"new\n")
    assert isinstance(caught.value, OSError)
    assert caught.value.errno == errno.EIO
    assert target.read_bytes() == b"new\n"


def test_create_synced_files_writes_each_file_and_raises_the_first_failure(tmp_path: Path) -> None:
    """bhn-ze7o9: the assembly writes and syncs its files several at once; a file that can't be made still fails
    it, and no file after it is started."""
    present = [tmp_path / f"f{index}" for index in range(20)]
    atomic.create_synced_files((path, path.name.encode()) for path in present)
    assert [path.read_bytes() for path in present] == [path.name.encode() for path in present]

    later = [tmp_path / f"later{index}" for index in range(20)]
    with pytest.raises(FileExistsError):
        atomic.create_synced_files((path, b"x") for path in [present[0], *later])
    assert sum(path.exists() for path in later) < len(later)


_FAKE_FULLFSYNC = 51  # F_FULLFSYNC's value on macOS; set on any platform so the macOS path runs


@pytest.mark.parametrize("code", [errno.EIO, errno.ENOSPC])
def test_a_full_sync_that_fails_raises_instead_of_falling_back_to_fsync(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: int
) -> None:
    """A real F_FULLFSYNC failure is the sync's failure: plain fsync doesn't flush a macOS drive's cache, so
    falling back to it would report bytes durable that may not be."""
    fsyncs: list[int] = []
    monkeypatch.setattr(atomic.fcntl, "F_FULLFSYNC", _FAKE_FULLFSYNC, raising=False)

    def fcntl(fd: int, command: int, *args: object) -> int:
        assert command == _FAKE_FULLFSYNC
        raise OSError(code, os.strerror(code))

    monkeypatch.setattr(atomic.fcntl, "fcntl", fcntl)
    monkeypatch.setattr(atomic.os, "fsync", fsyncs.append)
    with pytest.raises(OSError) as raised:
        atomic.create_synced_files([(tmp_path / "a.bin", b"a")])
    assert raised.value.errno == code
    assert fsyncs == []


def test_a_file_system_without_full_sync_falls_back_to_fsync(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fsyncs: list[int] = []
    monkeypatch.setattr(atomic.fcntl, "F_FULLFSYNC", _FAKE_FULLFSYNC, raising=False)

    def fcntl(fd: int, command: int, *args: object) -> int:
        raise OSError(errno.ENOTSUP, os.strerror(errno.ENOTSUP))

    monkeypatch.setattr(atomic.fcntl, "fcntl", fcntl)
    monkeypatch.setattr(atomic.os, "fsync", fsyncs.append)
    atomic.create_synced_files([(tmp_path / "a.bin", b"a")])
    assert len(fsyncs) == 1
    assert (tmp_path / "a.bin").read_bytes() == b"a"


def _tracked_closes(monkeypatch: pytest.MonkeyPatch, root: Path, fail_at: int) -> list[int]:
    """Track each close of a descriptor opened under `root`, and fail the `fail_at`-th of them after closing it."""
    real_open, real_close = os.open, os.close
    ours: set[int] = set()
    closed: list[int] = []

    def opener(path: object, *args: object, **kwargs: object) -> int:
        fd = real_open(path, *args, **kwargs)  # type: ignore[arg-type]
        if Path(str(path)).is_relative_to(root):
            ours.add(fd)
        return fd

    def close(fd: int) -> None:
        real_close(fd)
        if fd in ours:
            ours.discard(fd)
            closed.append(fd)
            if len(closed) == fail_at:
                raise OSError(errno.EBADF, "close failed")

    monkeypatch.setattr(atomic.os, "open", opener)
    monkeypatch.setattr(atomic.os, "close", close)
    return closed


def test_a_close_error_closes_every_other_descriptor_and_keeps_the_first_sync_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_sync = atomic._sync

    def sync(fd: int) -> None:  # the second file's sync fails; the syncs run at once, so it is picked by name
        real_sync(fd)
        if os.fstat(fd).st_ino == (tmp_path / "1.bin").stat().st_ino:
            raise OSError(errno.EIO, "sync failed")

    closed = _tracked_closes(monkeypatch, tmp_path, fail_at=1)
    monkeypatch.setattr(atomic, "_sync", sync)
    with pytest.raises(OSError) as raised:
        atomic.create_synced_files([(tmp_path / f"{n}.bin", b"x") for n in range(3)])
    assert raised.value.errno == errno.EIO
    assert len(closed) == 3


def test_a_close_error_alone_is_raised(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    closed = _tracked_closes(monkeypatch, tmp_path, fail_at=2)
    with pytest.raises(OSError) as raised:
        atomic.create_synced_files([(tmp_path / f"{n}.bin", b"x") for n in range(3)])
    assert raised.value.errno == errno.EBADF
    assert len(closed) == 3
