# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The named save: ``version.save(message, version?, op_id)`` (design-v8.7 §§4, 5 Named save, 12; beads
bhn-gp6tx.9, M2.8, and bhn-gp6tx.10, M2.9) [VI-RI3, V7-3, V7-4, FI-6, FI-7, FI-9, C-55].

Before any lock the request is checked: an empty message or an ``op_id`` that is no ULID is the caller's bug
(``ValueError``), and a message past :data:`MESSAGE_CAP_BYTES` is ``save.too_large``. The handle's folder is found
again in its repository, and this worktree's id and the folder's path in it read again: another id, as a ``git
worktree move`` and a new worktree at the old path leave it, or another path is ``project.stale_open``, so the
state the save writes is always the worktree's it runs in. The machine library is read then too, before the project
lock, since its read can take the library's own lock (design-v8.7 §7). Under the project lock, after the admission
every mutator runs first (:mod:`~benchhand_core.project.admission`); a refusal there, or at step 0, says
``published: true`` only when what this ``op_id``'s save recorded shows it published the tag object a ref names now
(step 1), as a retry of a save whose settlement keeps failing finds it:

0. **The site again.** The open's checks of the folder run again, since a handle outlives them: no tracked path of
   the folder hidden by sparse checkout (``git.sparse_checkout``), and this worktree's location ref still naming the
   folder (``project.moved``).
1. **op_id.** A tag of this project, under any prefix, that carries the call's ``op_id`` starts the retry, and what
   this ``op_id``'s save recorded decides it, never the tag alone: a tag made again on another commit, with the
   same message, carries the same ``op_id``. The evidence is a pending record of the save, here or in another
   worktree, or its stored result, whose tag's ref names the tag object it records, read again after that ref is
   synced again (B2), since the save that wrote it may have failed its barrier. A save another worktree still
   settles is then ``save.pending_elsewhere`` with ``published: true``, and its state is left to that worktree.
   Otherwise the stored result is the reply, this worktree's or one another worktree's settlement wrote: a retry
   after a lost reply returns the same version, findings, checks and suggestion, and nothing else runs, whichever
   other tag carries the ``op_id``. A result or a record whose tag's ref names another tag object, or is gone, is
   ``save.result_stale``; a result gone, as once it expired, is ``save.result_expired``, and one that can't be read
   its finding: each with ``published: false``. Each tag's version is read in the folder its message records, so a
   version saved before the project folder was renamed is this project's, and the save follows it. A tag of this
   project whose message records no folder, as a 0.1.0 writer wrote it, and whose version holds no manifest in this
   folder was saved from a folder no record names: ``save.saved_elsewhere`` with ``published: false``, unless its
   stored result is the evidence and the reply. One whose version holds no manifest in the folder its message
   records, or another project's manifest there, or one that isn't what a save writes, is damaged:
   ``save.saved_elsewhere`` too, so it never starts a new line. An ``op_id`` that no tag carries and that a stored
   result holds is never published again: a save's result, here or in another worktree, is the retry above, so a
   tag deleted since is ``save.result_stale`` and no tag is made; another kind of call's, such as a restore's, is
   ``write.record_invalid``. Settlement credits a result in place only when it is this save's reply.
2. **Lock HEAD, then pin.** Benchhand's token goes into ``<gitdir>/HEAD.lock`` by ``link()``; one that is there
   already is ``save.git_busy`` with nothing written. While the lock exists, git refuses every command in this
   worktree that moves ``HEAD``. The pin reads what ``HEAD`` names: a branch B, an unborn B or a detached ``HEAD``,
   and H0, the OID it resolves to now, C's parent. An ``index.lock`` is ``save.git_busy`` too. The index file's
   (inode, size, mtime_ns) is recorded, and then sparse checkout is checked again against the config and the
   index on disk, so a ``git sparse-checkout`` that finished after step 0 is ``git.sparse_checkout``, and one that
   runs after the pin changes the index stat step 4 compares.
3. **Capture, then parse.** The path set holds H0's source paths as well as ``<W>/head``'s, so a source file of H0
   deleted since leaves C; a git link (a submodule) is never source, so C keeps H0's. The project files a loader
   reads are within :data:`PROJECT_FILES_CAP` in all, by their blobs' headers, before any is parsed. Unrepresentable
   source takes a draft and is refused (``save.invalid`` and its kin). A ``[build.inputs]`` file captured as a link
   is ``save.input_outside``. A refusal drafts only once the captured ``benchhand.toml`` names no other project id:
   one that parses and names another is ``project.changed``, with no draft.
4. **Check the checkout.** ``HEAD.lock`` must still hold the token, ``index.lock`` must be absent and the index stat
   unchanged; otherwise a git command rewrote files and the index during the capture, and the save takes a draft and
   is refused with ``save.checkout_changed``.
5. **Name and derive.** The captured ``benchhand.toml`` decides, never the live file: its ``[project] id`` must be
   the open's (``project.changed``), and its ``[git]`` table gives the prefix and the branch mode. The prefix must be
   the one the project's versions hold, as it is fixed after the first (``git.tag_prefix_changed``), and the tag
   name one git takes (``git.tag_prefix_invalid``). Then portable names, the prefix check
   (``git.tag_prefix_conflict``), the version this save follows synced again (B2), the suggester or the chosen
   version's order, a name a tag or a tombstone holds (``save.version_taken``), another tag that shares a version
   prefix with the name (``git.tag_prefix_conflict``), the machines, the save checks, whose failure refuses the save
   with ``save.checks_failed`` and its error findings and keeps a draft (bead bhn-v9chz), the manifest, its documents and ``checks.json`` within their readers' caps (``save.too_large``), the version
   commit C (parent H0) and its tag object, within its reader's cap with its tagger line (``save.too_large``), then
   B1.
6. **Record**: ``<W>/pending-save`` (:mod:`~benchhand_core.project.pending_save`), with the facts of the reply, then
   B2. A record, the record step 8 rewrites with its disposition, or the result it settles to, past its reader's
   cap is ``save.too_large``.
7. **The commit point**, under the repository's tag publication lock, since every project shares the tag
   namespace: the overlap check of step 5 again, then ``refs/tags/<pfx><semver>``, create-only, then B2. A tag
   another project published since step 5 under an overlapping prefix is ``git.tag_prefix_conflict``, and a name
   another worktree took ``save.version_taken``; each deletes the record.
8. **Branch, worktree files and index** (:mod:`~benchhand_core.project.branch_update`, §12): with ``[git] branch =
   "always"`` in the captured config and ``HEAD`` on a branch, the branch moves from H0 to C, the worktree plan
   runs and the index gets C's entries for the managed paths; otherwise, or when a precondition, the index or the
   branch says no, the version is its tag only. The disposition is recorded by matching update and B2 before the
   lock it was decided under is released, and the reply names it: ``git.branch_skipped`` with its reason (none
   under ``[git] branch = "never"``, where nothing was asked of the branch), ``save.worktree_conflict`` for a file
   whose bytes were kept, or ``save.checkout_not_updated``.
9. **Finish**: the result, ``<W>/head`` to C, the record deleted, ``HEAD.lock`` unlinked.

**Refusals [FI-9].** Every refusal that promises no version happens before step 7, and leaves through one exit:
it deletes the record if step 6 created it, unlinks each of ``index.lock`` and ``HEAD.lock`` that holds the token,
and replies with ``published: false``; an unlink that fails adds ``save.lock_left``. Any write error from the lock's
take to step 7, such as ENOSPC while staging a source blob or writing C, or EIO syncing the git dir, is
``save.write_failed``, and a sync failure on the record ``store.sync_failed``, each with ``published: false``; an
error that is no write error runs the same exit and is raised on. After step 7 nothing is refused: an error keeps
the record and both locks, replies ``published: true``, and the next open or mutator settles the save.

