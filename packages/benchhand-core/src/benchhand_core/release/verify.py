# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``version.verify`` on a v8 project: a saved version, its kept build and its release, verified against what they
claim (design-v8.7 §3 Build identity, §5 Verify and Reproduce, §9 Binding; bead bhn-hdcaj.7, M4.7).

:func:`verify_version` reads git, the project's ``<C>/large/`` files and ``exports/``. It takes no lock and writes
nothing; ``recompose`` writes its zip to a temporary file outside the project. Each check that applies gives one
row, in this order, and its findings:

- **manifest.** The version tag must name a version a save of this project wrote, with a manifest that reads as
  one (:func:`~benchhand_core.project.versions.read_manifest`). Its entity documents must give its
  ``entities_sha256``, and every ``source`` file and ``[build.inputs]`` file it lists must be a blob of its tree
  with that sha256. Its source, derived again as a save derives it, must give its ``inputs``, each part's
  ``source_sha256`` and its ``entities_sha256``. Else ``verify.manifest_damaged``. A tag whose message names this
  project and whose commit holds no manifest of it, or, when its name is this project's tag prefix and a semver,
  a manifest of another version, is a damaged version, picked as any other: by its name, or as the latest when its
  version is, so a damaged latest version fails and is never passed over for an older one.
- **machines.** Each snapshot the manifest's ``machines`` names must be in the tree with that sha256, a
  ``store/machine-snapshot`` of its process, and the tree must hold no other. Else ``verify.snapshot_damaged``.
- **build**, when ``<P>/builds/<V>`` exists: the build must be whole, its parent, receipt and every output's bytes
  held to its receipt (:func:`~benchhand_core.kernel.attach.attached_build`), else ``build.wrong_version``.
- **reuse**, with a whole build: the receipt's part rows must bind to its outputs, so no output names a part-cache
  entry that no reused row owns, and every receipt part row with a key must recompute from the version's tree and
  the row's key document (:func:`~benchhand_core.release.view.reuse_unbound`), else ``build.reuse_unbound``. No
  part-cache entry and no provider is read [C-08].
- **release_tag**, when ``refs/tags/release/<tag>`` exists: a tag object whose message ``release.compose`` writes,
  held to its published schema before its model reads it, else ``release.tag_damaged``; that targets the whole
  kept build and holds an approval of this version commit and that build, else ``release.wrong_build``.
- **zip.** The zip the tag names, a regular file of ``exports/``, must hash to the tag's ``zip_sha256``, else
  ``zip.changed``. Its ``manifest.json`` must be RFC 8785 bytes of a ``store/release-manifest`` whose version, commits,
  view digest, entries, approval and waivers are the tag's approval's, whose ``manifest`` and ``machines`` are the
  version's and whose ``receipt_sha256`` is the kept build's. Its ``release_checks``, ``mates_with`` and ``missing``
  with its entries must make a gate view whose digest is the approval's ``view_sha256``, and each check's reading
  and the approval's ``drift_accepted`` must be what those checks give, and its waivers must be one for each
  waivable pair of that view, none of whose pairs fails, as approval requires
  (:func:`~benchhand_core.release.approve.waivers_refused`). Else ``zip.manifest_mismatch``. Its ``okh.toml`` must be
  the bytes :func:`~benchhand_core.release.okh.okh_bytes` derives from that manifest and the version's ``[project]``
  table, else ``zip.okh_mismatch``. That is an integrity check of a partial export, never a check that the file
  conforms to OKH. The view is held to
  the approval's digest, not judged again from the build. With no zip there, ``zip.absent`` (info) and the check is
  ``not_assessed``; an ``exports/`` that is a link or can't be read is ``zip.exports_unread``. It passes only with
  the release tag bound and the version's manifest and kept build read, else it is ``not_assessed`` with no error.
- **entries.** Each entry the approval plans must be in the kept build or the version's tree with its sha256 and
  size (:func:`~benchhand_core.release.compose.payload_bytes`), and the issued zip must hold exactly those entries,
  ``manifest.json`` and ``okh.toml``, each inflating to its sha256 and size. Else ``zip.entry_mismatch``. It passes only with
  both read: with no issued zip to read, or one that isn't its ``zip_sha256``, it is ``not_assessed``. Reading a
  zip inflates; nothing is deflated [K-5].
- **recompose**, only when asked: the zip is composed again from the kept build, the version's tree and the issued
  zip's ``manifest.json``, as ``release.compose`` writes it (:func:`~benchhand_core.release.archive.write_zip`). The
  same bytes are ``equal``. Other bytes, every entry checked equal as it is written, are ``encoder_differs``, the
  warning ``zip.encoder_differs``, only when every member header field but its compressed size, offset and deflate
  option bits, the members' order, the archive's comment, its end record but the central directory's offset, and
  the bytes between members are the issued zip's, and its comment ends at the end of the file; else
  ``zip.recompose_differs``. It needs the issued zip and its checks passed, else it is ``not_assessed``.

