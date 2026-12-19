# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The read observer of `storage.inside` (spec 007, FR-045): each file the bounded readers read to the end is told
to the observer installed for the block, with the sha256 of the bytes read, and to no other."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from benchhand_core.storage.inside import (
    FileOverCapError,
    read_regular,
    read_regular_below,
    sha256_regular,
)
from benchhand_core.storage.observed import observing

DATA = b"observed bytes\n"
SHA = hashlib.sha256(DATA).hexdigest()


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    (tmp_path / "a/b").mkdir(parents=True)
    (tmp_path / "a/b/file.txt").write_bytes(DATA)
    return tmp_path


def test_each_reader_tells_the_observer_the_file_and_the_digest_of_the_bytes_it_read(folder: Path) -> None:
    seen: list[tuple[Path, str]] = []
    with observing(lambda path, sha256: seen.append((path, sha256))):
        read_regular(folder / "a/b/file.txt", 100)
        read_regular_below(folder, ("a", "b", "file.txt"), 100)
        sha256_regular(folder / "a/b/file.txt")
    assert seen == [(folder / "a/b/file.txt", SHA)] * 3


def test_a_read_refused_over_its_cap_is_not_told_and_a_read_outside_the_block_is_not_either(
    folder: Path,
) -> None:
    seen: list[tuple[Path, str]] = []
    with observing(lambda path, sha256: seen.append((path, sha256))):
        with pytest.raises(FileOverCapError):
            read_regular(folder / "a/b/file.txt", 3)
    read_regular(folder / "a/b/file.txt", 100)
    assert seen == []
