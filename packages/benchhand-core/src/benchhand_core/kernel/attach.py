# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Attach: a finished build of every part becomes ``<P>/builds/<V>``, or is recorded under
``<P>/build-failed/<V>/<ulid>`` (design-v8.7 §3 Build tree and Large files, §5 Attach, §9 Part cache Binding; M4.3,
bead bhn-hdcaj.3).

:func:`attach` takes the :class:`~benchhand_core.kernel.build_job.BuildDone` of a build of every part of version V.
A cancelled build, one whose job accepted a cancel, is left alone: nothing is written, and V stays queued for the
next open (§5 Open step 5). Any other build is *whole* only when it failed no part and wasn't stopped, its
``outputs_present`` is ``pass``, and its job directory holds the whole build its receipt lists, as ``jobs.result``
would credit it (:func:`~benchhand_core.kernel.build_evidence.credited_receipt`, which gives the sha256 of the very
receipt bytes it checked). Then, under the project's store lock:

1. V's tag must still name V (:func:`~benchhand_core.project.job.saved_commit`); else ``build.wrong_version`` and
   nothing is written.
2. **The ref is there already**, direct or symbolic: it is judged before any file of this build is installed. A
   whole build of V (:func:`attached_build`) is kept, B2 runs on it again, since the run that created it may have
   died before its own, and this build is discarded: outcome ``kept``. Whole means it holds every output this
   build planned (``BuildDone.planned``). Anything else is ``build.wrong_version``, and
   the ref and the files it names are left as they are: a missing large file is never filled in by a retry.
3. ``receipt.json``, ``checks.json`` and every output the receipt lists are read once more from the job directory,
   with no link followed. The receipt must be the very bytes the credit check read, and the rest is held to it: the
   checks to its ``checks_sha256``, each output to its row's sha256 and size, the receipt to this job, project and
   version commit. A file that changed since is ``build.output_changed``, and the build is recorded as failed
   instead. The checks' one ``outputs_present`` must pass and find every output the build planned, each a row of
   the receipt: a receipt that dropped a planned output with its row is ``build.evidence_missing``, recorded as
   failed too.
4. **Large outputs.** An output of :data:`LARGE_BYTES` or more is installed as ``<C>/large/<sha256>``: a synced
   temp file linked into place, never renamed over an entry. One already there with those bytes is kept; any other
   entry there is ``build.large_occupied``, left as it is, and nothing is attached. ``<C>/large/`` is synced before
   the build commit exists, and the build tree holds a ``store/large-pointer`` blob at that role [C-07].
5. **The build commit**: a tree of ``receipt.json``, ``checks.json`` and each output at its role, its parent V. Every
   other output is a blob of the build tree, so the attached build holds its own copy of each, a reused part's
   included: evicting its part-cache entry and a ``git gc --prune=now`` leave the build whole (§9 Binding).
6. B1 over every object of the step, then ``<P>/builds/<V>`` is created, create-only, then B2
   (:func:`~benchhand_core.project.refs.create_ref`). A ref created meanwhile by anything outside the lock is judged
   as in step 2.

A build that isn't whole is recorded as a commit with parent V holding ``build-failed.json`` (``store/build-failed``:
the findings that say why) beside the job's ``receipt.json`` and ``checks.json`` when they are there, under the new
ref ``<P>/build-failed/<V>/<ulid>``: B1, the create, B2. ``builds/<V>`` stays free, so a retry can attach a whole
build, and the version leaves the queue until then. The :class:`Attached` of a failed build carries the findings
of its log that the build didn't report already, and the job that attached it fails
(:mod:`~benchhand_core.tools.model_build`).

A crash leaves no build or a whole one: until the ref exists, the objects are loose and nothing names them, and
the next open queues V again; once it exists, B1 has synced every object it names. The pause points
``attach.written`` (objects written, before B1), ``attach.synced`` (after B1, before the create), the fault point
``ref.created`` of :func:`~benchhand_core.project.refs.create_ref` (after the create, before B2) and ``attach.done``
(after B2) serve the kill tests (design-v8.7 §14, Kill tests).

:func:`attached_build` reads ``<P>/builds/<V>`` back and checks it whole. The ref must be direct, and the one commit
it names is the one checked and returned. That commit's only parent is V. It holds a receipt of this project that
names V, and the checks its receipt names: a ``store/checks`` document of V whose one ``outputs_present`` passes,
found only outputs the receipt lists, and found ``env/lock.txt``, which every build of every part plans, and each
role of the plan the caller gives. Its tree holds exactly the receipt, the checks and each output the
receipt lists at its role: a blob with its sha256 and size, or a pointer of at most a fixed size, read strictly
against its schema, whose ``<C>/large/`` file has them. A ``<C>/large/`` file that is missing is reported, never a
reason to delete anything.

:func:`attached_output` reads one output of such a build back, its blob or its ``<C>/large/`` file, held to its
receipt row again, for ``benchhand serve`` (spec 009, FR-003; bead bhn-dvcjf.10)."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import stat
from collections.abc import Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

import pygit2
from benchhand_contracts import Finding, violations
from benchhand_contracts.models.process.check_result_schema import CheckResult, CheckResultStatus
from benchhand_contracts.models.store.build_failed_schema import BuildFailedLog
from benchhand_contracts.models.store.large_pointer_schema import LargePointer
from benchhand_contracts.schema_ids import contract_id
from pydantic import ValidationError

