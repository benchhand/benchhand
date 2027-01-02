# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A build's job directory: the version a build reads, materialised from its commit (design-v8.7 §§1, 3, 5 Build,
9; M3.1, bead bhn-ni4ib.1).

:func:`open_job` checks the handle's site again (:func:`~benchhand_core.project.open.handle_site`), so a handle of a
worktree moved away never builds in the worktree added at its old path, and resolves the version to its commit V
once, from the tag a named save wrote for this project. Under the project's store lock it checks the site once more,
creates ``.benchhand/tmp/job-<ulid>/`` in the project folder, local state that git ignores and no capture takes
(design-v8.7 §1), with a ``.gitignore`` of its own so git lists none of it as untracked, and publishes
``owner.json`` (``store/job-owner``: the process's pid, its start identity and the host), then releases the lock. Outside the lock it materialises V's source into ``source/`` below the job directory:
the files the version's manifest lists as source and the version's own documents, ``.benchhand/version/``, each
written from its git blob, never read from the working tree, so an edit saved after the version, of a part, of a
``[build.inputs]`` file or of the machine library, changes nothing the build reads. The machine is the version's
snapshot (``.benchhand/version/machines/<process>.json``), never the live library's. A tracked file the manifest
doesn't list as source isn't materialised and counts toward no bound but the entries visited.

Each ``[build.inputs]`` file the manifest lists must name a project-relative path (``config/benchhand``'s
``ProjectRelativePath``) that the manifest lists as source with the same sha256; it is read back from the job's
source as a regular file, bounded and with no link followed, and a staged file whose sha256 isn't the manifest's is
``build.input_mismatch``: never a build of other bytes than the version's. A manifest whose inputs no receipt can
record, such as more than its recipe holds, is ``build.recipe_invalid``, before any job is made.
:func:`write_receipt` publishes the version commit and those hashes as the receipt's recipe (``store/receipt``), so
they equal the version tree's.

Every record is published whole or not at all: written to a temporary name in the job directory, synced, then moved
to its name by a rename that never replaces, and the folder synced. A failed write leaves no record under its name,
and a retry publishes the whole record.

Containment: every folder is created and opened from the one above it with no link followed, starting at the
project folder, so a ``.benchhand`` or ``tmp`` that is a link is ``build.path_refused`` and nothing is written
through it. The materialisation and the staged inputs go through descriptors of the job directory, and the receipt
through the job directory opened again from the project folder and checked to be the same directory, so a folder
replaced after the job was made is never written through. A tree entry whose name could leave its folder is refused
the same way. A link among V's source is not materialised: the job holds no link, and the warning
``build.link_skipped`` names it; a model that opens it fails on its own. A materialisation that fails removes the
job directory it made, which holds only benchhand's own files."""

from __future__ import annotations

import errno
import hashlib
import json
import os
import secrets
import shutil
import socket
import stat
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import pygit2
from benchhand_contracts import Finding, violations
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.store.job_owner_schema import JobOwnerRecord
from benchhand_contracts.models.store.manifest_schema import PartRevision, VersionManifest
from benchhand_contracts.models.store.receipt_schema import BuildReceipt
from benchhand_contracts.schema_ids import contract_id
from pygit2.enums import FileMode

from benchhand_core.jobs.identity import process_identity
from benchhand_core.jobs.paths import (
    JOB_DIR_PREFIX,
    JOB_DIRS,
    OWNER_FILE,
    RECEIPT_FILE,
    RECEIPT_MAX_BYTES,
    STATE_FOLDER,
)
from benchhand_core.project import source_read
from benchhand_core.project.open import Opened, handle_site, recheck_handle
from benchhand_core.project.ulid import is_ulid, new_ulid
from benchhand_core.project.versions import read_manifest, saved_versions, tree_prefix
from benchhand_core.record.finding import error
from benchhand_core.storage.atomic import rename_new_at
from benchhand_core.storage.lock import hold_store_lock

__all__ = [
    "INPUT_MISMATCH",
    "LINK_SKIPPED",
    "OWNER_FILE",
    "PATH_REFUSED",
    "RECEIPT_FILE",
    "RECIPE_INVALID",
    "SOURCE_DIR",
    "VERSION_UNKNOWN",
    "Job",
    "StagedInput",
    "StagedOutput",
    "checks_too_large",
    "commit_in_job",
    "discard_in_job",
    "empty_job_folder",
    "make_new_job_folder",
    "materialise_version",
    "open_job",
    "open_job_folder",
    "publish_in_job",
    "saved_commit",
    "stage_in_job",
    "replace_in_job",
    "write_receipt",
]

STATE_DIR = STATE_FOLDER
TMP_DIR = "tmp"
JOBS_AT = JOB_DIRS
"""Where the job directories are, below the project folder: local state, git-ignored (design-v8.7 §1)."""
JOB_PREFIX = JOB_DIR_PREFIX
SOURCE_DIR = "source"
GITIGNORE = ".gitignore"
VERSION_DOCS = ".benchhand/version"
"""The version's own documents, materialised with its source: the manifest, the machine snapshots, the entities."""
VERSION_UNKNOWN = "build.version_unknown"
INPUT_MISMATCH = "build.input_mismatch"
PATH_REFUSED = "build.path_refused"
LINK_SKIPPED = "build.link_skipped"
RECIPE_INVALID = "build.recipe_invalid"
RECEIPT_TOO_LARGE = "build.receipt_too_large"
CHECKS_TOO_LARGE = "build.checks_too_large"
FILE_NAME_MAX = 255
"""The most bytes of a file name on the file systems a project lives on."""
STAGED_NAME_OVERHEAD = len(".") + len(".") + 16 + len(".tmp")
"""The bytes ``_synced_temporary`` adds to a name for the file it writes first: ``.<name>.<16 hex>.tmp``."""
JOB_FILE_NAME_MAX = FILE_NAME_MAX - STAGED_NAME_OVERHEAD
"""The longest name, in bytes, ``publish_in_job`` and ``replace_in_job`` can make a file of."""
KERNEL_PATH_MAX = 4095
"""The most bytes of an absolute path a request names: ``KernelAbsPath`` holds 4,096 characters, and a path that
long can't be opened by name on the host that has the largest ``PATH_MAX`` we meet, 4,096 with the NUL."""
_REQUEST_SOURCES = ("parts/", "lib/")
"""The folders whose files a part request lists as ``sources``."""
OUTPUT_RESERVE = 512
"""A conservative policy, not a measured path: the bytes left below the job folder for the folders and file a
kernel's output is written at (``<stage>/parts/<pn>/manufacture.step`` and a request's own folders), which are
made after the job starts."""
MAX_FILES = 100_000
"""The most files one job materialises."""
MAX_ENTRIES = 400_000
"""The most tree entries, of every kind, one job visits while it materialises."""
MAX_BYTES = 4 << 30
"""The most bytes one job materialises: 4 GiB."""
MAX_INPUT_BYTES = 1 << 30
"""The most bytes of one staged input read back: 1 GiB, the kernel's bound of an input file."""
_RELATIVE_PATH = contract_id("config/benchhand.schema.json#/$defs/ProjectRelativePath")
_RECEIPT = contract_id("store/receipt.schema.json")
_FOLDER = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)
_ROOT = os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_CLOEXEC", 0)
_CREATE = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)
_READ = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | getattr(os, "O_CLOEXEC", 0)
_CHUNK = 1 << 20
_MODES = {FileMode.BLOB: 0o644, FileMode.BLOB_EXECUTABLE: 0o755}


