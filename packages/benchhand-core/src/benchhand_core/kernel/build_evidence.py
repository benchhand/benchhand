# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The evidence a finished build is credited from (design-v8.7 §5 Build, §3 Build tree; M3.7, bead bhn-ni4ib.8).

A ``model/build`` job's journal row and kept result say what the job reported. They are no proof that its job
directory holds the build: the directory may have been removed, or hold another job's files. So ``jobs.status``,
``jobs.cancel`` and ``jobs.result`` credit a succeeded build only once :func:`build_evidence` finds, below the
project folder, with no link followed and every read bounded:

- the job directory ``.benchhand/tmp/job-<job_id>/``, named by the very id the journal and the payload name;
- its ``receipt.json``, a regular file the ``store/receipt`` schema accepts, that names this job, this project and
  the version commit the kept payload names;
- its ``checks.json``, whose bytes hash to the receipt's ``checks_sha256`` and which names the same version commit;
- each output the receipt lists, a regular file at its role that hashes to its ``sha256`` and ``size``.

Anything else is ``build.evidence_missing``, which names what is missing, and the build gets no credit. This is a
build's own check: spec 004's kept-result read of any other kind still doesn't hash anything again (spec 004).

:func:`copy_built_part` makes the same check of a build, by its job and version commit, and then copies one built
part's STEP and features document out of the job directory: the receipt's one row of each for the part, each file
read once, with no link followed, within a cap the caller sets, into a new file, and held to the row's sha256 and
size. A topology run reads a part's design space so (design-v8.7 §6 Topology optimisation; M3.21), and never from a
path it was handed."""

from __future__ import annotations

import errno
import hashlib
import json
import os
import re
import stat
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from benchhand_contracts import Finding, violations

from benchhand_core.checks.outputs import PlannedOutput, measure
from benchhand_core.jobs.paths import JOB_DIR_PREFIX, JOB_DIRS, RECEIPT_FILE
from benchhand_core.project.open import Opened, inspect_project
from benchhand_core.record.finding import error

__all__ = ["EVIDENCE_MISSING", "BuiltFile", "BuiltPart", "build_evidence", "copy_built_part"]

EVIDENCE_MISSING = "build.evidence_missing"
CHECKS_FILE = "checks.json"
DOCUMENT_MAX_BYTES = 64 << 20
"""The most bytes of a receipt or ``checks.json`` read: 64 MiB, past the largest either contract holds."""
_RECEIPT = "https://benchhand.dev/contracts/store/receipt.schema.json"
_CHECKS = "https://benchhand.dev/contracts/store/checks.schema.json"
_FOLDER = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_FILE = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
_ROOT = os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC
_ACTION = "Build the version again with model.build."
_CHUNK = 1 << 20
_JOB_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
"""A job id, as ``jobs/job``'s ``JobId`` has it: one name of a folder, never a path."""
_NEW = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC


@dataclass(frozen=True)
class BuiltFile:
    """A file of a build the core copied: the ``path`` of the copy, and the ``role``, ``sha256`` and ``size`` the
    receipt names, which the copy's bytes have."""

    path: Path
    role: str
    sha256: str
    size: int


@dataclass(frozen=True)
class BuiltPart:
    """A built part's ``step`` and ``features`` document, as :func:`copy_built_part` copied them."""

    step: BuiltFile
    features: BuiltFile


class _Missing(Exception):
    """The evidence doesn't hold: ``why`` says what is missing."""

    def __init__(self, why: str) -> None:
        super().__init__(why)
        self.why = why


def build_evidence(root: Path | None, job_id: str, kept: Mapping[str, Any] | None) -> Finding | None:
    """None when the job directory of the build ``job_id`` below the project folder ``root`` holds the whole build
    its kept result ``kept`` reports (the module's rules); else ``build.evidence_missing``."""
    try:
        commit = _reported_commit(kept, job_id)
        folder, _ = _verified_folder(root, job_id, commit)
        os.close(folder)
    except _Missing as missing:
        return _missing_finding(job_id, missing)
    return None