from benchhand_core.checks.matching import CHECK_EXCLUDED
from benchhand_core.checks.outputs import OUTPUT_MAX_BYTES
from benchhand_core.jobs.paths import RECEIPT_FILE, RECEIPT_MAX_BYTES
from benchhand_core.kernel.build_evidence import credited_receipt, outputs_present_refusal
from benchhand_core.kernel.build_job import BUILD_CANCELLED, CHECKS_FILE, BuildDone
from benchhand_core.middleware.digest import canonical_json
from benchhand_core.project.build_queue import BUILD_FAILED, BUILDS
from benchhand_core.project.job import Job, open_job_folder, saved_commit
from benchhand_core.project.open import Opened, handle_site
from benchhand_core.project.pause import pause
from benchhand_core.project.refs import (
    REF_ROOT,
    RefMovedError,
    RefSyncError,
    create_ref,
    sync_objects,
    sync_ref,
    update_ref,
)
from benchhand_core.project.store import Store, project_store_dir
from benchhand_core.project.ulid import new_ulid
from benchhand_core.project.versions import object_header
from benchhand_core.record.finding import error, info
from benchhand_core.storage.atomic import sync_fd
from benchhand_core.storage.inside import open_folder_below
from benchhand_core.storage.lock import StorageBusyError, hold_store_lock

__all__ = [
    "ATTACH_FAILED",
    "ATTACH_KEPT",
    "ATTACH_PROMOTED",
    "ATTACH_STOPPED",
    "ATTACHED",
    "BUILD_SUPERSEDED",
    "EVIDENCE_MISSING",
    "FAILED",
    "FAILED_LOG",
    "KEPT",
    "LARGE_BYTES",
    "LARGE_DIR",
    "LARGE_OCCUPIED",
    "LARGE_QUARANTINE",
    "OUTPUT_CHANGED",
    "WRONG_VERSION",
    "AttachedBuild",
    "Attached",
    "attach",
    "attached_build",
    "attached_output",
    "attached_receipt",
    "build_ref",
    "failed_refs",
    "open_large_file",
]

LARGE_BYTES = 50 * 1000 * 1000
"""An output of this many bytes or more goes to ``<C>/large/`` (design-v8.7 §3 Large files: 50 MB)."""
LARGE_DIR: Final = "large"
LARGE_QUARANTINE: Final = ".gc-trash"
"""The folder under ``<C>/large/`` where ``benchhand gc`` moves a file no root named, as ``<sha256>``, before it
deletes it a day later (:mod:`~benchhand_core.project.gc`); a reader finds a file there too (:func:`open_large_file`)."""
FAILED_LOG: Final = "build-failed.json"
WRONG_VERSION: Final = "build.wrong_version"
ATTACH_KEPT: Final = "build.attach_kept"
ATTACH_PROMOTED: Final = "build.attach_promoted"
BUILD_SUPERSEDED: Final = "build-superseded"
"""The folder of refs below ``<P>/`` that keeps each whole build a fresh build replaced, ``<V>/<build-commit>``."""
ATTACH_FAILED: Final = "build.attach_failed"
ATTACH_STOPPED: Final = "build.attach_stopped"
SYNC_FAILED: Final = "store.sync_failed"
OUTPUT_CHANGED: Final = "build.output_changed"
EVIDENCE_MISSING: Final = "build.evidence_missing"
LARGE_OCCUPIED: Final = "build.large_occupied"
ATTACHED: Final = "attached"
KEPT: Final = "kept"
FAILED: Final = "failed"
_LOG_FORMAT: Final = "benchhand.build-failed/1"
_LARGE_FORMAT: Final = "benchhand.large/1"
_RECEIPT_SCHEMA: Final = contract_id("store/receipt.schema.json")
_CHECKS_SCHEMA: Final = contract_id("store/checks.schema.json")
_LOG_FINDINGS: Final = 1000
_POINTER_CAP: Final = 4096
_MESSAGE_MAX: Final = 4000
_SIGNATURE: Final = ("benchhand", "benchhand@localhost")
_CHUNK: Final = 1 << 20
_FOLDER: Final = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_FILE: Final = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
_NEW: Final = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC


@dataclass(frozen=True)
class Attached:
    """Where a build went: ``outcome`` is :data:`ATTACHED`, :data:`KEPT` or :data:`FAILED`, ``ref`` the ref and
    ``commit`` the build commit it names; ``findings`` are the attach's own, such as ``build.attach_kept``."""

    outcome: str
    ref: str
    commit: pygit2.Oid
    findings: tuple[Finding, ...] = ()

    def payload(self) -> dict[str, str]:
        """The ``model/build`` ``BuildAttach`` of this attach."""
        return {"outcome": self.outcome, "ref": self.ref, "build_commit": str(self.commit)}


@dataclass(frozen=True)
class AttachedBuild:
    """A whole attached build: its commit, its receipt, the sha256 of each output by role, and its ``checks.json``,
    the ``store/checks`` document of the version commit whose bytes the receipt names."""

    commit: pygit2.Oid
    receipt: Mapping[str, Any]
    outputs: Mapping[str, str]
    checks: Mapping[str, Any]


class _Changed(Exception):
    """A file of the job directory isn't what the receipt lists any more."""


class _Incomplete(Exception):
    """The job's checks don't find every output the build planned, each of them a row of its receipt."""


class _Occupied(Exception):
    """``<C>/large/<sha256>`` holds a file that isn't those bytes, which attach never replaces."""


class _Invalid(Exception):
    """Why a build ref doesn't name a whole build of its version."""


@dataclass
class _Tree:
    """The files of a build commit being made: each path's blob, and every object written for it."""

    entries: dict[str, pygit2.Oid] = field(default_factory=dict)
    written: list[pygit2.Oid] = field(default_factory=list)

    def add(self, repo: pygit2.Repository, path: str, data: bytes) -> None:
        blob = repo.create_blob(data)
        self.entries[path] = blob
        self.written.append(blob)


def build_ref(project_id: str, version_commit: pygit2.Oid | str) -> str:
    """``<P>/builds/<V>``."""
    return f"{REF_ROOT}{project_id}/{BUILDS}/{version_commit}"


