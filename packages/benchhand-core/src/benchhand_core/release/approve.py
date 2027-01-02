# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``release.approve``: the user's approval of a release, stored with the exact ``manifest.json`` bytes before any
zip is composed (design-v8.7 §5 Release, step 2; §10; RC-8, VC-RC8, O11, C-09; bead bhn-hdcaj.5, M4.5).

The rules are the ones ``record.approve_decision`` shares: a blank ``by`` or ``quote``, or a channel other than
``chat`` or ``app``, is ``release.approval_missing``, and nothing is written. A call that omits ``by`` takes the
user's configured name, else git's ``user.name`` for the repository, and the approval records which in ``by_source``;
with neither set it is ``release.approval_missing`` too (:mod:`~benchhand_core.project.approver`; bead bhn-41rth).
Under the project lock the gate view is
recomputed (:func:`~benchhand_core.release.view.prepare`):

- a version whose release tag exists is ``release.released``;
- a ``view_sha256`` other than the recomputed view's is ``release.stale``, naming the fresh digest;
- on the MCP surface, a ``view_sha256`` the caller's project and session weren't served whole, every part of it
  retrieved and none of them lossy, is ``release.view_unserved`` (bead ``bhn-06otg``). The caller says so with
  ``served``, a :class:`Serving`; the command line prints the view whole and passes none;
- a waiver that names a pair with a ``fail`` is ``waiver.on_fail`` [C-09], one that names a pair the view doesn't
  list as waivable is ``waiver.not_needed``, and a pair named twice is ``waiver.duplicate``;
- a failed pair, or a waivable pair no waiver names, is ``release.blocked``: an applicable unknown with no waiver
  blocks the release.

Then approve writes ``approval.json`` and the ``manifest.json`` it derives from it and the build, both RFC 8785
bytes, and the ``okh.toml`` that :func:`~benchhand_core.release.okh.okh_bytes` derives from that manifest and the
version's ``[project]`` table, into one commit whose parent is the build commit: B1, then ``<P>/release-pending/<semver>`` is created, or
moved by matching update from an earlier pending approval, then B2. The pause point ``release.recorded``, after the
commit and before the ref, serves the kill test of the release kill table's first row (bead bhn-hdcaj.6). ``manifest.json`` lists each waiver with its
(check, subject) and reason, and each release result with its reading, ``pass`` or ``waived``, so a waived unknown
never reads as measured. Composing the zip and tagging the release are ``release.compose``'s
(:mod:`~benchhand_core.release.compose`).

The approval records the user's attestation and catches an omitted field or an agent that approves on the user's
behalf without their words. Identical calls give identical records but for ``at``; it is not a security control
(ADR-0026 decision 1). The commit's message carries a nonce of its own, a new ULID, so a re-approval identical to a
withdrawn one, in the same second, is still a commit of its own: a ``release.withdraw`` retried with the withdrawn
approval's commit never matches it."""

from __future__ import annotations

import datetime
import enum
import hashlib
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace

import pygit2
from benchhand_contracts import Finding
from benchhand_contracts.models.process.check_result_schema import CheckResultStatus
from benchhand_contracts.models.project.decision_schema import ProjectApprovalBySource, ProjectApprovalChannel
from benchhand_contracts.models.release.view_schema import (
    ReleaseCheckId,
    ReleasePair,
    ReleaseResult,
    ReleaseView,
    ReleaseWaiver,
)
from benchhand_contracts.models.store.approval_schema import (
    DriftReading,
    ReleaseApproval,
    ReleaseApprovalGiven,
)
from benchhand_contracts.models.store.release_manifest_schema import ApprovedResult, Reading, ReleaseManifest

from benchhand_core.middleware.digest import canonical_json
from benchhand_core.project.approver import Approver, resolve_approver, unconfirmed_finding, unset_finding
from benchhand_core.project.open import Opened, handle_site
from benchhand_core.project.pause import pause
from benchhand_core.project.refs import RefMovedError, RefSyncError, create_ref, update_ref
from benchhand_core.project.store import Store
from benchhand_core.project.ulid import new_ulid
from benchhand_core.record.finding import error
from benchhand_core.release.okh import OKH_FILE, okh_bytes, project_settings
from benchhand_core.release.pending import pending_ref, release_tag
from benchhand_core.release.view import RECORD_UNREADABLE, Prepared, prepare
from benchhand_core.storage.lock import StorageBusyError, hold_store_lock

