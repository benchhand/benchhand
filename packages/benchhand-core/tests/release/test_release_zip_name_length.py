# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The handover zip's name, ``<project>-<tag>-<sha8>.zip``, must fit the 255 bytes a file name holds (bead
bhn-23kid). A version whose name would pass them is refused when the gate view is prepared, as
``release.zip_name_too_long`` naming the length, before anything is approved or written; one at the limit is
composed."""

from __future__ import annotations

from pathlib import Path

import pytest
from benchhand_contracts import Finding
from benchhand_core.release.approve import Approval, approve
from benchhand_core.release.archive import ZIP_NAME_MAX, zip_name_size, zip_stem
from benchhand_core.release.view import prepare

from release.test_release_compose import approved, built, composed, exports

TAG_OVERHEAD = len("v0.1.0")
NAME_OVERHEAD = len("-") + len("-") + 8 + len(".zip")
"""The bytes of ``<project>-<tag>-<sha8>.zip`` that aren't the project's name or the tag."""
LIMIT = ZIP_NAME_MAX - TAG_OVERHEAD - NAME_OVERHEAD
"""The longest project folder name whose zip for the tag ``v0.1.0`` fits."""


def test_the_name_size_counts_the_stem_a_dash_the_digest_and_the_extension() -> None:
    assert zip_name_size(zip_stem("hw/lamp", "v0.1.0")) == len("lamp-v0.1.0-") + 8 + len(".zip")
    assert zip_name_size(zip_stem(".", "v0.1.0")) == len("project-v0.1.0-") + 8 + len(".zip")


def test_a_project_folder_name_at_the_limit_gives_a_zip_name_of_255_bytes_that_is_composed(
    tmp_path: Path,
) -> None:
    project, version = built(tmp_path, subfolder="p" * LIMIT)

    approved(project, version)
    found = composed(project, version)

    assert len(Path(found.zip).name.encode()) == ZIP_NAME_MAX
    assert list(exports(project)) == [Path(found.zip).name]


@pytest.mark.parametrize("over", [1, 20])
def test_a_project_folder_name_past_the_limit_is_refused_at_prepare_naming_the_length_and_nothing_is_written(
    tmp_path: Path, over: int
) -> None:
    project, version = built(tmp_path, subfolder="p" * (LIMIT + over))

    refused = prepare(project.open(), version)

    assert isinstance(refused, Finding), refused
    assert refused.code == "release.zip_name_too_long"
    assert f"{ZIP_NAME_MAX + over:,} bytes, past the {ZIP_NAME_MAX}" in refused.message
    assert exports(project) == {}


def test_approve_is_refused_the_same_way_so_no_approval_is_stored(tmp_path: Path) -> None:
    project, version = built(tmp_path, subfolder="p" * (LIMIT + 1))
    approval = Approval(
        version=version, view_sha256="0" * 64, by="Sjors", channel="chat", quote="Release it", waivers=[]
    )

    refused = approve(project.open(), approval)

    assert isinstance(refused, Finding), refused
    assert refused.code == "release.zip_name_too_long"