def failed_refs(repo: pygit2.Repository, project_id: str, version_commit: pygit2.Oid | str) -> list[str]:
    """Every ``<P>/build-failed/<V>/<ulid>`` of ``version_commit``, in name order."""
    prefix = f"{REF_ROOT}{project_id}/{BUILD_FAILED}/{version_commit}/"
    return sorted(name for name in repo.references if name.startswith(prefix))


def attach(opened: Opened, done: BuildDone, *, cancelled: bool = False) -> Attached | Finding | None:
    """Attach ``done``, a finished build of every part of its version, in the project ``opened`` (the module's
    rules): the :class:`Attached` outcome; ``build.wrong_version``, ``build.large_occupied``, ``storage.busy`` or
    the handle's own finding, with nothing attached; or None for a cancelled build, which writes nothing: one whose
    job accepted a cancel, ``cancelled``, or that stopped with ``build.cancelled`` or a cancelled part."""
    if cancelled or _cancelled(done):
        return None
    site = handle_site(opened)
    if isinstance(site, Finding):
        return site
    checked = _not_whole(opened, done)
    try:
        with hold_store_lock(site.store.common_dir, opened.project_id):
            return _attach_locked(site.store, opened, done, checked)
    except StorageBusyError as busy:
        return busy.finding()
    except RefSyncError as failed:
        message = (
            f"{failed.ref} was written and couldn't be synced to disk ({failed.strerror}); build it again"
        )
        return error(SYNC_FAILED, RECEIPT_FILE, message, subject=done.job.version)
    except OSError as failed:
        message = f"the build couldn't be attached ({failed.strerror}), so nothing names it; build it again"
        return error(ATTACH_FAILED, RECEIPT_FILE, message, subject=done.job.version)


def _cancelled(done: BuildDone) -> bool:
    return any(each.code == BUILD_CANCELLED for each in done.errors) or any(
        row.get("state") == "cancelled" for row in done.rows
    )


def _not_whole(opened: Opened, done: BuildDone) -> list[Finding] | str:
    """The findings that keep ``done`` from being attached; else, for a whole build, the sha256 of the receipt bytes
    its credit check read, which the locked copy must hold."""
    if done.failed:
        return list(done.errors) or [
            error(EVIDENCE_MISSING, RECEIPT_FILE, "the build failed and named no error")
        ]
    present = [each for each in done.checks if each.check == "outputs_present"]
    if len(present) != 1 or present[0].status is not CheckResultStatus.pass_:
        missing = [each for each in done.findings if each.code == "output.missing"]
        return missing or [_not_present(present)]
    credited = credited_receipt(opened.folder, done.job_id, {"payload": done.payload()})
    return [credited] if isinstance(credited, Finding) else credited


def _not_present(present: Sequence[CheckResult]) -> Finding:
    """Why a build whose one ``outputs_present`` isn't ``pass`` and that names no missing output isn't attached. A
    ``[release]`` list that leaves the check out (``check.excluded``) says what to add to ``flow.toml``, since
    nothing else shows the build is whole (design-v8.7 §2, C-01; bead bhn-uapln)."""
    if len(present) == 1 and present[0].reason == CHECK_EXCLUDED:
        message = (
            "flow.toml's [release] checks leave outputs_present out, so nothing shows that the build holds every "
            'output it planned and it isn\'t attached; add "outputs_present" to the checks of [release] in '
            "flow.toml, save and build again"
        )
        return error(CHECK_EXCLUDED, "flow.toml", message)
    return error("output.missing", RECEIPT_FILE, "the build's outputs_present isn't pass")


def _attach_locked(
    store: Store, opened: Opened, done: BuildDone, checked: list[Finding] | str
) -> Attached | Finding:
    job = done.job
    moved = _version_moved(opened, job)
    if moved is not None:
        return moved
    if isinstance(checked, str):
        name = build_ref(opened.project_id, job.version_commit)
        replacing = None
        if _ref_there(store.repo, name):  # judged before any file of this build is installed
            replacing = _reused_kept(store, opened, job, done.planned)
            if replacing is None:
                return _compare(store, opened, job, name, done.planned)
        try:
            return _attach_whole(store, opened, job, (checked, done.planned), replacing)
        except _Occupied as occupied:
            return error(LARGE_OCCUPIED, RECEIPT_FILE, str(occupied), subject=job.version)
        except _Changed as changed:
            checked = [error(OUTPUT_CHANGED, RECEIPT_FILE, str(changed))]
        except _Incomplete as incomplete:
            checked = [error(EVIDENCE_MISSING, RECEIPT_FILE, str(incomplete))]
    return _record_failed(store, opened, done, checked)


def _ref_there(repo: pygit2.Repository, name: str) -> bool:
    """Whether any ref, direct or symbolic, is at ``name``."""
    return repo.references.get(name) is not None


def _version_moved(opened: Opened, job: Job) -> Finding | None:
    """``build.wrong_version`` when the version's tag doesn't name the commit the job built any more."""
    commit = saved_commit(opened, job.version)
    if isinstance(commit, Finding) and commit.code != "build.version_unknown":
        return commit
    if commit == str(job.version_commit):
        return None
    message = (
        f"the build read {job.version} at {job.version_commit}, and the version's tag no longer names that commit, "
        "so the build isn't attached"
    )
    return error(WRONG_VERSION, RECEIPT_FILE, message, subject=job.version)


# A whole build


def _reused_kept(store: Store, opened: Opened, job: Job, planned: Collection[str]) -> AttachedBuild | None:
    """The whole build ``builds/<V>`` already names when its receipt lists results it reused from the result cache,
    which a release never takes (result cache design §5.3), so a fresh build may replace it; else None."""
    found = attached_build(store, opened.project_id, job.version_commit, planned=planned)
    return None if isinstance(found, Finding) or not found.receipt.get("reused_results") else found


