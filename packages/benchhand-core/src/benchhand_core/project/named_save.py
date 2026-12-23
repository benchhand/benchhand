# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The named save, tag only: ``version.save(message, version?, op_id)`` (design-v8.7 §§4, 5 Named save; bead
bhn-gp6tx.9, M2.8) [VI-RI3, V7-3, V7-4, FI-6, FI-7, FI-9, C-55].

Under the project lock, after the pending-save settlement every mutator runs first:

1. **op_id.** A tag of this project that carries the call's ``op_id`` answers with the stored result: a retry after
   a lost reply returns the same version and nothing else runs.
2. **Lock HEAD, then pin.** Benchhand's token goes into ``<gitdir>/HEAD.lock`` by ``link()``; one that is there
   already is ``save.git_busy`` with nothing written. While the lock exists, git refuses every command in this
   worktree that moves ``HEAD``. The pin reads what ``HEAD`` names: a branch B, an unborn B or a detached ``HEAD``,
   and H0, the OID it resolves to now, C's parent. An ``index.lock`` is ``save.git_busy`` too. The index file's
   (inode, size, mtime_ns) is recorded.
3. **Capture, then parse.** Unrepresentable source takes a draft and is refused (``save.invalid`` and its kin).
4. **Check the checkout.** ``HEAD.lock`` must still hold the token, ``index.lock`` must be absent and the index stat
   unchanged; otherwise a git command rewrote files and the index during the capture, and the save takes a draft and
   is refused with ``save.checkout_changed``.
5. **Name and derive.** Portable names, the prefix check (``git.tag_prefix_conflict``), the suggester or the
   chosen version's order, a taken name (``save.version_taken``), the machines, the save checks (which record and
   never block), the manifest, ``checks.json``, the version commit C (parent H0) and its tag object, then B1.
6. **Record**: ``<W>/pending-save`` (:mod:`~benchhand_core.project.pending_save`), then B2.
7. **The commit point**: ``refs/tags/<pfx><semver>``, create-only, then B2. A name another worktree took since
   step 5 deletes the record and is ``save.version_taken``.
8. **Tag only.** This benchhand moves no branch, index or worktree file yet (M2.9 builds §12): the disposition is a
   skip, ``detached`` for a detached ``HEAD`` and ``tag_only`` otherwise, recorded by matching update and B2. The
   reply says ``git.branch_skipped``, except under ``[git] branch = "never"``, where nothing was asked of the branch.
9. **Finish**: the result, ``<W>/head`` to C, the record deleted, ``HEAD.lock`` unlinked.

**Refusals [FI-9].** Every refusal that promises no version happens before step 7, and leaves through one exit:
it deletes the record if step 6 created it, unlinks each of ``index.lock`` and ``HEAD.lock`` that holds the token,
and replies with ``published: false``; an unlink that fails adds ``save.lock_left``. An error before step 7, such
as ENOSPC while writing C, is ``save.write_failed``, and a sync failure on the record ``store.sync_failed``, each
with ``published: false``. After step 7 nothing is refused: an error keeps the record and both locks, replies
``published: true``, and the next open or mutator settles the save.

