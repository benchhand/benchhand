# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A captured path must fit a handover zip's ``source/<path>`` entry (bead bhn-om0ek): at most 4,089 characters, the
4,096 of a zip entry less ``source/``. A longer one is ``save.path_too_long``, named with its length, and no version
is published: no ref of the repository moves, though the capture may have left blobs in its object store. One at the
limit is saved, and the release can plan its entry."""

from __future__ import annotations

import contextlib
import os
from pathlib import Path

import pytest

from .save_support import World, saved, stopped, tags, world

ZIP_ENTRY_MAX = 4096
"""``PayloadPath``'s ``maxLength`` in ``contracts/release/view.tsp``."""
LONGEST = 4089
"""The most characters of a captured path: ``ZIP_ENTRY_MAX`` less the 7 of ``source/``."""
SEGMENT = 200


@pytest.fixture
def bracket(tmp_path: Path) -> World:
    return world(tmp_path)


def _long_file(folder: Path, length: int) -> str:
    """Write a file whose project-relative path is ``length`` characters, below ``assets/`` in folders of 200, made
    a level at a time by descriptor, as no path name this long opens by name; returns the path."""
    names = ["assets"]
    remaining = length - len("assets/") - 1  # the file name takes at least one character
    while remaining > SEGMENT + 1:
        names.append("d" * SEGMENT)
        remaining -= SEGMENT + 1
    leaf = "f" * (remaining + 1)
    descriptor = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for name in names:
            with contextlib.suppress(FileExistsError):
                os.mkdir(name, 0o755, dir_fd=descriptor)
            below = os.open(name, os.O_RDONLY | os.O_DIRECTORY, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = below
        file = os.open(leaf, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644, dir_fd=descriptor)
        os.write(file, b"x")
        os.close(file)
    finally:
        os.close(descriptor)
    path = "/".join([*names, leaf])
    assert len(path) == length
    return path


def test_a_source_path_one_past_the_limit_publishes_no_version_and_names_its_length(bracket: World) -> None:
    path = _long_file(bracket.folder, LONGEST + 1)
    before = bracket.git("for-each-ref")

    refused = stopped(bracket.save())

    assert (refused.finding.code, refused.published) == ("save.path_too_long", False)
    assert f"{len(path):,} characters, past the {LONGEST:,}" in refused.finding.message
    assert bracket.git("for-each-ref") == before


def test_a_source_path_at_the_limit_is_saved_and_its_zip_entry_fits(bracket: World) -> None:
    path = _long_file(bracket.folder, LONGEST)

    done = saved(bracket.save())

    assert tags(bracket.root) == [done.tag]
    assert len(f"source/{path}") == ZIP_ENTRY_MAX