def _attach_whole(
    store: Store,
    opened: Opened,
    job: Job,
    held: tuple[str, Collection[str]],
    replacing: AttachedBuild | None = None,
) -> Attached | Finding:
    """Attach the job's build: ``held`` is the sha256 of the receipt bytes its credit check read and the role of
    each output it planned. With ``replacing``, the kept build that reused results, this build replaces it only when
    it reused none itself (:func:`_promote`); else it is judged against it as any build of a kept version is."""
    repo = store.repo
    tree = _Tree()
    receipt_sha256, planned = held
    name = build_ref(opened.project_id, job.version_commit)
    with _job_folder(job) as folder:
        receipt = _held_receipt(repo, folder, job, tree, (receipt_sha256, planned))
        if replacing is not None and receipt.get("reused_results"):
            return _compare(store, opened, job, name, planned)
        with _large_folder(store, opened.project_id) as large:
            assert large is not None  # made when missing
            for row in receipt["outputs"]:
                tree.add(repo, row["role"], _output(folder, large, row))
            sync_fd(large)
    commit = _commit(repo, tree, job.version_commit, f"benchhand: build {job.version}\n")
    if replacing is not None:
        return _promote(store, opened, job, (name, commit, tree.written, planned), replacing)
    try:
        _publish(store, name, commit, tree.written)
    except pygit2.AlreadyExistsError:
        return _compare(store, opened, job, name, planned)
    return Attached(ATTACHED, name, commit)


def _promote(
    store: Store,
    opened: Opened,
    job: Job,
    built: tuple[str, pygit2.Oid, Sequence[pygit2.Oid], Collection[str]],
    replacing: AttachedBuild,
) -> Attached | Finding:
    """Replace the kept build ``replacing``, which reused results, by this fresh build's commit, so a release can
    take the version (result cache design §5.3): the prior build is kept first under
    ``<P>/build-superseded/<V>/<its commit>``, create-only, so nothing that named it loses its objects, then
    ``builds/<V>`` moves from it to this commit by matching update. No release or approval names the prior
    build, as neither takes one that reused results. A ref that moved meanwhile is judged as a kept build is; a
    crash between the two writes leaves the prior build kept under both, and the next fresh build moves on."""
    name, commit, written, planned = built
    superseded = f"{REF_ROOT}{opened.project_id}/{BUILD_SUPERSEDED}/{job.version_commit}/{replacing.commit}"
    try:
        create_ref(store, superseded, replacing.commit)
    except pygit2.AlreadyExistsError:
        if store.repo.references[superseded].target != replacing.commit:
            return _compare(store, opened, job, name, planned)
    try:
        update_ref(store, name, replacing.commit, commit, written=written)
    except RefMovedError:
        return _compare(store, opened, job, name, planned)
    message = (
        f"{job.version}'s kept build {replacing.commit} reused results from the result cache, so this fresh build "
        f"replaced it; the prior build is kept as {superseded}"
    )
    return Attached(
        ATTACHED, name, commit, (info(ATTACH_PROMOTED, RECEIPT_FILE, message, subject=job.version),)
    )


@contextlib.contextmanager
def _job_folder(job: Job) -> Iterator[int]:
    folder = open_job_folder(job)
    if isinstance(folder, Finding):
        raise _Changed(folder.message)
    try:
        yield folder
    finally:
        os.close(folder)


def _held_receipt(
    repo: pygit2.Repository, folder: int, job: Job, tree: _Tree, held: tuple[str, Collection[str]]
) -> Mapping[str, Any]:
    """The job's receipt, read once more, which must be the very bytes the credit check read, ``held``'s sha256,
    and held to this job, project and version commit, with its checks held to its ``checks_sha256``; both are added
    to ``tree``. The checks' one ``outputs_present`` must pass and find every output of the plan, ``held``'s roles,
    each a row of the receipt, else :class:`_Incomplete`: a receipt that dropped a planned output with its row
    isn't a whole build (PR #1381 delta review, P0)."""
    receipt_sha256, planned = held
    data = _read(folder, RECEIPT_FILE, RECEIPT_MAX_BYTES)
    if hashlib.sha256(data).hexdigest() != receipt_sha256:
        raise _Changed("the job's receipt isn't the receipt the build's credit check read")
    receipt = _receipt_of(data)
    if (receipt["job_id"], receipt["project_id"], receipt["recipe"]["version_commit"]) != (
        job.job_id,
        job.project_id,
        str(job.version_commit),
    ):
        raise _Changed("the job's receipt names another job, project or version commit")
    checks = _read(folder, CHECKS_FILE, RECEIPT_MAX_BYTES)
    if hashlib.sha256(checks).hexdigest() != receipt["checks_sha256"]:
        raise _Changed("the job's checks.json isn't the bytes its receipt names")
    try:
        _check_present(_checks_of(checks, job.version_commit), receipt["outputs"], planned)
    except _Invalid as invalid:
        raise _Incomplete(f"the build isn't whole: {invalid}") from None
    tree.add(repo, RECEIPT_FILE, data)
    tree.add(repo, CHECKS_FILE, checks)
    return receipt


def _receipt_of(data: bytes) -> Mapping[str, Any]:
    try:
        receipt = json.loads(data)
    except ValueError:
        raise _Changed("the job's receipt isn't JSON any more") from None
    if violations(_RECEIPT_SCHEMA, receipt):
        raise _Changed("the job's receipt breaks its schema")
    return receipt


def _output(folder: int, large: int, row: Mapping[str, Any]) -> bytes:
    """The bytes the build tree holds at ``row``'s role: the output, held to its row, or for an output of
    :data:`LARGE_BYTES` or more the pointer to its file, installed in ``large`` first."""
    role, size, sha256 = row["role"], row["size"], row["sha256"]
    source = _open_file(folder, role)
    try:
        if size >= LARGE_BYTES:
            _install_large(large, source, sha256, size)
            return _pointer(sha256, size)
        data = _read_fd(source, size)
    finally:
        os.close(source)
    if (hashlib.sha256(data).hexdigest(), len(data)) != (sha256, size):
        raise _Changed(f"the output {role} isn't the file its receipt names")
    return data