``untagged`` lists each regular file of ``exports/`` named as this project's zips are that no release tag's message
names, such as the zip of an older approval (§5 Release)."""

from __future__ import annotations

import functools
import hashlib
import json
import os
import re
import stat
import struct
import tempfile
import zipfile
from collections import Counter
from collections.abc import Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Any

import pygit2
from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.release.view_schema import PayloadEntry, ReleaseResult, ReleaseView
from benchhand_contracts.models.store.manifest_schema import VersionManifest
from benchhand_contracts.models.store.release_manifest_schema import ReleaseManifest
from benchhand_contracts.models.store.release_tag_schema import ReleaseTagMessage
from benchhand_contracts.schema_ids import contract_id
from benchhand_contracts.validation import violations
from pydantic import ValidationError
from pygit2.enums import FileMode

from benchhand_core.checks.outputs import OUTPUT_MAX_BYTES
from benchhand_core.freecad.document_input import project_name
from benchhand_core.kernel.attach import AttachedBuild, attached_build, build_ref
from benchhand_core.kernel.build_evidence import REUSE_UNBOUND
from benchhand_core.machines.snapshot import SNAPSHOT_DIR
from benchhand_core.middleware.digest import canonical_json
from benchhand_core.project.capture import PROJECT_FILES_CAP
from benchhand_core.project.entities import Unrepresentable, is_project_file
from benchhand_core.project.manifest import derive_version
from benchhand_core.project.open import Opened, handle_site
from benchhand_core.project.store import Store
from benchhand_core.project.suggest import semver_core
from benchhand_core.project.tombstones import names_deleted, read_tombstones
from benchhand_core.project.version_diff import saved_snapshot
from benchhand_core.project.versions import (
    SavedVersions,
    VersionTag,
    baseline_of,
    object_header,
    read_manifest,
    saved_versions,
    tree_prefix,
)
from benchhand_core.record.finding import error, info, warning
from benchhand_core.release.approve import drift_reading, release_reading, waivers_refused
from benchhand_core.release.archive import EXPORTS, write_zip
from benchhand_core.release.checks import sort_pairs
from benchhand_core.release.compose import payload_bytes
from benchhand_core.release.okh import OKH_FILE, okh_bytes, project_settings
from benchhand_core.release.pending import release_tag
from benchhand_core.release.tag import held_message
from benchhand_core.release.view import reuse_unbound, view_digest

__all__ = ["Check", "ReleaseZip", "Verified", "verify_version"]

VERSION_UNKNOWN = "verify.version_unknown"
MANIFEST_DAMAGED = "verify.manifest_damaged"
SNAPSHOT_DAMAGED = "verify.snapshot_damaged"
TAG_DAMAGED = "release.tag_damaged"
WRONG_BUILD = "release.wrong_build"
ZIP_ABSENT = "zip.absent"
ZIP_CHANGED = "zip.changed"
ENCODER_DIFFERS = "zip.encoder_differs"
ENTRY_MISMATCH = "zip.entry_mismatch"
EXPORTS_UNREAD = "zip.exports_unread"
MANIFEST_MISMATCH = "zip.manifest_mismatch"
OKH_MISMATCH = "zip.okh_mismatch"
RECOMPOSE_DIFFERS = "zip.recompose_differs"

MANIFEST_FILE = "manifest.json"
_RELEASE_MANIFEST_SCHEMA = contract_id("store/release-manifest.schema.json")
_RECEIPT = "receipt.json"
_RELEASES = "refs/tags/release/"
_MANIFEST_CAP = 64 * 1024 * 1024
_UNTAGGED_CAP = 10_000
_LISTED = 5
_CHUNK = 1 << 20
_DIRECTORY = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_READ = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
_BLOB = pygit2.enums.ObjectType.BLOB
_UNNAMED = "project"
_LOCAL = struct.Struct("<4s2B4HL2L2H")
"""A zip member's local header, as ``zipfile`` reads it, its name and extra field after it."""
_DEFLATE_OPTIONS = 0x06
"""The bits of a member's flags that its deflate encoder sets from its level."""
_END = struct.Struct("<4s4H2LH")
"""A zip's end of central directory record, its comment after it."""
_END_SIGNATURE = b"PK\x05\x06"
_GAP_CAP = 1 << 20
"""The most bytes read of a header or a stretch between a zip's members when its layout is compared."""


@dataclass(frozen=True)
class Check:
    """One check that applies, and its verdict: ``pass``, ``warn``, ``not_assessed`` or ``fail``."""

    check: str
    verdict: str


@dataclass(frozen=True)
class ReleaseZip:
    """The release's zip as its tag names it, whether ``exports/`` holds it, and the recomposition's outcome."""

    name: str
    sha256: str
    present: bool
    recomposed: str | None = None


@dataclass(frozen=True)
class Verified:
    """What :func:`verify_version` found."""

    version: str
    version_commit: str
    checks: tuple[Check, ...]
    zip: ReleaseZip | None
    untagged: tuple[str, ...]
    findings: tuple[Finding, ...]


@dataclass
class _Report:
    checks: list[Check] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)

    def add(self, check: str, found: Sequence[Finding] = (), *, assessed: bool = True) -> None:
        """One row: ``fail`` with an error among ``found``, else ``not_assessed`` when unassessed, else ``warn``
        with a warning, else ``pass``."""
        self.findings.extend(found)
        severities = {each.severity for each in found}
        if Severity.error in severities:
            verdict = "fail"
        elif not assessed:
            verdict = "not_assessed"
        else:
            verdict = "warn" if Severity.warning in severities else "pass"
        self.checks.append(Check(check, verdict))


@dataclass(frozen=True)
class _Exports:
    """``exports/``, opened with no link followed: its folder descriptor, or None when it is absent or unread."""

    fd: int | None
    unread: bool = False


@dataclass(frozen=True)
class _Release:
    store: Store
    project_id: str
    tag: VersionTag
    manifest: VersionManifest | None
    build: AttachedBuild | None
    message: ReleaseTagMessage
    bound: bool

    @property
    def payload(self) -> list[PayloadEntry]:
        return list(self.message.approval.payload)

    @property
    def zip_path(self) -> str:
        return f"{EXPORTS}/{self.message.zip.name}"


