# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The finding codes of ``version.verify`` on a v8 project: a saved version's tree against its manifest, its
machine snapshots, its release tag and the release's zip (design-v8.7 §5 Verify and Reproduce; bead bhn-hdcaj.7,
M4.7). A kept build that isn't whole is the kernel's ``build.wrong_version``, and a part row whose key doesn't
recompute is ``build.reuse_unbound``."""

from __future__ import annotations

from collections.abc import Mapping

CODES: Mapping[str, str] = {
    "release.tag_damaged": "a release tag of the version isn't a tag object whose message is one release.compose writes, so the release it names can't be verified",
    "release.wrong_build": "a release tag targets another commit than the version's whole kept build, or holds an approval of another version commit or build, so the release isn't bound to the version's build",
    "verify.manifest_damaged": "a version's manifest isn't one a save of this project writes, or a source file, input or entity document of its tree isn't the bytes its manifest records, or the hashes it derives from its source, such as a part's source_sha256, aren't what that source derives",
    "verify.no_project": "a version.verify call on a v8 project names no open project, so there is no version to verify",
    "verify.snapshot_damaged": "a machine snapshot of a version's tree isn't the sha256 its manifest records or a snapshot of its process, or the manifest names one the tree doesn't hold, or the tree holds one the manifest doesn't name",
    "verify.version_unknown": "the project has no saved version of the name the call asks for, or none at all, so there is nothing to verify",
    "zip.absent": "the zip a release tag names isn't a regular file in this clone's exports/, so only the entries of the kept build and the version's tree are verified, and the zip isn't composed again",
    "zip.changed": "the zip in exports/ that a release tag names isn't the bytes of the tag's zip_sha256",
    "zip.encoder_differs": "the zip composed again holds every entry its manifest lists and isn't the issued zip's bytes, so only the deflate encoder differs from the one that composed it",
    "zip.entry_mismatch": "an entry of a release, in the issued zip or in the kept build and the version's tree it is composed from, isn't the path, sha256 and size its manifest lists",
    "zip.exports_unread": "the project's exports/ folder is a link or can't be read, so no zip in it is verified or listed",
    "zip.manifest_mismatch": "the issued zip's manifest.json isn't what the release tag's approval, the version's manifest and its kept build derive",
    "zip.okh_mismatch": "the issued zip's okh.toml isn't what its manifest.json and the version's [project] table derive, or the zip holds none (an integrity check of the partial export, not an OKH conformance check)",
    "zip.recompose_differs": "the zip composed again holds every entry its manifest lists and differs from the issued zip in more than its deflate bytes, such as a member's header, the members' order or the archive's comment, so the issued zip isn't one release.compose writes",
}