def _pointer(sha256: str, size: int) -> bytes:
    pointer = LargePointer.model_validate({"format": _LARGE_FORMAT, "sha256": sha256, "size": size})
    return canonical_json(pointer.model_dump(mode="json", by_alias=True))


@contextlib.contextmanager
def _large_folder(store: Store, project_id: str, *, create: bool = True) -> Iterator[int | None]:
    """A descriptor of ``<C>/large/``, made when missing with ``create``, else None when missing; each folder below
    the common dir is opened with no link followed."""
    relative = project_store_dir(store, project_id).relative_to(store.common_dir)
    fd = open_folder_below(store.common_dir, [*relative.parts, LARGE_DIR], create=create)
    try:
        yield fd
    finally:
        if fd is not None:
            os.close(fd)


def _install_large(large: int, source: int, sha256: str, size: int) -> None:
    """``<C>/large/<sha256>`` with exactly the bytes of ``source``, which must hash to ``sha256`` and ``size``: a
    file there with those bytes is kept, and any other entry there is :class:`_Occupied`, never replaced. The copy
    is a synced temp file linked into place, so an entry made there meanwhile is never overwritten either. The
    caller syncs ``large``."""
    if _large_holds(large, sha256, size):
        return
    _refuse_occupied(large, sha256)
    temporary = f".attach-{new_ulid()}"
    out = os.open(temporary, _NEW, 0o444, dir_fd=large)
    try:
        try:
            found = _copy(source, out, size)
            sync_fd(out)
        finally:
            os.close(out)
        if found != (sha256, size):
            raise _Changed(f"a large output isn't the file its receipt names ({sha256})")
        try:
            os.link(temporary, sha256, src_dir_fd=large, dst_dir_fd=large, follow_symlinks=False)
        except FileExistsError:
            if not _large_holds(large, sha256, size):
                raise _Occupied(_occupied(sha256)) from None
    finally:
        with contextlib.suppress(OSError):
            os.unlink(temporary, dir_fd=large)


def _refuse_occupied(large: int, sha256: str) -> None:
    try:
        os.lstat(sha256, dir_fd=large)
    except FileNotFoundError:
        return
    raise _Occupied(_occupied(sha256))


def _occupied(sha256: str) -> str:
    return (
        f"the project's large file {sha256} is already there and isn't those bytes, so it is left as it is and "
        "the build isn't attached"
    )


def _large_holds(large: int, sha256: str, size: int, *, quarantined: bool = False) -> bool:
    """Whether ``<C>/large/<sha256>`` is a regular file of those bytes; with ``quarantined``, a reader's question,
    the file gc moved to :data:`LARGE_QUARANTINE` counts too."""
    try:
        fd = open_large_file(large, sha256) if quarantined else os.open(sha256, _FILE, dir_fd=large)
    except OSError:
        return False
    try:
        return stat.S_ISREG(os.fstat(fd).st_mode) and _copy(fd, None, size) == (sha256, size)
    finally:
        os.close(fd)


def _copy(source: int, out: int | None, size: int) -> tuple[str, int]:
    """The sha256 and count of the bytes read from ``source``, at most ``size`` plus one, each written to ``out``."""
    digest, copied = hashlib.sha256(), 0
    while copied <= size and (chunk := os.read(source, min(_CHUNK, size + 1 - copied))):
        digest.update(chunk)
        copied += len(chunk)
        view = memoryview(chunk)
        while out is not None and view:
            view = view[os.write(out, view) :]
    return digest.hexdigest(), copied


def _compare(
    store: Store, opened: Opened, job: Job, name: str, planned: Collection[str]
) -> Attached | Finding:
    """The build already at ``name``: kept when it is a whole build of the job's version that holds every output
    of this build's plan, ``planned``, else ``build.wrong_version``, and the ref and its files are left as they
    are; this build is discarded either way."""
    found = attached_build(store, opened.project_id, job.version_commit, planned=planned)
    if isinstance(found, Finding):
        message = f"{name} isn't a whole build of {job.version}: {found.message}"
        return error(WRONG_VERSION, RECEIPT_FILE, message, subject=job.version)
    sync_ref(store, name)
    message = f"{job.version} has a whole build already, {found.commit}, so this build was discarded"
    return Attached(
        KEPT, name, found.commit, (info(ATTACH_KEPT, RECEIPT_FILE, message, subject=job.version),)
    )


# A failed build


def _record_failed(store: Store, opened: Opened, done: BuildDone, why: Sequence[Finding]) -> Attached:
    """Record ``done`` under a new ``<P>/build-failed/<V>/<ulid>``: its log of ``why`` beside the job's receipt and
    checks when they are there."""
    job, repo, tree = done.job, store.repo, _Tree()
    findings: list[Finding] = []
    for each in (*why, *done.findings):
        if each not in findings:
            findings.append(each)
    findings = findings[:_LOG_FINDINGS]
    log = BuildFailedLog.model_validate(
        {
            "format": _LOG_FORMAT,
            "version": job.version,
            "version_commit": str(job.version_commit),
            "job_id": job.job_id,
            "findings": [each.to_wire() for each in findings],
        }
    )
    tree.add(repo, FAILED_LOG, canonical_json(log.model_dump(mode="json", by_alias=True, exclude_none=True)))
    for name, data in _kept_records(job).items():
        tree.add(repo, name, data)
    commit = _commit(repo, tree, job.version_commit, f"benchhand: failed build {job.version}\n")
    name = f"{REF_ROOT}{opened.project_id}/{BUILD_FAILED}/{job.version_commit}/{new_ulid()}"
    _publish(store, name, commit, tree.written)
    reported = (*done.errors, *done.findings)
    return Attached(FAILED, name, commit, tuple(each for each in why if each not in reported))