@dataclass(frozen=True)
class _Archive:
    """What the issued zip gave: whether it is here, the zip check's findings and whether it was assessed, the
    entries that don't match, whether its entries were read, and its ``manifest.json`` once it passed."""

    present: bool
    findings: tuple[Finding, ...] = ()
    assessed: bool = False
    mismatched: tuple[str, ...] = ()
    entries_read: bool = False
    manifest_bytes: bytes | None = None
    okh_bytes: bytes | None = None
    layout: tuple[object, ...] | None = None


class _Mismatch(Exception):
    """A payload entry that isn't in the kept build or the version's tree with its planned bytes."""


# --- the version ---------------------------------------------------------------------------------------------------


def _order(tag: VersionTag) -> tuple[tuple[int, int, int], int, str, bool]:
    """Semver precedence for the versions a save writes: by core, a pre-release below its release, and a damaged
    tag above a whole one of the same version, so it is never passed over."""
    return semver_core(tag.version) or (-1, -1, -1), 0 if "-" in tag.version else 1, tag.version, tag.damaged


def _unknown(why: str, subject: str) -> Finding:
    return error(VERSION_UNKNOWN, ".", f"{why}, so there is nothing to verify", subject=subject)


def _version_of(name: str, prefixes: frozenset[str]) -> str | None:
    """The version the tag name ``name`` ends in: after one of this project's tag prefixes, else its longest
    semver suffix; None when it ends in none."""
    for prefix in prefixes:
        if name.startswith(prefix) and semver_core(name[len(prefix) :]) is not None:
            return name[len(prefix) :]
    return next((name[cut:] for cut in range(len(name)) if semver_core(name[cut:]) is not None), None)


def _misnamed_version(name: str, prefixes: frozenset[str]) -> str | None:
    """The version the tag name ``name`` ends in after one of this project's tag prefixes, or, before it has one, its
    longest semver suffix; None when it ends in none, as an alias such as ``stable`` does."""
    if not prefixes:
        return _version_of(name, prefixes)
    return next(
        (name[len(p) :] for p in prefixes if name.startswith(p) and semver_core(name[len(p) :]) is not None),
        None,
    )


def _candidates(saved: SavedVersions) -> list[VersionTag]:
    """This project's saved versions, and, as damaged ones, each tag whose message names the project and whose
    commit holds no manifest of it in the folder read (:class:`~benchhand_core.project.versions.ElsewhereTag`),
    named for the version its name ends in, and each whose name is this project's prefix and a semver and whose
    manifest names another version (``misnamed``). A damaged tag is a candidate, so a latest version whose manifest
    is damaged, gone or of another version is verified and fails, never passed over for an older one."""
    tags = [tag for tag in saved.tags if tag.commit is not None]
    named = [(each, _version_of(each.name, saved.prefixes)) for each in saved.elsewhere]
    named += [(each, _misnamed_version(each.name, saved.prefixes)) for each in saved.misnamed]
    for each, version in named:
        if version is not None:
            tags.append(
                VersionTag(
                    each.name, version, each.target, each.commit, None, False, True, each.folder, each.other
                )
            )
    return tags


def _pick(repo: pygit2.Repository, opened: Opened, version: str | None) -> VersionTag | Finding:
    """The tag of ``version``, or of the latest version by semver when it is None, that a save of ``opened``'s
    project wrote, or that names the project and is damaged (:func:`_candidates`), and no tombstone holds. A
    damaged one is picked too, so its check fails rather than hides. A tombstone hides the tag object it holds, as
    :func:`~benchhand_core.project.versions.saved_versions` does, never another tag of its version; a version named
    by exactly what a tombstone deleted, when no live tag names it, is unknown as deleted."""
    deleted = read_tombstones(repo, opened.project_id)
    if isinstance(deleted, Finding):
        return deleted
    saved = saved_versions(repo, opened.project_id, opened.project_path)
    tags = _candidates(saved)
    if version is None:
        return max(tags, key=_order) if tags else _unknown("this project has no saved version", ".")
    found = [tag for tag in tags if version in (tag.version, tag.name)]
    if not found and any(names_deleted(version, record) for _, record in deleted):
        return _unknown(f"{version} is deleted: a tombstone holds its tag", version)
    if len(found) != 1:
        why = "this project saved no version of that name" if not found else "more than one tag names it"
        return _unknown(f"{version}: {why}", version)
    return found[0]


def _commit(tag: VersionTag) -> pygit2.Oid:
    if tag.commit is None:  # verify_version goes on only with a tag that names a commit
        raise ValueError(f"{tag.name} names no commit")
    return tag.commit


def _blob_sha256(repo: pygit2.Repository, tree: pygit2.Tree, path: str) -> str | None:
    try:
        entry = tree[path]
    except (KeyError, ValueError):
        return None
    kind, size = object_header(repo, entry.id)
    if kind != _BLOB or size > OUTPUT_MAX_BYTES:
        return None
    return hashlib.sha256(repo[entry.id].peel(pygit2.Blob).data).hexdigest()


def _changed_files(repo: pygit2.Repository, tag: VersionTag, manifest: VersionManifest) -> list[str]:
    """Each source and input path of ``manifest`` whose blob in the version's tree isn't its recorded sha256."""
    tree = repo[_commit(tag)].peel(pygit2.Tree)
    prefix = tree_prefix(tag.folder)
    listed = [*manifest.source.items(), *((each.path, each.sha256) for each in manifest.inputs.values())]
    return sorted({path for path, sha256 in listed if _blob_sha256(repo, tree, prefix + path) != sha256})