def copy_built_part(
    root: Path | None, build: tuple[str, str], pn: str, into: Path, caps: tuple[int, int]
) -> BuiltPart | Finding:
    """The STEP and the features document of the part ``pn`` of the build ``build``, its job id and version commit,
    below the project folder ``root``, copied into the existing folder ``into`` as ``part.step`` and
    ``features.json``, once the whole build holds (the module's rules). ``caps`` is the most bytes of the STEP and
    of the features document copied. Else ``build.evidence_missing``, which says what is missing, such as a receipt
    that lists no STEP or no features document of ``pn``."""
    job_id, commit = build
    try:
        folder, receipt = _verified_folder(root, job_id, commit)
        try:
            step, features = _part_rows(receipt["outputs"], pn)
            return BuiltPart(
                _copy_row(folder, step, into / "part.step", caps[0]),
                _copy_row(folder, features, into / "features.json", caps[1]),
            )
        finally:
            os.close(folder)
    except _Missing as missing:
        return _missing_finding(job_id, missing)


def _missing_finding(job_id: str, missing: _Missing) -> Finding:
    named = _JOB_ID.fullmatch(job_id) is not None
    shown = f"{JOB_DIRS}/{JOB_DIR_PREFIX}{job_id}" if named else JOB_DIRS
    message = (
        f"the build job {job_id if named else repr(job_id[:64])} is credited with no build: {missing.why}"
    )
    return error(EVIDENCE_MISSING, shown, message[:4000], subject=job_id if named else "job", action=_ACTION)


def _verified_folder(root: Path | None, job_id: str, commit: str) -> tuple[int, dict[str, Any]]:
    """A descriptor of the job directory of ``job_id`` below ``root`` and its receipt, once the whole build of
    ``commit`` holds; the caller closes the descriptor."""
    project_id = _project_id(root)
    assert root is not None  # _project_id refuses no root
    folder = _job_folder(root, job_id)
    try:
        return folder, _check_folder(folder, (job_id, project_id, commit))
    except BaseException:
        os.close(folder)
        raise


def _reported_commit(kept: Mapping[str, Any] | None, job_id: str) -> str:
    payload = kept.get("payload") if isinstance(kept, Mapping) else None
    if not isinstance(payload, Mapping) or payload.get("job_id") != job_id:
        raise _Missing("its kept result holds no build payload of this job")
    commit = payload.get("version_commit")
    if not isinstance(commit, str):
        raise _Missing("its kept result names no version commit")
    return commit


def _project_id(root: Path | None) -> str:
    opened = None if root is None else inspect_project(root)
    if not isinstance(opened, Opened):
        raise _Missing("the call names no open project to read its job directory in")
    return opened.project_id


def _job_folder(root: Path, job_id: str) -> int:
    """A descriptor of ``.benchhand/tmp/job-<job_id>/`` below ``root``, each folder opened with no link followed."""
    if not _JOB_ID.fullmatch(job_id):
        raise _Missing("its job id isn't a job id, one folder name")
    fd = os.open(root, _ROOT)
    try:
        for name in (*JOB_DIRS.split("/"), f"{JOB_DIR_PREFIX}{job_id}"):
            child = os.open(name, _FOLDER, dir_fd=fd)
            os.close(fd)
            fd = child
    except OSError:
        os.close(fd)
        raise _Missing("its job directory is gone, a link or no folder") from None
    return fd


def _read(folder: int, name: str) -> bytes:
    """The bytes of the regular file ``name`` in ``folder``, read once with no link followed, within the bound."""
    try:
        fd = os.open(name, _FILE, dir_fd=folder)
    except OSError as failure:
        why = "is missing" if failure.errno == errno.ENOENT else "is a link or can't be opened"
        raise _Missing(f"its {name} {why}") from None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > DOCUMENT_MAX_BYTES:
            raise _Missing(f"its {name} isn't a regular file within {DOCUMENT_MAX_BYTES} bytes")
        chunks: list[bytes] = []
        left = DOCUMENT_MAX_BYTES + 1
        while left > 0 and (chunk := os.read(fd, left)):
            chunks.append(chunk)
            left -= len(chunk)
    except OSError:
        raise _Missing(f"its {name} can't be read") from None
    finally:
        os.close(fd)
    if left <= 0:
        raise _Missing(f"its {name} is over {DOCUMENT_MAX_BYTES} bytes")
    return b"".join(chunks)


def _document(data: bytes, schema: str, name: str) -> dict[str, Any]:
    try:
        found = json.loads(data)
    except (ValueError, RecursionError):
        raise _Missing(f"its {name} isn't JSON") from None
    if not isinstance(found, dict) or violations(schema, found):
        raise _Missing(f"its {name} breaks its contract")
    return found