__all__ = [
    "APPROVAL_FILE",
    "APPROVAL_MISSING",
    "APPROVER_UNCONFIRMED",
    "BLOCKED",
    "MANIFEST_FILE",
    "ON_FAIL",
    "RELEASED",
    "STALE",
    "VIEW_UNSERVED",
    "WAIVER_DUPLICATE",
    "WAIVER_NOT_NEEDED",
    "Approval",
    "Approved",
    "approve",
    "drift_reading",
    "release_reading",
    "waivers_refused",
]

APPROVAL_MISSING = "release.approval_missing"
APPROVER_UNCONFIRMED = "release.approver_unconfirmed"
STALE = "release.stale"
VIEW_UNSERVED = "release.view_unserved"
BLOCKED = "release.blocked"
RELEASED = "release.released"
ON_FAIL = "waiver.on_fail"
WAIVER_NOT_NEEDED = "waiver.not_needed"
WAIVER_DUPLICATE = "waiver.duplicate"
SYNC_FAILED = "store.sync_failed"
APPROVAL_FILE = "approval.json"
MANIFEST_FILE = "manifest.json"
CHANNELS = frozenset({"chat", "app"})
_SIGNATURE = ("benchhand", "benchhand@localhost")
_PASSING = frozenset({CheckResultStatus.pass_, CheckResultStatus.not_applicable})
_LISTED = 5


@dataclass(frozen=True)
class Approval:
    """What the user approved: the version, the digest of the view they read, who, where, their words, and a waiver
    for each waivable pair. ``by`` is None when the call names nobody: :func:`approve` then fills it and
    ``by_source`` from the configured name or git, and refuses unless ``confirmed``, the approver ``release.prepare``
    named and the user confirmed, equals what it resolves now."""

    version: str
    view_sha256: str
    by: str | None
    channel: str
    quote: str
    waivers: Sequence[ReleaseWaiver] = ()
    by_source: ProjectApprovalBySource = ProjectApprovalBySource.call
    confirmed: Approver | None = None


@dataclass(frozen=True)
class Approved:
    """The pending release approve stored: its ref and commit, the sha256 of the manifest bytes, and the approval."""

    version: str
    ref: str
    commit: pygit2.Oid
    manifest_sha256: str
    approval: ReleaseApproval


class _Refused(Exception):
    def __init__(self, finding: Finding) -> None:
        super().__init__(finding.message)
        self.finding = finding


def _refuse(code: str, message: str, subject: str) -> _Refused:
    return _Refused(error(code, ".", message, subject=subject))


def _named(pairs: Sequence[ReleasePair] | Sequence[tuple[str, str]]) -> str:
    keys = [(each.check, each.subject) if isinstance(each, ReleasePair) else each for each in pairs]
    shown = ", ".join(f"({check}, {subject})" for check, subject in keys[:_LISTED])
    more = len(keys) - _LISTED
    return shown + (f" and {more} more" if more > 0 else "")


def _given(approval: Approval) -> None:
    blank_by = approval.by is not None and not approval.by.strip()
    if blank_by or not approval.quote.strip() or approval.channel not in CHANNELS:
        message = (
            "a release needs the user's approval: who gave it (by), where (channel chat or app) and their own words "
            "(quote); a blank one, or another channel, approves nothing"
        )
        raise _refuse(APPROVAL_MISSING, message, approval.version)


def _with_approver(approval: Approval, configured: str | None, repo: pygit2.Repository) -> Approval:
    """``approval`` with the approver a call that omits ``by`` gets, or refused when neither name is set, or when the
    call doesn't echo the approver the user confirmed or the name in force has changed since."""
    if approval.by is not None:
        return approval
    found = resolve_approver(configured, repo)
    if found is None:
        raise _Refused(unset_finding(APPROVAL_MISSING, approval.version))
    if approval.confirmed != found:
        raise _Refused(unconfirmed_finding(APPROVER_UNCONFIRMED, approval.version, found, approval.confirmed))
    return replace(approval, by=found.name, by_source=found.source)


def _waived(view: ReleaseView, waivers: Sequence[ReleaseWaiver]) -> dict[tuple[str, str], ReleaseWaiver]:
    failed = {(pair.check, pair.subject) for pair in view.failed}
    waivable = {(pair.check, pair.subject) for pair in view.waivable}
    found: dict[tuple[str, str], ReleaseWaiver] = {}
    for waiver in waivers:
        key = (waiver.check, waiver.subject)
        if key in failed:
            message = (
                f"a waiver names ({waiver.check}, {waiver.subject}), which fails; a fail is never waived"
            )
            raise _refuse(ON_FAIL, message, view.version)
        if key not in waivable:
            message = (
                f"a waiver names ({waiver.check}, {waiver.subject}), which the view lists as needing none"
            )
            raise _refuse(WAIVER_NOT_NEEDED, message, view.version)
        if key in found:
            raise _refuse(
                WAIVER_DUPLICATE, f"two waivers name ({waiver.check}, {waiver.subject})", view.version
            )
        found[key] = waiver
    return found