@dataclass(frozen=True)
class StagedInput:
    """One ``[build.inputs]`` file as the job staged it: its path in the job's source and the sha256 of its bytes."""

    path: Path
    sha256: str


@dataclass(frozen=True)
class Job:
    """A job directory with V's source materialised in it: the job's id and folder, the version's name and commit,
    the staged source folder, each staged input by name, the job directory's identity (device and inode), by which
    a later write finds the same directory, and the warnings of the materialisation."""

    job_id: str
    folder: Path
    version: str
    version_commit: pygit2.Oid
    source: Path
    inputs: Mapping[str, StagedInput]
    identity: tuple[int, int]
    findings: tuple[Finding, ...] = ()
    project_id: str = ""
    """The project the version is of, as its manifest and the handle both name it."""
    revisions: Mapping[str, PartRevision] = field(default_factory=dict)
    """Each part's revision, as the version's manifest records it: the report's BOM rows name them."""
    saved: Mapping[str, str] = field(default_factory=dict)
    """The sha256 of each source file of the version, by project-relative path, as its manifest lists them: what a
    build checks a staged file it reads again against, so an edit of the job's source after it was materialised is
    never read as the version's."""
    project_path: str = "."
    """The project folder's path in its repository that the version's manifest recorded at save, ``.`` for the
    root: the build names the project's document after its last segment (C-45), never after the folder it runs in."""
    machines: Mapping[str, str] = field(default_factory=dict)
    """The sha256 of each machine snapshot of the version, by process, as its manifest's ``machines`` lists them: the
    bytes a build reads a process's machine from must be these, else it reads no machine."""
    committed: str = ""
    """The version commit's committer date in UTC, ``YYYY-MM-DD``: the date a part sheet's title block reads, so every
    build of one version draws the same sheet (design-v8.7 §10 Title block)."""


class _Refused(Exception):
    def __init__(self, finding: Finding) -> None:
        super().__init__(finding.message)
        self.finding = finding


@dataclass
class _Folders:
    """The open descriptors of a new job directory and of the ``tmp`` folder that holds it."""

    tmp: int
    job: int
    name: str

    def close(self) -> None:
        os.close(self.job)
        os.close(self.tmp)

    def remove(self) -> None:
        """Remove the job directory, by its name in the ``tmp`` folder it was made in, then close both."""
        try:
            shutil.rmtree(self.name, dir_fd=self.tmp, ignore_errors=True)
        finally:
            self.close()


