# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A build's job directory: the version a build reads, materialised from its commit (design-v8.7 §§3, 5 Build, 9;
M3.1, bead bhn-ni4ib.1).

:func:`open_job` resolves the version to its commit V once, from the tag a named save wrote for this project. Under
the project's store lock it creates ``tmp/job-<ulid>/`` in the project folder and writes ``owner.json``
(``store/job-owner``: the process's pid, its start identity and the host), then releases the lock. Outside the lock
it materialises V's tree of the project folder into ``source/`` below the job directory: every file is written from
its git blob, never read from the working tree, so an edit saved after the version, of a part, of a ``[build.inputs]``
file or of the machine library, changes nothing the build reads. ``.benchhand/version/`` comes with it, so the
machine is the version's snapshot (``.benchhand/version/machines/<process>.json``), never the live library's.

Each ``[build.inputs]`` file the version's manifest lists is hashed as staged, and a staged file whose sha256 isn't
the manifest's is ``build.input_mismatch``: never a build of other bytes than the version's. :func:`write_receipt`
records the version commit and those hashes as the receipt's recipe (``store/receipt``), so they equal the version
tree's.

Containment: every folder is created and opened from the one above it with no link followed, starting at the
project folder, so a ``tmp`` that is a link is ``build.path_refused`` and nothing is written through it. A tree entry
whose name could leave its folder is refused the same way. A link in V's tree is not materialised: the job holds no
link, and the warning ``build.link_skipped`` names it; a model that opens it fails on its own. A materialisation that
fails removes the job directory it made, which holds only benchhand's own files."""

from __future__ import annotations

import errno
import hashlib
import json
import os
import shutil
import socket
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

import pygit2
from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.store.job_owner_schema import JobOwnerRecord
from benchhand_contracts.models.store.receipt_schema import BuildReceipt
from pygit2.enums import FileMode

from benchhand_core.jobs.identity import process_identity
from benchhand_core.project.open import Opened
from benchhand_core.project.store import Store, find_store
from benchhand_core.project.ulid import new_ulid
from benchhand_core.project.versions import read_manifest, saved_versions, tree_prefix
from benchhand_core.record.finding import error
from benchhand_core.storage.lock import hold_store_lock

__all__ = [
    "INPUT_MISMATCH",
    "LINK_SKIPPED",
    "OWNER_FILE",
    "PATH_REFUSED",
    "RECEIPT_FILE",
    "SOURCE_DIR",
    "VERSION_UNKNOWN",
    "Job",
    "StagedInput",
    "open_job",
    "write_receipt",
]

TMP_DIR = "tmp"
JOB_PREFIX = "job-"
OWNER_FILE = "owner.json"
SOURCE_DIR = "source"
RECEIPT_FILE = "receipt.json"
VERSION_UNKNOWN = "build.version_unknown"
INPUT_MISMATCH = "build.input_mismatch"
PATH_REFUSED = "build.path_refused"
LINK_SKIPPED = "build.link_skipped"
MAX_FILES = 100_000
"""The most files one job materialises."""
MAX_BYTES = 4 << 30
"""The most bytes one job materialises: 4 GiB."""
_FOLDER = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)
_CREATE = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)
_MODES = {FileMode.BLOB: 0o644, FileMode.BLOB_EXECUTABLE: 0o755}


@dataclass(frozen=True)
class StagedInput:
    """One ``[build.inputs]`` file as the job staged it: its path in the job's source and the sha256 of its bytes."""

    path: Path
    sha256: str


@dataclass(frozen=True)
class Job:
    """A job directory with V's source materialised in it: the job's id and folder, the version's name and commit,
    the staged source folder, each staged input by name, and the warnings of the materialisation."""

    job_id: str
    folder: Path
    version: str
    version_commit: pygit2.Oid
    source: Path
    inputs: Mapping[str, StagedInput]
    findings: tuple[Finding, ...] = ()


class _Refused(Exception):
    def __init__(self, finding: Finding) -> None:
        super().__init__(finding.message)
        self.finding = finding