def _unblocked(view: ReleaseView, waived: dict[tuple[str, str], ReleaseWaiver]) -> None:
    if view.failed:
        message = f"{view.version} can't be released while these fail: {_named(view.failed)}"
        raise _refuse(BLOCKED, message, view.version)
    open_pairs = [pair for pair in view.waivable if (pair.check, pair.subject) not in waived]
    if open_pairs:
        message = f"{view.version} can't be released until a waiver names each of {_named(open_pairs)}"
        raise _refuse(BLOCKED, message, view.version)


def waivers_refused(view: ReleaseView, waivers: Sequence[ReleaseWaiver]) -> Finding | None:
    """The finding approval refuses ``waivers`` with for the gate view ``view``, or None when they are exactly one
    waiver for each of its waivable pairs and none of its pairs fails."""
    try:
        _unblocked(view, _waived(view, waivers))
    except _Refused as refused:
        return refused.finding
    return None


def release_reading(result: ReleaseResult) -> Reading:
    """How an approval reads the release result ``result`` in the release manifest: ``pass``, or ``waived``."""
    return Reading.pass_ if result.status in _PASSING else Reading.waived


def drift_reading(results: Sequence[ReleaseResult]) -> DriftReading:
    """The approval's ``drift_accepted``, from the view's release results."""
    drift = [each for each in results if each.check is ReleaseCheckId.drift_accepted]
    if drift and all(each.status is CheckResultStatus.pass_ for each in drift):
        return DriftReading.pass_
    if drift and all(each.status is CheckResultStatus.not_applicable for each in drift):
        return DriftReading.not_applicable
    return DriftReading.waived


def _records(
    prepared: Prepared, approval: Approval, waivers: list[ReleaseWaiver], at: str
) -> tuple[ReleaseApproval, ReleaseManifest]:
    view, pinned = prepared.view, prepared.pinned
    channel = ProjectApprovalChannel(approval.channel)
    assert approval.by is not None  # approve() names the approver before it gets here
    given = ReleaseApprovalGiven(
        by=approval.by, by_source=approval.by_source, channel=channel, quote=approval.quote, at=at
    )
    stored = ReleaseApproval(
        format="benchhand.approval/1",
        version=view.version,
        version_commit=view.version_commit,
        build_commit=view.build_commit,
        view_sha256=prepared.view_sha256,
        payload=view.payload,
        approval=given,
        waivers=waivers,
        drift_accepted=drift_reading(view.checks),
    )
    manifest = ReleaseManifest(
        format="benchhand.release/1",
        version=view.version,
        project_id=pinned.manifest.project_id,
        version_commit=view.version_commit,
        build_commit=view.build_commit,
        view_sha256=prepared.view_sha256,
        manifest=pinned.manifest,
        receipt_sha256=pinned.receipt_sha256,
        machines=dict(pinned.manifest.machines),
        release_checks=[
            ApprovedResult(**each.model_dump(), reading=release_reading(each)) for each in view.checks
        ],
        approval=given,
        waivers=waivers,
        mates_with=view.mates_with,
        missing=view.missing,
        entries=view.payload,
    )
    return stored, manifest


def _bytes(record: ReleaseApproval | ReleaseManifest) -> bytes:
    return canonical_json(record.model_dump(mode="json", by_alias=True, exclude_none=True))


def _commit(
    repo: pygit2.Repository, files: dict[str, bytes], parent: pygit2.Oid, version: str
) -> tuple[pygit2.Oid, list[pygit2.Oid]]:
    builder = repo.TreeBuilder()
    written: list[pygit2.Oid] = []
    for name, data in sorted(files.items()):
        blob = repo.create_blob(data)
        written.append(blob)
        builder.insert(name, blob, pygit2.enums.FileMode.BLOB)
    tree = builder.write()
    written.append(tree)
    signature = pygit2.Signature(*_SIGNATURE)
    message = f"benchhand: release approval {version}\n\nApproval-Nonce: {new_ulid()}\n"
    commit = repo.create_commit(None, signature, signature, message, tree, [parent])
    return commit, written


def _store_pending(store: Store, name: str, commit: pygit2.Oid, written: list[pygit2.Oid]) -> None:
    existing = store.repo.references.get(name)
    if existing is None:
        create_ref(store, name, commit, written=written)
        return
    old = existing.target
    if not isinstance(old, pygit2.Oid):
        raise _refuse(STALE, f"{name} isn't a ref to a commit, so it is left as it is", name)
    update_ref(store, name, old, commit, written=written)


