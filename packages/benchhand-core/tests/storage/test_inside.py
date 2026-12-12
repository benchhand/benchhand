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

import pytest
from benchhand_core.storage.inside import (
    FileOverCapError,
    NotRegularFileError,
    PathOutsideRootError,
    inside,
    read_regular,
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
