# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A captured path must fit a handover zip's ``source/<path>`` entry (bead bhn-om0ek): at most ``SOURCE_PATH_MAX``
characters. A longer one is ``save.path_too_long``, named with its length, before anything is written; one at the
limit is saved, and the release can plan its entry."""

from __future__ import annotations

import contextlib
import os
from pathlib import Path

import pytest
from benchhand_core.project.version_tree import SOURCE_PATH_MAX
from benchhand_core.release.payload import SOURCE_PREFIX

from .save_support import World, locks, pending, saved, stopped, tags, world

ZIP_ENTRY_MAX = 4096
"""``PayloadPath``'s ``maxLength`` in ``contracts/release/view.tsp``."""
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


def test_the_limit_is_what_the_zip_entry_leaves_after_its_source_prefix() -> None:
    assert SOURCE_PATH_MAX + len(SOURCE_PREFIX) == ZIP_ENTRY_MAX


def test_a_source_path_one_past_the_limit_is_refused_before_any_write_naming_its_length(
    bracket: World,
) -> None:
    path = _long_file(bracket.folder, SOURCE_PATH_MAX + 1)

    refused = stopped(bracket.save())

    assert (refused.finding.code, refused.published) == ("save.path_too_long", False)
    assert f"{len(path):,} characters, past the {SOURCE_PATH_MAX:,}" in refused.finding.message
    assert (tags(bracket.root), pending(bracket.root), locks(bracket.root)) == ([], [], [])


def test_a_source_path_at_the_limit_is_saved_and_its_zip_entry_fits(bracket: World) -> None:
    path = _long_file(bracket.folder, SOURCE_PATH_MAX)

    done = saved(bracket.save())

    assert tags(bracket.root) == [done.tag]
    assert len(f"{SOURCE_PREFIX}{path}") == ZIP_ENTRY_MAX
