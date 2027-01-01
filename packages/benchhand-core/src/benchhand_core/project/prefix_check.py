# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The check of a ``[git] tag_prefix`` when ``benchhand.toml`` is written, not only at the save that first uses it
(bead bhn-9us1z).

The config contract already holds the charset of the prefix (``^[A-Za-z0-9._-]+$``), so a value outside it never
reaches here. This adds what the contract can't say, as a save judges it when it names the tag
(:mod:`benchhand_core.project.named_save`), with the same codes:

- ``git.tag_prefix_invalid``: the prefix and a version make a name git refuses as a tag, such as one that starts
  with a dot or holds ``..``;
- ``git.tag_prefix_conflict``: a tag of the repository that isn't one of this project's versions shares a version
  prefix with the new one (:func:`~benchhand_core.project.versions.overlapping`), so each project would read the
  other's tags as its own. The sample version's own tag counts, as no save is about to make it: with ``v20.0.0`` of
  another project held, ``v2`` is refused, though a save's check leaves out the name it makes.

The check runs only for an edit that changes the prefix: a file whose prefix was valid once keeps opening and keeps
every other edit, and a prefix already held by versions is judged by the save as before. The length cap is the
record contract's, not this module's."""

from __future__ import annotations

import tomllib

import pygit2
from benchhand_contracts import Finding
from benchhand_contracts.models.config.benchhand_schema import GitSettings

from benchhand_core.project.named_save import TAG_PREFIX_CONFLICT, TAG_PREFIX_INVALID
from benchhand_core.project.settings import CONFIG_FILE
from benchhand_core.project.versions import TAGS, overlapping, project_versions, saved_versions
from benchhand_core.record.finding import error

__all__ = ["DEFAULT_TAG_PREFIX", "prefix_refusal", "tag_prefix_of"]

DEFAULT_TAG_PREFIX = GitSettings().tag_prefix
"""The prefix of a project whose ``benchhand.toml`` sets none: the config contract's default, as a save reads it."""
_SAMPLE_VERSION = "0.0.0"
"""A version that stands for any: a prefix is judged by the tag it would make."""


def tag_prefix_of(data: bytes | None) -> str:
    """The ``[git] tag_prefix`` that the ``benchhand.toml`` bytes ``data`` set, the default when they set none or
    aren't a readable file."""
    try:
        document = tomllib.loads((data or b"").decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError, RecursionError):
        return DEFAULT_TAG_PREFIX
    git = document.get("git")
    prefix = git.get("tag_prefix") if isinstance(git, dict) else None
    return prefix if isinstance(prefix, str) else DEFAULT_TAG_PREFIX


def prefix_refusal(
    repo: pygit2.Repository, project_id: str, project_path: str, prefix: str
) -> Finding | None:
    """The finding that refuses ``prefix`` as this project's tag prefix, or None: a tag name git refuses, or a tag
    of another project, or under no project, that shares a version prefix with it. The project's own tags, of
    any prefix, are never a conflict."""
    tag = f"{prefix}{_SAMPLE_VERSION}"
    if not pygit2.reference_is_valid_name(f"{TAGS}{tag}"):
        return _invalid(prefix)
    saved = saved_versions(repo, project_id, project_path)
    own = {each.name for each in (*saved.tags, *saved.elsewhere, *saved.misnamed)}
    own.update(each.name for each in project_versions(repo, prefix, project_id, project_path).own)
    clash = overlapping(
        repo, tag, own, exact=True
    )  # no save is about to make the sample, so a tag of it clashes
    return None if clash is None else _conflict(prefix, clash)


def _invalid(prefix: str) -> Finding:
    message = (
        f"the tag prefix {prefix!r} makes a tag name git refuses, so benchhand.toml wasn't changed; give [git] tag_prefix a "
        "value that doesn't start with a dot or hold '..'"
    )
    return error(TAG_PREFIX_INVALID, CONFIG_FILE, message, subject=prefix)


def _conflict(prefix: str, clash: str) -> Finding:
    message = (
        f"the tag {clash} names no version of this project and shares a version prefix with {prefix!r}, so each "
        "project would read the other's tags as its own versions, and benchhand.toml wasn't changed; give this project a "
        "[git] tag_prefix that no other tag starts with"
    )
    return error(TAG_PREFIX_CONFLICT, CONFIG_FILE, message, subject=clash)
