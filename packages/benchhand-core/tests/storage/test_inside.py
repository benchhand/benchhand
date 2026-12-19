# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Containment and bounded regular-file reads (spec 003, FR-063; spec 005, FR-080; ADR-0026 decision 2): a path
that resolves outside its root, a FIFO and a file over its cap are each refused with a named error."""

from __future__ import annotations

import hashlib
import os
import threading
from pathlib import Path
from typing import Any

import pytest
from benchhand_core.storage.inside import (
    FileOverCapError,
    LinkedFolderError,
    NotRegularFileError,
    PathOutsideRootError,
    inside,
    read_regular,
    read_regular_below,
    sha256_regular,
)

WAIT = 10  # seconds: the most the FIFO read may take before it counts as hung


@pytest.fixture
def root(tmp_path: Path) -> Path:
    project = tmp_path / "project"
    (project / "design").mkdir(parents=True)
    (project / "design" / "product.yaml").write_bytes(b"record_version: 3\n")
    (tmp_path / "outside.yaml").write_bytes(b"outside: true\n")
    return project


def test_a_path_inside_the_root_resolves_and_reads(root: Path) -> None:
    path = inside(root, "design/product.yaml")

    assert path == (root / "design" / "product.yaml").resolve()
    assert read_regular(path, 64) == b"record_version: 3\n"


@pytest.mark.parametrize("escape", ["../outside.yaml", "design/../../outside.yaml", "/etc/hosts", "link"])
def test_a_path_that_resolves_outside_the_root_is_refused(root: Path, escape: str) -> None:
    (root / "link").symlink_to(root.parent / "outside.yaml")

    with pytest.raises(PathOutsideRootError) as caught:
        inside(root, escape)

    assert caught.value.relative == escape


def test_a_link_that_stays_inside_the_root_is_followed(root: Path) -> None:
    (root / "alias.yaml").symlink_to(root / "design" / "product.yaml")

    assert read_regular(inside(root, "alias.yaml"), 64) == b"record_version: 3\n"


def test_a_fifo_is_refused_without_blocking(root: Path) -> None:
    """No writer ever opens the FIFO, so a read that opened it without O_NONBLOCK would hang: the read runs in a
    thread, bounded by WAIT, and a hung one is let go by opening the FIFO's write end."""
    fifo = root / "design" / "pipe.yaml"
    os.mkfifo(fifo)
    raised: list[BaseException] = []

    def read() -> None:
        try:
            read_regular(inside(root, "design/pipe.yaml"), 64)
        except BaseException as failure:  # handed to the test, which asserts on it
            raised.append(failure)

    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    reader.join(WAIT)
    hung = reader.is_alive()
    if hung:
        os.close(os.open(fifo, os.O_WRONLY | os.O_NONBLOCK))
        reader.join(WAIT)

    assert not hung
    assert len(raised) == 1 and isinstance(raised[0], NotRegularFileError)


def test_a_folder_is_refused(root: Path) -> None:
    with pytest.raises(NotRegularFileError):
        read_regular(inside(root, "design"), 64)


def test_a_file_over_its_cap_is_refused_and_one_at_the_cap_reads(root: Path) -> None:
    path = inside(root, "design/product.yaml")
    size = path.stat().st_size

    assert read_regular(path, size) == b"record_version: 3\n"
    with pytest.raises(FileOverCapError) as caught:
        read_regular(path, size - 1)
    assert caught.value.cap == size - 1


def test_an_absent_file_is_not_found(root: Path) -> None:
    with pytest.raises(FileNotFoundError):
        read_regular(inside(root, "design/absent.yaml"), 64)


def test_a_regular_file_is_digested_whatever_its_size_and_a_fifo_or_folder_is_refused(root: Path) -> None:
    path = root / "design" / "product.yaml"
    assert sha256_regular(path) == hashlib.sha256(b"record_version: 3\n").hexdigest()
    os.mkfifo(root / "pipe")
    with pytest.raises(NotRegularFileError):
        sha256_regular(root / "pipe")
    with pytest.raises(NotRegularFileError):
        sha256_regular(root / "design")
    with pytest.raises(FileNotFoundError):
        sha256_regular(root / "absent")


