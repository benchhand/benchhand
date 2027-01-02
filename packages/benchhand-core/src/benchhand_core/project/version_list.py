# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The saved versions of a project as ``version.list`` lists them, and as ``serve``'s ``/api/versions`` does
(design-v8.7 §8; beads bhn-gp6tx.12 and bhn-bn3w.9.1).

:func:`list_versions` reads the tags and manifests of the project's saved versions
(:func:`~benchhand_core.project.versions.saved_versions`), each with the facts of its manifest, in semver order,
oldest first, and the mainline version the next save follows. A tag that names the project and isn't a version a save
of it wrote is left out, with ``version.tag_damaged``. Past :data:`LISTED_CAP` versions the newest are listed, with
``version.list_capped``. Nothing is written and no lock is taken."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import pygit2
from benchhand_contracts import Finding

from benchhand_core.project.suggest import semver_core
from benchhand_core.project.versions import (
    ElsewhereTag,
    ProjectVersions,
    VersionTag,
    read_manifest,
    saved_versions,
)
from benchhand_core.record.finding import warning

__all__ = ["LISTED_CAP", "LIST_CAPPED", "TAG_DAMAGED", "ListedVersions", "list_versions", "semver_order"]

TAG_DAMAGED = "version.tag_damaged"
LIST_CAPPED = "version.list_capped"
LISTED_CAP = 10_000
"""The most versions ``version.list`` returns, as its contract's ``versions`` holds them: the newest."""
_PROJECT = "."


@dataclass(frozen=True)
class ListedVersions:
    """The saved versions as ``version.list`` gives them: each as its contract's ``ListedVersion`` holds it, oldest
    first, the mainline version the next save follows, and the warnings of the tags left out."""

    versions: list[dict[str, Any]]
    previous: str | None
    findings: list[Finding]


def list_versions(repo: pygit2.Repository, project_id: str, project_path: str) -> ListedVersions:
    """The saved versions of the project ``project_id`` at ``project_path`` of ``repo`` (the module's rules)."""
    saved = saved_versions(repo, project_id, project_path)
    findings = [_damaged(tag) for tag in sorted(saved.elsewhere, key=lambda each: each.name)]
    listed, left_out = _newest(repo, sorted(saved.tags, key=_semver_order), findings)
    if left_out:
        findings.append(_capped(left_out))
    previous = ProjectVersions(saved.tags, ()).previous()
    return ListedVersions(listed, None if previous is None else previous.version, findings)


def _newest(
    repo: pygit2.Repository, tags: Sequence[VersionTag], findings: list[Finding]
) -> tuple[list[dict[str, Any]], int]:
    """The entries of the newest :data:`LISTED_CAP` readable versions of ``tags``, in semver order, and how many
    readable versions older than them are left out. Each version whose manifest can't be read adds its warning to
    ``findings``; past the cap no manifest is read."""
    listed: list[dict[str, Any]] = []
    for index in range(len(tags) - 1, -1, -1):
        if len(listed) == LISTED_CAP:
            return listed[::-1], index + 1
        entry = _listed(repo, tags[index])
        if entry is None:
            findings.append(_unreadable(tags[index]))
        else:
            listed.append(entry)
    return listed[::-1], 0


def _capped(left_out: int) -> Finding:
    message = (
        f"the project has more saved versions than the {LISTED_CAP:,} version.list returns, so it lists the newest "
        f"{LISTED_CAP:,} and leaves out the {left_out:,} older tags"
    )
    return warning(LIST_CAPPED, _PROJECT, message)


def semver_order(version: str) -> tuple[tuple[int, int, int], int, str]:
    """Semver precedence for the versions a save writes: by core, a pre-release below its release."""
    return semver_core(version) or (-1, -1, -1), 0 if "-" in version else 1, version


def _semver_order(tag: VersionTag) -> tuple[tuple[int, int, int], int, str]:
    return semver_order(tag.version)


def _listed(repo: pygit2.Repository, tag: VersionTag) -> dict[str, Any] | None:
    manifest = None if tag.commit is None else read_manifest(repo, tag.commit, tag.folder)
    if manifest is None:
        return None
    entry: dict[str, Any] = {
        "version": tag.version,
        "tag": tag.name,
        "tag_object": str(tag.target),
        "version_commit": str(tag.commit),
        "previous": None if manifest.previous is None else manifest.previous.version,
        "message": manifest.message,
        "author": manifest.author.value,
        "created_at": manifest.created_at,
    }
    if manifest.bump is not None:
        entry["bump"] = manifest.bump.model_dump(mode="json", exclude_none=True)
    return entry


def _damaged(tag: ElsewhereTag) -> Finding:
    if tag.damaged:
        why = f"its version holds no manifest of this project's version in {tag.folder}, as a save writes one"
    else:
        why = "its tag records no folder and its version holds no manifest in the project's folder"
    message = f"the tag {tag.name} names this project and {why}, so it isn't listed"
    return warning(TAG_DAMAGED, _PROJECT, message, subject=tag.name)


def _unreadable(tag: VersionTag) -> Finding:
    message = f"the manifest of the tag {tag.name} couldn't be read as a save writes it, so it isn't listed"
    return warning(TAG_DAMAGED, _PROJECT, message, subject=tag.name)