def open_job(opened: Opened, version: str) -> Job | Finding:
    """The job directory of a build of ``version`` (its name, or its tag's name) of the project ``opened``, with V's
    source materialised in it. A version this project didn't save is ``build.version_unknown``; a ``tmp`` folder
    that is a link or a tree entry that names no file of its folder is ``build.path_refused``; a staged input whose
    bytes aren't the manifest's is ``build.input_mismatch``. A store lock held past its wait raises
    ``StorageBusyError``."""
    store = find_store(opened.folder)
    if not isinstance(store, Store):
        return _version_unknown(version, "the project folder is in no git repository")
    commit = _version_commit(store.repo, opened, version)
    if isinstance(commit, Finding):
        return commit
    manifest = read_manifest(store.repo, commit, opened.project_path)
    if manifest is None:
        return _version_unknown(version, "its commit holds no manifest a named save writes")
    job_id = new_ulid()
    with hold_store_lock(store.common_dir, opened.project_id):
        try:
            folder = _create_job_folder(opened.folder, job_id)
        except _Refused as refused:
            return refused.finding
    try:
        skipped = _materialise(store.repo, commit, opened.project_path, folder / SOURCE_DIR)
        staged = _staged_inputs(
            folder / SOURCE_DIR, {name: (entry.path, entry.sha256) for name, entry in manifest.inputs.items()}
        )
    except _Refused as refused:
        shutil.rmtree(folder, ignore_errors=True)
        return refused.finding
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    return Job(job_id, folder, manifest.version, commit, folder / SOURCE_DIR, staged, skipped)


def write_receipt(job: Job) -> Path:
    """Write ``receipt.json`` in the job directory, create-only: the recipe's version commit and the sha256 of each
    staged input by name (``store/receipt``). Gives its path."""
    receipt = BuildReceipt.model_validate(
        {
            "recipe": {
                "version_commit": str(job.version_commit),
                "inputs": {name: staged.sha256 for name, staged in sorted(job.inputs.items())},
            }
        }
    )
    data = json.dumps(receipt.model_dump(mode="json"), sort_keys=True, separators=(",", ":")).encode() + b"\n"
    path = job.folder / RECEIPT_FILE
    _write_in(job.folder, RECEIPT_FILE, data, 0o644)
    return path


def _version_unknown(version: str, why: str) -> Finding:
    return error(
        VERSION_UNKNOWN,
        version,
        f"the version {version} can't be built: {why}",
        subject=version,
        action="Name a version a named save of this project wrote.",
    )


def _version_commit(repo: pygit2.Repository, opened: Opened, version: str) -> pygit2.Oid | Finding:
    """The commit of this project's version ``version``, by its name or its tag's."""
    saved = saved_versions(repo, opened.project_id, opened.project_path)
    found = [tag for tag in saved.tags if version in (tag.version, tag.name)]
    if len(found) != 1 or found[0].commit is None:
        why = "this project saved no version of that name" if not found else "more than one tag names it"
        return _version_unknown(version, why)
    return found[0].commit


def _create_job_folder(project: Path, job_id: str) -> Path:
    """Create ``tmp/job-<job_id>/`` below ``project`` with its ``owner.json``, each folder opened from the one above
    it with no link followed."""
    top = os.open(project, _FOLDER)
    try:
        tmp = _folder_in(top, TMP_DIR, TMP_DIR, exist_ok=True)
        try:
            name = f"{JOB_PREFIX}{job_id}"
            job = _folder_in(tmp, name, f"{TMP_DIR}/{name}", exist_ok=False)
            try:
                _write_owner(job)
            finally:
                os.close(job)
            os.fsync(tmp)
        finally:
            os.close(tmp)
    finally:
        os.close(top)
    return project / TMP_DIR / f"{JOB_PREFIX}{job_id}"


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
    _write_at(job, OWNER_FILE, data, 0o644, sync=True)
    os.fsync(job)


def _folder_in(parent: int, name: str, shown: str, *, exist_ok: bool) -> int:
    """A descriptor of the folder ``name`` in ``parent``, made when missing (or always, without ``exist_ok``);
    ``build.path_refused`` when ``name`` is a link or no folder."""
    try:
        os.mkdir(name, 0o755, dir_fd=parent)
    except FileExistsError:
        if not exist_ok:
            raise
    try:
        return os.open(name, _FOLDER, dir_fd=parent)
    except OSError as failure:
        if failure.errno in (errno.ELOOP, errno.ENOTDIR):
            raise _Refused(_path_refused(shown, "is a link or no folder")) from None
        raise