def open_job(opened: Opened, version: str, *, job_id: str | None = None) -> Job | Finding:
    """The job directory of a build of ``version`` (its name, or its tag's name) of the project ``opened``, with V's
    source materialised in it, named ``job-<job_id>``: the job service's id of the job that builds it, or a new
    ULID. A handle whose folder is now another worktree's is ``project.stale_open``; a version this project didn't
    save is ``build.version_unknown``; a ``.benchhand`` or ``tmp`` folder that is a link or a tree entry that names
    no file of its folder is ``build.path_refused``; a staged input whose bytes aren't the manifest's is
    ``build.input_mismatch``. A store lock held past its wait raises ``StorageBusyError``, and a ``job_id`` that
    isn't a ULID raises ``ValueError``: the stale sweep judges only a ``job-<ulid>`` folder.

    The version's manifest and source are read in the folder its tag records, the one ``saved_versions`` judged the
    tag by, never the project's folder now: after a rename, that path may hold another project's files at V, or
    nothing. A manifest there that isn't this project's is ``build.version_unknown``."""
    job_id = new_ulid() if job_id is None else job_id
    if not is_ulid(job_id):
        raise ValueError("a job directory is named by a ULID")
    site = handle_site(opened)
    if isinstance(site, Finding):
        return site
    repo = site.store.repo
    tag = _version_tag(repo, opened, version)
    if isinstance(tag, Finding):
        return tag
    commit, folder, _ = tag
    manifest = read_manifest(repo, commit, folder)
    if manifest is None or manifest.project_id != opened.project_id or manifest.project != folder:
        return _version_unknown(version, "its commit holds no manifest of this project a named save writes")
    refused = _recipe_refusal(manifest, commit) or _too_deep(opened.folder, job_id, manifest)
    if refused is not None:
        return refused
    with hold_store_lock(site.store.common_dir, opened.project_id):
        again = recheck_handle(opened)
        if again is not None:
            return again
        try:
            folders = _create_job_folder(opened.folder, job_id)
        except _Refused as stopped:
            return stopped.finding
    return _stage(folders, repo, (commit, folder), manifest, opened)


def _stage(
    folders: _Folders,
    repo: pygit2.Repository,
    version: tuple[pygit2.Oid, str],
    manifest: VersionManifest,
    opened: Opened,
) -> Job | Finding:
    """Materialise V's source, from ``version``'s commit and the folder its tag records, in the new job directory
    and stage its inputs; on any failure the directory goes."""
    commit, recorded = version
    try:
        source = _source_folder(folders.job)
        try:
            skipped = _materialise(repo, commit, recorded, source, manifest)
            staged = _staged_inputs(source, manifest)
        finally:
            os.close(source)
        info = os.fstat(folders.job)
    except _Refused as stopped:
        folders.remove()
        return stopped.finding
    except BaseException:
        folders.remove()
        raise
    folders.close()
    folder = opened.folder / JOBS_AT / folders.name
    inputs = {name: StagedInput(folder / SOURCE_DIR / path, sha) for name, (path, sha) in staged.items()}
    return Job(
        folders.name.removeprefix(JOB_PREFIX),
        folder,
        manifest.version,
        commit,
        folder / SOURCE_DIR,
        inputs,
        (info.st_dev, info.st_ino),
        skipped,
        opened.project_id,
        dict(manifest.parts),
        dict(manifest.source),
        manifest.project,
        dict(manifest.machines),
        committed=_committed(repo, commit),
    )


def _committed(repo: pygit2.Repository, commit: pygit2.Oid) -> str:
    """The committer date of ``commit`` in UTC, ``YYYY-MM-DD``."""
    seconds = repo[commit].peel(pygit2.Commit).commit_time
    return datetime.fromtimestamp(seconds, UTC).date().isoformat()


def write_receipt(  # noqa: PLR0913 - the job and the receipt's five keyword-only parts, each named
    job: Job,
    *,
    checks_sha256: str,
    expected: Sequence[tuple[str, str]] = (),
    outputs: Sequence[Mapping[str, object]] = (),
    parts: Sequence[Mapping[str, object]] = (),
    reused_results: Sequence[Mapping[str, object]] = (),
) -> Path | Finding:
    """Publish ``receipt.json`` in the job directory, create-only: the job's id and its project's, the sha256 of the
    ``checks.json`` bytes the build published, the recipe's version commit and the sha256 of each staged input by
    name, the build's ``expected`` (check, subject) pairs, its ``outputs``, each a ``ReceiptOutput``, and its
    ``parts``, each a ``ReceiptPart`` (``store/receipt``), and its ``reused_results``, each a ``ReceiptReusedResult``,
    listed only when there is one. The JSON keeps each number's type and sign, ``3.0`` and
    ``-0.0`` as written, so a part row's key document reads back with its key. Gives its path, ``build.receipt_too_large``
    for a receipt past ``RECEIPT_MAX_BYTES``, which no reader would read, or ``build.path_refused`` when the job's folder is no longer the directory
    the job made, so nothing is written through a replacement. A receipt the job holds already raises
    ``FileExistsError``."""
    receipt = BuildReceipt.model_validate(
        {
            "job_id": job.job_id,
            "project_id": job.project_id,
            "checks_sha256": checks_sha256,
            "recipe": {
                "version_commit": str(job.version_commit),
                "inputs": {name: staged.sha256 for name, staged in sorted(job.inputs.items())},
            },
            "expected": [{"check": check, "subject": subject} for check, subject in expected],
            "outputs": [dict(each) for each in outputs],
            "parts": [dict(each) for each in parts],
            **({"reused_results": [dict(each) for each in reused_results]} if reused_results else {}),
        }
    )
    dumped = receipt.model_dump(mode="json", by_alias=True, exclude_none=True)
    data = json.dumps(dumped, sort_keys=True, separators=(",", ":"), allow_nan=False).encode() + b"\n"
    if len(data) > RECEIPT_MAX_BYTES:
        message = (
            f"the build's receipt is {len(data):,} bytes, past the {RECEIPT_MAX_BYTES:,} its credit check reads, "
            "so it isn't published"
        )
        return error(RECEIPT_TOO_LARGE, RECEIPT_FILE, message, subject="project")
    published = publish_in_job(job, RECEIPT_FILE, data)
    return published if isinstance(published, Finding) else job.folder / RECEIPT_FILE


