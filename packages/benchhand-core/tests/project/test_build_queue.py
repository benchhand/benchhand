# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Open step 5, the build queue (design-v8.7 §5 Open, Build; M3.7, bead bhn-ni4ib.8): a version with neither a
build nor a failed build ref is queued by every open, so a restart between a save and its build queues it again."""

from __future__ import annotations

from pathlib import Path

import pygit2

from .save_support import saved, world


def _ref(root: Path, name: str, commit: pygit2.Oid) -> None:
    repo = pygit2.Repository(str(root))
    repo.references.create(name, commit)


def test_a_restart_between_save_and_build_queues_the_version_again(tmp_path: Path) -> None:
    project = world(tmp_path)
    first = saved(project.save("the first bracket"))

    reopened = project.open()  # a new server's open: nothing of the saving process is left

    assert reopened.queued == (first.version,)
    assert project.open().queued == (first.version,)


def test_a_version_with_a_build_or_a_failed_build_is_not_queued(tmp_path: Path) -> None:
    project = world(tmp_path)
    first = saved(project.save("the first bracket"))
    (project.folder / "spec.md").write_text("A wider bracket.\n")
    second = saved(project.save("the second bracket"))
    (project.folder / "spec.md").write_text("A taller bracket.\n")
    third = saved(project.save("the third bracket"))
    opened = project.open()
    assert opened.queued == (first.version, second.version, third.version)

    _ref(
        project.root,
        f"refs/benchhand/{opened.project_id}/builds/{first.version_commit}",
        first.version_commit,
    )
    failed = (
        f"refs/benchhand/{opened.project_id}/build-failed/{second.version_commit}/01JDQ4ZZZZZZZZZZZZZZZZZZZZ"
    )
    _ref(project.root, failed, second.version_commit)

    assert project.open().queued == (third.version,)


def test_a_build_ref_of_another_project_leaves_this_project_s_version_queued(tmp_path: Path) -> None:
    project = world(tmp_path)
    first = saved(project.save("the first bracket"))

    _ref(
        project.root,
        f"refs/benchhand/01JDQ4AAAAAAAAAAAAAAAAAAAA/builds/{first.version_commit}",
        first.version_commit,
    )

    assert project.open().queued == (first.version,)