def opened(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The name of every path `os.open` is called with from now on; each call still runs."""
    names: list[str] = []
    real = os.open

    def recording(path: Any, *args: Any, **kwargs: Any) -> int:
        names.append(Path(os.fsdecode(path)).name)
        return real(path, *args, **kwargs)

    monkeypatch.setattr(os, "open", recording)
    return names


def test_a_fifo_or_a_link_to_a_device_is_refused_before_it_is_opened(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    os.mkfifo(root / "design" / "pipe.yaml")
    (root / "design" / "zero.yaml").symlink_to("/dev/zero")
    names = opened(monkeypatch)

    for name in ("pipe.yaml", "zero.yaml"):
        with pytest.raises(NotRegularFileError):
            read_regular(root / "design" / name, 64)
        with pytest.raises(NotRegularFileError):
            sha256_regular(root / "design" / name)
        with pytest.raises(NotRegularFileError):
            read_regular_below(root / "design", [name], 64)

    assert names == ["design", "design"] and {"pipe.yaml", "zero.yaml", "zero"}.isdisjoint(names)


def test_below_a_real_folder_a_nested_file_reads_and_its_cap_holds(root: Path) -> None:
    (root / "design" / "parts" / "LMP-0001").mkdir(parents=True)
    (root / "design" / "parts" / "LMP-0001" / "part.yaml").write_bytes(b"pn: LMP-0001\n")
    parts = ["parts", "LMP-0001", "part.yaml"]

    assert read_regular_below(root / "design", parts, 64) == b"pn: LMP-0001\n"
    with pytest.raises(FileOverCapError):
        read_regular_below(root / "design", parts, 4)
    with pytest.raises(FileNotFoundError):
        read_regular_below(root / "design", ["parts", "absent.yaml"], 64)
    with pytest.raises(NotRegularFileError):
        read_regular_below(root / "design", [], 64)


def test_below_a_folder_a_linked_component_is_refused_and_nothing_below_it_is_opened(
    root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "part.yaml").write_bytes(b"outside: true\n")
    (root / "design" / "parts").symlink_to(elsewhere, target_is_directory=True)
    (root / "design" / "alias.yaml").symlink_to("product.yaml")
    names = opened(monkeypatch)

    with pytest.raises(OSError) as caught:
        read_regular_below(root / "design", ["parts", "part.yaml"], 64)
    assert not isinstance(caught.value, FileNotFoundError)
    with pytest.raises(NotRegularFileError):
        read_regular_below(root / "design", ["alias.yaml"], 64)

    assert "part.yaml" not in names and "alias.yaml" not in names


def test_a_folder_that_is_a_link_is_refused_below(root: Path) -> None:
    (root / "linked").symlink_to(root / "design", target_is_directory=True)

    with pytest.raises(LinkedFolderError):
        read_regular_below(root / "linked", ["product.yaml"], 64)


@pytest.mark.skipif(not hasattr(os, "O_PATH"), reason="search-only folder descriptors need O_PATH (Linux)")
@pytest.mark.skipif(
    hasattr(os, "geteuid") and os.geteuid() == 0, reason="root bypasses folder read permission"
)
def test_a_search_only_folder_still_gives_its_readable_leaf(root: Path) -> None:
    folder = root / "design" / "parts"
    folder.mkdir()
    (folder / "part.yaml").write_bytes(b"pn: LMP-0001\n")
    root.joinpath("design").chmod(0o311)  # search without read, on the folder opened first
    folder.chmod(0o311)  # and on a nested one
    try:
        with pytest.raises(PermissionError):
            os.listdir(folder)  # the folder really is unlistable here
        assert read_regular_below(root / "design", ["parts", "part.yaml"], 64) == b"pn: LMP-0001\n"
    finally:
        root.joinpath("design").chmod(0o755)
        folder.chmod(0o755)