def _damaged(tag: VersionTag, why: str, path: str = ".") -> Finding:
    message = f"version {tag.version} isn't what its save wrote: {why}"
    return error(MANIFEST_DAMAGED, path, message[:4000], subject=tag.version)


def _manifest(repo: pygit2.Repository, tag: VersionTag) -> tuple[VersionManifest | None, list[Finding]]:
    manifest = read_manifest(repo, _commit(tag), tag.folder) if tag.owned else None
    if manifest is None:
        why = (
            "its tag names this project and its commit holds no manifest of this project's version in the folder "
            f"{tag.folder}"
            if tag.damaged
            else "its manifest isn't one a save of this project writes"
        )
        return None, [_damaged(tag, why)]
    if baseline_of(repo, tag) is None:
        return manifest, [
            _damaged(tag, "its entity documents aren't the ones its manifest's entities_sha256 names")
        ]
    changed = _changed_files(repo, tag, manifest)
    if changed:
        why = f"these files aren't the bytes its manifest records: {', '.join(changed[:_LISTED])}"
        return manifest, [_damaged(tag, why, changed[0])]
    underived = _underived_hashes(repo, tag, manifest)
    if underived is not None:
        return manifest, [_damaged(tag, underived)]
    return manifest, []


class _TreeSource(Mapping[str, bytes]):
    """The version's source files its manifest lists, by project-relative path, each read from its blob at each
    access, as a save reads its capture; ``links`` names those the tree holds as links."""

    def __init__(self, repo: pygit2.Repository, tree: pygit2.Tree, prefix: str, paths: Iterable[str]) -> None:
        self.repo = repo
        entries = {path: tree[prefix + path] for path in paths}
        self.blobs = {path: entry.id for path, entry in entries.items()}
        self.links = frozenset(path for path, entry in entries.items() if entry.filemode == FileMode.LINK)

    def __getitem__(self, path: str) -> bytes:
        return self.repo[self.blobs[path]].peel(pygit2.Blob).data

    def __iter__(self) -> Iterator[str]:
        return iter(self.blobs)

    def __len__(self) -> int:
        return len(self.blobs)


def _underived_hashes(repo: pygit2.Repository, tag: VersionTag, manifest: VersionManifest) -> str | None:
    """Why the hashes ``manifest`` derives from its source, its ``inputs``, each part's ``source_sha256`` and its
    ``entities_sha256``, aren't what the version tree's source derives again as a save derives it, or None. Its
    listed files are already the bytes it records. Each part's ``rev`` follows the previous version, not the source,
    so it isn't derived again."""
    source = _TreeSource(repo, repo[_commit(tag)].peel(pygit2.Tree), tree_prefix(tag.folder), manifest.source)
    total = sum(object_header(repo, oid)[1] for path, oid in source.blobs.items() if is_project_file(path))
    if total > PROJECT_FILES_CAP:
        return f"its project files are {total} bytes, past the {PROJECT_FILES_CAP} a save derives, so its hashes can't be derived again"
    derived = derive_version(source, source.links)
    if isinstance(derived, Unrepresentable):
        return f"its source doesn't derive as a save derives it: {derived.findings[0].message}"
    recorded: dict[str, Any] = {
        "inputs": {name: _dumped(each) for name, each in manifest.inputs.items()},
        "parts": {pn: each.source_sha256 for pn, each in manifest.parts.items()},
        "entities_sha256": manifest.entities_sha256,
    }
    again: dict[str, Any] = {
        "inputs": {name: _dumped(each) for name, each in derived.inputs.items()},
        "parts": dict(derived.part_sources),
        "entities_sha256": derived.entities_sha256,
    }
    differ = [key for key in recorded if recorded[key] != again[key]]
    return f"its {', '.join(differ)} aren't what its source derives" if differ else None


def _snapshot_names(repo: pygit2.Repository, tag: VersionTag) -> list[str]:
    """The name of each entry of the version tree's snapshot folder."""
    tree = repo[_commit(tag)].peel(pygit2.Tree)
    try:
        folder = tree[f"{tree_prefix(tag.folder)}{SNAPSHOT_DIR}"]
    except KeyError:
        return []
    return [entry.name or "" for entry in folder] if isinstance(folder, pygit2.Tree) else [SNAPSHOT_DIR]


def _machines(repo: pygit2.Repository, tag: VersionTag, manifest: VersionManifest) -> list[Finding]:
    commit = _commit(tag)
    named = {f"{process}.json": sha256 for process, sha256 in manifest.machines.items()}
    bad = [
        name
        for name, sha256 in sorted(named.items())
        if saved_snapshot(repo, commit, tag.folder, name.removesuffix(".json"), sha256) is None
    ]
    bad += sorted(name for name in _snapshot_names(repo, tag) if name not in named)
    if not bad:
        return []
    message = (
        f"version {tag.version}'s machine snapshots aren't the ones its manifest records: "
        f"{', '.join(bad[:_LISTED])} is missing, changed, not a snapshot of its process, or not named"
    )
    return [error(SNAPSHOT_DAMAGED, f"{SNAPSHOT_DIR}/{bad[0]}", message[:4000], subject=tag.version)]