def _path_refused(path: str, why: str) -> Finding:
    return error(PATH_REFUSED, path, f"{path} {why}, so the job writes nothing through it")


def _write_at(folder: int, name: str, data: bytes, mode: int, *, sync: bool = False) -> None:
    fd = os.open(name, _CREATE, mode, dir_fd=folder)
    try:
        view = memoryview(data)
        while view:
            view = view[os.write(fd, view) :]
        if sync:
            os.fsync(fd)
    finally:
        os.close(fd)


def _write_in(folder: Path, name: str, data: bytes, mode: int) -> None:
    fd = os.open(folder, _FOLDER)
    try:
        _write_at(fd, name, data, mode, sync=True)
        os.fsync(fd)
    finally:
        os.close(fd)


def _materialise(
    repo: pygit2.Repository, commit: pygit2.Oid, project_path: str, target: Path
) -> tuple[Finding, ...]:
    """Write V's tree of the project folder into ``target``, which it creates; the warnings of the links skipped."""
    tree = repo[commit].peel(pygit2.Tree)
    prefix = tree_prefix(project_path).rstrip("/")
    if prefix:
        tree = repo[tree[prefix].id].peel(pygit2.Tree)
    os.mkdir(target, 0o755)
    fd = os.open(target, _FOLDER)
    writer = _Writer(repo)
    try:
        writer.tree(tree, fd, "")
    finally:
        os.close(fd)
    return tuple(writer.skipped)


def _entry_name(name: str, path: str) -> str:
    if name in ("", ".", "..", ".git") or "/" in name or "\x00" in name:
        raise _Refused(_path_refused(path or name, "names no file of its folder"))
    return name


class _Writer:
    """Writes one tree's files below a folder, within the job's bounds, and keeps the links it skipped."""

    def __init__(self, repo: pygit2.Repository) -> None:
        self.repo = repo
        self.files = 0
        self.size = 0
        self.skipped: list[Finding] = []

    def tree(self, tree: pygit2.Tree, folder: int, at: str) -> None:
        for entry in tree:
            name = _entry_name(str(entry.name), f"{at}{entry.name}")
            path = f"{at}{name}"
            mode = FileMode(entry.filemode)
            if mode == FileMode.TREE:
                os.mkdir(name, 0o755, dir_fd=folder)
                child = os.open(name, _FOLDER, dir_fd=folder)
                try:
                    self.tree(self.repo[entry.id].peel(pygit2.Tree), child, f"{path}/")
                finally:
                    os.close(child)
            elif mode in _MODES:
                self.blob(entry.id, folder, path, _MODES[mode])
            elif mode == FileMode.LINK:
                message = f"{path} is a link in the version, and the job materialises no link"
                self.skipped.append(
                    Finding(code=LINK_SKIPPED, severity=Severity.warning, path=path, message=message)
                )

    def blob(self, oid: pygit2.Oid, folder: int, path: str, mode: int) -> None:
        _, size = self.repo.odb.read_header(oid)
        self.files += 1
        self.size += size
        if self.files > MAX_FILES or self.size > MAX_BYTES:
            message = f"the version's source passes the job's bound of {MAX_FILES:,} files or {MAX_BYTES:,} bytes at {path}"
            raise _Refused(error(PATH_REFUSED, path, message))
        _write_at(folder, path.rsplit("/", 1)[-1], self.repo[oid].peel(pygit2.Blob).data, mode)


def _staged_inputs(source: Path, listed: Mapping[str, tuple[str, str]]) -> dict[str, StagedInput]:
    """Each input the manifest lists, by name, hashed from the bytes the job staged; ``build.input_mismatch`` for
    one whose bytes aren't the manifest's or that the job holds no regular file for."""
    staged: dict[str, StagedInput] = {}
    for name, (relative, expected) in sorted(listed.items()):
        path = source / relative
        try:
            digest = hashlib.sha256(path.read_bytes()).hexdigest() if not path.is_symlink() else None
        except OSError:
            digest = None
        if digest != expected:
            message = (
                f"the input {name}, {relative}, isn't staged with the sha256 {expected} the version's manifest lists, "
                "so the job builds nothing from other bytes"
            )
            raise _Refused(error(INPUT_MISMATCH, relative, message, subject=name))
        staged[name] = StagedInput(path, expected)
    return staged
