# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A build names every file it gives a provider by an absolute path of at most ``REQUEST_PATH_MAX`` bytes
(``KernelAbsPath``, and the operating system's ``PATH_MAX``; bead bhn-6qaif). A job folder deep enough to pass that
with the longest path below it is refused as ``build.path_refused`` naming the lengths, before the folder is made; one
at the limit is opened."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from benchhand_contracts import Finding
from benchhand_core.project.job import JOBS_AT, OUTPUT_RESERVE, REQUEST_PATH_MAX, Job, open_job

from .save_support import World, saved, world

SEGMENT = 200
JOB_SUFFIX = len(f"/{JOBS_AT}/job-") + 26
"""What ``<project folder>/.benchhand/tmp/job-<ulid>`` adds to the project folder's path."""
FOLDER_LIMIT = REQUEST_PATH_MAX - OUTPUT_RESERVE - JOB_SUFFIX
"""The longest project folder path, in bytes, whose job the bracket's short source paths leave room in."""


def _deep(base: Path, length: int) -> str:
    """A relative path of folders of at most 200 characters whose join below ``base`` is ``length`` in all."""
    room = length - len(os.fsencode(base)) - 1
    names: list[str] = []
    while room > 0:
        take = min(SEGMENT, room)
        if room - take == 1:  # a last name of one character needs its slash, so leave two
            take -= 1
        names.append("d" * take)
        room -= take + 1
    path = "/".join(names)
    assert len(os.fsencode(base)) + 1 + len(path) == length
    return path


def _bracket_at(tmp_path: Path, length: int) -> tuple[World, str]:
    base = tmp_path / "repo"
    project = world(tmp_path, subfolder=_deep(base, length))
    assert len(os.fsencode(os.path.realpath(project.folder))) == length
    return project, saved(project.save("the bracket")).version


def test_the_limit_leaves_the_output_reserve_below_the_job_folder() -> None:
    assert FOLDER_LIMIT + JOB_SUFFIX + OUTPUT_RESERVE == REQUEST_PATH_MAX


def test_a_project_folder_at_the_limit_opens_a_job(tmp_path: Path) -> None:
    project, version = _bracket_at(tmp_path, FOLDER_LIMIT)

    job = open_job(project.open(), version)

    assert isinstance(job, Job), job


def test_a_project_folder_one_byte_past_the_limit_is_refused_naming_the_lengths_and_no_job_is_made(
    tmp_path: Path,
) -> None:
    project, version = _bracket_at(tmp_path, FOLDER_LIMIT + 1)

    refused = open_job(project.open(), version)

    assert isinstance(refused, Finding), refused
    assert refused.code == "build.path_refused"
    size = FOLDER_LIMIT + 1 + JOB_SUFFIX
    assert f"{size:,} bytes and the longest path below it {OUTPUT_RESERVE:,}" in refused.message
    assert f"{size + OUTPUT_RESERVE:,} in all, past the {REQUEST_PATH_MAX:,}" in refused.message
    assert not list(project.folder.glob(".benchhand/tmp/job-*"))


@pytest.mark.parametrize("last", [183, 184], ids=["at-the-limit", "one-past-it"])
def test_the_longest_source_path_counts_not_only_the_reserve(tmp_path: Path, last: int) -> None:
    """The project folder leaves 600 bytes below the job folder, more than the reserve; a captured path whose
    ``/source/<path>`` is 600 bytes opens the job, and one of 601 is refused."""
    folder_length = REQUEST_PATH_MAX - 600 - JOB_SUFFIX
    base = tmp_path / "repo"
    project = world(tmp_path, subfolder=_deep(base, folder_length))
    name = f"assets/{'f' * 200}/{'g' * 200}/{'h' * last}"
    target = project.folder / name
    target.parent.mkdir(parents=True)
    target.write_text("x")
    version = saved(project.save("with a long path")).version

    opened = open_job(project.open(), version)

    below = len(f"/source/{name}")
    assert below == 600 + last - 183
    if last == 183:
        assert isinstance(opened, Job), opened
    else:
        assert isinstance(opened, Finding), opened
        assert (opened.code, f"the longest path below it {below:,}" in opened.message) == (
            "build.path_refused",
            True,
        )


def test_the_request_limit_is_the_os_pathname_limit_less_its_terminating_nul() -> None:
    assert os.pathconf("/", "PC_PATH_MAX") - 1 == REQUEST_PATH_MAX
