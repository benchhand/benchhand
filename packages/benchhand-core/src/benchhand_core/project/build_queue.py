# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The versions Open queues for a build (design-v8.7 §5 Open step 5, Build; M3.7, bead bhn-ni4ib.8).

Open queues each version of this project that has neither a build, ``refs/benchhand/<project-id>/builds/<oid>``, nor
a failed build, a ref below ``refs/benchhand/<project-id>/build-failed/<oid>/``, where ``<oid>`` is the version's
commit. The queue is read from refs alone, never from a process's memory, so a server killed between a save and its
build finds the version queued again on its next open. A build becomes a ref only at attach
(:mod:`~benchhand_core.kernel.attach`, M4.3), so a version stays queued until one is attached or recorded as
failed; a failed build's ref leaves its version out until it is retried. Each queued version comes with the commit
its tag names, which keys the build Open starts of it."""

from __future__ import annotations

import pygit2

from benchhand_core.project.refs import REF_ROOT
from benchhand_core.project.suggest import semver_core
from benchhand_core.project.versions import saved_versions

__all__ = ["BUILDS", "BUILD_FAILED", "build_queue"]

BUILDS = "builds"
BUILD_FAILED = "build-failed"


def build_queue(repo: pygit2.Repository, project_id: str, project_path: str) -> dict[str, str]:
    """This project's versions with neither a build nor a failed build, oldest first, each name with the commit
    its tag names."""
    project = f"{REF_ROOT}{project_id}/"
    taken = {
        name.removeprefix(project).split("/")[1]
        for name in repo.references
        if name.startswith((f"{project}{BUILDS}/", f"{project}{BUILD_FAILED}/"))
    }
    tags = saved_versions(repo, project_id, project_path).tags
    queued = [tag for tag in tags if tag.owned and tag.commit is not None and str(tag.commit) not in taken]
    queued.sort(key=lambda tag: (semver_core(tag.version) or (-1, -1, -1), tag.version))
    return {tag.version: str(tag.commit) for tag in queued}