def checks_too_large(relative: str, data: bytes) -> Finding | None:
    """``build.checks_too_large`` for the ``checks.json`` bytes ``data`` past ``RECEIPT_MAX_BYTES``, the most its
    evidence reader reads, so a build never publishes or receipts a check document no reader would read; None when
    they fit. Nothing of it is cut: the build fails instead."""
    if len(data) <= RECEIPT_MAX_BYTES:
        return None
    message = (
        f"the build's checks are {len(data):,} bytes, past the {RECEIPT_MAX_BYTES:,} its evidence reader reads, "
        "so they aren't published"
    )
    return error(CHECKS_TOO_LARGE, relative, message, subject="project")


def publish_in_job(job: Job, relative: str, data: bytes) -> Path | Finding:
    """Publish ``data`` at ``relative``, a ``/``-separated path below the job directory, create-only and whole or
    not at all, each folder on the way made and opened from the one above it with no link followed. Gives the
    path, or ``build.path_refused`` when the job's folder is no longer the directory the job made or a folder on
    the way is a link. A file already at ``relative`` raises ``FileExistsError``."""
    *folders, name = relative.split("/")
    try:
        fd = _folder_below(job, folders, relative)
    except _Refused as stopped:
        return stopped.finding
    try:
        _publish(fd, _entry_name(name, relative), data)
    except _Refused as stopped:
        return stopped.finding
    finally:
        os.close(fd)
    return job.folder / relative


@dataclass(frozen=True)
class StagedOutput:
    """Bytes staged for ``relative``, a ``/``-separated path below the job directory: a synced file under a private
    name of its own beside it, ``temporary``, that no other writer names. :func:`commit_in_job` publishes it at
    ``relative``; :func:`discard_in_job` removes it, touching nothing at ``relative``."""

    relative: str
    temporary: str


def stage_in_job(job: Job, relative: str, data: bytes) -> StagedOutput | Finding:
    """Stage ``data`` for ``relative`` beside it, synced, publishing nothing: a later :func:`commit_in_job` puts it
    at ``relative`` in one step, or :func:`discard_in_job` removes it. Each folder on the way is made and opened from
    the one above it with no link followed. ``build.path_refused`` as :func:`publish_in_job` gives it."""
    *folders, name = relative.split("/")
    try:
        fd = _folder_below(job, folders, relative)
    except _Refused as stopped:
        return stopped.finding
    try:
        temporary = _synced_temporary(fd, _entry_name(name, relative), data)
        os.fsync(fd)
    except _Refused as stopped:
        return stopped.finding
    finally:
        os.close(fd)
    return StagedOutput(relative, temporary)


def commit_in_job(job: Job, staged: StagedOutput) -> Finding | None:
    """Publish the file :func:`stage_in_job` staged at its path, create-only and in one step, then sync the folder.
    Where the file system has no no-replace rename it is published by a link and keeps its private name too, which
    the job's removal takes with it. A file already at the path raises ``FileExistsError``, with the staged file
    removed and the file there untouched. ``build.path_refused`` as :func:`publish_in_job` gives it."""
    *folders, name = staged.relative.split("/")
    try:
        fd = _folder_below(job, folders, staged.relative)
    except _Refused as stopped:
        return stopped.finding
    try:
        _commit(fd, staged.temporary, _entry_name(name, staged.relative))
    except _Refused as stopped:
        return stopped.finding
    finally:
        os.close(fd)
    return None


def discard_in_job(job: Job, staged: StagedOutput) -> Finding | None:
    """Remove the file :func:`stage_in_job` staged, by its private name, then sync the folder: nothing at its path is
    moved, opened or removed, so a file another writer put there meanwhile keeps its name and inode (ADR-0026). None
    once the staged file is gone; ``build.path_refused`` as :func:`publish_in_job` gives it. An ``OSError`` of the
    removal is raised, never taken as done."""
    *folders, _name = staged.relative.split("/")
    try:
        fd = _folder_below(job, folders, staged.relative)
    except _Refused as stopped:
        return stopped.finding
    try:
        _unlink_own(fd, staged.temporary)
        os.fsync(fd)
    finally:
        os.close(fd)
    return None


def make_new_job_folder(job: Job, relative: str) -> Path | Finding:
    """Make the folder ``relative``, a ``/``-separated path below the job directory, each folder on the way made
    when missing and opened from the one above it with no link followed, and its last folder new: made where no
    entry of its name stands, so nothing a provider writes below it can land on a file or a link that was there
    first. Gives its path, or ``build.path_refused`` when anything stands at its name already, when the job's
    folder is no longer the directory the job made, or when a folder on the way is a link or no folder."""
    *folders, name = relative.split("/")
    try:
        fd = _folder_below(job, folders, relative)
    except _Refused as stopped:
        return stopped.finding
    try:
        os.mkdir(_entry_name(name, relative), 0o755, dir_fd=fd)
    except FileExistsError:
        return _path_refused(relative, "already exists, so it isn't a fresh folder")
    except _Refused as stopped:
        return stopped.finding
    finally:
        os.close(fd)
    return job.folder / relative