**The hold** lasts from the ``link()`` of ``HEAD.lock`` to its unlink; the save logs its length at ``INFO``, for the
lock-cost measurement (design-v8.7 §21). No duration is claimed for it."""

from __future__ import annotations

import errno
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path

import pygit2
from benchhand_contracts import Finding
from benchhand_contracts.models.config.benchhand_schema import GitBranchMode
from benchhand_contracts.models.process.check_result_schema import CheckResult
from benchhand_contracts.models.store.manifest_schema import ManifestAuthor
from benchhand_contracts.models.store.pending_save_schema import (
    Kind,
    PendingSaveRecord,
    PinnedHead,
    SaveDisposition,
    SkipReason,
)
from benchhand_contracts.models.store.tag_message_schema import TagBump, VersionTagMessage

from benchhand_core.machines.library import Library, open_library
from benchhand_core.machines.project import load_machine_view, resolve_in_use
from benchhand_core.machines.resolve import ResolvedMachine
from benchhand_core.machines.snapshot import snapshot_documents, snapshot_hashes
from benchhand_core.middleware.digest import canonical_json
from benchhand_core.project.capture import Captured, capture
from benchhand_core.project.checks.loaded import load_project
from benchhand_core.project.checks.run import run_save_checks
from benchhand_core.project.drafts import draft_captured
from benchhand_core.project.entities import Unrepresentable, is_project_file, project_view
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
from benchhand_core.project.open import Opened
from benchhand_core.project.pending_save import (
    crossed,
    decided,
    delete_pending,
    finish_save,
    read_pending,
    read_save_result,
    settle_pending,
    update_pending,
    write_pending,
)
from benchhand_core.project.plan import interrupted
from benchhand_core.project.plan_records import PlanSite, utc_now
from benchhand_core.project.refs import RefMovedError, RefSyncError, WorktreeState, create_ref, write_tag
from benchhand_core.project.settings import load_project_settings
from benchhand_core.project.store import Store, find_store
from benchhand_core.project.suggest import (
    PREVIOUS_DAMAGED,
    Baseline,
    Suggestion,
    manifest_bump,
    suggest,
    version_order,
)
from benchhand_core.project.version_tree import GITIGNORE, VersionTree, not_portable, version_tree
from benchhand_core.project.versions import (
    TAGS,
    ProjectVersions,
    VersionTag,
    baseline_of,
    project_versions,
    tree_prefix,
)
from benchhand_core.record.finding import error, warning
from benchhand_core.storage.lock import hold_store_lock

__all__ = [
    "BRANCH_SKIPPED",
    "CHECKOUT_CHANGED",
    "CHECKS_FILE",
    "GIT_BUSY",
    "LOCK_LEFT",
    "SYNC_FAILED",
    "TAG_PREFIX_CONFLICT",
    "VERSION_TAKEN",
    "WRITE_FAILED",
    "SaveRequest",
    "SaveStopped",
    "Saved",
    "save_version",
]

GIT_BUSY = "save.git_busy"
CHECKOUT_CHANGED = "save.checkout_changed"
VERSION_TAKEN = "save.version_taken"
TAG_PREFIX_CONFLICT = "git.tag_prefix_conflict"
BRANCH_SKIPPED = "git.branch_skipped"
LOCK_LEFT = "save.lock_left"
WRITE_FAILED = "save.write_failed"
SYNC_FAILED = "store.sync_failed"
RESULT_EXPIRED = "save.result_expired"
CHECKS_FILE = f"{VERSION_DIR}/checks.json"
MAINLINE = "main"
PROJECT = "."
_DEFAULT_PREFIX = "v"
_SIGNATURE = ("benchhand", "benchhand@localhost")
_log = logging.getLogger(__name__)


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
    suggestion and the save checks of a save that ran, and the warnings and notes of the reply."""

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


@dataclass
class _Named:
    """What step 5 decided: the version and its tag, and what the reply carries."""

    version: str
    tag: str
    suggestion: Suggestion
    previous: PreviousVersion | None
    machines: dict[str, ResolvedMachine]
    checks: tuple[CheckResult, ...]
    findings: list[Finding] = field(default_factory=list)


def save_version(opened: Opened, request: SaveRequest) -> Saved | SaveStopped:
    """Save the project ``opened`` as a named version, tag only. A store lock held past its wait raises
    ``StorageBusyError``; a message that is empty raises ``ValueError``, the caller's bug."""
    if not request.message.strip():
        raise ValueError("a named save needs a message")
    store = find_store(opened.folder)
    if not isinstance(store, Store):
        raise RuntimeError(f"{opened.folder} is no longer in the repository it was opened in")
    site = PlanSite(
        store, WorktreeState(opened.project_id, opened.worktree_id), opened.folder, opened.project_path
    )
    with hold_store_lock(store.common_dir, opened.project_id):
        return _Save(site, request).run()


