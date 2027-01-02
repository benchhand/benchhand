# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The bound of the walk for documents a save leaves out (bead bhn-lnuka; PR #1820 review, save bounds): a walk that
reaches :data:`~benchhand_core.project.uncaptured.SCAN_ENTRIES_CAP` says its look is incomplete, whether or not it
found a document first, and never reads a folder past the cap."""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pygit2
import pytest
from benchhand_core.project import uncaptured
from benchhand_core.project.uncaptured import DOCUMENTS_LEFT_OUT, left_out_documents

CAP = 5


@pytest.fixture
def folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(uncaptured, "SCAN_ENTRIES_CAP", CAP)
    pygit2.init_repository(str(tmp_path))
    return tmp_path


def _left_out(folder: Path) -> str | None:
    found = left_out_documents(pygit2.Repository(str(folder)), folder, ".", ())
    if found is None:
        return None
    assert found.code == DOCUMENTS_LEFT_OUT
    return found.message


def test_a_walk_that_stops_before_any_document_says_its_look_is_incomplete(folder: Path) -> None:
    for number in range(CAP + 3):
        (folder / f"part-{number}.step").write_bytes(b"")

    message = _left_out(folder)

    assert message is not None
    assert f"stopped after {CAP:,} entries before it found one" in message


def test_a_walk_under_the_cap_that_finds_nothing_is_quiet(folder: Path) -> None:
    for number in range(CAP - 2):  # the repository's .git counts as one entry
        (folder / f"part-{number}.step").write_bytes(b"")

    assert _left_out(folder) is None


def test_a_folder_past_the_cap_is_read_no_further(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for number in range(CAP * 4):
        (folder / f"page-{number:02d}.md").write_bytes(b"")
    read: list[int] = []
    scandir = os.scandir

    @contextmanager
    def counted(fd: int) -> Iterator[Iterator[os.DirEntry[str]]]:
        with scandir(fd) as listed:

            def each() -> Iterator[os.DirEntry[str]]:
                for entry in listed:
                    read.append(1)
                    yield entry

            yield each()

    monkeypatch.setattr(uncaptured.os, "scandir", counted)

    message = _left_out(folder)

    assert message is not None
    assert "there may be more" in message
    assert len(read) == CAP + 1  # the cap, and one more that tells the folder holds more