def empty_job_folder(job: Job, relative: str) -> Finding | None:
    """None when the folder ``relative``, a ``/``-separated path below the job directory, opened from the one above
    it with no link followed, holds no entry: a stage's destinations in it are still free when its request is sent.
    ``build.path_refused`` when an entry stands in it, or when it or a folder on the way is a link, missing or no
    folder."""
    try:
        fd = _job_folder_again(job)
        try:
            for each in relative.split("/"):
                child = _folder_in(fd, _entry_name(each, relative), relative, create=False)
                os.close(fd)
                fd = child
            entries = sorted(os.listdir(fd))
        finally:
            os.close(fd)
    except _Refused as stopped:
        return stopped.finding
    if entries:
        return _path_refused(f"{relative}/{entries[0]}", "is already there before the stage is sent")
    return None


def open_job_folder(job: Job) -> int | Finding:
    """A descriptor of the job's directory, opened from its project folder with no link followed, when it is the
    very directory the job made; ``build.path_refused`` otherwise. The caller closes it."""
    try:
        return _job_folder_again(job)
    except _Refused as stopped:
        return stopped.finding


def _folder_below(job: Job, folders: Sequence[str], shown: str) -> int:
    """A descriptor of the folder ``folders`` names below the job directory, each made when missing and opened
    from the one above it with no link followed."""
    fd = _job_folder_again(job)
    try:
        for each in folders:
            child = _folder_in(fd, _entry_name(each, shown), shown, create=True)
            os.close(fd)
            fd = child
    except BaseException:
        os.close(fd)
        raise
    return fd


def _job_folder_again(job: Job) -> int:
    """A descriptor of the job's directory, opened from its project folder with no link followed, when it is the
    very directory the job made."""
    project = job.folder.parent.parent.parent
    names = [*JOBS_AT.split("/"), job.folder.name]
    fd = os.open(project, _ROOT)
    try:
        for name in names:
            child = _folder_in(fd, name, f"{JOBS_AT}/{job.folder.name}", create=False)
            os.close(fd)
            fd = child
        info = os.fstat(fd)
    except BaseException:
        os.close(fd)
        raise
    if (info.st_dev, info.st_ino) != job.identity:
        os.close(fd)
        shown = f"{JOBS_AT}/{job.folder.name}"
        raise _Refused(_path_refused(shown, "isn't the job directory this job made any more"))
    return fd


def _version_unknown(version: str, why: str) -> Finding:
    return error(
        VERSION_UNKNOWN,
        version,
        f"the version {version} can't be built: {why}",
        subject=version,
        action="Name a version a named save of this project wrote.",
    )


def saved_commit(opened: Opened, version: str) -> str | Finding:
    """The commit of the project ``opened``'s saved version ``version``, by its name or its tag's, as
    :func:`open_job` resolves it; ``build.version_unknown`` for a version this project didn't save, and the handle's
    own finding when it can't be read."""
    site = handle_site(opened)
    if isinstance(site, Finding):
        return site
    tag = _version_tag(site.store.repo, opened, version)
    return tag if isinstance(tag, Finding) else str(tag[0])


def _version_tag(
    repo: pygit2.Repository, opened: Opened, version: str
) -> tuple[pygit2.Oid, str, str] | Finding:
    """The commit of this project's version ``version``, by its name or its tag's, the project folder its tag
    records, in which ``saved_versions`` found the version's manifest, and the tag's name, ``<pfx><semver>``."""
    saved = saved_versions(repo, opened.project_id, opened.project_path)
    found = [tag for tag in saved.tags if version in (tag.version, tag.name)]
    if len(found) != 1 or found[0].commit is None:
        why = "this project saved no version of that name" if not found else "more than one tag names it"
        return _version_unknown(version, why)
    return found[0].commit, found[0].folder, found[0].name


def _recipe_refusal(manifest: VersionManifest, commit: pygit2.Oid) -> Finding | None:
    """``build.recipe_invalid`` when the receipt couldn't record the manifest's inputs, such as more of them than a
    recipe holds, so no job is made that could never get its receipt."""
    recipe = {
        "job_id": new_ulid(),
        "project_id": manifest.project_id,
        "checks_sha256": "0" * 64,
        "recipe": {
            "version_commit": str(commit),
            "inputs": {n: e.sha256 for n, e in manifest.inputs.items()},
        },
        "expected": [],
        "outputs": [],
        "parts": [],
    }
    found = violations(_RECEIPT, recipe)
    if not found:
        return None
    message = f"the version's [build.inputs] can't be recorded in a build's receipt: {found[0].message}"[
        :2000
    ]
    return error(RECIPE_INVALID, ".benchhand/version/manifest.json", message)


def path_max(folder: Path) -> int:
    """The most bytes of an absolute path that opens by name on the file system of ``folder``: the host's
    ``PATH_MAX`` (4,096 on Linux, 1,024 on macOS) less the NUL, and never more than ``KERNEL_PATH_MAX``."""
    try:
        host = os.pathconf(folder, "PC_PATH_MAX") - 1
    except (OSError, ValueError):
        return KERNEL_PATH_MAX
    return min(host, KERNEL_PATH_MAX) if host > 0 else KERNEL_PATH_MAX


def _named_by_request(manifest: VersionManifest) -> list[str]:
    """The source paths a provider opens by an absolute name: the files of a part's folder and of ``lib/`` that a
    part request's ``sources`` lists (``kernel/part_plan.py``), and each ``[build.inputs]`` file. Any other source
    file is opened by descriptor, or by no one, so its length is no bound on a job."""
    paths = [path for path in manifest.source if path.startswith(_REQUEST_SOURCES)]
    return [*paths, *(entry.path for entry in manifest.inputs.values())]