def _now() -> str:
    return datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class Serving(enum.Enum):
    """What the caller can say of the gate view a digest names, on the MCP surface."""

    WHOLE = "whole"
    """The session was served the view whole."""
    REFIT_DROPPED = "refit_dropped"
    """The saved result records that a refit dropped findings from the view, so retrieving it again can't serve it."""
    NOT_WHOLE = "not_whole"
    """No note of the session being served the view whole: it wasn't, or the session's record of it is gone."""


def _served(view: ReleaseView, approval: Approval, served: Callable[[str], Serving] | None) -> None:
    """Refuse a digest the caller wasn't served whole, when ``served`` can say."""
    serving = Serving.WHOLE if served is None else served(approval.view_sha256)
    if serving is Serving.WHOLE:
        return
    message = (
        f"the gate view {approval.view_sha256} of {view.version} wasn't served to this session whole: call "
        "result.retrieve with each handle until no part is left, show the user the whole view, then approve it. "
    )
    if serving is Serving.REFIT_DROPPED:
        message += (
            "The saved result reports that a refit dropped findings, and retrieving it again can't clear that: run "
            "release.prepare again for a fresh result. "
        )
    else:
        message += (
            "If every part was retrieved and this is still refused, the view wasn't served whole to this session: "
            "run release.prepare, then retrieve it again. "
        )
    message += (
        "A view with a part that names an item no part can hold (envelope.part_unshowable) can't be approved here: "
        "the command line prints it whole"
    )
    raise _refuse(VIEW_UNSERVED, message, view.version)


def _approve_locked(
    store: Store, opened: Opened, approval: Approval, served: Callable[[str], Serving] | None
) -> Approved:
    prepared = prepare(opened, approval.version)
    if isinstance(prepared, Finding):
        raise _Refused(prepared)
    if prepared.unanswered is not None:
        raise _Refused(prepared.unanswered)
    view, tag = prepared.view, prepared.pinned.tag
    if store.repo.references.get(release_tag(tag.name)) is not None:
        raise _refuse(
            RELEASED, f"{view.version} is released already: {release_tag(tag.name)} exists", view.version
        )
    if prepared.view_sha256 != approval.view_sha256:
        message = (
            f"the gate view of {view.version} is now {prepared.view_sha256}, not the {approval.view_sha256} the user "
            "approved; show them the view again with release.prepare"
        )
        raise _refuse(STALE, message, view.version)
    _served(view, approval, served)
    waived = _waived(view, approval.waivers)
    _unblocked(view, waived)
    waivers = [waived[key] for key in sorted(waived)]
    stored, manifest = _records(prepared, approval, waivers, _now())
    manifest_bytes = _bytes(manifest)
    try:
        okh = okh_bytes(manifest, project_settings(prepared.pinned.tree))
    except ValueError as unreadable:
        raise _refuse(RECORD_UNREADABLE, f"{view.version}: {unreadable}", view.version) from None
    files = {APPROVAL_FILE: _bytes(stored), MANIFEST_FILE: manifest_bytes, OKH_FILE: okh}
    commit, written = _commit(store.repo, files, prepared.pinned.build.commit, view.version)
    pause("release.recorded")  # the records are written and no ref names them: the kill table's first row
    name = pending_ref(opened.project_id, view.version)
    _store_pending(store, name, commit, written)
    return Approved(view.version, name, commit, hashlib.sha256(manifest_bytes).hexdigest(), stored)


def approve(
    opened: Opened,
    approval: Approval,
    *,
    served: Callable[[str], Serving] | None = None,
    configured_by: str | None = None,
) -> Approved | Finding:
    """Store the user's ``approval`` of a release of ``opened``'s version (the module's rules), or the finding that
    refuses it, with nothing written. ``served``, when given, says whether the caller was served the gate view of a
    digest whole; None checks nothing, as on the command line. ``configured_by`` is the user's configured name,
    which a call that omits ``by`` takes before git's ``user.name``."""
    try:
        _given(approval)
        site = handle_site(opened)
        if isinstance(site, Finding):
            return site
        approval = _with_approver(approval, configured_by, site.store.repo)
        with hold_store_lock(site.store.common_dir, opened.project_id):
            return _approve_locked(site.store, opened, approval, served)
    except _Refused as refused:
        return refused.finding
    except StorageBusyError as busy:
        return busy.finding()
    except RefMovedError:
        message = "the pending release moved while it was being approved; approve it again"
        return error(STALE, ".", message, subject=approval.version)
    except RefSyncError as failed:
        message = (
            f"{failed.ref} was written and couldn't be synced to disk ({failed.strerror}); approve it again"
        )
        return error(SYNC_FAILED, ".", message, subject=approval.version)
