# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``release.compose``: the handover zip of an approved release and its release tag (design-v8.7 §5 Release, steps 3
and 4, the kill table; §10; §12 Bounded system git; V7-8; bead bhn-hdcaj.6, M4.6).

Under the project lock, also run on its own after a crash:

1. **The pending approval.** ``<P>/release-pending/<semver>`` must name a commit whose parent is the approved build
   commit and that holds ``approval.json`` and ``manifest.json``, each read against its schema and the manifest held
   to the approval (its digest and its entries). No pending ref is ``release.not_approved``, and nothing is written,
   ``exports/`` included; with the release tag in place it is ``release.released``.
2. **The recheck.** The version name and its tombstone, as ``release.prepare`` reads them. A release tag that targets
   the approved build and holds this very approval (:func:`~benchhand_core.release.pending.issued_release`) finishes
   the release: its B2 runs again, then the pending ref is deleted, as an open does (kill table, last row), and
   nothing is composed again. A failed B2 is ``store.sync_failed``, and the pending ref stays. One that holds another is ``release.released``. The version's commit and its build ref
   must still be the approved ones, else ``release.stale``.
3. **The payload.** Each planned entry is read from the build tree or ``<C>/large/`` by its role
   (:func:`~benchhand_core.kernel.attach.attached_output`), or from the version's tree for ``source/``, a regular or
   executable blob as a save captures it, and held to the planned sha256 and size. Each is read as the zip writes it
   and dropped after, so one entry's bytes are held at a time. A missing or different one is
   ``release.missing_output`` naming it, and no zip is left. ``manifest.json`` is the pending commit's bytes, copied
   byte for byte, and so is ``okh.toml``, which must be the file its manifest and the version's ``[project]`` table
   derive (:func:`~benchhand_core.release.okh.okh_bytes`).
4. **The zip** (:mod:`~benchhand_core.release.archive`): deterministic, linked create-only to
   ``exports/<project>-<pfx><semver>-<sha8>.zip``. ``<project>`` is the last segment of the project path the version's
   manifest records, ``project`` for a project at its repository's root. A name that holds other bytes is
   ``release.zip_conflict``, left as it is.
5. **The tag** (:mod:`~benchhand_core.release.tag`): signed through ``git tag -s``, or unsigned with the warning
   ``release.unsigned``. A failed signing is ``release.sign_failed``, and the pending ref stays for a rerun.
6. **The end.** A matching delete of the pending ref, then B2.