def _too_deep(project: Path, job_id: str, manifest: VersionManifest) -> Finding | None:
    """``build.path_refused`` when the job folder's path, with the longest path below it that a request names
    absolute, or ``OUTPUT_RESERVE`` when that is shorter, passes what the host opens by name, ``path_max``: a
    longer one is refused as ``build.request_invalid`` or can't be opened. Checked before the folder is made."""
    folder = f"{os.path.realpath(project)}/{STATE_DIR}/{TMP_DIR}/{JOB_PREFIX}{job_id}"
    named = max((len(f"/{SOURCE_DIR}/{path}".encode()) for path in _named_by_request(manifest)), default=0)
    below = max(OUTPUT_RESERVE, named)
    held = len(os.fsencode(folder))
    limit = path_max(project)
    if held + below <= limit:
        return None
    what = (
        f"the longest source path a request names, {named:,}"
        if named > OUTPUT_RESERVE
        else (f"the {OUTPUT_RESERVE:,} bytes a job reserves for its outputs")
    )
    message = (
        f"the job folder {folder[:64]}… is {held:,} bytes and {what}, {held + below:,} in all, past the {limit:,} "
        "a path opens by on this host, so no job is made; move the project to a shorter path"
    )
    return error(PATH_REFUSED, ".", message, subject=folder[:64])


def _create_job_folder(project: Path, job_id: str) -> _Folders:
    """Create ``.benchhand/tmp/job-<job_id>/`` below ``project`` with its ``owner.json``, each folder opened from
    the one above it with no link followed. A failure to publish the owner removes the new folder."""
    top = os.open(project, _ROOT)
    try:
        state = _folder_in(top, STATE_DIR, STATE_DIR, create=True)
        try:
            tmp = _folder_in(state, TMP_DIR, JOBS_AT, create=True)
        finally:
            os.close(state)
    finally:
        os.close(top)
    name = f"{JOB_PREFIX}{job_id}"
    try:
        _ignore_all(tmp)
        os.mkdir(name, 0o755, dir_fd=tmp)
        job = _folder_in(tmp, name, f"{JOBS_AT}/{name}", create=False)
    except BaseException:
        os.close(tmp)
        raise
    folders = _Folders(tmp, job, name)
    try:
        _write_owner(job)
        os.fsync(tmp)
    except BaseException:
        folders.remove()
        raise
    return folders


def _ignore_all(tmp: int) -> None:
    """Give the jobs' folder a ``.gitignore`` that ignores all of it, when it has none, so git lists no job file
    as untracked even in a worktree whose own ``.gitignore`` lacks a save's rules."""
    try:
        _publish(tmp, GITIGNORE, b"*\n")
    except FileExistsError:
        pass


def _write_owner(job: int) -> None:
    pid = os.getpid()
    owner = JobOwnerRecord.model_validate(
        {
            "format": "benchhand.job-owner/1",
            "pid": pid,
            "start_time": process_identity(pid) or "unknown",
            "host": socket.gethostname() or "unknown",
        }
    )
    data = json.dumps(owner.model_dump(mode="json"), sort_keys=True, separators=(",", ":")).encode() + b"\n"
    _publish(job, OWNER_FILE, data)


def _folder_in(parent: int, name: str, shown: str, *, create: bool) -> int:
    """A descriptor of the folder ``name`` in ``parent``, made when missing with ``create``; ``build.path_refused``
    when ``name`` is a link or no folder."""
    if create:
        try:
            os.mkdir(name, 0o755, dir_fd=parent)
        except FileExistsError:
            pass
    try:
        return os.open(name, _FOLDER, dir_fd=parent)
    except OSError as failure:
        if failure.errno in (errno.ELOOP, errno.ENOTDIR, errno.ENOENT):
            raise _Refused(_path_refused(shown, "is a link, missing or no folder")) from None
        raise


def _path_refused(path: str, why: str) -> Finding:
    return error(PATH_REFUSED, path, f"{path} {why}, so the job writes nothing through it")


def _write_at(folder: int, name: str, data: bytes, mode: int) -> None:
    fd = os.open(name, _CREATE, mode, dir_fd=folder)
    try:
        view = memoryview(data)
        while view:
            view = view[os.write(fd, view) :]
    finally:
        os.close(fd)


def _publish(folder: int, name: str, data: bytes) -> None:
    """Publish ``data`` as ``name`` in the open ``folder``, whole or not at all and never over anything there: a
    synced temporary file, renamed to ``name`` with no replace, then the folder synced (:func:`_commit`). A failed
    write unlinks its own temporary file, never published. ``FileExistsError`` when ``name`` is taken."""
    _commit(folder, _synced_temporary(folder, name, data), name)


def _commit(folder: int, temporary: str, name: str) -> None:
    """Rename the synced ``temporary`` in the open ``folder`` to ``name`` with no replace, then sync the folder.
    Where the file system has no no-replace rename, the file is published by a link and keeps its temporary name
    too, which the job's removal takes with it. A failure unlinks ``temporary``, never published, and leaves
    ``name`` as it was; ``FileExistsError`` when ``name`` is taken."""
    try:
        renamed = rename_new_at(folder, temporary, folder, name)
        if not renamed:
            os.link(temporary, name, src_dir_fd=folder, dst_dir_fd=folder, follow_symlinks=False)
    except BaseException:
        _unlink_own(folder, temporary)
        raise
    os.fsync(folder)