def _kept_records(job: Job) -> dict[str, bytes]:
    """The job's receipt and checks, each that is a regular file within its cap, as they are now."""
    found: dict[str, bytes] = {}
    folder = open_job_folder(job)
    if isinstance(folder, Finding):
        return found
    try:
        for name in (RECEIPT_FILE, CHECKS_FILE):
            with contextlib.suppress(OSError, _Changed):
                found[name] = _read(folder, name, RECEIPT_MAX_BYTES)
    finally:
        os.close(folder)
    return found


# Objects and refs


def _commit(repo: pygit2.Repository, tree: _Tree, parent: pygit2.Oid, message: str) -> pygit2.Oid:
    index = pygit2.Index()
    for path, blob in tree.entries.items():
        index.add(pygit2.IndexEntry(path, blob, pygit2.enums.FileMode.BLOB))
    root = index.write_tree(repo)
    tree.written.extend(_trees(repo, root))
    signature = pygit2.Signature(*_SIGNATURE)
    commit = repo.create_commit(None, signature, signature, message, root, [parent])
    tree.written.append(commit)
    return commit


def _trees(repo: pygit2.Repository, oid: pygit2.Oid) -> list[pygit2.Oid]:
    found = [oid]
    tree = repo[oid]
    assert isinstance(tree, pygit2.Tree)
    for entry in tree:
        if isinstance(entry, pygit2.Tree):
            found.extend(_trees(repo, entry.id))
    return found


def _publish(store: Store, name: str, commit: pygit2.Oid, written: Sequence[pygit2.Oid]) -> None:
    """B1 over ``written``, then ``name`` created naming ``commit``, then B2. A ref already there raises
    ``pygit2.AlreadyExistsError`` and is left as it was."""
    pause("attach.written")
    sync_objects(store, written)
    pause("attach.synced")
    create_ref(store, name, commit, written=written)
    pause("attach.done")


# Reading an attached build


def attached_build(
    store: Store, project_id: str, version_commit: pygit2.Oid, *, planned: Collection[str] = ()
) -> AttachedBuild | Finding:
    """The whole build ``<P>/builds/<version_commit>`` names (the module's rules), else ``build.wrong_version``
    saying what isn't whole; an absent ref included. Its ``outputs_present`` must find ``env/lock.txt``, which
    every build of every part plans, and each role of ``planned``, the plan of a build of the version. Nothing is
    written."""
    try:
        return _attached(store, project_id, version_commit, planned)
    except _Invalid as invalid:
        message = f"the build of {version_commit} isn't whole: {invalid}"
        return error(WRONG_VERSION, RECEIPT_FILE, message, subject=str(version_commit))


def _attached(
    store: Store, project_id: str, version_commit: pygit2.Oid, planned: Collection[str]
) -> AttachedBuild:
    commit, receipt, checks = _attached_receipt(store, project_id, version_commit, planned)
    repo = store.repo
    large = _open_large(store, project_id)
    try:
        outputs = {
            row["role"]: _committed_output(repo, commit.tree, large, row) for row in receipt["outputs"]
        }
    finally:
        if large is not None:
            os.close(large)
    return AttachedBuild(commit.id, receipt, outputs, checks)


def attached_receipt(store: Store, project_id: str, version_commit: pygit2.Oid) -> AttachedBuild | Finding:
    """The build ``<P>/builds/<version_commit>`` names, checked as :func:`attached_build` checks it but for the
    bytes of each output, which the returned build lists none of: its ref, commit, parent, receipt, checks and tree
    inventory. A reader that names a missing output itself, such as ``release.compose``, reads each one with
    :func:`attached_output`, which holds it to its receipt row (bead bhn-hdcaj.6, M4.6). Nothing is written."""
    try:
        commit, receipt, checks = _attached_receipt(store, project_id, version_commit, ())
    except _Invalid as invalid:
        message = f"the build of {version_commit} isn't whole: {invalid}"
        return error(WRONG_VERSION, RECEIPT_FILE, message, subject=str(version_commit))
    return AttachedBuild(commit.id, receipt, {}, checks)


def _attached_receipt(
    store: Store, project_id: str, version_commit: pygit2.Oid, planned: Collection[str]
) -> tuple[pygit2.Commit, Mapping[str, Any], Mapping[str, Any]]:
    repo = store.repo
    reference = repo.references.get(build_ref(project_id, version_commit))
    if reference is None:
        raise _Invalid("no build ref")
    target = reference.target
    if not isinstance(target, pygit2.Oid):
        raise _Invalid(f"its ref is symbolic, to {target}")
    commit = repo.get(target)
    if not isinstance(commit, pygit2.Commit):
        raise _Invalid(f"its ref names {target}, no commit")
    if commit.parent_ids != [version_commit]:
        raise _Invalid("its parent isn't the version commit")
    receipt, checks = _committed_receipt(repo, commit.tree, (project_id, version_commit), planned)
    _check_sizes(receipt["outputs"])
    _check_inventory(repo, commit.tree, receipt["outputs"])
    return commit, receipt, checks


def _committed_receipt(
    repo: pygit2.Repository, tree: pygit2.Tree, of: tuple[str, pygit2.Oid], planned: Collection[str]
) -> tuple[Mapping[str, Any], Mapping[str, Any]]:
    project_id, version_commit = of
    data = _blob(repo, tree, RECEIPT_FILE, RECEIPT_MAX_BYTES).data
    try:
        receipt = _receipt_of(data)
    except _Changed as changed:
        raise _Invalid(str(changed).replace("the job's", "its")) from None
    if (receipt["project_id"], receipt["recipe"]["version_commit"]) != (project_id, str(version_commit)):
        raise _Invalid("its receipt names another project or version commit")
    checks = _blob(repo, tree, CHECKS_FILE, RECEIPT_MAX_BYTES).data
    if hashlib.sha256(checks).hexdigest() != receipt["checks_sha256"]:
        raise _Invalid("its checks.json isn't the bytes its receipt names")
    document = _checks_of(checks, version_commit)
    _check_present(document, receipt["outputs"], planned)
    return receipt, document