The pause points ``release.zip_linked`` (the zip in place) and ``release.tagged`` (after the tag's B2) serve the
kill tests, and the fault point ``release.tagging`` (the zip synced, no tag object yet) the fault tests.

An ENOSPC, EIO or failed sync from the recheck on is a :class:`~benchhand_core.project.write_stop.WriteStopped`:
``release.exports_unusable`` for the zip, ``store.sync_failed`` for a ref's B2 and ``store.write_failed`` for any
other write, with ``published`` true exactly when a release tag that holds this approval is in place once the
failure is caught (design-v8.7 §3, What ``published`` means; M5.5). Before the tag the approval stays pending for a
rerun; after it, the open or a rerun deletes the pending ref, as the kill table's last row says."""

from __future__ import annotations

import functools
import hashlib
import json
from dataclasses import dataclass
from typing import Any

import pygit2
from benchhand_contracts import Finding
from benchhand_contracts.models.release.view_schema import PayloadEntry
from benchhand_contracts.models.store.approval_schema import ReleaseApproval
from benchhand_contracts.models.store.release_manifest_schema import ReleaseManifest
from pydantic import ValidationError

from benchhand_core.checks.outputs import OUTPUT_MAX_BYTES
from benchhand_core.freecad.document_input import project_name
from benchhand_core.kernel.attach import AttachedBuild, attached_output, attached_receipt
from benchhand_core.project.faults import fault_point
from benchhand_core.project.open import Opened, handle_site
from benchhand_core.project.pause import pause
from benchhand_core.project.refs import RefMovedError, delete_ref, sync_ref
from benchhand_core.project.store import Store
from benchhand_core.project.versions import VersionTag
from benchhand_core.project.write_stop import WriteStopped, write_stopped
from benchhand_core.record.finding import error, warning
from benchhand_core.release.archive import EXPORTS, Entry, ZipConflict, publish_zip
from benchhand_core.release.okh import OKH_FILE, okh_bytes, project_settings
from benchhand_core.release.payload import SOURCE_PREFIX, entry_role
from benchhand_core.release.pending import (
    APPROVAL_FILE,
    approval_bytes,
    issued_release,
    pending_ref,
    release_tag,
)
from benchhand_core.release.tag import SignFailed, Tagged, tag_message, tag_release
from benchhand_core.release.view import RECORD_UNREADABLE, version_tree
from benchhand_core.storage.inside import LinkedFolderError
from benchhand_core.storage.lock import StorageBusyError, hold_store_lock

__all__ = [
    "EXPORTS_UNUSABLE",
    "MISSING_OUTPUT",
    "NOT_APPROVED",
    "SIGN_FAILED",
    "UNSIGNED",
    "ZIP_CONFLICT",
    "Composed",
    "compose",
    "payload_bytes",
]

NOT_APPROVED = "release.not_approved"
MISSING_OUTPUT = "release.missing_output"
ZIP_CONFLICT = "release.zip_conflict"
SIGN_FAILED = "release.sign_failed"
UNSIGNED = "release.unsigned"
EXPORTS_UNUSABLE = "release.exports_unusable"
RELEASED = "release.released"
STALE = "release.stale"
MANIFEST_FILE = "manifest.json"
_RECORD_CAP = 64 * 1024 * 1024
_SOURCE_MODES = (pygit2.enums.FileMode.BLOB, pygit2.enums.FileMode.BLOB_EXECUTABLE)
_UNNAMED = "project"


@dataclass(frozen=True)
class Composed:
    """The issued release: its version, release tag and tag object, the zip's path in the project folder and its
    sha256, whether git signed the tag, and the warnings, such as ``release.unsigned``."""

    version: str
    release_tag: str
    tag_object: pygit2.Oid
    zip: str
    zip_sha256: str
    signed: bool
    findings: tuple[Finding, ...] = ()


@dataclass(frozen=True)
class _Pending:
    ref: str
    commit: pygit2.Oid
    raw: dict[str, Any]
    approval: ReleaseApproval
    manifest: ReleaseManifest
    manifest_bytes: bytes
    okh_bytes: bytes


class _Stop(Exception):
    def __init__(self, finding: Finding) -> None:
        super().__init__(finding.message)
        self.finding = finding


class _Unwritten(Exception):
    """A write failure: its finding, and whether the release tag was in place once it was caught (``None``: unknown)."""

    def __init__(self, finding: Finding, published: bool | None = False) -> None:
        super().__init__(finding.message)
        self.finding = finding
        self.published = published


def _stop(code: str, message: str, subject: str) -> _Stop:
    return _Stop(error(code, ".", message[:4000], subject=subject))


def _file(commit: pygit2.Commit, name: str) -> bytes | None:
    try:
        entry = commit.tree[name]
    except KeyError:
        return None
    return entry.data if isinstance(entry, pygit2.Blob) and entry.size <= _RECORD_CAP else None


def _records(repo: pygit2.Repository, commit: pygit2.Oid, version: str) -> tuple[bytes, bytes, bytes]:
    unreadable = _stop(
        RECORD_UNREADABLE, f"{version}: its pending approval can't be read; approve it again", version
    )
    found = repo.get(commit)
    if not isinstance(found, pygit2.Commit):
        raise unreadable
    stored, manifest, okh = approval_bytes(repo, commit), _file(found, MANIFEST_FILE), _file(found, OKH_FILE)
    if stored is None or manifest is None or okh is None:
        raise unreadable
    return stored, manifest, okh


def _read_pending(store: Store, project_id: str, tag: VersionTag) -> _Pending:
    repo, version = store.repo, tag.version
    name = pending_ref(project_id, version)
    reference = repo.references.get(name)
    if reference is None:
        if repo.references.get(release_tag(tag.name)) is not None:
            raise _stop(RELEASED, f"{version} is released already: {release_tag(tag.name)} exists", version)
        message = f"{version} has no stored approval to compose; prepare it, and approve it with the user"
        raise _stop(NOT_APPROVED, message, version)
    commit = reference.target
    if not isinstance(commit, pygit2.Oid):
        raise _stop(RECORD_UNREADABLE, f"{name} isn't a ref to a commit", version)
    stored, manifest_bytes, okh = _records(repo, commit, version)
    try:
        raw = json.loads(stored)
        approval = ReleaseApproval.model_validate(raw)
        manifest = ReleaseManifest.model_validate_json(manifest_bytes)
    except (ValueError, ValidationError):
        raise _stop(
            RECORD_UNREADABLE, f"{version}: its {APPROVAL_FILE} or {MANIFEST_FILE} breaks its schema", version
        ) from None
    _held_together(repo, commit, approval, manifest)
    return _Pending(name, commit, raw, approval, manifest, manifest_bytes, okh)


def _held_together(
    repo: pygit2.Repository, commit: pygit2.Oid, approval: ReleaseApproval, manifest: ReleaseManifest
) -> None:
    """The pending commit's parent is the approved build commit, and its manifest was derived from its approval."""
    try:
        found = repo[commit].peel(pygit2.Commit)
    except (KeyError, ValueError, pygit2.InvalidSpecError):
        raise _stop(
            RECORD_UNREADABLE, f"{approval.version}: its pending approval isn't a commit", approval.version
        ) from None
    parents = [str(each) for each in found.parent_ids]
    together = (
        parents == [approval.build_commit]
        and approval.version == manifest.version
        and (manifest.view_sha256, manifest.build_commit) == (approval.view_sha256, approval.build_commit)
        and manifest.entries == approval.payload
    )
    if not together:
        message = f"{approval.version}: its pending approval and manifest don't agree; approve it again"
        raise _stop(RECORD_UNREADABLE, message, approval.version)


def _okh_held(pending: _Pending, tree: pygit2.Tree) -> None:
    """The pending commit's ``okh.toml`` is the one its manifest and the version's ``[project]`` table derive."""
    version = pending.approval.version
    try:
        derived = okh_bytes(pending.manifest, project_settings(tree))
    except ValueError:
        derived = None
    if derived != pending.okh_bytes:
        message = f"{version}: its pending {OKH_FILE} isn't the one its manifest derives; approve it again"
        raise _stop(RECORD_UNREADABLE, message, version)


def _build(store: Store, opened: Opened, tag: VersionTag, pending: _Pending) -> AttachedBuild:
    version, approval = tag.version, pending.approval
    if tag.commit is None or str(tag.commit) != approval.version_commit:
        message = f"{version}: its tag no longer names the approved version commit; approve it again"
        raise _stop(STALE, message, version)
    build = attached_receipt(store, opened.project_id, tag.commit)
    if isinstance(build, Finding) or str(build.commit) != approval.build_commit:
        why = build.message if isinstance(build, Finding) else f"it names {build.commit}"
        message = f"{version}: the approved build {approval.build_commit} isn't its kept build ({why})"
        raise _stop(STALE, message, version)
    return build


def _source(tree: pygit2.Tree, path: str) -> bytes | None:
    try:
        entry = tree[path]
    except (KeyError, ValueError):
        return None
    if not isinstance(entry, pygit2.Blob) or entry.filemode not in _SOURCE_MODES:
        return None
    return entry.data if entry.size <= OUTPUT_MAX_BYTES else None


def payload_bytes(
    store: Store, project_id: str, build: AttachedBuild, tree: pygit2.Tree, entry: PayloadEntry
) -> bytes | None:
    """The bytes of the payload entry ``entry``, from the kept build ``build`` or, for ``source/``, the version's
    tree of the project folder ``tree``, held to its planned sha256 and size; None when they aren't there with
    those bytes. ``version.verify`` reads each entry so too (M4.7)."""
    role = entry_role(entry.path)
    if role is None:
        data = _source(tree, entry.path.removeprefix(SOURCE_PREFIX))
    else:
        found = attached_output(store, project_id, build, role, OUTPUT_MAX_BYTES)
        data = None if isinstance(found, Finding) else found
    if data is None or len(data) != entry.size or hashlib.sha256(data).hexdigest() != entry.sha256:
        return None
    return data


def _entry(
    store: Store, opened: Opened, build: AttachedBuild, tree: pygit2.Tree, entry: PayloadEntry
) -> bytes:
    data = payload_bytes(store, opened.project_id, build, tree, entry)
    if data is None:
        message = (
            f"the zip entry {entry.path} isn't in the kept build or the version with the bytes the approval planned, "
            "so the release isn't composed"
        )
        raise _Stop(error(MISSING_OUTPUT, entry.path, message, subject=entry.path))
    return data


def _entries(
    store: Store, opened: Opened, build: AttachedBuild, tree: pygit2.Tree, pending: _Pending
) -> list[Entry]:
    """Each zip entry and the call that reads and checks its bytes as the zip writes it."""
    entries: list[Entry] = [
        (each.path, functools.partial(_entry, store, opened, build, tree, each))
        for each in pending.approval.payload
    ]
    return [*entries, (MANIFEST_FILE, lambda: pending.manifest_bytes), (OKH_FILE, lambda: pending.okh_bytes)]


def _issued(store: Store, ref: str, pending: _Pending, version: str) -> Composed | None:
    """The release tag ``ref`` that holds this very approval, once the pending ref is deleted; None with no tag."""
    if store.repo.references.get(ref) is None:
        return None
    held = issued_release(store.repo, ref, pending.raw)
    if held is None:
        raise _stop(RELEASED, f"{version} is released already, from another approval: {ref} exists", version)
    sync_ref(store, ref, published=True)  # the run that wrote the tag may have died before its B2
    delete_ref(store, pending.ref, pending.commit)
    target = store.repo.references[ref].target
    tag = store.repo.get(target)
    signed = isinstance(tag, pygit2.Tag) and "\n-----BEGIN " in tag.message
    oid = target if isinstance(target, pygit2.Oid) else pygit2.Oid(hex="0" * 40)
    zip_path = f"{EXPORTS}/{held['zip']['name']}"
    return Composed(version, ref, oid, zip_path, held["zip"]["sha256"], signed)


def _stem(pending: _Pending, tag: VersionTag) -> str:
    return f"{project_name(pending.manifest.manifest.project) or _UNNAMED}-{tag.name}"


def _publish(opened: Opened, pending: _Pending, tag: VersionTag, entries: list[Entry]) -> Any:
    version = tag.version
    try:
        return publish_zip(opened.folder, _stem(pending, tag), entries)
    except ZipConflict as conflict:
        raise _stop(
            ZIP_CONFLICT, f"{version}: {conflict}; move it aside and compose again", version
        ) from None
    except LinkedFolderError as linked:
        message = f"{version}: the zip can't be written to {EXPORTS}/ ({linked.strerror or linked})"
        raise _stop(EXPORTS_UNUSABLE, message, version) from None
    except OSError as failed:  # ENOSPC or EIO: a write failure, before the release tag
        message = f"{version}: the zip can't be written to {EXPORTS}/ ({failed.strerror or failed})"
        raise _Unwritten(error(EXPORTS_UNUSABLE, ".", message, subject=version)) from None


def _tagged(store: Store, ref: str, build: AttachedBuild, message: bytes, version: str) -> Tagged:
    try:
        return tag_release(store, ref, build.commit, message)
    except SignFailed as failed:
        text = (
            f"git couldn't sign the release tag of {version} ({failed.reason}); nothing is tagged and the approval "
            f"stays pending: fix the signing and run release.compose({version}) again"
        )
        raise _stop(SIGN_FAILED, text, version) from None
    except pygit2.AlreadyExistsError:
        raise _stop(
            RELEASED, f"{version} is released already, from another approval: {ref} exists", version
        ) from None


def _compose_locked(store: Store, opened: Opened, version: str) -> Composed:
    pinned = version_tree(store, opened, version)
    if isinstance(pinned, Finding):
        raise _Stop(pinned)
    tag, tree = pinned
    pending = _read_pending(store, opened.project_id, tag)
    _okh_held(pending, tree)
    ref = release_tag(tag.name)
    try:
        return _issue(store, opened, (tag, tree), pending, ref)
    except _Unwritten as failed:
        raise _Unwritten(failed.finding, _released(store, ref, pending)) from None
    except OSError as failed:  # RefSyncError and GitWriteError included; ENOSPC or EIO on an object or a ref
        published = _released(store, ref, pending)
        outcome = _outcome(tag.version, published)
        raise _Unwritten(write_stopped(failed, tag.version, published, outcome).finding, published) from None


def _outcome(version: str, published: bool | None) -> str:
    """What the stop means for the caller, by whether the release tag is in place (``None``: it couldn't be read)."""
    if published is None:
        return (
            f"whether the release of {version} is issued couldn't be read; compose it again, which finishes it if "
            "it is issued and issues it if not"
        )
    if published:
        return f"the release of {version} is issued, and the next open or release.compose finishes it"
    return f"the release of {version} isn't issued yet and its approval stays pending, so compose it again"


def _released(store: Store, ref: str, pending: _Pending) -> bool | None:
    """Whether the release tag ``ref`` is in place and is this release's: it targets the approved build and holds this
    very approval (:func:`~benchhand_core.release.pending.issued_release`), or ``None`` when libgit2 can't read it.
    Git commands take no benchhand lock, so a fetch may have brought a tag of that name from another approval since
    the recheck, and that tag is no reply."""
    try:
        return issued_release(store.repo, ref, pending.raw, strict=True) is not None
    except pygit2.GitError:
        return None


def _issue(
    store: Store, opened: Opened, pinned: tuple[VersionTag, pygit2.Tree], pending: _Pending, ref: str
) -> Composed:
    """Steps 2 to 6 from the recheck of an issued release on. The release tag ``ref`` is the commit point: at a
    failure, :func:`_released` reads whether a tag there holds this approval."""
    tag, tree = pinned
    issued = _issued(store, ref, pending, tag.version)
    if issued is not None:
        return issued
    build = _build(store, opened, tag, pending)
    entries = _entries(store, opened, build, tree, pending)
    published = _publish(opened, pending, tag, entries)
    message = tag_message(pending.raw, published.name, published.sha256)
    fault_point("release.tagging")  # the zip is linked and synced, and the tag object isn't written yet
    tagged = _tagged(store, ref, build, message, tag.version)
    pause("release.tagged")
    delete_ref(store, pending.ref, pending.commit)
    findings: tuple[Finding, ...] = ()
    if not tagged.signed:
        text = f"the release tag of {tag.version} isn't signed: git or its user.signingkey isn't set up"
        findings = (warning(UNSIGNED, ".", text, subject=tag.version),)
    zip_path = f"{EXPORTS}/{published.name}"
    return Composed(tag.version, ref, tagged.tag_object, zip_path, published.sha256, tagged.signed, findings)


def compose(opened: Opened, version: str) -> Composed | Finding | WriteStopped:
    """Compose and tag the approved release of ``opened``'s version ``version`` (the module's rules), or the
    finding that stops it: a refusal, or a :class:`WriteStopped` for an ENOSPC, EIO or failed sync, whose
    ``published`` says whether the release tag is in place."""
    site = handle_site(opened)
    if isinstance(site, Finding):
        return site
    try:
        with hold_store_lock(site.store.common_dir, opened.project_id):
            return _compose_locked(site.store, opened, version)
    except _Stop as stopped:
        return stopped.finding
    except _Unwritten as failed:
        return WriteStopped(failed.finding, failed.published)
    except StorageBusyError as busy:
        return busy.finding()
    except RefMovedError:
        message = "the pending release moved while it was being composed; compose it again"
        return error(STALE, ".", message, subject=version)