def _synced_temporary(folder: int, name: str, data: bytes) -> str:
    """A new temporary file of ``data`` beside ``name`` in the open ``folder``, synced: its name. A failed write
    unlinks it."""
    temporary = f".{name}.{secrets.token_hex(8)}.tmp"
    try:
        fd = os.open(temporary, _CREATE, 0o644, dir_fd=folder)
        try:
            view = memoryview(data)
            while view:
                view = view[os.write(fd, view) :]
            os.fsync(fd)
        finally:
            os.close(fd)
    except BaseException:
        _unlink_own(folder, temporary)
        raise
    return temporary


def replace_in_job(job: Job, relative: str, data: bytes) -> Path | Finding:
    """Put ``data`` at ``relative``, a ``/``-separated path below the job directory, in place of the file the job
    published there, whole or not at all: a synced temporary file renamed over it, then the folder synced, each
    folder on the way opened from the one above it with no link followed. Only for a file no receipt credits, such
    as ``checks.json`` of a build that withholds its receipt: a kill leaves the old bytes or the new, and at most a
    temporary file that the job's removal takes. Gives the path, or ``build.path_refused`` as
    :func:`publish_in_job` does."""
    *folders, name = relative.split("/")
    try:
        fd = _folder_below(job, folders, relative)
    except _Refused as stopped:
        return stopped.finding
    try:
        entry = _entry_name(name, relative)
        temporary = _synced_temporary(fd, entry, data)
        try:
            os.replace(temporary, entry, src_dir_fd=fd, dst_dir_fd=fd)
        except BaseException:
            _unlink_own(fd, temporary)
            raise
        os.fsync(fd)
    except _Refused as stopped:
        return stopped.finding
    finally:
        os.close(fd)
    return job.folder / relative


def _unlink_own(folder: int, name: str) -> None:
    try:
        os.unlink(name, dir_fd=folder)
    except FileNotFoundError:
        pass


def retire_own_in_job(job: Job, relative: str, held: tuple[str, int]) -> bool | Finding:
    """Remove the file at ``relative``, a ``/``-separated path below the job directory, only when it is the one the
    job published there, whose sha256 and size are ``held``, each folder on the way opened from the one above it
    with no link followed, then the folder synced. Only for a file no receipt credits whose bytes no longer hold, such
    as a failed build's report the late recheck withdrew a result of (bead bhn-tt5n3). The
    entry is first renamed to a private name of its own in its folder, the job's trash, that no other writer names,
    and judged there: a check of the path before an unlink could pass on the job's file and then remove one another
    writer put in its place between the two. The job's file is unlinked from the trash; anything else is renamed
    back with no replace and left as it was, or, when a third file took the name meanwhile, kept under its trash
    name, which the job's removal takes. True once the job's file is gone; False when nothing, or another writer's
    entry, stands at ``relative``; ``build.path_refused`` as :func:`publish_in_job` gives it."""
    *folders, name = relative.split("/")
    try:
        fd = _folder_below(job, folders, relative)
    except _Refused as stopped:
        return stopped.finding
    try:
        entry = _entry_name(name, relative)
        trash = f".{entry}.{secrets.token_hex(8)}.retired"
        try:
            os.rename(entry, trash, src_dir_fd=fd, dst_dir_fd=fd)
        except FileNotFoundError:
            return False
        own = _holds(fd, trash, held)
        if own:
            os.unlink(trash, dir_fd=fd)
        else:
            _put_back(fd, trash, entry)
        os.fsync(fd)
    finally:
        os.close(fd)
    return own


def _holds(folder: int, name: str, held: tuple[str, int]) -> bool:
    """True when ``name`` in the open ``folder`` is a regular file of ``held``, its sha256 and size, read with no
    link followed and at most one byte past that size."""
    sha256, size = held
    try:
        fd = os.open(name, _READ, dir_fd=folder)
    except OSError:
        return False
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return False
        digest = hashlib.sha256()
        read = 0
        while read <= size and (chunk := os.read(fd, min(_CHUNK, size + 1 - read))):
            digest.update(chunk)
            read += len(chunk)
    finally:
        os.close(fd)
    return read == size and digest.hexdigest() == sha256


def _put_back(folder: int, trash: str, entry: str) -> None:
    """Rename ``trash`` in the open ``folder`` back to ``entry``, never over anything there; where the file system has
    no no-replace rename, by a link, then the trash name unlinked. A name taken meanwhile keeps ``trash`` as it is."""
    try:
        if not rename_new_at(folder, trash, folder, entry):
            os.link(trash, entry, src_dir_fd=folder, dst_dir_fd=folder, follow_symlinks=False)
            os.unlink(trash, dir_fd=folder)
    except FileExistsError:
        pass


def _source_folder(job: int) -> int:
    os.mkdir(SOURCE_DIR, 0o755, dir_fd=job)
    return os.open(SOURCE_DIR, _FOLDER, dir_fd=job)


def materialise_version(
    repo: pygit2.Repository, commit: pygit2.Oid, project_path: str, folder: Path, manifest: VersionManifest
) -> tuple[Finding, ...] | Finding:
    """Write V's source of the project folder ``project_path``, and its version documents, into ``folder``, a new
    empty folder, as a job stages them: the warnings of the links skipped, or the finding that stopped it. A release
    reads a kept build's part keys over it (design-v8.7 §2 Required outputs, O19)."""
    target = os.open(folder, _FOLDER)
    try:
        return _materialise(repo, commit, project_path, target, manifest)
    except _Refused as stopped:
        return stopped.finding
    finally:
        os.close(target)