class _Save:
    def __init__(self, site: PlanSite, request: SaveRequest) -> None:
        self.site = site
        self.store = site.store
        self.repo = site.store.repo
        self.request = request
        self.token = token(site.project_id, request.op_id)
        self.findings: list[Finding] = []
        settings = load_project_settings(site.folder).model
        git = None if settings is None else settings.git
        self.prefix = _DEFAULT_PREFIX if git is None else git.tag_prefix
        self.branch_never = git is not None and git.branch == GitBranchMode.never

    def run(self) -> Saved | SaveStopped:
        stopped = self._settled()
        if stopped is not None:
            return stopped
        versions = project_versions(self.repo, self.prefix, self.site.project_id, self.site.project_path)
        retried = versions.with_op_id(self.request.op_id)
        if retried is not None:
            return self._retried(retried)
        if not take_lock(self.store.git_dir, HEAD_LOCK, self.token):
            return SaveStopped(_busy(HEAD_LOCK), tuple(self.findings))
        self.locked_at = time.monotonic()
        try:
            return self._locked(versions)
        except _Refused as refused:
            return self._leave(refused)

    def _settled(self) -> SaveStopped | None:
        """Every mutator's first steps: an interrupted write plan refuses, and a pending save is settled."""
        pending = interrupted(self.site)
        if pending is not None:
            return SaveStopped(pending)
        settled = settle_pending(self.site)
        if isinstance(settled, Finding):
            return SaveStopped(settled)
        self.findings.extend(settled)
        return None

    def _retried(self, tag: VersionTag) -> Saved | SaveStopped:
        stored = read_save_result(self.site, self.request.op_id)
        if isinstance(stored, Finding):
            return SaveStopped(stored, published=True)
        assert tag.commit is not None  # an own version peels to a commit with a manifest
        base = None if stored is None else stored.reply.base
        disposition = None if stored is None else stored.reply.disposition
        findings = list(self.findings)
        if stored is None:
            message = f"{tag.name} was saved by this op_id, and its stored reply is gone, so only the version is given"
            findings.append(warning(RESULT_EXPIRED, PROJECT, message, subject=tag.name))
        else:
            findings.extend(self._skipped(stored.reply.disposition))
        return Saved(
            tag.version,
            tag.name,
            tag.target,
            tag.commit,
            None if base is None else pygit2.Oid(hex=base),
            disposition,
            tuple(findings),
            retried=True,
        )

    # Steps 2 to 9, under HEAD.lock

    def _locked(self, versions: ProjectVersions) -> Saved | SaveStopped:
        pin = self._pin()
        crossed("capture.started")
        head = self._head()
        captured = self._capture(head)
        source = self._source(captured)
        derived = self._derive(head, captured, source)
        self._check_checkout(pin, head, captured)
        crossed("checkout.checked")
        named = self._name(versions, derived, source)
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
        )
        pending = self._record(record, [*tree.written, commit, tag_object, *captured.blobs()])
        crossed("step6.recorded")
        try:
            self._publish(named.tag, tag_object)
        except RefSyncError as failed:
            return self._kept(failed)
        return self._after_commit(pending, record, named)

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
        return _Pin(pinned, tip, index_stat(self.store.git_dir))

    def _head(self) -> pygit2.Commit | None:
        reference = self.repo.references.get(self.site.state.ref("head"))
        return None if reference is None else self.repo[reference.target].peel(pygit2.Commit)

    def _capture(self, head: pygit2.Commit | None) -> Captured:
        captured = capture(
            self.repo,
            self.site.folder,
            self.site.project_path,
            None if head is None else head.tree,
            also=(GITIGNORE,),
        )
        if isinstance(captured, Finding):
            raise _Refused(captured)
        self.findings.extend(captured.findings)
        return captured

    def _source(self, captured: Captured) -> dict[str, bytes]:
        """The captured source by project-relative path: ``.gitignore`` is the save's to write, not source."""
        prefix = tree_prefix(self.site.project_path)
        return {
            path[len(prefix) :]: self.repo[file.oid].peel(pygit2.Blob).data
            for path, file in captured.files.items()
            if file is not None and path != f"{prefix}{GITIGNORE}"
        }

    def _draft(self, head: pygit2.Commit | None, captured: Captured) -> pygit2.Oid | None:
        prefix = tree_prefix(self.site.project_path)
        source = {path: file for path, file in captured.files.items() if path != f"{prefix}{GITIGNORE}"}
        return draft_captured(self.store, self.site.state, head, Captured(source, captured.findings)).draft

    def _derive(
        self, head: pygit2.Commit | None, captured: Captured, source: dict[str, bytes]
    ) -> DerivedVersion:
        derived = derive_version(source)
        if isinstance(derived, Unrepresentable):
            draft = self._draft(head, captured)
            self.findings.extend(derived.findings[1:])
            raise _Refused(derived.findings[0], draft=draft)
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

    def _name(self, versions: ProjectVersions, derived: DerivedVersion, source: dict[str, bytes]) -> _Named:
        portable = not_portable(source)
        if portable is not None:
            raise _Refused(portable)
        if versions.foreign:
            raise _Refused(_foreign(versions.foreign[0], self.prefix))
        previous = self._previous(versions)
        machines, machine_findings, checks = self._judged(source)
        hashes = snapshot_hashes(machines)
        suggestion = suggest(derived, hashes, None if previous is None else previous[0])
        if isinstance(suggestion, Finding):
            raise _Refused(suggestion)
        version = self._chosen(suggestion)
        tag = f"{self.prefix}{version}"
        if self.repo.references.get(f"{TAGS}{tag}") is not None:
            raise _Refused(_taken(tag))
        named = _Named(version, tag, suggestion, None if previous is None else previous[1], machines, checks)
        named.findings.extend((*machine_findings, *suggestion.notes))
        return named

    def _previous(self, versions: ProjectVersions) -> tuple[Baseline, PreviousVersion] | None:
        tag = versions.previous()
        if tag is None:
            return None
        found = None if tag.damaged else baseline_of(self.repo, tag, self.site.project_path)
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
        self, source: dict[str, bytes]
    ) -> tuple[dict[str, ResolvedMachine], list[Finding], tuple[CheckResult, ...]]:
        """The machines the project uses and the save checks, both over the captured project files."""
        files = {path: data for path, data in source.items() if is_project_file(path)}
        library = _library(self.request.library)
        machines: dict[str, ResolvedMachine] = {}
        findings: list[Finding] = list(library.findings)
        with project_view(files) as root:
            if isinstance(root, Unrepresentable):
                raise _Refused(root.findings[0])
            view = load_machine_view(root)
            for process in view.needed:
                resolved = resolve_in_use(view, library, process)
                if isinstance(resolved, ResolvedMachine):
                    machines[process] = resolved
                else:
                    findings.extend(resolved)
            checks = run_save_checks(load_project(root))
        return machines, findings, checks

    def _objects(
        self, pin: _Pin, captured: Captured, derived: DerivedVersion, named: _Named
    ) -> tuple[VersionTree, pygit2.Oid, pygit2.Oid]:
        """The end of step 5: C's tree, C and the tag object. A write that fails is ``save.write_failed``."""
        try:
            crossed("step5.objects")
            return self._write_objects(pin, captured, derived, named)
        except (OSError, pygit2.GitError) as failed:
            raise _Refused(_write_failed(failed, before=True)) from failed

    def _write_objects(
        self, pin: _Pin, captured: Captured, derived: DerivedVersion, named: _Named
    ) -> tuple[VersionTree, pygit2.Oid, pygit2.Oid]:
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
        documents = {
            **derived.documents,
            **snapshot_documents(named.machines),
            MANIFEST_FILE: manifest_bytes(version_manifest(derived, facts)),
            CHECKS_FILE: _checks_bytes(named.checks),
        }
        base = None if pin.old_tip is None else self.repo[pin.old_tip].peel(pygit2.Tree)
        tree = version_tree(self.repo, base, captured, tree_prefix(self.site.project_path), documents)
        signature = _signature(self.repo)
        message = f"benchhand: {named.tag}: {self.request.message.strip()}\n"
        parents = [] if pin.old_tip is None else [pin.old_tip]
        commit = self.repo.create_commit(None, signature, signature, message, tree.tree, parents)
        tag_message = VersionTagMessage(
            op_id=self.request.op_id,
            author=self.request.author,
            bump=None if bump is None else TagBump(suggested=bump.suggested, chosen=bump.chosen),
            project_id=self.site.project_id,
        )
        text = canonical_json(tag_message.model_dump(mode="json")).decode()
        tag_object = write_tag(self.store, name=named.tag, target=commit, tagger=signature, message=text)
        return tree, commit, tag_object

    # Steps 6 and 7

    def _record(self, record: PendingSaveRecord, written: list[pygit2.Oid]) -> pygit2.Oid:
        try:
            return write_pending(self.site, record, written)
        except RefSyncError as failed:
            raise _Refused(_sync_failed(failed, published=False)) from failed
        except (OSError, pygit2.GitError) as failed:
            raise _Refused(_write_failed(failed, before=True)) from failed

    def _publish(self, tag: str, tag_object: pygit2.Oid) -> None:
        """Step 7, the commit point. Anything but a published tag is a refusal; a published tag whose sync failed
        is raised on as ``RefSyncError`` with ``published`` true."""
        try:
            create_ref(self.store, f"{TAGS}{tag}", tag_object, publishes=True)
        except pygit2.AlreadyExistsError as taken:
            raise _Refused(_taken(tag, since=True)) from taken
        except RefSyncError:
            raise
        except (OSError, pygit2.GitError) as failed:
            found = self.repo.references.get(f"{TAGS}{tag}")
            if found is None or found.target != tag_object:
                raise _Refused(_write_failed(failed, before=True)) from failed
            raise RefSyncError(f"{TAGS}{tag}", True, OSError(errno.EIO, str(failed))) from failed

    def _after_commit(
        self, pending: pygit2.Oid, record: PendingSaveRecord, named: _Named
    ) -> Saved | SaveStopped:
        try:
            crossed("published")
            record = record.model_copy(update={"disposition": decided(record)})
            pending = update_pending(self.site, pending, record)
            crossed("step8.recorded")
            disposition = finish_save(self.site, pending, record)
        except (OSError, pygit2.GitError, RefMovedError) as failed:
            return self._kept(failed)
        self._log_hold()
        return Saved(
            named.version,
            named.tag,
            pygit2.Oid(hex=record.tag_object),
            pygit2.Oid(hex=record.version_commit),
            None if record.old_tip is None else pygit2.Oid(hex=record.old_tip),
            disposition,
            (*self.findings, *named.findings, *self._skipped(disposition)),
            named.checks,
            named.suggestion,
        )

    def _kept(self, failed: Exception) -> SaveStopped:
        """An error after the commit point: the version exists, and the record and both locks stay."""
        if isinstance(failed, RefSyncError):
            finding = _sync_failed(failed, published=True)
        else:
            finding = _write_failed(failed, before=False)
        return SaveStopped(finding, tuple(self.findings), published=True)

    def _skipped(self, disposition: SaveDisposition) -> list[Finding]:
        if disposition.reason == SkipReason.tag_only and self.branch_never:
            return []
        reason = "detached" if disposition.reason == SkipReason.detached else "tag_only"
        message = (
            "HEAD names no branch, so the version is its tag only, and HEAD, the index and the files are as they were"
            if reason == "detached"
            else "this benchhand saves the version as its tag only, and the branch, the index and the files are as "
            "they were"
        )
        return [warning(BRANCH_SKIPPED, PROJECT, message, subject=reason)]

    # The exit

    def _leave(self, refused: _Refused) -> SaveStopped:
        """The one exit of a refusal before the commit point: the record deleted, the locks unlinked."""
        findings = [*self.findings]
        pending = read_pending(self.site)
        if isinstance(pending, tuple) and pending[1].op_id == self.request.op_id:
            try:
                delete_pending(self.site, pending[0])
            except (OSError, pygit2.GitError):
                findings.append(_left("<W>/pending-save"))
        for name in (INDEX_LOCK, HEAD_LOCK):
            try:
                release_lock(self.store.git_dir, name, self.token)
            except OSError:
                findings.append(_left(name))
        self._log_hold()
        return SaveStopped(refused.finding, tuple(findings), published=False, draft=refused.draft)

    def _log_hold(self) -> None:
        if not holds(self.store.git_dir, HEAD_LOCK, self.token):
            held = (time.monotonic() - self.locked_at) * 1000
            _log.info("benchhand save %s held HEAD.lock for %.1f ms", self.request.op_id, held)


