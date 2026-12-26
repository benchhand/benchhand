# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The pending release ref, and the open's report of one that no release tag finished (design-v8.7 §3, §5 Open step
3, Release kill table; bead bhn-hdcaj.5, M4.5).

``<P>/release-pending/<semver>`` names the commit that holds ``approval.json`` and the exact ``manifest.json``
bytes. An open that finds one whose version has no release tag, ``refs/tags/release/<pfx><semver>``, reports it as
``release.interrupted``, a warning whose message names the next step, ``release.compose(<semver>)``. The report reads
refs only: the pending commit, and the manifest bytes in it, are never written by an open."""

from __future__ import annotations

import pygit2
from benchhand_contracts import Finding

from benchhand_core.project.refs import REF_ROOT
from benchhand_core.project.versions import saved_versions
from benchhand_core.record.finding import warning

__all__ = ["INTERRUPTED", "PENDING", "interrupted_releases", "pending_ref", "release_tag"]

INTERRUPTED = "release.interrupted"
PENDING = "release-pending"


def pending_ref(project_id: str, version: str) -> str:
    """``<P>/release-pending/<semver>``."""
    return f"{REF_ROOT}{project_id}/{PENDING}/{version}"


def release_tag(tag_name: str) -> str:
    """The release tag of the version tag ``tag_name``: ``refs/tags/release/<pfx><semver>``."""
    return f"refs/tags/release/{tag_name}"


def interrupted_releases(repo: pygit2.Repository, project_id: str, project_path: str) -> list[Finding]:
    """``release.interrupted`` for each pending release of the project whose version has no release tag."""
    prefix = pending_ref(project_id, "")
    pending = sorted(name for name in repo.references if name.startswith(prefix))
    if not pending:
        return []
    names = {tag.version: tag.name for tag in saved_versions(repo, project_id, project_path).tags}
    found: list[Finding] = []
    for ref in pending:
        version = ref.removeprefix(prefix)
        tag = names.get(version)
        if tag is not None and repo.references.get(release_tag(tag)) is not None:
            continue
        message = (
            f"the release of {version} was approved and its zip isn't composed and tagged yet; "
            f"next: release.compose({version})"
        )
        found.append(warning(INTERRUPTED, ".", message, subject=version))
    return found
