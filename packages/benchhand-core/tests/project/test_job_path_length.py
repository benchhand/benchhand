# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A build names the files it gives a provider by an absolute path that the host opens by name (``KernelAbsPath``
and ``PATH_MAX``; bead bhn-6qaif). A job folder deep enough that it, with the longest path below it that a request
names (a part's or ``lib/``'s file, or an input), or the 512 bytes a job reserves for its outputs, passes the host's
limit is refused as ``build.path_refused`` naming the lengths, before the folder is made; one at the limit is opened.
A source file no request names is no bound."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from benchhand_contracts import Finding
from benchhand_core.project.job import Job, open_job

from .save_support import World, saved, world

SEGMENT = 200
HOST_MAX = min(os.pathconf("/", "PC_PATH_MAX") - 1, 4095)
"""The most bytes of an absolute path that opens by name here: ``PATH_MAX`` less its NUL, and the 4,095 a request
holds."""
JOB_SUFFIX = len("/.benchhand/tmp/job-") + 26
"""What ``<project folder>/.benchhand/tmp/job-<ulid>`` adds to the project folder's path."""
FOLDER_LIMIT = HOST_MAX - 512 - JOB_SUFFIX
"""The longest project folder path, in bytes, whose job the bracket's short source paths leave 512 bytes in."""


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
    assert f"is {size:,} bytes and the 512 bytes a job reserves for its outputs" in refused.message
    assert f"{size + 512:,} in all, past the {HOST_MAX:,}" in refused.message
    assert not list(project.folder.glob(".benchhand/tmp/job-*"))


def _deep_source(tmp_path: Path, below: int, name: str) -> tuple[World, str]:
    """A bracket whose project folder leaves ``below`` bytes under the job folder, with the file ``name`` saved."""
    base = tmp_path / "repo"
    project = world(tmp_path, subfolder=_deep(base, HOST_MAX - below - JOB_SUFFIX))
    target = project.folder / name
    target.parent.mkdir(parents=True)
    target.write_text("x")
    return project, saved(project.save("with a long path")).version


def _long(root: str, last: int) -> str:
    return f"{root}/{'f' * SEGMENT}/{'g' * SEGMENT}/{'h' * last}"


@pytest.mark.parametrize(("last", "below"), [(186, 600), (187, 601)], ids=["at-the-limit", "one-past-it"])
def test_the_longest_lib_path_counts_not_only_the_reserve(tmp_path: Path, last: int, below: int) -> None:
    """The project folder leaves 600 bytes below the job folder, more than the 512 reserve; a ``lib/`` file whose
    ``/source/<path>`` is 600 bytes opens the job, and one of 601 is refused."""
    name = _long("lib", last)
    project, version = _deep_source(tmp_path, 600, name)
    assert len(f"/source/{name}") == below

    opened = open_job(project.open(), version)

    if below == 600:
        assert isinstance(opened, Job), opened
    else:
        assert isinstance(opened, Finding), opened
        assert opened.code == "build.path_refused"
        assert "the longest source path a request names, 601" in opened.message


def test_a_source_file_no_request_names_is_no_bound_however_long_its_path(tmp_path: Path) -> None:
    """A file below ``assets/`` is materialised by descriptor and no provider opens it by name, so a path that would
    pass the limit under ``lib/`` leaves the job opening."""
    project, version = _deep_source(tmp_path, 600, _long("assets", 200))

    assert isinstance(open_job(project.open(), version), Job)