def _check_folder(folder: int, expected: tuple[str, str, str]) -> dict[str, Any]:
    """The receipt, once the checks and the outputs in the open job directory ``folder`` hold, against the job's id,
    the project's and the reported version commit."""
    job_id, project_id, commit = expected
    receipt = _document(_read(folder, RECEIPT_FILE), _RECEIPT, RECEIPT_FILE)
    named = (receipt["job_id"], receipt["project_id"], receipt["recipe"]["version_commit"])
    if named != expected:
        raise _Missing(
            f"its receipt names the job {named[0]} of the project {named[1]} at {named[2]}, not the job "
            f"{job_id} of {project_id} at {commit}"
        )
    checks = _read(folder, CHECKS_FILE)
    if hashlib.sha256(checks).hexdigest() != receipt["checks_sha256"]:
        raise _Missing(f"its {CHECKS_FILE} isn't the one its receipt names")
    if _document(checks, _CHECKS, CHECKS_FILE).get("version_commit") != commit:
        raise _Missing(f"its {CHECKS_FILE} names another version commit")
    _check_outputs(folder, receipt["outputs"])
    return receipt


def _check_outputs(folder: int, rows: list[dict[str, Any]]) -> None:
    plan = [PlannedOutput(row["role"], row["subject"]) for row in rows]
    for row, found in zip(rows, measure(plan, folder), strict=True):
        measured = found.found
        if measured is None or (measured["sha256"], measured["size"]) != (row["sha256"], row["size"]):
            raise _Missing(f"its output {row['role']} isn't the file its receipt names")


def _part_rows(rows: list[dict[str, Any]], pn: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """The receipt's one row of the STEP of ``pn``, as a made part's role or in its kernel's folder, and its one row
    of the features document, in its kernel's folder."""
    mine = [row for row in rows if row["subject"] == pn]
    steps = [
        row
        for row in mine
        if row["role"] == f"step/{pn}.step"
        or (row["role"].startswith("kernel/") and row["role"].endswith(f"/parts/{pn}/part.step"))
    ]
    features = [
        row
        for row in mine
        if row["role"].startswith("kernel/") and row["role"].endswith(f"/parts/{pn}/features.json")
    ]
    for found, what in ((steps, "STEP"), (features, "features document")):
        if len(found) != 1:
            raise _Missing(f"its receipt lists {len(found)} {what} rows of {pn}, not one")
    return steps[0], features[0]


def _copy_row(folder: int, row: dict[str, Any], target: Path, cap: int) -> BuiltFile:
    """Copy the output ``row`` names, below the open job directory ``folder``, to the new file ``target``: read once
    with no link followed, at most ``cap`` bytes, and held to the row's sha256 and size."""
    role, size = row["role"], row["size"]
    if size > cap:
        raise _Missing(f"its {role} holds {size} bytes, over the {cap} this reader takes")
    try:
        source = _open_role(folder, role)
    except OSError:
        raise _Missing(f"its output {role} is gone, a link or can't be opened") from None
    try:
        digest, copied = _copy_into(source, target, size)
    except OSError as failure:
        raise _Missing(f"its output {role} can't be copied: {failure.strerror}") from None
    finally:
        os.close(source)
    if (digest, copied) != (row["sha256"], size):
        raise _Missing(f"its output {role} isn't the file its receipt names")
    return BuiltFile(target, role, digest, size)


def _open_role(folder: int, role: str) -> int:
    """A descriptor of the regular file at ``role`` below ``folder``, each part opened with no link followed."""
    *folders, name = role.split("/")
    fd = os.dup(folder)
    try:
        for each in folders:
            child = os.open(each, _FOLDER, dir_fd=fd)
            os.close(fd)
            fd = child
        found = os.open(name, _FILE, dir_fd=fd)
    finally:
        os.close(fd)
    if not stat.S_ISREG(os.fstat(found).st_mode):
        os.close(found)
        raise OSError(errno.EINVAL, "not a regular file")
    return found


def _copy_into(source: int, target: Path, size: int) -> tuple[str, int]:
    """The sha256 and the count of the bytes read from ``source``, at most ``size`` plus one, each written to the new
    file ``target``."""
    digest, copied = hashlib.sha256(), 0
    out = os.open(target, _NEW, 0o600)
    try:
        while copied <= size and (chunk := os.read(source, min(_CHUNK, size + 1 - copied))):
            digest.update(chunk)
            copied += len(chunk)
            view = memoryview(chunk)
            while view:
                view = view[os.write(out, view) :]
    finally:
        os.close(out)
    return digest.hexdigest(), copied
