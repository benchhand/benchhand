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
- each output the receipt lists, a regular file at its role that hashes to its ``sha256`` and ``size``;
- each part row with a key bound to the version (design-v8.7 §9 Part cache, Binding; M3.9): its key is its key
  document's, and :func:`~benchhand_core.kernel.reuse.bound_key` recomputes it from the job's staged source, the
  ``[build.inputs]`` the version's manifest lists with the sha256 the receipt records, and the environment keys the
  row holds. No part-cache entry and no provider is read, so an evicted entry or a host with no provider installed
  changes nothing.

Anything else is ``build.evidence_missing``, which names what is missing, or ``build.reuse_unbound`` for a part row
whose key the version no longer gives, and the build gets no credit. This is a
build's own check: spec 004's kept-result read of any other kind still doesn't hash anything again (spec 004)."""

from __future__ import annotations

import errno
import hashlib
import json
import os
import stat
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from benchhand_contracts import Finding, violations
from benchhand_contracts.models.store.manifest_schema import VersionManifest
from pydantic import ValidationError

from benchhand_core.checks.outputs import PlannedOutput, measure
from benchhand_core.jobs.paths import JOB_DIR_PREFIX, JOB_DIRS, RECEIPT_FILE
from benchhand_core.kernel.part_plan import StagedFile
from benchhand_core.kernel.reuse import bound_key
from benchhand_core.project.job import SOURCE_DIR
from benchhand_core.project.manifest import MANIFEST_FILE
from benchhand_core.project.open import Opened, inspect_project
from benchhand_core.record.finding import error

__all__ = ["EVIDENCE_MISSING", "REUSE_UNBOUND", "build_evidence"]

EVIDENCE_MISSING = "build.evidence_missing"
REUSE_UNBOUND = "build.reuse_unbound"
CHECKS_FILE = "checks.json"
DOCUMENT_MAX_BYTES = 64 << 20
"""The most bytes of a receipt or ``checks.json`` read: 64 MiB, past the largest either contract holds."""
_RECEIPT = "https://benchhand.dev/contracts/store/receipt.schema.json"
_CHECKS = "https://benchhand.dev/contracts/store/checks.schema.json"
_FOLDER = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_FILE = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
_ROOT = os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC
_ACTION = "Build the version again with model.build."


class _Missing(Exception):
    """The evidence doesn't hold: ``why`` says what is missing."""

    def __init__(self, why: str, code: str = EVIDENCE_MISSING) -> None:
        super().__init__(why)
        self.why = why
        self.code = code


def build_evidence(root: Path | None, job_id: str, kept: Mapping[str, Any] | None) -> Finding | None:
    """None when the job directory of the build ``job_id`` below the project folder ``root`` holds the whole build
    its kept result ``kept`` reports (the module's rules); else ``build.evidence_missing``."""
    shown = f"{JOB_DIRS}/{JOB_DIR_PREFIX}{job_id}"
    try:
        commit = _reported_commit(kept, job_id)
        project_id = _project_id(root)
        assert root is not None  # _project_id refuses no root
        folder = _job_folder(root, job_id)
        try:
            receipt = _check_folder(folder, (job_id, project_id, commit))
        finally:
            os.close(folder)
        _check_parts(root / shown / SOURCE_DIR, receipt)
    except _Missing as missing:
        message = f"the build job {job_id} is credited with no build: {missing.why}"
        return error(missing.code, shown, message[:4000], subject=job_id, action=_ACTION)
    return None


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
    """The receipt, the checks and the outputs in the open job directory ``folder``, against the job's id, the
    project's and the reported version commit."""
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


def _check_parts(source: Path, receipt: Mapping[str, Any]) -> None:
    """Each part row with a key bound to the version's staged ``source`` (the module's rules)."""
    keyed = [row for row in receipt["parts"] if "key" in row]
    if not keyed:
        return
    inputs = _staged_inputs(source, receipt["recipe"]["inputs"])
    for row in keyed:
        if not bound_key(source, row, inputs):
            why = f"its part row {row['pn']} names a key the version's source and the row don't give"
            raise _Missing(why, REUSE_UNBOUND)


def _staged_inputs(source: Path, recorded: Mapping[str, str]) -> dict[str, StagedFile]:
    """Each ``[build.inputs]`` file the version's manifest lists, at its staged path, with the sha256 the receipt
    records; ``_Missing`` when the manifest doesn't read or lists other inputs than the receipt."""
    try:
        manifest = VersionManifest.model_validate_json(_bounded(source / MANIFEST_FILE))
    except (OSError, ValidationError):
        raise _Missing(f"its staged {MANIFEST_FILE} can't be read") from None
    if set(manifest.inputs) != set(recorded):
        raise _Missing(f"its staged {MANIFEST_FILE} lists other inputs than its receipt")
    return {name: StagedFile(source / entry.path, recorded[name]) for name, entry in manifest.inputs.items()}


def _bounded(path: Path) -> bytes:
    """The bytes of the regular file ``path``, its last component opened with no link followed, within the bound."""
    with os.fdopen(os.open(path, _FILE), "rb") as file:
        info = os.fstat(file.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > DOCUMENT_MAX_BYTES:
            raise OSError(errno.EINVAL, "not a regular file within the bound")
        return file.read(DOCUMENT_MAX_BYTES + 1)


def _check_outputs(folder: int, rows: list[dict[str, Any]]) -> None:
    plan = [PlannedOutput(row["role"], row["subject"]) for row in rows]
    for row, found in zip(rows, measure(plan, folder), strict=True):
        measured = found.found
        if measured is None or (measured["sha256"], measured["size"]) != (row["sha256"], row["size"]):
            raise _Missing(f"its output {row['role']} isn't the file its receipt names")