def _library(folder: Path | None) -> Library:
    return Library(Path(), None, {}) if folder is None else open_library(folder)


def _checks_bytes(checks: tuple[CheckResult, ...]) -> bytes:
    return canonical_json(
        [check.model_dump(mode="json", by_alias=True, exclude_none=True) for check in checks]
    )


def _signature(repo: pygit2.Repository) -> pygit2.Signature:
    try:
        return repo.default_signature
    except KeyError:
        return pygit2.Signature(*_SIGNATURE)


def _busy(lock: str) -> Finding:
    message = (
        f"git holds {lock} in this worktree, so the save wrote nothing; retry once the git command ends, or delete "
        f"{lock} when no git process runs"
    )
    return error(GIT_BUSY, PROJECT, message, subject=lock)


def _foreign(tag: VersionTag, prefix: str) -> Finding:
    message = (
        f"the tag {tag.name} is under this project's tag prefix {prefix!r} and names no version of this project, so "
        "no version is made; give this project a [git] tag_prefix no other tag uses"
    )
    return error(TAG_PREFIX_CONFLICT, PROJECT, message, subject=tag.name)


def _taken(tag: str, *, since: bool = False) -> Finding:
    when = "another save took it since this one chose it" if since else "a tag holds it"
    return error(
        VERSION_TAKEN, PROJECT, f"the version name {tag} is taken: {when}, so no version is made", subject=tag
    )


def _write_failed(failed: Exception, *, before: bool) -> Finding:
    reason = failed.strerror if isinstance(failed, OSError) and failed.strerror else type(failed).__name__
    if before:
        message = f"an object or ref of the save couldn't be written ({reason}), so no version was made"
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