def _checks_of(data: bytes, version_commit: pygit2.Oid) -> Mapping[str, Any]:
    """The committed ``checks.json``, which must be a ``store/checks`` document of the version commit."""
    try:
        checks = json.loads(data)
    except (ValueError, RecursionError):
        raise _Invalid("its checks.json isn't JSON") from None
    if not isinstance(checks, dict) or violations(_CHECKS_SCHEMA, checks):
        raise _Invalid("its checks.json breaks its schema")
    if checks["version_commit"] != str(version_commit):
        raise _Invalid("its checks.json names another version commit")
    return checks


def _check_present(
    checks: Mapping[str, Any], rows: Sequence[Mapping[str, Any]], planned: Collection[str]
) -> None:
    """The build's one ``outputs_present`` must be evidence of the whole build, by the rule a job directory's build
    is held to too (:func:`~benchhand_core.kernel.build_evidence.outputs_present_refusal`)."""
    why = outputs_present_refusal(checks, rows, planned)
    if why is not None:
        raise _Invalid(why)


def _check_sizes(rows: Sequence[Mapping[str, Any]]) -> None:
    """No row may be over :data:`~benchhand_core.checks.outputs.OUTPUT_MAX_BYTES`, the most a build measures of an
    output, which the receipt's schema doesn't bound: such a row is refused before any blob or large file is read
    (PR #1407 review r1, P1)."""
    over = next((row for row in rows if row["size"] > OUTPUT_MAX_BYTES), None)
    if over is not None:
        raise _Invalid(
            f"its receipt lists {over['role']} at {over['size']} bytes, over the {OUTPUT_MAX_BYTES} a build measures"
        )


def _check_inventory(repo: pygit2.Repository, tree: pygit2.Tree, rows: Sequence[Mapping[str, Any]]) -> None:
    """The tree must hold exactly the receipt, the checks and the role of each output the receipt lists."""
    expected = {RECEIPT_FILE, CHECKS_FILE, *(row["role"] for row in rows)}
    if _tree_paths(repo, tree, len(expected)) != expected:
        raise _Invalid("its tree holds other files than its receipt lists")


def _tree_paths(repo: pygit2.Repository, tree: pygit2.Tree, most: int) -> set[str]:
    """The path of each file of ``tree``, and once there are over ``most``, no more are read. Each entry is told by
    its mode, so no file's bytes are loaded: a folder is read as a tree, a file must be a regular blob, as attach
    writes them, and a link, an executable or a submodule is :class:`_Invalid`."""
    found: set[str] = set()
    pending: list[tuple[str, pygit2.Tree]] = [("", tree)]
    while pending and len(found) <= most:
        prefix, each = pending.pop()
        for entry in each:
            path = f"{prefix}{entry.name}"
            if entry.filemode == pygit2.enums.FileMode.TREE:
                pending.append((f"{path}/", _subtree(repo, entry, path)))
            elif entry.filemode == pygit2.enums.FileMode.BLOB:
                found.add(path)
            else:
                raise _Invalid(f"its {path} isn't a regular file")
    return found


def _subtree(repo: pygit2.Repository, entry: pygit2.Object, path: str) -> pygit2.Tree:
    kind, _size = object_header(repo, entry.id)
    child = repo.get(entry.id) if kind == pygit2.enums.ObjectType.TREE else None
    if not isinstance(child, pygit2.Tree):
        raise _Invalid(f"its {path} isn't a folder")
    return child


def _committed_output(
    repo: pygit2.Repository, tree: pygit2.Tree, large: int | None, row: Mapping[str, Any]
) -> str:
    """``row``'s output at its role: a blob of its size and sha256, else a pointer of at most
    :data:`_POINTER_CAP` bytes to a ``<C>/large/`` file that has them."""
    role, size, sha256 = row["role"], row["size"], row["sha256"]
    blob = _blob(repo, tree, role, max(size, _POINTER_CAP))
    if blob.size == size and hashlib.sha256(blob.data).hexdigest() == sha256:
        return sha256
    if blob.size > _POINTER_CAP:
        raise _Invalid(f"its output {role} isn't the bytes its receipt names")
    _check_pointer(large, blob.data, role, (sha256, size))
    return sha256


def _check_pointer(large: int | None, data: bytes, role: str, expected: tuple[str, int]) -> None:
    try:
        pointer = LargePointer.model_validate_json(data, strict=True)
    except ValidationError:
        raise _Invalid(f"its output {role} isn't the bytes its receipt names") from None
    if (pointer.sha256, pointer.size) != expected:
        raise _Invalid(f"its output {role} points to other bytes than its receipt names")
    if large is None or not _large_holds(large, *expected, quarantined=True):
        raise _Invalid(f"its large output {role} isn't in the project's large files with its bytes")


def _blob(repo: pygit2.Repository, tree: pygit2.Tree, path: str, cap: int) -> pygit2.Blob:
    """The regular blob at ``path`` of ``tree``, its mode and its object header checked, and its size held to
    ``cap``, before its bytes are loaded."""
    try:
        entry = tree[path]
    except KeyError:
        raise _Invalid(f"it holds no {path}") from None
    kind, size = object_header(repo, entry.id)
    if entry.filemode != pygit2.enums.FileMode.BLOB or kind != pygit2.enums.ObjectType.BLOB or size > cap:
        raise _Invalid(f"its {path} isn't a file within its bound")
    blob = repo.get(entry.id)
    if not isinstance(blob, pygit2.Blob) or blob.size > cap:
        raise _Invalid(f"its {path} isn't a file within its bound")
    return blob