**The hold** lasts from the ``link()`` of ``HEAD.lock`` to its unlink, and :mod:`~benchhand_core.project.git_locks`
logs it to the file ``BENCHHAND_HOLD_LOG`` names, when that is set, for the lock-cost measurement (design-v8.7 §21). No
duration is claimed for it."""

from __future__ import annotations

import errno
import os
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import pygit2
from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.config.benchhand_schema import GitBranchMode, GitSettings
from benchhand_contracts.models.process.check_result_schema import CheckResult, CheckResultStatus
from benchhand_contracts.models.store.manifest_schema import ManifestAuthor, ManifestBumpReason
from benchhand_contracts.models.store.pending_save_schema import (
    Kind,
    PendingSaveRecord,
    PinnedHead,
    SaveDisposition,
    SaveSuggestion,
)
from benchhand_contracts.models.store.result_schema import ResultRecord
from benchhand_contracts.models.store.save_result_schema import SaveReply, SaveResultRecord
from benchhand_contracts.models.store.tag_message_schema import TagBump, VersionTagMessage
from pydantic import JsonValue, ValidationError
from pygit2.enums import FileMode

from benchhand_core.checks.result_contract import breach_reason, first_breach
from benchhand_core.drawing import cellfit
from benchhand_core.machines.library import Library, open_library
from benchhand_core.machines.project import load_machine_view, resolve_in_use
from benchhand_core.machines.resolve import ResolvedMachine
from benchhand_core.machines.snapshot import snapshot_documents, snapshot_hashes
from benchhand_core.middleware.digest import canonical_json
from benchhand_core.project.admission import admit
from benchhand_core.project.branch_update import step8
from benchhand_core.project.capture import (
    PROJECT_FILES_CAP,
    Captured,
    Widened,
    capture,
    declared_model,
    linked_project_file,
)
from benchhand_core.project.checks.loaded import LoadedProject, load_project
from benchhand_core.project.checks.run import run_save_checks, save_notes
from benchhand_core.project.checks.unlisted import missing_warning
from benchhand_core.project.drafts import captured_project_id, draft_captured
from benchhand_core.project.entities import Unrepresentable, is_project_file, project_view
from benchhand_core.project.explorations import (
    SketchJudge,
    captured_sketch,
    is_exploration_container,
)
from benchhand_core.project.git_locks import (
    HEAD_LOCK,
    INDEX_LOCK,
    IndexStat,
    holds,
    index_stat,
    release_lock,
    take_lock,
    token,
)
from benchhand_core.project.load import part_file
from benchhand_core.project.manifest import (
    MANIFEST_FILE,
    VERSION_DIR,
    DerivedVersion,
    PreviousVersion,
    SaveFacts,
    derive_version,
    manifest_bytes,
    version_manifest,
)
from benchhand_core.project.model_kernel import MOST_MODEL_BYTES
from benchhand_core.project.open import CHANGED, STALE_OPEN, Opened, handle_site, recheck_site, sparse_refusal
from benchhand_core.project.pending_save import (
    BRANCH_SKIPPED,
    SYNC_FAILED,
    WRITE_FAILED,
    RecordTooLarge,
    crossed,
    delete_pending,
    finish_save,
    pending_elsewhere,
    read_pending,
    read_save_result,
    result_elsewhere,
    write_pending,
)
from benchhand_core.project.plan_records import RECORD_INVALID, PlanSite, read_result, result_ref, utc_now
from benchhand_core.project.read import TOML_CAP_BYTES
from benchhand_core.project.refs import (
    RefMovedError,
    RefSyncError,
    TagTooLarge,
    create_ref,
    sync_ref,
    write_tag,
)
from benchhand_core.project.save_outcome import outcome_findings
from benchhand_core.project.settings import CONFIG_FILE
from benchhand_core.project.suggest import (
    PREVIOUS_DAMAGED,
    TAG_NAME_MAX,
    Baseline,
    Suggestion,
    manifest_bump,
    suggest,
    version_order,
)
from benchhand_core.project.tombstones import deleted_versions
from benchhand_core.project.toml import SAVE_INVALID
from benchhand_core.project.ulid import is_ulid
from benchhand_core.project.uncaptured import left_out_documents
from benchhand_core.project.version_tree import (
    GITIGNORE,
    VersionTree,
    case_clash,
    not_portable,
    path_too_long,
    version_tree,
)
from benchhand_core.project.versions import (
    MANIFEST_CAP,
    TAGS,
    ElsewhereTag,
    ProjectVersions,
    SavedVersions,
    VersionTag,
    baseline_of,
    documents_past_caps,
    object_header,
    overlapping,
    project_versions,
    saved_versions,
    tombstoned,
    tree_prefix,
)
from benchhand_core.record.finding import error, pointer, warning
from benchhand_core.storage.lock import StorageBusyError, hold_store_lock, hold_tag_lock

__all__ = [
    "BRANCH_SKIPPED",
    "Checked",
    "CHECKOUT_CHANGED",
    "CHECKS_FAILED",
    "CHECKS_FILE",
    "GIT_BUSY",
    "LOCK_LEFT",
    "MESSAGE_CAP_BYTES",
    "PENDING_ELSEWHERE",
    "PROJECT_FILES_CAP",
    "RESULT_STALE",
    "SAVED_ELSEWHERE",
    "STALE_OPEN",
    "SYNC_FAILED",
    "TAG_PREFIX_CHANGED",
    "TAG_PREFIX_CONFLICT",
    "TAG_PREFIX_INVALID",
    "TOO_LARGE",
    "VERSION_TAKEN",
    "WRITE_FAILED",
    "SaveRequest",
    "SaveStopped",
    "Saved",
    "check_version",
    "save_version",
]

GIT_BUSY = "save.git_busy"
CHECKOUT_CHANGED = "save.checkout_changed"
VERSION_TAKEN = "save.version_taken"
CHECKS_INVALID = "save.checks_invalid"
CHECKS_FAILED = "save.checks_failed"
MOST_LIFTED = 20
"""The most error findings of failed save checks a refused save lists beside its refusal; the rest stay in the
draft's files for the next save's checks to find again."""
TAG_PREFIX_CONFLICT = "git.tag_prefix_conflict"
TAG_PREFIX_CHANGED = "git.tag_prefix_changed"
TAG_PREFIX_INVALID = "git.tag_prefix_invalid"
LOCK_LEFT = "save.lock_left"
TOO_LARGE = "save.too_large"
RESULT_EXPIRED = "save.result_expired"
DRY_CAPTURES = 2
"""How many times a dry run captures the checkout before a change under it declines the run: the first, and one
retry."""
RESULT_STALE = "save.result_stale"
PENDING_ELSEWHERE = "save.pending_elsewhere"
SAVED_ELSEWHERE = "save.saved_elsewhere"
CHECKS_FILE = f"{VERSION_DIR}/checks.json"
MESSAGE_CAP_BYTES = 64 * 1024
"""The most bytes of a save's message: it goes into the manifest and the version commit's message."""
MAINLINE = "main"
PROJECT = "."
_SIGNATURE = ("benchhand", "benchhand@localhost")  # when no source names a name or an email for a role
_FIELDS = ("name", "email")
IDENTITY_INCOMPLETE = "save.identity_incomplete"


@dataclass(frozen=True)
class SaveRequest:
    """A ``version.save`` call: its message, its ``op_id`` (a ULID the caller makes for each new call), the version
    the caller chose, or None to take the suggestion, who asked, and the machine library's folder, or None for
    none."""

    message: str
    op_id: str
    version: str | None = None
    author: ManifestAuthor = ManifestAuthor.agent
    library: Path | None = None


@dataclass(frozen=True)
class Saved:
    """A version saved, or found again by its ``op_id`` (``retried``): its name and tag, the tag object and the
    version commit, ``base`` (H0, C's parent, or None in an unborn repository), the disposition step 8 recorded, the
    suggestion and the save checks of the save, and the warnings and notes of the reply. The suggestion's notes
    are among the findings, so it holds none, and a retry gives the same one."""

    version: str
    tag: str
    tag_object: pygit2.Oid
    version_commit: pygit2.Oid
    base: pygit2.Oid | None
    disposition: SaveDisposition | None
    findings: tuple[Finding, ...] = ()
    checks: tuple[CheckResult, ...] = ()
    suggestion: Suggestion | None = None
    retried: bool = False
    published: bool = True


@dataclass(frozen=True)
class SaveStopped:
    """A save that made no version (``published`` false), or one whose version exists and whose settlement waits for
    the next open or mutator (``published`` true). ``draft`` is the draft a refusal took."""

    finding: Finding
    findings: tuple[Finding, ...] = ()
    published: bool = False
    draft: pygit2.Oid | None = None


@dataclass(frozen=True)
class Checked:
    """A dry run of a save (:func:`check_version`, bead bhn-ylhmg): the version and tag a save would take now, or
    None when the suggestion refuses (its finding is among ``findings``), the suggestion, the save checks, and the
    findings the save's reply would carry. No version was made."""

    version: str | None
    tag: str | None
    suggestion: Suggestion | None
    checks: tuple[CheckResult, ...]
    findings: tuple[Finding, ...]


class _Refused(Exception):
    """A refusal before the commit point: the exit runs, and the reply promises no version."""

    def __init__(self, finding: Finding, *, draft: pygit2.Oid | None = None) -> None:
        super().__init__(finding.message)
        self.finding = finding
        self.draft = draft


@dataclass(frozen=True)
class _Pin:
    """What ``HEAD`` named under the lock, H0, and the index stat."""

    head: PinnedHead
    old_tip: pygit2.Oid | None
    index: IndexStat


class _Source(Mapping[str, bytes]):
    """The captured source by project-relative path, read from its blob at each access, so a save holds no more
    than the source file it reads at a time; ``.gitignore`` is the save's to write, not source. ``links`` names the
    paths captured as links."""

    def __init__(self, repo: pygit2.Repository, captured: Captured, prefix: str) -> None:
        ignore = f"{prefix}{GITIGNORE}"
        files = {path: file for path, file in captured.files.items() if file is not None and path != ignore}
        self.repo = repo
        self.blobs = {path[len(prefix) :]: file.oid for path, file in files.items()}
        self.links = frozenset(
            path[len(prefix) :] for path, file in files.items() if file.mode == FileMode.LINK
        )

    def __getitem__(self, path: str) -> bytes:
        return self.repo[self.blobs[path]].peel(pygit2.Blob).data

    def __contains__(self, path: object) -> bool:
        return path in self.blobs

    def __iter__(self) -> Iterator[str]:
        return iter(self.blobs)

    def __len__(self) -> int:
        return len(self.blobs)


@dataclass(frozen=True)
class _Settings:
    """What the captured ``benchhand.toml`` decides for the save: the tag prefix, and whether the branch is never
    moved, or always."""

    prefix: str
    branch_never: bool
    branch_always: bool


@dataclass
class _Named:
    """What step 5 decided: the version and its tag, and what the reply carries."""

    version: str
    tag: str
    suggestion: Suggestion
    previous: PreviousVersion | None
    machines: dict[str, ResolvedMachine]
    checks: tuple[CheckResult, ...]
    branch_never: bool
    branch_always: bool
    own: frozenset[str] = frozenset()
    findings: list[Finding] = field(default_factory=list)


@dataclass(frozen=True)
class _Prepared:
    """Steps 2 to 6 done: the record's commit, the record, and what step 5 decided."""

    pending: pygit2.Oid
    record: PendingSaveRecord
    named: _Named


def save_version(opened: Opened, request: SaveRequest) -> Saved | SaveStopped:
    """Save the project ``opened`` as a named version, tag only. A store lock held past its wait raises
    ``StorageBusyError``; a message that is empty, or an ``op_id`` that is no ULID, raises ``ValueError``, the
    caller's bug. A message past :data:`MESSAGE_CAP_BYTES` is ``save.too_large``, before any lock."""
    site = _request_site(opened, request)
    if isinstance(site, SaveStopped):
        return site
    library = _library(request.library)
    with hold_store_lock(site.store.common_dir, opened.project_id):
        return _Save(site, opened, request, library).run()


def check_version(opened: Opened, request: SaveRequest) -> Checked | SaveStopped:
    """Run what a save of the project ``opened`` runs up to its naming, and stop there (bead bhn-ylhmg): the capture,
    the parse with its record findings, the machines, the save checks and the suggestion. It takes the store lock
    to read, and neither ``HEAD.lock`` nor the admission's settlement: it writes no ref, tag, draft, record or
    stored reply, so the ``op_id`` stays free and no version number is used. The capture's blobs may stay as loose
    objects, which git collects. A refusal a save would give, before its checks or from them, as
    ``save.checks_failed`` with the failed checks' error findings, is a ``SaveStopped`` with ``published`` false, so
    a dry run never names a version a save would refuse. The request's rules are the save's."""
    site = _request_site(opened, request)
    if isinstance(site, SaveStopped):
        return site
    with hold_store_lock(site.store.common_dir, opened.project_id):
        return _Save(site, opened, request, _library(request.library)).dry()


def _request_site(opened: Opened, request: SaveRequest) -> PlanSite | SaveStopped:
    """The site of a save of ``opened``, once ``request`` is one: an empty message or an ``op_id`` that is no ULID
    raises ``ValueError``, the caller's bug, and a message past :data:`MESSAGE_CAP_BYTES` is ``save.too_large``."""
    if not request.message.strip():
        raise ValueError("a named save needs a message")
    if not is_ulid(request.op_id):
        raise ValueError("a named save's op_id is a ULID the caller makes for each new call")
    size = len(request.message.encode())
    if size > MESSAGE_CAP_BYTES:
        return SaveStopped(_too_large("message", size, MESSAGE_CAP_BYTES))
    site = handle_site(opened)
    return SaveStopped(site) if isinstance(site, Finding) else site


class _Save:
    def __init__(self, site: PlanSite, opened: Opened, request: SaveRequest, library: Library) -> None:
        self.site = site
        self.opened = opened
        self.store = site.store
        self.repo = site.store.repo
        self.request = request
        self.library = library
        self.prefix = tree_prefix(site.project_path)
        self.token = token(site.project_id, request.op_id)
        self.settled: tuple[Finding, ...] = ()
        self.findings: list[Finding] = []
        self.identity: _Identity | None = None

    def run(self) -> Saved | SaveStopped:
        """An incomplete identity refuses first, reading only: before the admission's settlement, ``HEAD.lock`` and the
        capture, since each of them writes. A retry of a save already published, or recorded by an earlier run, is the
        one exception: it settles that run's save and replies from what the run wrote, which needs no identity, and
        a retry that must make a new version after all refuses before ``HEAD.lock``."""
        identity = _identity(self.repo)
        if isinstance(identity, Finding) and not self._resumes():
            return self._stopped(identity)
        admitted = admit(self.site)
        if isinstance(admitted, Finding):
            return self._stopped(admitted)
        self.settled = admitted
        changed = recheck_site(self.store, self.opened)
        if changed is not None:
            return self._stopped(changed)
        saved = saved_versions(self.repo, self.site.project_id, self.site.project_path)
        retried = saved.with_op_id(self.request.op_id)
        if retried is not None:
            return self._retried(retried.name)
        if saved.elsewhere:
            return self._elsewhere(saved.elsewhere)
        occupied = self._occupied()
        if occupied is not None:
            return occupied
        if isinstance(identity, Finding):
            return self._stopped(identity)
        self.identity = identity
        try:
            if not take_lock(self.store.git_dir, HEAD_LOCK, self.token):
                return SaveStopped(_busy(HEAD_LOCK), self.settled)
        except OSError as failed:  # the take unlinked any lock it linked
            return SaveStopped(_write_failed(failed, before=True), self.settled)
        return self._locked(saved)

    def dry(self) -> Checked | SaveStopped:
        """Steps 2, 3 and 5 of a save, read only, up to the name it would take (:func:`check_version`)."""
        changed = recheck_site(self.store, self.opened)
        if changed is not None:
            return SaveStopped(changed)
        saved = saved_versions(self.repo, self.site.project_id, self.site.project_path)
        try:
            head, captured = self._dry_capture()
            source = _Source(self.repo, captured, self.prefix)
            if (linked := linked_project_file(source.links)) is not None:
                raise _Refused(linked)
            derived = self._derive(head, captured, source, draft=False)
            return self._dry_named(saved, derived, source)
        except _Refused as refused:
            return SaveStopped(refused.finding, tuple(self.findings))

    def _dry_capture(self) -> tuple[pygit2.Commit | None, Captured]:
        """Step 2's capture without ``HEAD.lock``, whose pin still holds once it is read: a git command that changed
        ``HEAD``, the index or its lock meanwhile could give a mix of two checkouts, so the capture is taken again
        once, and a second change is ``save.checkout_changed`` (PR #1818 review r1)."""
        for _ in range(DRY_CAPTURES):
            pin = self._pin()
            crossed("capture.started")
            head = self._head()
            captured = self._capture(head, pin)
            try:
                if self._pin() == pin:
                    return head, captured
            except _Refused:  # an index.lock taken meanwhile: the capture may be a mix
                continue
        message = (
            "a git command changed the checkout while the dry run read it, twice, so nothing is judged; run it again "
            "once the command ends"
        )
        raise _Refused(error(CHECKOUT_CHANGED, PROJECT, message))

    def _dry_named(self, saved: SavedVersions, derived: DerivedVersion, source: _Source) -> Checked:
        """Step 5 without its objects: the checks always, then the name the suggestion gives, when it gives one."""
        portable = not_portable(source) or path_too_long(source)
        if portable is not None:
            raise _Refused(portable)
        settings = self._settings(derived, saved)
        versions = project_versions(self.repo, settings.prefix, self.site.project_id, self.site.project_path)
        if versions.foreign:
            raise _Refused(_foreign(versions.foreign[0], settings.prefix, self.site.project_id))
        previous = self._previous(versions)
        machines, machine_findings, checks = self._judged(source)
        found = [*self.findings, *machine_findings]
        refusal = _checks_refusal(checks)
        if refusal is not None:
            return Checked(None, None, None, checks, (refusal, *found))
        suggestion = suggest(derived, snapshot_hashes(machines), None if previous is None else previous[0])
        if isinstance(suggestion, Finding):
            return Checked(None, None, None, checks, (suggestion, *found))
        version = self._chosen(suggestion)
        revision = _revision_unfit(version, derived)
        if revision is not None:
            raise _Refused(revision)
        tag = f"{settings.prefix}{version}"
        self._free(tag, version, frozenset(each.name for each in (*saved.tags, *versions.own)))
        # what a save refuses after its naming, so the dry run names no version it won't make
        failed = _checks_failed(checks, draft=False)
        if failed is not None:
            self.findings.extend(failed[1])
            raise _Refused(failed[0])
        return Checked(version, tag, suggestion, checks, (*found, *suggestion.notes))

    def _stopped(self, finding: Finding) -> SaveStopped:
        """A refusal before step 1: ``published`` says whether this ``op_id``'s save shows it published the tag
        object a ref names now (:meth:`_visible`), so a retry of a save whose settlement keeps failing never reads as
        no version, and a tag made again never reads as this save's."""
        return SaveStopped(finding, self.settled, published=self._visible())

    def _resumes(self) -> bool:
        """Whether this ``op_id`` has a save in place or recorded, which needs no identity to finish or reply."""
        pending = read_pending(self.site)
        return self._visible() or (isinstance(pending, tuple) and pending[1].op_id == self.request.op_id)

    def _visible(self) -> bool:
        """Whether evidence shows that this ``op_id``'s save published the tag object its ref names now: a pending
        record of it, here or in another worktree, or its stored result, whose tag's ref names the tag object it
        records. A tag that carries the ``op_id`` is none on its own, since a tag made again carries the same
        message, and neither is a stored result gone or unreadable."""
        op_id = self.request.op_id
        pending = read_pending(self.site)
        records = [pending[1]] if isinstance(pending, tuple) and pending[1].op_id == op_id else []
        records += pending_elsewhere(self.site, op_id)
        if any(self._names(record.tag, record.tag_object) for record in records):
            return True
        stored = self._stored()
        return isinstance(stored, SaveResultRecord) and self._names(stored.reply.tag, stored.reply.tag_object)

    def _retried(self, name: str) -> Saved | SaveStopped:
        """Step 1: a tag carries this ``op_id``, ``name`` the first the scan found; what this ``op_id``'s save
        recorded decides, never the tag alone. A save another worktree still settles, whose tag's ref names the tag
        object its record does, is ``save.pending_elsewhere``, and that worktree's state is left to it. Otherwise
        the stored result, this worktree's or one another worktree's settlement wrote, is the reply while its tag's
        ref names the tag object it records (:meth:`_checked`). A result or a record that names another tag object,
        or a tag that is gone, is ``save.result_stale``; a result gone is ``save.result_expired``, and one that
        can't be read its finding: each credits no version."""
        records = pending_elsewhere(self.site, self.request.op_id)
        settling = next((record for record in records if self._names(record.tag, record.tag_object)), None)
        if settling is not None:
            checked = self._checked(settling.tag, settling.tag_object)
            return checked or SaveStopped(_pending_elsewhere(settling.tag), self.settled, published=True)
        stored = self._stored()
        if isinstance(stored, SaveResultRecord):
            return self._checked(stored.reply.tag, stored.reply.tag_object) or _replied(
                stored.reply, self.settled
            )
        if records:
            stale = _result_stale(records[0].tag, records[0].tag_object, self._now(records[0].tag))
            return SaveStopped(stale, self.settled)
        if isinstance(stored, Finding):
            return SaveStopped(stored, self.settled)
        return SaveStopped(_result_expired(name), self.settled)

    def _occupied(self) -> Saved | SaveStopped | None:
        """Step 1 for an ``op_id`` no tag of this project carries and a stored result holds, before any lock is
        taken or tag made: publishing would leave that result in place, so a retry would get its reply and not this
        save's. A save's result, here or in another worktree, is step 1's retry of it (:meth:`_retried`), which
        credits it only while its tag's ref names the tag object it records: a tag deleted since is
        ``save.result_stale``, and no tag is made again. Another kind of call's result, such as a restore's, is
        ``write.record_invalid``, and one that can't be read its finding; None when no result holds the
        ``op_id``."""
        stored = self._stored()
        if isinstance(stored, SaveResultRecord):
            return self._retried(stored.reply.tag)
        other = read_result(self.site, self.request.op_id)
        if isinstance(other, ResultRecord):
            return SaveStopped(_not_a_save(self.site, self.request.op_id, other.kind.value), self.settled)
        refused = stored or other
        return None if refused is None else SaveStopped(refused, self.settled)

    def _checked(self, tag: str, tag_object: str) -> SaveStopped | None:
        """B2 again for ``tag``, which this ``op_id``'s save recorded with ``tag_object``, since the save that wrote
        it may have failed its barrier; then its ref read again, so a ref that moved meanwhile never counts. None
        when it names ``tag_object``; ``save.result_stale`` when it names another or is gone, and no sync is tried
        for a ref that already does; a sync that fails on the tag object recorded is ``store.sync_failed`` with
        ``published: true``."""
        failed: RefSyncError | None = None
        if self._names(tag, tag_object):
            try:
                sync_ref(self.store, f"{TAGS}{tag}", published=True)
            except RefSyncError as sync_error:
                failed = sync_error
        if not self._names(tag, tag_object):
            return SaveStopped(_result_stale(tag, tag_object, self._now(tag)), self.settled)
        if failed is not None:
            return SaveStopped(_sync_failed(failed, published=True), self.settled, published=True)
        return None

    def _target(self, tag: str) -> pygit2.Oid | None:
        """The object the ref of ``tag`` names now, read from disk, or None when it is gone. A save writes a direct
        ref; a symbolic one names only what it resolves to, and one that resolves to nothing is gone."""
        found = self.repo.references.get(f"{TAGS}{tag}")
        if found is None:
            return None
        try:
            target = found.resolve().target
        except (KeyError, pygit2.GitError):
            return None
        return target if isinstance(target, pygit2.Oid) else None

    def _now(self, tag: str) -> pygit2.Oid | str | None:
        """What the ref of ``tag`` holds now, for ``save.result_stale``: the object, ``"deleted"`` when a tombstone
        holds it, or None when it is gone."""
        target = self._target(tag)
        return (
            "deleted"
            if target is not None and tombstoned(self.repo, self.site.project_id, target)
            else target
        )

    def _names(self, tag: str, tag_object: str) -> bool:
        """Whether the ref of ``tag`` names ``tag_object`` now, and no tombstone holds it: a version deleted since,
        whose tag is still there until the open settles it, is no evidence that this save published a version
        every reader lists (design-v8.7 §5 Delete)."""
        oid = pygit2.Oid(hex=tag_object)
        return self._target(tag) == oid and not tombstoned(self.repo, self.site.project_id, oid)

    def _stored(self) -> SaveResultRecord | Finding | None:
        """The stored result of this ``op_id``: this worktree's, or one another worktree's settlement wrote."""
        stored = read_save_result(self.site, self.request.op_id)
        return stored if stored is not None else result_elsewhere(self.site, self.request.op_id)

    def _elsewhere(self, tags: tuple[ElsewhereTag, ...]) -> Saved | SaveStopped:
        """A version of this project saved from a folder no record names: a retry of it gets its stored reply while
        that reply's tag's ref names the tag object it records (:meth:`_checked`), and anything else is
        ``save.saved_elsewhere`` with ``published: false``, since its line can't be followed and nothing shows this
        ``op_id``'s save published the tag. A sync that fails on the tag object recorded says ``published: true``."""
        mine = next((tag for tag in tags if tag.op_id == self.request.op_id), None)
        stored = None if mine is None else self._stored()
        if isinstance(stored, SaveResultRecord):
            checked = self._checked(stored.reply.tag, stored.reply.tag_object)
            if checked is None:
                return _replied(stored.reply, self.settled)
            if checked.published:
                return checked
        found = mine or tags[0]
        return SaveStopped(
            _saved_elsewhere(found, self.site.project_id, self.site.project_path), self.settled
        )

    # Steps 2 to 9, under HEAD.lock

    def _locked(self, saved: SavedVersions) -> Saved | SaveStopped:
        """Steps 2 to 6 leave through the one exit; a write error there is ``save.write_failed``, and an error that
        is no write error runs the exit and is raised on."""
        try:
            prepared = self._prepared(saved)
        except _Refused as refused:
            return self._leave(refused)
        except (OSError, pygit2.GitError) as failed:
            return self._leave(_Refused(_write_failed(failed, before=True)))
        except BaseException:
            self._exit()
            raise
        try:
            self._publish(prepared.named, pygit2.Oid(hex=prepared.record.tag_object))
        except _Refused as refused:
            return self._leave(refused)
        except RefSyncError as failed:
            return self._kept(failed)
        return self._after_commit(prepared)

    def _prepared(self, saved: SavedVersions) -> _Prepared:
        pin = self._pin()
        crossed("capture.started")
        head = self._head()
        captured = self._capture(head, pin)
        source = _Source(self.repo, captured, self.prefix)
        if (linked := linked_project_file(source.links)) is not None:
            raise _Refused(linked)
        derived = self._derive(head, captured, source)
        self._check_checkout(pin, head, captured)
        crossed("checkout.checked")
        named = self._name(saved, derived, source)
        failed = _checks_failed(named.checks)
        if failed is not None:
            draft = self._draft(head, captured)
            self.findings.extend(failed[1])
            raise _Refused(failed[0], draft=draft)
        crossed("step5.objects")
        tree, commit, tag_object = self._objects(pin, captured, derived, named)
        crossed("step5.written")
        record = PendingSaveRecord(
            format="benchhand.pending-save/1",
            op_id=self.request.op_id,
            project_path=self.site.project_path,  # type: ignore[arg-type]  # the open checked its shape
            tag=named.tag,
            tag_object=str(tag_object),
            version_commit=str(commit),
            head=pin.head,
            old_tip=None if pin.old_tip is None else str(pin.old_tip),
            disposition=None,
            index_installed=False,
            worktree_plan=list(tree.plan),
            findings=[*self.findings, *named.findings],
            checks=list(named.checks),
            suggestion=_suggestion_record(named.suggestion),
            branch_never=named.branch_never,
            branch_always=named.branch_always,
        )
        pending = self._record(record, [*tree.written, commit, tag_object, *captured.blobs()])
        crossed("step6.recorded")
        return _Prepared(pending, record, named)

    def _pin(self) -> _Pin:
        """Step 2, after ``HEAD.lock``: what ``HEAD`` names and H0, then ``index.lock`` and the index stat."""
        head = self.repo.references.get("HEAD")
        assert head is not None  # a repository always has HEAD
        if head.type == pygit2.enums.ReferenceType.SYMBOLIC:
            branch = str(head.target)
            found = self.repo.references.get(branch)
            oid = None if found is None else found.resolve().target
            pinned = PinnedHead(kind=Kind.branch, branch=branch, oid=None if oid is None else str(oid))
        else:
            oid = head.target
            pinned = PinnedHead(kind=Kind.detached, branch=None, oid=str(oid))
        if (self.store.git_dir / INDEX_LOCK).exists():
            raise _Refused(_busy(INDEX_LOCK))
        tip = None if oid is None else pygit2.Oid(hex=str(oid))
        index = index_stat(self.store.git_dir)
        # a sparse checkout that finished since step 0 is in the index this pin records
        hidden = sparse_refusal(self.store, self.site.project_path)
        if hidden is not None:
            raise _Refused(hidden)
        return _Pin(pinned, tip, index)

    def _head(self) -> pygit2.Commit | None:
        reference = self.repo.references.get(self.site.state.ref("head"))
        return None if reference is None else self.repo[reference.target].peel(pygit2.Commit)

    def _capture(self, head: pygit2.Commit | None, pin: _Pin) -> Captured:
        """Step 3's capture, over ``<W>/head``'s source paths and H0's: C is H0's tree with the captured paths
        replaced, so each source path H0 holds must be captured, or recorded absent."""
        base = None if pin.old_tip is None else self.repo[pin.old_tip].peel(pygit2.Tree)
        captured = capture(
            self.repo,
            self.site.folder,
            self.site.project_path,
            None if head is None else head.tree,
            Widened((GITIGNORE,), () if base is None else (base,)),
            bounded=True,  # a named save publishes a version: past the bound, no push of it would succeed
        )
        if isinstance(captured, Finding):
            raise _Refused(captured)
        self.findings.extend(captured.findings)
        held = [path for path, file in captured.files.items() if file is not None]
        if (
            left_out := left_out_documents(self.repo, self.site.folder, self.site.project_path, held)
        ) is not None:
            self.findings.append(left_out)
        return captured

    def _draft(self, head: pygit2.Commit | None, captured: Captured) -> pygit2.Oid | None:
        """The draft a refusal takes of the capture, once its ``benchhand.toml`` names no other project: a capture
        whose config parses and names another project id is ``project.changed``, and no draft is taken."""
        found = captured_project_id(self.repo, captured, self.site.project_path)
        if found is not None and found != self.site.project_id:
            raise _Refused(_changed(found, self.site.project_id))
        ignore = f"{self.prefix}{GITIGNORE}"
        source = {path: file for path, file in captured.files.items() if path != ignore}
        return draft_captured(self.store, self.site.state, head, Captured(source, captured.findings)).draft

    def _derive(
        self, head: pygit2.Commit | None, captured: Captured, source: _Source, *, draft: bool = True
    ) -> DerivedVersion:
        """Step 3's parse. The project files a loader reads are held together while they load, so their bytes, from
        their blobs' headers, are within :data:`PROJECT_FILES_CAP` before any is read. A refusal takes a draft of
        the capture unless ``draft`` is false, as for a dry run."""
        total = sum(
            object_header(self.repo, source.blobs[path])[1] for path in source if is_project_file(path)
        )
        if total > PROJECT_FILES_CAP:
            raise _Refused(_too_large("project files", total, PROJECT_FILES_CAP))
        derived = derive_version(source, source.links)
        if isinstance(derived, Unrepresentable):
            taken = self._draft(head, captured) if draft else None
            self.findings.extend(derived.findings[1:])
            raise _Refused(derived.findings[0], draft=taken)
        self.findings.extend(derived.findings)
        return derived

    def _check_checkout(self, pin: _Pin, head: pygit2.Commit | None, captured: Captured) -> None:
        """Step 4: the lock still holds the token, no ``index.lock``, and the index stat unchanged."""
        git_dir = self.store.git_dir
        if (
            holds(git_dir, HEAD_LOCK, self.token)
            and not (git_dir / INDEX_LOCK).exists()
            and index_stat(git_dir) == pin.index
        ):
            return
        draft = self._draft(head, captured)
        message = (
            "a git command rewrote the index or the files while the save captured them, so no version was made; "
            "the capture is kept as a draft, and a retry once the command ends saves what is on disk then"
        )
        raise _Refused(error(CHECKOUT_CHANGED, PROJECT, message), draft=draft)

    # Step 5

    def _name(self, saved: SavedVersions, derived: DerivedVersion, source: _Source) -> _Named:
        portable = not_portable(source) or path_too_long(source)
        if portable is not None:
            raise _Refused(portable)
        settings = self._settings(derived, saved)
        versions = project_versions(self.repo, settings.prefix, self.site.project_id, self.site.project_path)
        if versions.foreign:
            raise _Refused(_foreign(versions.foreign[0], settings.prefix, self.site.project_id))
        previous = self._previous(versions)
        machines, machine_findings, checks = self._judged(source)
        refusal = _checks_refusal(checks)
        if refusal is not None:
            raise _Refused(refusal)
        suggestion = suggest(derived, snapshot_hashes(machines), None if previous is None else previous[0])
        if isinstance(suggestion, Finding):
            raise _Refused(suggestion)
        version = self._chosen(suggestion)
        revision = _revision_unfit(version, derived)
        if revision is not None:
            raise _Refused(revision)
        tag = f"{settings.prefix}{version}"
        own = frozenset(each.name for each in (*saved.tags, *versions.own))
        self._free(tag, version, own)
        named = _Named(
            version,
            tag,
            suggestion,
            None if previous is None else previous[1],
            machines,
            checks,
            settings.branch_never,
            settings.branch_always,
            own,
        )
        named.findings.extend((*machine_findings, *suggestion.notes))
        return named

    def _settings(self, derived: DerivedVersion, saved: SavedVersions) -> _Settings:
        """What the captured ``benchhand.toml`` decides: its project id is the open's, and its prefix the one the
        project's versions hold."""
        document = derived.entities.settings
        project = document.get("project")
        found = project.get("id") if isinstance(project, dict) else None
        if found != self.site.project_id:
            raise _Refused(_changed(found, self.site.project_id))
        git = document.get("git", {})
        try:
            settings = GitSettings.model_validate(git if isinstance(git, dict) else None)
        except ValidationError as invalid:
            raise _Refused(_git_invalid(invalid)) from invalid
        if saved.prefixes and settings.tag_prefix not in saved.prefixes:
            raise _Refused(_prefix_changed(settings.tag_prefix, saved.prefixes))
        return _Settings(
            settings.tag_prefix,
            settings.branch == GitBranchMode.never,
            settings.branch == GitBranchMode.always,
        )

    def _free(self, tag: str, version: str, own: frozenset[str]) -> None:
        """The tag name is one git takes, no tag or tombstone of the project holds it, and no other tag shares a
        version prefix with it."""
        if not pygit2.reference_is_valid_name(f"{TAGS}{tag}"):
            raise _Refused(_prefix_invalid(tag))
        if len(tag.encode()) > TAG_NAME_MAX:
            raise _Refused(_tag_too_long(tag))
        if self.repo.references.get(f"{TAGS}{tag}") is not None:
            raise _Refused(_taken(tag))
        clash = overlapping(self.repo, tag, own)
        if clash is not None:
            raise _Refused(_overlap(clash, tag))
        deleted = deleted_versions(self.repo, self.site.project_id)
        if isinstance(deleted, Finding):
            raise _Refused(deleted)
        if version in deleted:
            raise _Refused(_taken(tag, deleted=True))

    def _previous(self, versions: ProjectVersions) -> tuple[Baseline, PreviousVersion] | None:
        tag = versions.previous()
        if tag is None:
            return None
        try:  # another worktree's save of it may still wait for the B2 of its tag
            sync_ref(self.store, f"{TAGS}{tag.name}")
        except RefSyncError as failed:
            raise _Refused(_sync_failed(failed, published=False)) from failed
        found = None if tag.damaged else baseline_of(self.repo, tag)
        if found is None:
            message = f"the version {tag.name} that this save follows isn't what a save writes, so no version is made"
            raise _Refused(error(PREVIOUS_DAMAGED, PROJECT, message, subject=tag.name))
        return found

    def _chosen(self, suggestion: Suggestion) -> str:
        chosen = self.request.version
        if chosen is None:
            return suggestion.suggested
        order = version_order(chosen, suggestion.previous)
        if order is not None:
            raise _Refused(order)
        return chosen

    def _judged(
        self, source: _Source
    ) -> tuple[dict[str, ResolvedMachine], list[Finding], tuple[CheckResult, ...]]:
        """The machines the project uses and the save checks, both over the captured project files, with the
        machines' findings and the save's advisory notes. A captured link
        among them, or at ``explorations`` or a folder of it, is a link there too, so the checks never read through
        it. Each sketch a round names is judged from its captured blob, its size read before any byte and one at a
        time, so no sketch enters the view."""
        models = [path for path in self._declared_models(source) if self._small(source, path)]
        files = {path: source[path] for path in (*filter(is_project_file, source), *models)}
        links = frozenset(path for path in source.links if path in files or is_exploration_container(path))
        files.update((path, b"") for path in links - files.keys())
        machines: dict[str, ResolvedMachine] = {}
        findings: list[Finding] = list(self.library.findings)
        judge = self._sketches(source)
        with project_view(files, links) as root:
            if isinstance(root, Unrepresentable):
                raise _Refused(root.findings[0])
            view = load_machine_view(root)
            for process in view.needed:
                resolved = resolve_in_use(view, self.library, process)
                if isinstance(resolved, ResolvedMachine):
                    machines[process] = resolved
                else:
                    findings.extend(resolved)
            loaded = load_project(root, judge)
            unsupported = _unsupported_sheets(loaded)
            if unsupported:
                self.findings.extend(unsupported[1:])
                raise _Refused(unsupported[0])
            checks = run_save_checks(loaded)
            findings.extend(save_notes(loaded))
            findings.extend(missing_warning(loaded, loaded.flow.model))  # bead bhn-fvu9j
        return machines, findings, checks

    def _declared_models(self, source: _Source) -> Iterator[str]:
        """The captured path of the model each captured ``part.toml`` declares, at any depth below its part's folder
        as the build reads it (``kernel.part_plan``), so the ``references`` check judges the model the build would
        send (PR #1810 review r1). A ``part.toml`` that is a link, past ``TOML_CAP_BYTES`` or not TOML, or a model
        outside its part's folder or reached through a captured link, gives none: the build refuses those itself."""
        for path in source:
            pn = _part_of(path)
            if (
                pn is None
                or path in source.links
                or object_header(self.repo, source.blobs[path])[1] > TOML_CAP_BYTES
            ):
                continue
            declared = declared_model(pn, source[path])
            if declared is not None and not _through_link(source, declared):
                yield declared

    def _small(self, source: _Source, path: str) -> bool:
        """Whether the captured ``path`` is a blob the ``references`` check reads a model's imports from, within
        ``MOST_MODEL_BYTES``; a larger one, or a link, is judged by no import."""
        oid = source.blobs.get(path)
        return (
            oid is not None
            and path not in source.links
            and object_header(self.repo, oid)[1] <= MOST_MODEL_BYTES
        )

    def _sketches(self, source: _Source) -> SketchJudge:
        """The judge of the captured sketches of ``source``, by their blobs' size, then their bytes."""

        def judge(path: str) -> str | None:
            oid = source.blobs.get(path)
            size = None if oid is None or path in source.links else object_header(self.repo, oid)[1]
            return captured_sketch(path, source.links, size, lambda: source[path])

        return judge

    def _objects(
        self, pin: _Pin, captured: Captured, derived: DerivedVersion, named: _Named
    ) -> tuple[VersionTree, pygit2.Oid, pygit2.Oid]:
        """The end of step 5: C's tree, C and the tag object, each document within its reader's cap."""
        bump = manifest_bump(named.suggestion, named.version)
        facts = SaveFacts(
            project_id=self.site.project_id,
            project=self.site.project_path,
            version=named.version,
            line=MAINLINE,
            message=self.request.message,
            author=self.request.author,
            created_at=utc_now(),
            machines=snapshot_hashes(named.machines),
            previous=named.previous,
            bump=bump,
        )
        manifest = manifest_bytes(version_manifest(derived, facts))
        if len(manifest) > MANIFEST_CAP:
            raise _Refused(_too_large("manifest", len(manifest), MANIFEST_CAP))
        _check_documents(derived.documents)
        documents = {
            **derived.documents,
            **snapshot_documents(named.machines),
            MANIFEST_FILE: manifest,
            CHECKS_FILE: _checks_bytes(named.checks),
        }
        base = None if pin.old_tip is None else self.repo[pin.old_tip].peel(pygit2.Tree)
        tree = version_tree(self.repo, base, captured, self.prefix, documents)
        written = (*captured.files, *(f"{self.prefix}{path}" for path in (*documents, GITIGNORE)))
        clash = case_clash(self.repo, tree.tree, written, self.prefix)
        if clash is not None:
            raise _Refused(clash)
        message = f"benchhand: {named.tag}: {self.request.message.strip()}\n"
        parents = [] if pin.old_tip is None else [pin.old_tip]
        identity = self.identity
        assert identity is not None  # a save that runs past the admission holds a complete identity
        commit = self.repo.create_commit(
            None, identity.author, identity.committer, message, tree.tree, parents
        )
        tag_message = VersionTagMessage(
            op_id=self.request.op_id,
            author=self.request.author,
            bump=None if bump is None else TagBump(suggested=bump.suggested, chosen=bump.chosen),
            project_id=self.site.project_id,
            project_path=self.site.project_path,
        )
        text = canonical_json(tag_message.model_dump(mode="json")).decode()
        try:
            tag_object = write_tag(
                self.store, name=named.tag, target=commit, tagger=identity.committer, message=text
            )
        except TagTooLarge as large:
            raise _Refused(_too_large(large.what, large.size, large.cap)) from large
        return tree, commit, tag_object

    # Steps 6 and 7

    def _record(self, record: PendingSaveRecord, written: list[pygit2.Oid]) -> pygit2.Oid:
        try:
            return write_pending(self.site, record, written)
        except RecordTooLarge as large:
            raise _Refused(_too_large(large.record, large.size, large.cap)) from large
        except RefSyncError as failed:
            raise _Refused(_sync_failed(failed, published=False)) from failed

    def _publish(self, named: _Named, tag_object: pygit2.Oid) -> None:
        """Step 7, the commit point, under the repository's tag publication lock: no other tag shares a version
        prefix with this one now, then the create. Anything but a published tag is a refusal; a published tag
        whose sync failed is raised on as ``RefSyncError`` with ``published`` true."""
        tag = named.tag
        try:
            with hold_tag_lock(self.store.common_dir):
                clash = overlapping(self.repo, tag, named.own)
                if clash is not None:
                    raise _Refused(_overlap(clash, tag))
                create_ref(self.store, f"{TAGS}{tag}", tag_object, publishes=True)
        except pygit2.AlreadyExistsError as taken:
            raise _Refused(_taken(tag, since=True)) from taken
        except StorageBusyError as busy:
            raise _Refused(busy.finding()) from busy
        except RefSyncError:
            raise
        except (OSError, pygit2.GitError) as failed:
            found = self.repo.references.get(f"{TAGS}{tag}")
            if found is None or found.target != tag_object:
                raise _Refused(_write_failed(failed, before=True)) from failed
            raise RefSyncError(f"{TAGS}{tag}", True, OSError(errno.EIO, str(failed))) from failed

    def _after_commit(self, prepared: _Prepared) -> Saved | SaveStopped:
        record, pending = prepared.record, prepared.pending
        try:
            crossed("published")
            pending, record = step8(self.site, pending, record)
            crossed("step8.recorded")
            disposition = finish_save(self.site, pending, record)
        except (OSError, pygit2.GitError, RefMovedError, ValueError) as failed:
            return self._kept(failed)
        return Saved(
            prepared.named.version,
            prepared.named.tag,
            pygit2.Oid(hex=record.tag_object),
            pygit2.Oid(hex=record.version_commit),
            None if record.old_tip is None else pygit2.Oid(hex=record.old_tip),
            disposition,
            (
                *self.settled,
                *self.findings,
                *prepared.named.findings,
                *outcome_findings(self.repo, record, disposition),
            ),
            prepared.named.checks,
            replace(prepared.named.suggestion, notes=()),
        )

    def _kept(self, failed: Exception) -> SaveStopped:
        """An error after the commit point: the version exists, and the record and both locks stay."""
        if isinstance(failed, RefSyncError):
            finding = _sync_failed(failed, published=True)
        else:
            finding = _write_failed(failed, before=False)
        return SaveStopped(finding, (*self.settled, *self.findings), published=True)

    # The exit

    def _leave(self, refused: _Refused) -> SaveStopped:
        """The one exit of a refusal before the commit point: the record deleted, the locks unlinked."""
        left = self._exit()
        findings = (*self.settled, *self.findings, *left)
        return SaveStopped(refused.finding, findings, published=False, draft=refused.draft)

    def _exit(self) -> list[Finding]:
        """Delete this save's record, if step 6 created it, and unlink each lock that holds its token; a removal
        that fails is ``save.lock_left``."""
        left: list[Finding] = []
        try:
            pending = read_pending(self.site)
            if isinstance(pending, tuple) and pending[1].op_id == self.request.op_id:
                delete_pending(self.site, pending[0])
        except (OSError, pygit2.GitError, RefMovedError):
            left.append(_left("<W>/pending-save"))
        for name in (INDEX_LOCK, HEAD_LOCK):
            try:
                release_lock(self.store.git_dir, name, self.token)
            except OSError:
                left.append(_left(name))
        return left


def _replied(reply: SaveReply, settled: tuple[Finding, ...]) -> Saved:
    """The stored reply of a save, as a retry with its ``op_id`` gives it."""
    suggestion = reply.suggestion
    return Saved(
        reply.version,
        reply.tag,
        pygit2.Oid(hex=reply.tag_object),
        pygit2.Oid(hex=reply.version_commit),
        None if reply.base is None else pygit2.Oid(hex=reply.base),
        reply.disposition,
        (
            *settled,
            *(
                Finding.model_validate(each.model_dump(mode="json", exclude_unset=True))
                for each in reply.findings
            ),
        ),
        tuple(reply.checks),
        Suggestion(suggestion.previous, suggestion.suggested, suggestion.bump, tuple(suggestion.reasons)),
        retried=True,
    )


def _suggestion_record(suggestion: Suggestion) -> SaveSuggestion:
    """The suggestion as the record and the result hold it. A reason that isn't ambiguous leaves ``ambiguous`` out,
    as the manifest does: the contract takes only ``true`` there, never null."""
    reasons = [
        ManifestBumpReason.model_validate(reason.model_dump(mode="json", exclude_none=True))
        for reason in suggestion.reasons
    ]
    return SaveSuggestion(
        previous=suggestion.previous, suggested=suggestion.suggested, bump=suggestion.bump, reasons=reasons
    )


def _check_documents(documents: Mapping[str, bytes]) -> None:
    """The entity documents within the caps their reader reads a version's with: each, in number, and in all."""
    past = documents_past_caps(documents)
    if past is not None:
        what, size, cap, unit = past
        raise _Refused(_too_large(what, size, cap, unit=unit))


def _library(folder: Path | None) -> Library:
    return Library(Path(), None, {}) if folder is None else open_library(folder)


def _checks_wire(checks: tuple[CheckResult, ...]) -> list[JsonValue]:
    return [check.model_dump(mode="json", by_alias=True, exclude_none=True) for check in checks]


def _checks_bytes(checks: tuple[CheckResult, ...]) -> bytes:
    return canonical_json(_checks_wire(checks))


def _revision_unfit(version: str, derived: DerivedVersion) -> Finding | None:
    """The record checks' code when a build of the version draws a part's sheet (``cellfit.draws_sheet``: a made part
    with a ``[drawing]`` table, in a project with the ``[drawing]`` defaults) and the title block's Rev. cell, which
    holds the version's semver, can't hold ``version`` even at the smallest size (bead bhn-h3q4z). A project that
    draws no sheet takes any version name."""
    found = cellfit.revision_problem(version)
    if found is None or not _draws_a_sheet(derived):
        return None
    message = f"the version {version[:64]} {found.text}, and a part of the project has a sheet, so no version was made"
    return error(found.code, PROJECT, message, subject="revision", action="Name a shorter version.")


def _draws_a_sheet(derived: DerivedVersion) -> bool:
    drawings = derived.entities.of_kind("drawing")
    return any(
        cellfit.draws_sheet(derived.entities.settings, part, drawings.get(f"{pn}/drawing"))
        for pn, part in derived.entities.of_kind("part").items()
    )


_SHEET_UNSUPPORTED_ACTION = "Write one of the values the message names, which the sheet layer draws."


def _unsupported_sheets(project: LoadedProject) -> list[Finding]:
    """A ``drawing.unsupported`` error for each sheet orientation or size of a part's ``[drawing.sheet]`` or of
    ``benchhand.toml``'s ``default_sheet`` that the drawing layer doesn't draw, so the save makes no version the build
    would leave undrawn (bead bhn-tokcz). A version saved before this refusal still opens and builds: its sheet is
    ``unknown`` with ``drawing.unsupported`` and no PDF (``kernel.sheet_stage``)."""
    settings = project.settings.document or {}
    product = settings.get("drawing")
    tables: list[tuple[str, str | None, object, tuple[str, ...]]] = [
        (
            project.settings.path,
            None,
            product.get("default_sheet") if isinstance(product, dict) else None,
            ("drawing", "default_sheet"),
        )
    ]
    for pn, part in project.parts.items():
        drawing = (part.document or {}).get("drawing")
        sheet = drawing.get("sheet") if isinstance(drawing, dict) else None
        tables.append((part_file(pn), pn, sheet, ("drawing", "sheet")))
    return [
        error(
            cellfit.UNSUPPORTED,
            path,
            f"{problem.message(path)}, so no version was made",
            pointer=pointer(*problem.at),
            subject=pn or problem.field,
            action=_SHEET_UNSUPPORTED_ACTION,
        )
        for path, pn, sheet, at in tables
        for problem in cellfit.sheet_table_problems(sheet, at)
    ]


def _checks_refusal(checks: tuple[CheckResult, ...]) -> Finding | None:
    """``save.checks_invalid`` for the first result that breaks the published check-result contract, which the
    generated model lets through (a ``limit`` with no ``measured`` value), so that no version holds a ``checks.json``
    that breaks it. None when each keeps it (bead bhn-po3d4)."""
    breach = first_breach(_checks_wire(checks))
    if breach is None:
        return None
    message = (
        f"the save's checks break their contract at {breach.pointer or '/'}: {breach_reason(breach)}, "
        "so no version was made"
    )
    return error(CHECKS_INVALID, CHECKS_FILE, message, pointer=breach.pointer or None, subject=PROJECT)


def _part_of(path: str) -> str | None:
    """The part whose ``part.toml`` is at ``path``, or None for another file."""
    parts = path.split("/")
    return parts[1] if len(parts) == 3 and path == part_file(parts[1]) else None


def _through_link(source: _Source, path: str) -> bool:
    """Whether a captured link stands at ``path`` or a folder on the way to it."""
    parts = path.split("/")
    return any("/".join(parts[:depth]) in source.links for depth in range(1, len(parts) + 1))


def _checks_failed(
    checks: tuple[CheckResult, ...], *, draft: bool = True
) -> tuple[Finding, list[Finding]] | None:
    """``save.checks_failed`` and the error findings of the save checks that failed, at most :data:`MOST_LIFTED` of
    them, or None when no check failed (bead bhn-v9chz). A failed check is a fact the version would carry to its
    builds and its release, so the save makes none: the refusal names each failure at the top of the reply, where
    the guidance reads it, and the capture is kept as a draft, which a dry run (``draft`` false) never makes."""
    failed = [check for check in checks if check.status is CheckResultStatus.fail]
    if not failed:
        return None
    lifted: list[Finding] = []
    for check in failed:
        listed = (check.report or {}).get("findings", [])
        for each in listed if isinstance(listed, list) else []:
            if isinstance(each, dict) and each.get("severity") == Severity.error.value:
                lifted.append(Finding.model_validate({k: v for k, v in each.items() if k != "status"}))
    names = ", ".join(dict.fromkeys(check.check for check in failed))
    kept = "the capture is kept as a draft" if draft else "the dry run keeps no draft"
    message = f"the save checks {names} failed with {len(lifted) or len(failed)} error(s), so no version was made; {kept}"
    action = "Fix what each error finding names, then call version.save again with a new op_id."
    refusal = error(CHECKS_FAILED, PROJECT, message, subject=PROJECT, action=action)
    return refusal, lifted[:MOST_LIFTED]


@dataclass(frozen=True)
class _Identity:
    """Who a version is signed by, as git resolves the two roles apart: the author of the commit, and the committer of
    the commit and the tagger of its tag."""

    author: pygit2.Signature
    committer: pygit2.Signature


def _identity(repo: pygit2.Repository) -> _Identity | Finding:
    """The identity of the version commit and its tag, read as git reads it and never guessed. Each role takes its
    name and its email from the first source that sets one: ``GIT_AUTHOR_*`` or ``GIT_COMMITTER_*``, then
    ``author.*`` or ``committer.*``, then ``user.*``. A role no source names at all signs as ``benchhand``. A role
    with a name and no email, or the reverse, or a blank one, is a mistake the user can fix in a line, and signing as
    ``benchhand`` would drop what they set: the save refuses and names the source."""
    config = repo.config
    roles = [_role(config, "author", "AUTHOR"), _role(config, "committer", "COMMITTER")]
    for role in roles:
        if isinstance(role, Finding):
            return role
    author, committer = roles
    assert isinstance(author, pygit2.Signature) and isinstance(committer, pygit2.Signature)
    return _Identity(author, committer)


def _role(config: pygit2.Config, role: str, env: str) -> pygit2.Signature | Finding:
    found = {field_: _first_source(config, role, env, field_) for field_ in _FIELDS}
    if all(source is None for source in found.values()):
        return pygit2.Signature(*_SIGNATURE)
    blank = [
        f"user.{field_}" if source is None else source[0]
        for field_, source in found.items()
        if source is None or not _usable(source[1])
    ]
    if blank:
        return _identity_incomplete(blank)
    name, email = (found[field_] for field_ in _FIELDS)
    assert name is not None and email is not None  # no source was blank
    return pygit2.Signature(name[1], email[1])


def _usable(value: str) -> bool:
    """A value a signature holds: not blank, and with no angle bracket or control character, which git drops from
    an identity and a commit's header can't carry."""
    return bool(value) and not any(char in "<>" or ord(char) < 0x20 or ord(char) == 0x7F for char in value)


def _first_source(config: pygit2.Config, role: str, env: str, field_: str) -> tuple[str, str] | None:
    """The label and the stripped value of the first source that sets ``field_`` for the role, blank or not."""
    variable = f"GIT_{env}_{field_.upper()}"
    if variable in os.environ:
        return variable, os.environ[variable].strip()
    for key in (f"{role}.{field_}", f"user.{field_}"):
        if key in config:
            return key, _config_value(config, key)
    return None


def _config_value(config: pygit2.Config, key: str) -> str:
    try:
        return (config[key] or "").strip()
    except KeyError:
        return ""


def _identity_incomplete(blank: list[str]) -> Finding:
    keys = " and ".join(blank)
    hint = (
        f"`git config {blank[0]} <value>`"
        if "." in blank[0]
        else f"a value for {blank[0]} in the environment"
    )
    message = (
        f"the git identity has no usable {keys} (a name and an email are not blank and hold no angle bracket or control character), and a version is signed with both a name and an email or "
        f"with neither, so no version was made; set it with {hint}, or unset both"
    )
    return error(IDENTITY_INCOMPLETE, PROJECT, message, subject=blank[0])


def _busy(lock: str) -> Finding:
    message = (
        f"git holds {lock} in this worktree, so the save wrote nothing; retry once the git command ends, or delete "
        f"{lock} when no git process runs"
    )
    return error(GIT_BUSY, PROJECT, message, subject=lock)


def _changed(found: Any, opened: str) -> Finding:
    message = (
        f"the captured benchhand.toml names the project {found!r}, and this handle opened {opened}, so no version "
        "was made; open the folder again"
    )
    return error(CHANGED, CONFIG_FILE, message)


def _git_invalid(invalid: ValidationError) -> Finding:
    detail = invalid.errors()[0].get("msg", "a value its contract refuses")
    message = (
        f"the [git] table of the captured benchhand.toml breaks its contract ({detail}), so the tag prefix isn't "
        "known and no version was made"
    )
    return error(SAVE_INVALID, CONFIG_FILE, message, subject="git")


def _tag_too_long(tag: str) -> Finding:
    size = len(tag.encode())
    message = (
        f"the tag {tag[:32]}… is {size:,} bytes, past the {TAG_NAME_MAX} git can write, because a loose tag is "
        "written through a lock file in a file name of 255 bytes, so no version is made; choose a shorter version "
        "name, since the tag prefix is fixed after the first version"
    )
    return error(TAG_PREFIX_INVALID, PROJECT, message, subject=tag[:64])


def _prefix_changed(prefix: str, established: frozenset[str]) -> Finding:
    held = ", ".join(repr(each) for each in sorted(established))
    message = (
        f"this project's versions are tagged under {held}, and a project's tag prefix is fixed after its first "
        f"version, so no version is made under {prefix!r}; set [git] tag_prefix back to {held}"
    )
    return error(TAG_PREFIX_CHANGED, CONFIG_FILE, message, subject=prefix)


def _prefix_invalid(tag: str) -> Finding:
    message = (
        f"{tag} is no tag name git takes, so no version is made; give [git] tag_prefix a value that doesn't start "
        "with a dot or hold '..', '@{' or a lock suffix"
    )
    return error(TAG_PREFIX_INVALID, CONFIG_FILE, message, subject=tag)


def _overlap(clash: str, tag: str) -> Finding:
    message = (
        f"the tag {clash} names no version of this project and shares a version prefix with {tag}, so each "
        "project would read the other's tags as its own versions and no version is made; give this project a "
        "[git] tag_prefix that no other tag starts with"
    )
    return error(TAG_PREFIX_CONFLICT, PROJECT, message, subject=clash)


def _result_stale(tag: str, tag_object: str, target: pygit2.Oid | str | None) -> Finding:
    if target is None:
        now = "its ref is gone"
    elif target == "deleted":
        now = "a tombstone holds that tag object, so the version is deleted"
    else:
        now = f"its ref names {target} now"
    message = (
        f"this op_id's save recorded {tag} as the tag object {tag_object}, and {now}: the tag was made again or "
        "deleted since, so nothing shows this op_id's save published the tag there and no version is credited to "
        "it; save again with a new op_id"
    )
    return error(RESULT_STALE, PROJECT, message, subject=tag)


def _not_a_save(site: PlanSite, op_id: str, kind: str) -> Finding:
    name = result_ref(site, op_id)
    message = (
        f"{name} is the reply of a {kind} call, not of a named save, so no version was made; a new save takes a "
        "new op_id"
    )
    return Finding(code=RECORD_INVALID, severity=Severity.error, subject=name, message=message)


def _result_expired(tag: str) -> Finding:
    message = (
        f"{tag} carries this op_id, and its stored reply is gone, as once it expired: a tag made again carries the "
        "same message, so nothing shows this op_id's save published the tag, and no version is credited to it; "
        "save again with a new op_id"
    )
    return error(RESULT_EXPIRED, PROJECT, message, subject=tag)


def _pending_elsewhere(tag: str) -> Finding:
    message = (
        f"{tag} was saved by this op_id in another worktree, and that worktree hasn't finished its settlement yet; "
        "the version is published, and the next open or benchhand write there finishes it"
    )
    return error(PENDING_ELSEWHERE, PROJECT, message, subject=tag)


def _saved_elsewhere(tag: ElsewhereTag, project_id: str, project_path: str) -> Finding:
    if tag.other is not None:
        held = (
            f"its version holds the manifest of another project, {tag.other}, in {tag.folder}, the folder its tag "
            "records, so it is no version of this project"
        )
    elif tag.damaged and tag.missing:
        held = f"its version holds no manifest in {tag.folder}, the folder its tag records, so a save never wrote it"
    elif tag.damaged:
        held = f"its version's manifest in {tag.folder}, the folder its tag records, isn't what a save writes"
    else:
        held = (
            f"its tag records no folder and its version holds no manifest in {project_path}, so it was saved from a "
            "folder no record names"
        )
    message = (
        f"the tag {tag.name} names this project, {project_id}, and {held}; its version line can't be followed, so "
        "no version is made here"
    )
    return error(SAVED_ELSEWHERE, PROJECT, message, subject=tag.name)


def _foreign(tag: VersionTag, prefix: str, project_id: str) -> Finding:
    names = "no version of this project" if tag.other is None else f"the project {tag.other}, not this one"
    message = (
        f"the tag {tag.name} is under the tag prefix {prefix!r} of this project, {project_id}, and names {names}, "
        "so no version is made; give this project a [git] tag_prefix no other tag uses"
    )
    return error(TAG_PREFIX_CONFLICT, PROJECT, message, subject=tag.name)


def _taken(tag: str, *, since: bool = False, deleted: bool = False) -> Finding:
    if deleted:
        when = "a deleted version had it, and a deleted version's name is never used again"
    elif since:
        when = "another save took it since this one chose it"
    else:
        when = "a tag holds it"
    return error(
        VERSION_TAKEN, PROJECT, f"the version name {tag} is taken: {when}, so no version is made", subject=tag
    )


def _too_large(what: str, size: int, cap: int, *, unit: str = "bytes") -> Finding:
    message = (
        f"the save's {what} would be {size:,} {unit}, past the {cap:,} its reader takes, so nothing was written and "
        "no version was made"
    )
    return error(TOO_LARGE, PROJECT, message, subject=what)


def _write_failed(failed: Exception, *, before: bool) -> Finding:
    reason = failed.strerror if isinstance(failed, OSError) and failed.strerror else type(failed).__name__
    if before:
        message = f"an object, ref or lock of the save couldn't be written ({reason}), so no version was made"
    else:
        message = (
            f"the version is saved, and its settlement couldn't be written ({reason}); git commit and git switch stay "
            "blocked in this worktree until the next open or benchhand write settles the save"
        )
    return error(WRITE_FAILED, PROJECT, message)


def _sync_failed(failed: RefSyncError, *, published: bool) -> Finding:
    if published:
        message = (
            f"the version is saved and {failed.ref} couldn't be synced to disk; git commit and git switch stay "
            "blocked in this worktree until the next open or benchhand write settles the save"
        )
    else:
        message = f"{failed.ref} couldn't be synced to disk, so the save stopped and no version was made"
    return error(SYNC_FAILED, PROJECT, message, subject=failed.ref)


def _left(name: str) -> Finding:
    message = f"the save couldn't remove its own {name}, so the next open or benchhand write removes it"
    return warning(LOCK_LEFT, PROJECT, message, subject=name)