def _version_checks(repo: pygit2.Repository, tag: VersionTag, report: _Report) -> VersionManifest | None:
    manifest, found = _manifest(repo, tag)
    report.add("manifest", found)
    if manifest is None:
        report.add("machines", assessed=False)
        return None
    report.add("machines", _machines(repo, tag, manifest))
    return manifest


# --- the kept build ------------------------------------------------------------------------------------------------


def _build_checks(
    store: Store, opened: Opened, tag: VersionTag, manifest: VersionManifest | None, report: _Report
) -> AttachedBuild | None:
    """The whole kept build, after its rows; None with no build ref, which adds no row, or one that isn't whole."""
    commit = _commit(tag)
    if store.repo.references.get(build_ref(opened.project_id, commit)) is None:
        return None
    build = attached_build(store, opened.project_id, commit)
    if isinstance(build, Finding):
        report.add("build", [build])
        report.add("reuse", assessed=False)
        return None
    report.add("build")
    if manifest is None:
        report.add("reuse", assessed=False)
        return build
    why = reuse_unbound(store, opened, tag, manifest, build)
    found = (
        []
        if why is None
        else [error(REUSE_UNBOUND, ".", f"{tag.version}'s kept build: {why}", subject=tag.version)]
    )
    report.add("reuse", found)
    return build


# --- the release ---------------------------------------------------------------------------------------------------


def _message(repo: pygit2.Repository, ref: str) -> ReleaseTagMessage | None:
    held = held_message(repo, ref)
    try:
        return None if held is None else ReleaseTagMessage.model_validate(held)
    except ValidationError:
        return None


def _unbound(
    repo: pygit2.Repository,
    ref: str,
    tag: VersionTag,
    build: AttachedBuild | None,
    message: ReleaseTagMessage,
) -> Finding | None:
    """``release.wrong_build`` when the release tag ``ref`` isn't bound to the version's whole kept build."""
    found = repo.get(repo.references[ref].target)
    target = found.target if isinstance(found, pygit2.Tag) else None
    approval = message.approval
    if build is None:
        why = "the version has no whole kept build to bind it to"
    elif target != build.commit:
        why = f"it targets {target}, not the kept build {build.commit}"
    elif (approval.version, approval.version_commit, approval.build_commit) != (
        tag.version,
        str(tag.commit),
        str(build.commit),
    ):
        why = "its approval names another version, version commit or build"
    else:
        return None
    message_text = f"the release tag {ref} isn't bound to {tag.version}'s kept build: {why}"
    return error(WRONG_BUILD, ".", message_text, subject=tag.version)


def _dumped(model: Any) -> Any:
    return model.model_dump(mode="json", by_alias=True, exclude_none=True)


def _receipt_sha256(release: _Release) -> str | None:
    if release.build is None:
        return None
    repo = release.store.repo
    tree = repo[release.build.commit].peel(pygit2.Tree)
    return hashlib.sha256(repo[tree[_RECEIPT].id].peel(pygit2.Blob).data).hexdigest()


def _underived(release: _Release, data: bytes) -> str | None:
    """Why the issued ``manifest.json`` bytes ``data`` aren't what the tag's approval, the version's manifest and its
    kept build derive, or None. Its release checks, ``mates_with`` and ``missing`` come from the gate view, which
    no record keeps: the view is put together again from them and the manifest's entries, and must give the
    approval's ``view_sha256``, and each release check's reading and the approval's ``drift_accepted`` must be what
    the approval derives from those checks. The view isn't judged again from the build."""
    try:
        loaded = json.loads(data)
        problems = violations(_RELEASE_MANIFEST_SCHEMA, loaded)
        model = None if problems else ReleaseManifest.model_validate(loaded)
    except (ValueError, ValidationError):
        model = None
    if model is None:
        return "it isn't a release manifest"
    issued = _dumped(model)
    if canonical_json(issued) != data:
        return "it isn't the RFC 8785 bytes of its document"
    approval = _dumped(release.message.approval)
    expected: dict[str, Any] = {
        key: approval[key] for key in ("version", "version_commit", "build_commit", "view_sha256", "waivers")
    }
    expected |= {
        "entries": approval["payload"],
        "approval": approval["approval"],
        "project_id": release.project_id,
    }
    if release.manifest is not None:
        expected |= {"manifest": _dumped(release.manifest), "machines": dict(release.manifest.machines)}
    receipt = _receipt_sha256(release)
    if receipt is not None:
        expected["receipt_sha256"] = receipt
    differ = sorted(key for key, value in expected.items() if issued.get(key) != value)
    differ += _unviewed(release, model)
    return f"its {', '.join(differ)} differ" if differ else None


def _unviewed(release: _Release, issued: ReleaseManifest) -> list[str]:
    """What of the gate view the issued manifest carries isn't the approved view: its release checks, ``mates_with``
    and ``missing`` as one view of its entries that doesn't give the approval's ``view_sha256``, a reading that isn't
    the one its check's status gives, or a ``drift_accepted`` that isn't the one its checks give."""
    results = [
        ReleaseResult.model_validate(each.model_dump(exclude={"reading"})) for each in issued.release_checks
    ]
    pairs = sort_pairs(results)
    view = ReleaseView(
        version=issued.version,
        version_commit=issued.version_commit,
        build_commit=issued.build_commit,
        checks=results,
        waivable=pairs.waivable,
        failed=pairs.failed,
        payload=issued.entries,
        missing=issued.missing,
        mates_with=issued.mates_with,
    )
    approval = release.message.approval
    differ = []
    if view_digest(view) != approval.view_sha256:
        differ.append("release_checks, mates_with or missing (their view isn't the approval's view_sha256)")
    readings = zip(issued.release_checks, results, strict=True)
    if any(each.reading != release_reading(result) for each, result in readings):
        differ.append("release_checks readings")
    if drift_reading(results) != approval.drift_accepted:
        differ.append("drift readings")
    if waivers_refused(view, issued.waivers) is not None:
        differ.append("waivers (they aren't one for each waivable pair of its view, or a pair of it fails)")
    return differ