def attached_output(
    store: Store, project_id: str, build: AttachedBuild, role: str, cap: int
) -> bytes | Finding:
    """The bytes of the output ``role`` of the whole attached build ``build``, as :func:`attached_build` read it:
    the blob at that role in its commit's tree, or the ``<C>/large/`` file its pointer names, opened with no link
    followed and read within the row's size, each held to the sha256 and size its receipt's row gives. A role the
    receipt lists no row of, a row of over ``cap`` bytes, and bytes that aren't the row's are
    ``build.wrong_version``, naming what isn't there. Nothing is written."""
    rows = [row for row in build.receipt["outputs"] if row["role"] == role]
    try:
        if len(rows) != 1:
            raise _Invalid(f"its receipt lists no output {role}")
        size, sha256 = rows[0]["size"], rows[0]["sha256"]
        if size > cap:
            raise _Invalid(f"its output {role} holds {size} bytes, over the {cap} this reader takes")
        commit = store.repo.get(build.commit)
        if not isinstance(commit, pygit2.Commit):
            raise _Invalid(f"its ref names {build.commit}, no commit")
        blob = _blob(store.repo, commit.tree, role, max(size, _POINTER_CAP))
        if blob.size == size and hashlib.sha256(blob.data).hexdigest() == sha256:
            return blob.data
        return _large_output(store, project_id, blob, role, (sha256, size))
    except _Invalid as invalid:
        message = f"the build of {build.receipt['recipe']['version_commit']} isn't whole: {invalid}"
        return error(WRONG_VERSION, role, message[:_MESSAGE_MAX], subject=role)


def _large_output(
    store: Store, project_id: str, blob: pygit2.Blob, role: str, expected: tuple[str, int]
) -> bytes:
    """The bytes of the ``<C>/large/`` file the pointer ``blob`` at ``role`` names, held to ``expected``."""
    sha256, size = expected
    if blob.size > _POINTER_CAP:
        raise _Invalid(f"its output {role} isn't the bytes its receipt names")
    try:
        pointer = LargePointer.model_validate_json(blob.data, strict=True)
    except ValidationError:
        raise _Invalid(f"its output {role} isn't the bytes its receipt names") from None
    if (pointer.sha256, pointer.size) != expected:
        raise _Invalid(f"its output {role} points to other bytes than its receipt names")
    large = _open_large(store, project_id)
    try:
        data = None if large is None else _large_bytes(large, sha256, size)
    finally:
        if large is not None:
            os.close(large)
    if data is None or len(data) != size or hashlib.sha256(data).hexdigest() != sha256:
        raise _Invalid(f"its large output {role} isn't in the project's large files with its bytes")
    return data


def _open_large(store: Store, project_id: str) -> int | None:
    """A descriptor of ``<C>/large/`` for a reader, which the caller closes, None when it is missing; a folder on the
    way that is a link or can't be opened is :class:`_Invalid`, so a reader answers with a finding (PR #1407
    review r1, P2)."""
    relative = project_store_dir(store, project_id).relative_to(store.common_dir)
    try:
        return open_folder_below(store.common_dir, [*relative.parts, LARGE_DIR])
    except OSError as failure:
        raise _Invalid(
            f"its large files' folder is a link or can't be opened ({failure.strerror or failure})"
        ) from None


def _large_bytes(large: int, sha256: str, size: int) -> bytes | None:
    """At most ``size`` plus one bytes of the regular file ``<C>/large/<sha256>``, or of the one gc moved to
    :data:`LARGE_QUARANTINE`, None when it can't be read."""
    try:
        fd = open_large_file(large, sha256)
    except OSError:
        return None
    try:
        return _read_fd(fd, size) if stat.S_ISREG(os.fstat(fd).st_mode) else None
    except _Changed:
        return None
    finally:
        os.close(fd)


# Files of the job directory


def open_large_file(large: int, sha256: str) -> int:
    """A read descriptor of ``<C>/large/<sha256>`` in the open ``large`` folder, which the caller closes, or, when
    that name is missing, of the file gc moved to ``<C>/large/`` :data:`LARGE_QUARANTINE` ``/<sha256>``: a ref that
    Git made while gc ran keeps its build readable (ADR-0026). No link is followed. ``OSError`` when neither opens."""
    try:
        return os.open(sha256, _FILE, dir_fd=large)
    except FileNotFoundError:
        pass
    quarantine = os.open(LARGE_QUARANTINE, _FOLDER, dir_fd=large)
    try:
        return os.open(sha256, _FILE, dir_fd=quarantine)
    finally:
        os.close(quarantine)


def _open_file(folder: int, relative: str) -> int:
    """A descriptor of the regular file ``relative`` below ``folder``, each part opened with no link followed."""
    *folders, name = relative.split("/")
    fd = os.dup(folder)
    try:
        for each in folders:
            child = os.open(each, _FOLDER, dir_fd=fd)
            os.close(fd)
            fd = child
        found = os.open(name, _FILE, dir_fd=fd)
    except OSError as failure:
        raise _Changed(f"{relative} is gone, a link or can't be opened ({failure.strerror})") from None
    finally:
        os.close(fd)
    if not stat.S_ISREG(os.fstat(found).st_mode):
        os.close(found)
        raise _Changed(f"{relative} isn't a regular file")
    return found


def _read(folder: int, relative: str, cap: int) -> bytes:
    fd = _open_file(folder, relative)
    try:
        data = _read_fd(fd, cap)
    finally:
        os.close(fd)
    if len(data) > cap:
        raise _Changed(f"{relative} is over its bound of {cap} bytes")
    return data


def _read_fd(fd: int, size: int) -> bytes:
    """At most ``size`` plus one bytes of ``fd``, so a file longer than it reads as longer."""
    chunks, read = [], 0
    while read <= size:
        try:
            chunk = os.read(fd, min(_CHUNK, size + 1 - read))
        except OSError as failure:
            raise _Changed(f"a file of the build can't be read ({failure.strerror})") from None
        if not chunk:
            break
        chunks.append(chunk)
        read += len(chunk)
    return b"".join(chunks)
