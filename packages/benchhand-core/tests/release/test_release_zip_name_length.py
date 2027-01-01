# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The handover zip's name, ``<project>-<tag>-<sha8>.zip``, must fit the 255 bytes a file name holds (bead
bhn-23kid). A version whose name would pass them is refused when the gate view is prepared, as
``release.zip_name_too_long`` naming the length, before anything is approved or written; one at the limit is
composed."""

from __future__ import annotations

from pathlib import Path

from benchhand_contracts import Finding
from benchhand_core.release.approve import Approval, approve
from benchhand_core.release.view import prepare

from release.test_release_compose import approved, built, composed, exports

LIMIT = 235
"""The longest project folder name, in bytes, whose zip for the tag ``v0.1.0`` fits the 255 of a file name: 255 less
``-v0.1.0-`` and 8 hex characters and ``.zip``, that is 20."""


def test_a_project_with_no_folder_name_of_its_own_is_named_project_in_its_zip(tmp_path: Path) -> None:
    project, version = built(tmp_path, subfolder=None)

    approved(project, version)
    found = composed(project, version)

    assert Path(found.zip).name.startswith("project-v0.1.0-")


def test_a_project_folder_name_at_the_limit_gives_a_zip_name_of_255_bytes_that_is_composed(
    tmp_path: Path,
) -> None:
    project, version = built(tmp_path, subfolder="p" * LIMIT)

    approved(project, version)
    found = composed(project, version)

    assert len(Path(found.zip).name.encode()) == 255
    assert list(exports(project)) == [Path(found.zip).name]


def test_a_multibyte_project_folder_name_past_the_limit_in_bytes_is_refused_naming_the_length(
    tmp_path: Path,
) -> None:
    """118 two-byte characters are 236 bytes, one past the limit, though far fewer than 235 characters."""
    project, version = built(tmp_path, subfolder="é" * 118)
    before = project.git("for-each-ref")

    refused = prepare(project.open(), version)

    assert isinstance(refused, Finding), refused
    assert refused.code == "release.zip_name_too_long"
    assert "256 bytes, past the 255" in refused.message
    assert exports(project) == {}
    assert project.git("for-each-ref") == before


def test_approve_is_refused_the_same_way_so_no_approval_is_stored(tmp_path: Path) -> None:
    project, version = built(tmp_path, subfolder="p" * (LIMIT + 1))
    approval = Approval(
        version=version, view_sha256="0" * 64, by="Sjors", channel="chat", quote="Release it", waivers=[]
    )

    before = project.git("for-each-ref")

    refused = approve(project.open(), approval)

    assert isinstance(refused, Finding), refused
    assert refused.code == "release.zip_name_too_long"
    assert project.git("for-each-ref") == before