def _sha256(file: IO[bytes]) -> str:
    digest = hashlib.sha256()
    while chunk := file.read(_CHUNK):
        digest.update(chunk)
    return digest.hexdigest()


def _member_matches(archive: zipfile.ZipFile, entry: PayloadEntry) -> bool:
    """Whether the zip's member ``entry.path`` inflates to its sha256 and size, read no further than that size."""
    try:
        info_ = archive.getinfo(entry.path)
        if info_.file_size != entry.size:
            return False
        digest, read = hashlib.sha256(), 0
        with archive.open(info_) as member:
            while read <= entry.size and (chunk := member.read(min(_CHUNK, entry.size + 1 - read))):
                read += len(chunk)
                digest.update(chunk)
    except (KeyError, zipfile.BadZipFile, OSError, ValueError):
        return False
    return read == entry.size and digest.hexdigest() == entry.sha256


def _member(archive: zipfile.ZipFile, name: str) -> bytes | None:
    """The bytes of the zip's member ``name``, None when it is absent, unreadable or past the cap."""
    try:
        info_ = archive.getinfo(name)
        if info_.file_size > _MANIFEST_CAP:
            return None
        with archive.open(info_) as member:
            data = member.read(_MANIFEST_CAP + 1)
    except (KeyError, zipfile.BadZipFile, OSError, ValueError):
        return None
    return data if len(data) <= _MANIFEST_CAP else None


def _read_zip(release: _Release, archive: zipfile.ZipFile, file: IO[bytes]) -> _Archive:
    payload = release.payload
    counted = Counter(each.filename for each in archive.infolist())
    names = set(counted)
    expected = {entry.path for entry in payload} | {MANIFEST_FILE, OKH_FILE}
    mismatched = {name for name, count in counted.items() if count > 1} | (names ^ expected)
    mismatched |= {
        entry.path for entry in payload if entry.path in names and not _member_matches(archive, entry)
    }
    data = _member(archive, MANIFEST_FILE)
    why = "it can't be read" if data is None else _underived(release, data)
    found: tuple[Finding, ...] = ()
    if why is not None:
        message = f"the {MANIFEST_FILE} of the issued zip of {release.tag.version} isn't what its approval derives: {why}"
        found = (error(MANIFEST_MISMATCH, release.zip_path, message[:4000], subject=release.tag.version),)
    okh = _member(archive, OKH_FILE)
    if why is None and data is not None:
        found += _okh_findings(release, data, okh)
    kept = data if why is None else None
    return _Archive(
        True,
        found,
        True,
        tuple(sorted(mismatched)),
        True,
        kept,
        okh if not found else None,
        _layout(file, archive),
    )


def _okh_findings(release: _Release, manifest_data: bytes, okh: bytes | None) -> tuple[Finding, ...]:
    """``zip.okh_mismatch`` unless the issued ``okh.toml`` bytes ``okh`` are what the issued ``manifest.json`` bytes
    ``manifest_data``, already derived from the approval, and the version's ``[project]`` table give."""
    try:
        derived = okh_bytes(
            ReleaseManifest.model_validate_json(manifest_data), project_settings(_folder_tree(release))
        )
    except (ValueError, KeyError):
        derived = None
    if derived is not None and derived == okh:
        return ()
    why = (
        "it can't be read"
        if okh is None
        else "it isn't the file its manifest.json and the version's [project] table derive"
    )
    message = f"the {OKH_FILE} of the issued zip of {release.tag.version}: {why}"
    return (error(OKH_MISMATCH, release.zip_path, message[:4000], subject=release.tag.version),)


def _layout(file: IO[bytes], archive: zipfile.ZipFile) -> tuple[object, ...] | None:
    """Everything of the zip ``file`` but its deflate streams and what they set: each member's central and local
    header fields in order, but its compressed size, its offset and the deflate option bits of its flags; the
    bytes before, between and after its members' data; the archive's comment; and its end record
    (:func:`_end_record`). None when a header or the end record can't be read, a byte follows the comment, or a
    stretch between members is past :data:`_GAP_CAP`. A zip64 extra field, which carries the sizes, is
    compared whole."""
    infos = archive.infolist()
    rows: list[object] = [archive.comment, len(infos)]
    starts = [*sorted(each.header_offset for each in infos), archive.start_dir]
    read = _read_at(file, 0, starts[0])
    if read is None:
        return None
    rows.append(read)
    following = dict(zip(starts, starts[1:], strict=False))
    for each in infos:
        header = _read_at(file, each.header_offset, _LOCAL.size)
        if header is None or len(header) != _LOCAL.size:
            return None
        local = list(_LOCAL.unpack(header))
        named = _read_at(file, each.header_offset + _LOCAL.size, local[10] + local[11])
        end = each.header_offset + _LOCAL.size + local[10] + local[11] + each.compress_size
        gap = _read_at(file, end, following.get(each.header_offset, end) - end)
        if named is None or gap is None:
            return None
        local[3] &= ~_DEFLATE_OPTIONS
        del local[8]  # the compressed size
        rows.append((_central(each), tuple(local), named, gap))
    end = _end_record(file, archive)
    return None if end is None else (*rows, end)