def _materialise(
    repo: pygit2.Repository, commit: pygit2.Oid, project_path: str, target: int, manifest: VersionManifest
) -> tuple[Finding, ...]:
    """Write V's source of the project folder, and its version documents, into the open folder ``target``; the
    warnings of the links skipped."""
    tree = repo[commit].peel(pygit2.Tree)
    prefix = tree_prefix(project_path).rstrip("/")
    if prefix:
        tree = repo[tree[prefix].id].peel(pygit2.Tree)
    writer = _Writer(repo, frozenset(manifest.source))
    writer.tree(tree, target, "")
    return tuple(writer.skipped)


def _entry_name(name: str, path: str) -> str:
    if name in ("", ".", "..", ".git") or "/" in name or "\x00" in name:
        raise _Refused(_path_refused(path or name, "names no file of its folder"))
    return name


def _folders_of(paths: frozenset[str]) -> frozenset[str]:
    """Every folder that holds one of ``paths``, as a project-relative path."""
    found: set[str] = set()
    for path in paths:
        parts = path.split("/")
        found.update("/".join(parts[:depth]) for depth in range(1, len(parts)))
    return frozenset(found)


class _Writer:
    """Writes the wanted files of one tree below a folder, within the job's bounds, and keeps the links it
    skipped: the manifest's source files and everything below the version's documents."""

    def __init__(self, repo: pygit2.Repository, source: frozenset[str]) -> None:
        self.repo = repo
        self.source = source
        self.folders = _folders_of(source) | {STATE_DIR, VERSION_DOCS}
        self.entries = 0
        self.files = 0
        self.size = 0
        self.skipped: list[Finding] = []

    def _wanted(self, path: str) -> bool:
        return path in self.source or path.startswith(f"{VERSION_DOCS}/")

    def _visit(self, path: str) -> None:
        self.entries += 1
        if self.entries > MAX_ENTRIES:
            message = f"the version's tree passes the job's bound of {MAX_ENTRIES:,} entries at {path}"
            raise _Refused(error(PATH_REFUSED, path, message))

    def tree(self, tree: pygit2.Tree, folder: int, at: str) -> None:
        for entry in tree:
            path = f"{at}{entry.name}"
            self._visit(path)
            mode = FileMode(entry.filemode)
            if mode == FileMode.TREE:
                if path in self.folders or self._wanted(path):
                    self._folder(entry.id, folder, _entry_name(str(entry.name), path), path)
            elif not self._wanted(path):
                continue
            elif mode in _MODES:
                self.blob(entry.id, folder, _entry_name(str(entry.name), path), path, _MODES[mode])
            elif mode == FileMode.LINK:
                message = f"{path} is a link in the version, and the job materialises no link"
                self.skipped.append(
                    Finding(code=LINK_SKIPPED, severity=Severity.warning, path=path, message=message)
                )

    def _folder(self, oid: pygit2.Oid, folder: int, name: str, path: str) -> None:
        os.mkdir(name, 0o755, dir_fd=folder)
        child = os.open(name, _FOLDER, dir_fd=folder)
        try:
            self.tree(self.repo[oid].peel(pygit2.Tree), child, f"{path}/")
        finally:
            os.close(child)

    def blob(self, oid: pygit2.Oid, folder: int, name: str, path: str, mode: int) -> None:
        _, size = self.repo.odb.read_header(oid)
        self.files += 1
        self.size += size
        if self.files > MAX_FILES or self.size > MAX_BYTES:
            message = f"the version's source passes the job's bound of {MAX_FILES:,} files or {MAX_BYTES:,} bytes at {path}"
            raise _Refused(error(PATH_REFUSED, path, message))
        _write_at(folder, name, self.repo[oid].peel(pygit2.Blob).data, mode)


def _staged_inputs(source: int, manifest: VersionManifest) -> dict[str, tuple[str, str]]:
    """Each input the manifest lists, by name, as its project-relative path and the sha256 of the bytes the job
    staged; ``build.input_mismatch`` for one whose path isn't a project-relative path the manifest lists as source
    with the same sha256, or whose staged copy isn't a regular file within the bound with the manifest's bytes."""
    staged: dict[str, tuple[str, str]] = {}
    for name, entry in sorted(manifest.inputs.items()):
        relative, expected = entry.path, entry.sha256
        listed = not violations(_RELATIVE_PATH, relative) and manifest.source.get(relative) == expected
        if not listed or _staged_digest(source, relative) != expected:
            message = (
                f"the input {name}, {relative}, isn't staged as the version's source with the sha256 {expected} "
                "the version's manifest lists, so the job builds nothing from other bytes"
            )
            shown = relative if listed else ".benchhand/version/manifest.json"
            raise _Refused(error(INPUT_MISMATCH, shown, message, subject=name))
        staged[name] = (relative, expected)
    return staged


def _staged_digest(source: int, relative: str) -> str | None:
    """The sha256 of the regular file at ``relative`` below the job's source, read once within the bound with no
    link followed; None for anything else."""
    try:
        found = source_read.load(source, relative, MAX_INPUT_BYTES)
    except (source_read.LinkedFolder, source_read.Moved, source_read.TooLarge, source_read.Unreadable):
        return None
    if found is None or found.kind != "file" or not found.steady:
        return None
    return hashlib.sha256(found.data).hexdigest()