def _end_record(file: IO[bytes], archive: zipfile.ZipFile) -> tuple[object, ...] | None:
    """The zip's end record, but the central directory's offset, which moves with the deflate streams, and the bytes
    between its central directory and it; None unless it is the one ``archive`` read, with its declared comment
    ending at the end of the file, so no byte past it goes uncompared."""
    size = file.seek(0, os.SEEK_END)
    at = size - _END.size - len(archive.comment)
    record = _read_at(file, at, _END.size)
    if record is None or len(record) != _END.size:
        return None
    fields = _END.unpack(record)
    if fields[0] != _END_SIGNATURE or fields[7] != len(archive.comment):
        return None
    between = _read_at(file, archive.start_dir + fields[5], at - archive.start_dir - fields[5])
    return None if between is None else (*fields[:6], fields[7], between)


def _central(each: zipfile.ZipInfo) -> tuple[object, ...]:
    return (
        each.filename,
        each.date_time,
        each.compress_type,
        each.comment,
        each.extra,
        each.create_system,
        each.create_version,
        each.extract_version,
        each.reserved,
        each.flag_bits & ~_DEFLATE_OPTIONS,
        each.volume,
        each.internal_attr,
        each.external_attr,
        each.CRC,
        each.file_size,
    )


def _read_at(file: IO[bytes], offset: int, size: int) -> bytes | None:
    if offset < 0 or size < 0 or size > _GAP_CAP:
        return None
    file.seek(offset)
    return file.read(size)


def _open_regular(folder: int, name: str) -> int | None:
    try:
        fd = os.open(name, _READ, dir_fd=folder)
    except OSError:
        return None
    if stat.S_ISREG(os.fstat(fd).st_mode):
        return fd
    os.close(fd)
    return None


def _archive(release: _Release, exports: _Exports) -> _Archive:
    if exports.unread:
        return _Archive(False)  # zip.exports_unread is reported once, for the folder
    version, name = release.tag.version, release.message.zip.name
    fd = None if exports.fd is None else _open_regular(exports.fd, name)
    if fd is None:
        message = f"the zip of {version}'s release, {release.zip_path}, isn't in this clone, so it isn't read"
        return _Archive(False, (info(ZIP_ABSENT, release.zip_path, message, subject=version),))
    with os.fdopen(fd, "rb") as file:
        if _sha256(file) != release.message.zip.sha256:
            message = f"{release.zip_path} isn't the bytes its release tag's zip_sha256 names"
            return _Archive(True, (error(ZIP_CHANGED, release.zip_path, message, subject=version),), True)
        file.seek(0)
        try:
            with zipfile.ZipFile(file) as archive:
                return _read_zip(release, archive, file)
        except (zipfile.BadZipFile, OSError):
            message = f"{release.zip_path} hashes to its zip_sha256 and can't be read as a zip"
            return _Archive(
                True, (error(MANIFEST_MISMATCH, release.zip_path, message, subject=version),), True
            )


def _folder_tree(release: _Release) -> pygit2.Tree:
    repo, tag = release.store.repo, release.tag
    tree = repo[_commit(tag)].peel(pygit2.Tree)
    prefix = tree_prefix(tag.folder).rstrip("/")
    return repo[tree[prefix].id].peel(pygit2.Tree) if prefix else tree


def _loaded(release: _Release, tree: pygit2.Tree, entry: PayloadEntry) -> bytes:
    build = release.build
    data = None if build is None else payload_bytes(release.store, release.project_id, build, tree, entry)
    if data is None:
        raise _Mismatch(entry.path)
    return data


def _built_mismatches(release: _Release) -> list[str]:
    """Each planned entry the kept build and the version's tree don't hold with its sha256 and size."""
    tree = _folder_tree(release)
    missing = []
    for entry in release.payload:
        try:
            _loaded(release, tree, entry)
        except _Mismatch:
            missing.append(entry.path)
    return missing


def _entries_check(release: _Release, archive: _Archive, report: _Report) -> bool:
    built = release.bound and release.build is not None
    mismatched = sorted({*archive.mismatched, *(_built_mismatches(release) if built else ())})
    found: list[Finding] = []
    if mismatched:
        message = (
            f"these entries of {release.tag.version}'s release aren't the path, sha256 and size its manifest lists, "
            f"in the issued zip or the kept build: {', '.join(mismatched[:_LISTED])}"
        )
        found.append(error(ENTRY_MISMATCH, ".", message[:4000], subject=mismatched[0][:400]))
    report.add("entries", found, assessed=built and archive.entries_read)
    return built and not mismatched


def _recompose(release: _Release, archive: _Archive) -> tuple[list[Finding], str | None]:
    """The zip composed again, as ``release.compose`` writes it, against the issued one."""
    manifest_bytes, okh, version = archive.manifest_bytes, archive.okh_bytes, release.tag.version
    tree = _folder_tree(release)
    loaders = [(entry.path, functools.partial(_loaded, release, tree, entry)) for entry in release.payload]
    with tempfile.TemporaryFile() as out:
        try:
            write_zip(
                out,
                [*loaders, (MANIFEST_FILE, lambda: manifest_bytes or b""), (OKH_FILE, lambda: okh or b"")],
            )
        except _Mismatch as mismatch:
            message = f"the entry {mismatch} of {version}'s release changed while it was composed again"
            return [error(ENTRY_MISMATCH, ".", message, subject=str(mismatch)[:400])], None
        out.seek(0)
        digest = _sha256(out)
        if digest == release.message.zip.sha256:
            return [], "equal"
        try:
            with zipfile.ZipFile(out) as again:
                layout = _layout(out, again)
        except (zipfile.BadZipFile, OSError):
            layout = None
    if layout is None or layout != archive.layout:
        message = (
            f"the zip of {version} composed again holds every entry its manifest lists, and differs from "
            f"{release.zip_path} in more than its deflate bytes: a member's header, its order, the archive's "
            "comment or bytes between its members"
        )
        return [error(RECOMPOSE_DIFFERS, release.zip_path, message, subject=version)], None
    message = (
        f"the zip of {version} composed again holds every entry its manifest lists, and its deflate bytes differ "
        f"from {release.zip_path}'s"
    )
    return [warning(ENCODER_DIFFERS, release.zip_path, message, subject=version)], "encoder_differs"


def _release_rows(release: _Release, exports: _Exports, recompose: bool, report: _Report) -> ReleaseZip:
    archive = _archive(release, exports)
    # the zip check compares the version's manifest and the kept build's receipt too, so it passes only with both
    whole = archive.assessed and release.bound and release.manifest is not None and release.build is not None
    report.add("zip", archive.findings, assessed=whole)
    entries_ok = _entries_check(release, archive, report)
    recomposed = None
    if recompose:
        ready = (
            whole
            and entries_ok
            and archive.manifest_bytes is not None
            and archive.okh_bytes is not None
            and not archive.mismatched
        )
        found, recomposed = _recompose(release, archive) if ready else ([], None)
        report.add("recompose", found, assessed=ready)
    zip_ = release.message.zip
    return ReleaseZip(zip_.name, zip_.sha256, archive.present, recomposed)


def _release_checks(
    context: tuple[Store, Opened, VersionTag],
    held: tuple[VersionManifest | None, AttachedBuild | None],
    exports: _Exports,
    recompose: bool,
    report: _Report,
) -> ReleaseZip | None:
    store, opened, tag = context
    ref = release_tag(tag.name)
    if store.repo.references.get(ref) is None:
        return None
    message = _message(store.repo, ref)
    if message is None:
        text = f"the release tag {ref} isn't a tag object whose message release.compose writes"
        report.add("release_tag", [error(TAG_DAMAGED, ".", text, subject=tag.version)])
        for check in ("zip", "entries", *(("recompose",) if recompose else ())):
            report.add(check, assessed=False)
        return None
    manifest, build = held
    unbound = _unbound(store.repo, ref, tag, build, message)
    report.add("release_tag", [] if unbound is None else [unbound])
    release = _Release(store, opened.project_id, tag, manifest, build, message, unbound is None)
    return _release_rows(release, exports, recompose, report)


# --- exports/ ------------------------------------------------------------------------------------------------------


@contextmanager
def _exports(folder: Path) -> Iterator[_Exports]:
    try:
        fd = os.open(folder / EXPORTS, _DIRECTORY)
    except FileNotFoundError:
        yield _Exports(None)
        return
    except OSError:
        yield _Exports(None, unread=True)
        return
    try:
        yield _Exports(fd)
    finally:
        os.close(fd)


def _tagged_zips(repo: pygit2.Repository) -> set[str]:
    names = set()
    for ref in repo.references:
        message = _message(repo, ref) if ref.startswith(_RELEASES) else None
        if message is not None:
            names.add(message.zip.name)
    return names


def _untagged(repo: pygit2.Repository, opened: Opened, exports: _Exports) -> tuple[str, ...]:
    """Each regular file of ``exports/`` named ``<project>-<tag>-<sha8>.zip`` that no release tag names."""
    if exports.fd is None:
        return ()
    stem = re.escape(project_name(opened.project_path) or _UNNAMED)
    named = re.compile(rf"{stem}-.+-[0-9a-f]{{8}}\.zip")
    tagged = _tagged_zips(repo)
    with os.scandir(exports.fd) as listing:
        names = [
            each.name
            for each in listing
            if named.fullmatch(each.name) and each.name not in tagged and each.is_file(follow_symlinks=False)
        ]
    return tuple(sorted(names)[:_UNTAGGED_CAP])


def _exports_unread() -> Finding:
    message = f"{EXPORTS}/ is a link or can't be read, so no zip in it is verified or listed"
    return warning(EXPORTS_UNREAD, EXPORTS, message)


# --- the whole verification ----------------------------------------------------------------------------------------


def verify_version(opened: Opened, version: str | None, *, recompose: bool = False) -> Verified | Finding:
    """Verify ``opened``'s version ``version``, or its latest version by semver when None (the module's rules); the
    finding when there is no such version. Nothing is written."""
    site = handle_site(opened)
    if isinstance(site, Finding):
        return site
    store = site.store
    tag = _pick(store.repo, opened, version)
    if isinstance(tag, Finding):
        return tag
    if tag.commit is None:
        return _damaged(tag, "its tag names this project and no commit")
    report = _Report()
    manifest = _version_checks(store.repo, tag, report)
    build = _build_checks(store, opened, tag, manifest, report)
    with _exports(opened.folder) as exports:
        if exports.unread:
            report.findings.append(_exports_unread())
        zip_ = _release_checks((store, opened, tag), (manifest, build), exports, recompose, report)
        untagged = _untagged(store.repo, opened, exports)
    return Verified(
        tag.version, str(_commit(tag)), tuple(report.checks), zip_, untagged, tuple(report.findings)
    )
